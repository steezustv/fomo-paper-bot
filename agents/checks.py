"""Local scanner, score, skeptic, and sizer. On-chain gates live in strategy.gates."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from config import Settings
from risk.limits import size_order
from strategy.exits import pool_age_minutes


def scanner_check(token: dict, settings: Settings, now: datetime | None = None) -> tuple[bool, list[str], str]:
    now = now or datetime.now(timezone.utc)
    reasons: list[str] = []
    liq = token.get("liquidity_usd")
    if liq is None:
        return False, ["liquidity unknown"], "infra"
    liq = float(liq or 0)
    if liq < settings.min_liquidity_usd:
        reasons.append(f"liquidity ${liq:,.0f} < ${settings.min_liquidity_usd:,.0f}")
        return False, reasons, "liquidity"

    change = token.get("price_change_1h")
    if change is not None and abs(float(change)) > settings.max_h1_change_pct:
        reasons.append(
            f"1h change {abs(float(change)):.0f}% > {settings.max_h1_change_pct:.0f}% (too extended)"
        )
        return False, reasons, "extended"

    age = pool_age_minutes(token.get("created_at"), now)
    if age is None:
        return False, ["pool age unknown"], "unknown_age"
    if age < settings.min_pool_age_min:
        return False, [f"pool age {age:.1f}m < {settings.min_pool_age_min:.0f}m"], "too_young"
    if age > settings.max_pool_age_hours * 60.0:
        return False, [f"pool age {age / 60:.1f}h > {settings.max_pool_age_hours:.0f}h"], "pool_age"

    buys = token.get("txns_1h_buys")
    sells = token.get("txns_1h_sells")
    if buys is None and sells is None:
        return False, ["no 1h transaction data"], "infra"
    total_tx = int(buys or 0) + int(sells or 0)
    if total_tx < settings.min_txns_1h and liq < settings.min_activity_liquidity_usd:
        return False, ["very low 1h activity"], "activity"
    return True, [], "ok"


def analyst_score(token: dict) -> tuple[float, dict]:
    liq = float(token.get("liquidity_usd") or 0)
    vol_1h = float(token.get("volume_1h") or 0)
    buys = int(token.get("txns_1h_buys") or 0)
    sells = int(token.get("txns_1h_sells") or 0)
    change_1h = float(token.get("price_change_1h") or 0)

    liq_score = min(liq / 100_000.0, 1.0) * 30.0
    vol_score = min(vol_1h / 50_000.0, 1.0) * 25.0
    total_tx = buys + sells
    buy_ratio = (buys / total_tx) if total_tx > 0 else 0.5
    pressure_score = buy_ratio * 20.0
    extension_penalty = 0.0
    if change_1h > 80:
        extension_penalty = min((change_1h - 80) / 5.0, 15.0)
    score = max(0.0, min(100.0, liq_score + vol_score + pressure_score - extension_penalty + 15.0))
    breakdown = {
        "liquidity": round(liq_score, 1),
        "volume": round(vol_score, 1),
        "buy_pressure": round(pressure_score, 1),
        "extension_penalty": round(extension_penalty, 1),
        "final": round(score, 1),
    }
    return score, breakdown


def skeptic_check(token: dict, score: float, settings: Settings) -> tuple[bool, list[str], str]:
    reasons = []
    if score < settings.min_score:
        reasons.append(f"score {score:.0f} < {settings.min_score:.0f}")
    change_1h = float(token.get("price_change_1h") or 0)
    if change_1h > settings.late_h1_change_pct:
        reasons.append(f"already up {change_1h:.0f}% in 1h")
    liq = float(token.get("liquidity_usd") or 0)
    if liq < settings.low_liq_skeptic_usd and change_1h > settings.low_liq_move_pct:
        reasons.append("low liquidity and already moved")
    if reasons:
        code = "score" if score < settings.min_score else "skeptic"
        return False, reasons, code
    return True, [], "ok"


def full_evaluation(
    token: dict,
    balance_usd: float,
    settings: Settings,
    *,
    sol_price: float,
    now: datetime | None = None,
    live: bool = False,
    balance_sol: float = 0.0,
) -> dict[str, Any]:
    """Run the local agents. On-chain safety gates are applied by the engine after this."""
    now = now or datetime.now(timezone.utc)
    symbol = token.get("symbol") or token.get("name") or "UNKNOWN"
    results: dict[str, Any] = {
        "mint": token.get("mint") or token.get("base_token_address"),
        "symbol": symbol,
        "name": token.get("name"),
        "price": token.get("price_usd"),
        "liquidity": token.get("liquidity_usd"),
        "passed": False,
        "score": 0.0,
        "size": None,
        "kill_reasons": [],
        "reason_code": "ok",
        "pass_reasons": [],
        "agent_results": {},
    }

    price = float(token.get("price_usd") or 0)
    if price <= 0:
        results["kill_reasons"].append("invalid price")
        results["reason_code"] = "infra"
        return results

    scan_ok, scan_reasons, scan_code = scanner_check(token, settings, now)
    results["agent_results"]["scanner"] = {"passed": scan_ok, "reasons": scan_reasons}
    if not scan_ok:
        results["kill_reasons"].extend(f"Scanner: {reason}" for reason in scan_reasons)
        results["reason_code"] = scan_code
        return results

    score, breakdown = analyst_score(token)
    results["score"] = score
    results["agent_results"]["analyst"] = {"score": score, "breakdown": breakdown}

    skep_ok, skep_reasons, skep_code = skeptic_check(token, score, settings)
    results["agent_results"]["skeptic"] = {"passed": skep_ok, "reasons": skep_reasons}
    if not skep_ok:
        results["kill_reasons"].extend(f"Skeptic: {reason}" for reason in skep_reasons)
        results["reason_code"] = skep_code
        return results

    sized = size_order(
        balance_usd,
        price,
        sol_price,
        settings,
        balance_sol=balance_sol,
        live=live,
    )
    results["size"] = {
        "size_usd": sized.size_usd,
        "size_sol": sized.size_sol,
        "stop_price": sized.stop_price,
        "stop_pct": settings.stop_pct,
        "reason": sized.reason,
    }
    results["agent_results"]["sizer"] = results["size"]
    if not sized.ok:
        results["kill_reasons"].append(f"Sizer: {sized.reason}")
        results["reason_code"] = "size"
        return results

    results["passed"] = True
    results["reason_code"] = "pass"
    results["pass_reasons"] = [
        f"Score {score:.0f}",
        f"Liquidity ${float(token.get('liquidity_usd') or 0):,.0f}",
        f"Size ${sized.size_usd:.2f}",
    ]
    return results
