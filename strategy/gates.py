"""Fail-closed entry gates. Missing data is a reject, not a pass."""

from __future__ import annotations

from datetime import datetime

from config import Settings
from execution.pricing import price_impact_pct
from strategy.exits import pool_age_minutes


def authority_is_set(value) -> bool:
    if value is None:
        return False
    text = str(value).strip().lower()
    return text not in {"", "null", "none"}


def judge_authorities(info: dict | None) -> tuple[list[str], str]:
    if not isinstance(info, dict):
        return ["mint account unavailable"], "infra"
    reasons = []
    if authority_is_set(info.get("mintAuthority")):
        reasons.append("mint authority not revoked")
    if authority_is_set(info.get("freezeAuthority")):
        reasons.append("freeze authority not revoked")
    if reasons:
        return reasons, "authority"
    decimals = info.get("decimals")
    if decimals is None:
        return ["mint decimals unavailable"], "infra"
    return [], "ok"


def judge_holders(
    supply_ui: float | None,
    holder_amounts: list[float] | None,
    settings: Settings,
) -> tuple[list[str], str, float | None, float | None]:
    """Top-10 and largest-holder checks.

    The single largest account is treated as the pool vault when it holds at
    least `lp_holder_share_pct` of supply, then the remaining accounts are scored.
    """
    if supply_ui is None or supply_ui <= 0 or holder_amounts is None:
        return ["holder data unavailable"], "infra", None, None
    amounts = sorted((float(a) for a in holder_amounts if a and float(a) > 0), reverse=True)
    if len(amounts) < 2:
        return ["holder list too thin"], "holders", None, None
    if (amounts[0] / supply_ui * 100.0) >= settings.lp_holder_share_pct:
        amounts = amounts[1:]
    if not amounts:
        return ["no holders left after LP exclusion"], "holders", None, None
    top10_pct = sum(amounts[:10]) / supply_ui * 100.0
    dev_pct = amounts[0] / supply_ui * 100.0
    reasons = []
    if top10_pct > settings.max_top10_pct:
        reasons.append(f"top holders {top10_pct:.1f}% > {settings.max_top10_pct:.1f}%")
    if dev_pct > settings.max_dev_hold_pct:
        reasons.append(f"largest holder {dev_pct:.1f}% > {settings.max_dev_hold_pct:.1f}%")
    code = "holders" if reasons else "ok"
    return reasons, code, top10_pct, dev_pct


def judge_pool_age(created_at, now: datetime, settings: Settings) -> tuple[list[str], str]:
    age = pool_age_minutes(created_at, now)
    if age is None:
        return ["pool age unknown"], "unknown_age"
    if age < settings.min_pool_age_min:
        return [f"pool age {age:.1f}m < {settings.min_pool_age_min:.0f}m"], "too_young"
    max_minutes = settings.max_pool_age_hours * 60.0
    if age > max_minutes:
        return [f"pool age {age / 60:.1f}h > {settings.max_pool_age_hours:.0f}h"], "pool_age"
    return [], "ok"


def judge_liquidity(liquidity: float | None, settings: Settings) -> tuple[list[str], str]:
    if liquidity is None:
        return ["liquidity unknown"], "infra"
    if liquidity < settings.min_liquidity_usd:
        return [f"liquidity ${liquidity:,.0f} < ${settings.min_liquidity_usd:,.0f}"], "liquidity"
    return [], "ok"


def judge_sell_quote(quote: dict | None, settings: Settings) -> tuple[list[str], str, float | None]:
    if not isinstance(quote, dict) or not quote.get("outAmount"):
        return ["sell quote unavailable"], "infra", None
    impact = price_impact_pct(quote)
    if impact > settings.max_sell_impact_pct:
        return [f"sell impact {impact:.2f}% > {settings.max_sell_impact_pct:.2f}%"], "sell", impact
    return [], "ok", impact


def judge_rugcheck(report: dict | None, settings: Settings) -> tuple[list[str], str]:
    if not settings.rugcheck_enabled:
        return [], "ok"
    if not isinstance(report, dict) or "score_normalised" not in report:
        return ["rugcheck unavailable (fail closed)"], "infra"
    try:
        score = int(report.get("score_normalised"))
    except (TypeError, ValueError):
        return ["rugcheck score missing (fail closed)"], "infra"
    reasons = []
    if score > settings.rugcheck_max_score_normalised:
        reasons.append(
            f"rugcheck score_normalised {score} > {settings.rugcheck_max_score_normalised}"
        )
    for risk in report.get("risks") or []:
        if not isinstance(risk, dict):
            continue
        if str(risk.get("level") or "").lower() == "danger":
            name = risk.get("name") or "unnamed"
            reasons.append(f"rugcheck danger: {name}")
    if report.get("rugged") is True:
        reasons.append("rugcheck marked rugged")
    return (reasons, "rug") if reasons else ([], "ok")


def pair_liquidity_usd(pair: dict) -> float:
    """DexScreener sometimes sends `"liquidity": null`, which is not a dict."""
    liquidity = pair.get("liquidity") if isinstance(pair, dict) else None
    if not isinstance(liquidity, dict):
        return 0.0
    try:
        value = liquidity.get("usd")
        return float(value) if value is not None else 0.0
    except (TypeError, ValueError):
        return 0.0
