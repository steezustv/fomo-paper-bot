"""
Core agent checks based on the original rules.
Returns structured pass/fail with reasons.
"""

import logging
from typing import Dict, Any, List, Tuple
from config import (
    MIN_LIQUIDITY_USD, MAX_TOP10_PCT, MAX_H1_CHANGE_PCT,
    MIN_POOL_AGE_MIN, MIN_SCORE, MAX_DEV_HOLD_PCT,
    RISK_PER_TRADE_PCT, STOP_PCT, MAX_TICKET_USD, MIN_TICKET_USD
)

logger = logging.getLogger(__name__)


def scanner_check(token: Dict) -> Tuple[bool, List[str]]:
    """Scanner agent - hard liquidity and activity filters."""
    reasons = []
    liq = token.get("liquidity_usd") or 0
    h1_change = abs(token.get("price_change_1h") or 0)
    
    if liq < MIN_LIQUIDITY_USD:
        reasons.append(f"liquidity ${liq:,.0f} < ${MIN_LIQUIDITY_USD:,}")
    
    if h1_change > MAX_H1_CHANGE_PCT:
        reasons.append(f"1h change {h1_change:.0f}% > {MAX_H1_CHANGE_PCT}% (too extended)")
    
    # Basic activity - temporarily disabled for testing
    # buys = token.get("txns_1h_buys") or 0
    # sells = token.get("txns_1h_sells") or 0
    # if buys + sells < 10 and liq < 50000:
    #     reasons.append("very low 1h activity")
    
    passed = len(reasons) == 0
    return passed, reasons


def auditor_check(token: Dict) -> Tuple[bool, List[str]]:
    """
    Auditor - basic safety.
    Note: Full mint/freeze authority and honeypot checks require extra RPC calls.
    We do what we can with free public data and flag limitations.
    """
    reasons = []
    
    # Placeholder for deeper checks. In production we would call:
    # - GoPlus / RugCheck style endpoints if available for free
    # - Solana RPC for mint/freeze authority
    # For now we pass basic and note it.
    
    if token.get("liquidity_usd", 0) < 1000:
        reasons.append("liquidity too low for safe exit")
    
    # If we later add GoPlus or similar, put real checks here.
    passed = len(reasons) == 0
    return passed, reasons


def holder_watch_check(token: Dict) -> Tuple[bool, List[str]]:
    """
    Holder concentration.
    Full top-10 and bundle detection needs extra data sources.
    We approximate with available fields and are conservative.
    """
    reasons = []
    
    # Without full holder list we cannot do perfect top-10 %.
    # We flag high FDV + low liq as potential concentration risk.
    liq = token.get("liquidity_usd") or 0
    fdv = token.get("fdv") or 0
    if fdv > 0 and liq > 0 and (fdv / liq) > 50:
        reasons.append("FDV/liquidity ratio very high (possible concentrated holdings)")
    
    passed = len(reasons) == 0
    return passed, reasons


def analyst_score(token: Dict) -> Tuple[float, Dict]:
    """
    Simple scoring inspired by the original Analyst agent.
    Returns score 0-100 and breakdown.
    """
    liq = token.get("liquidity_usd") or 0
    vol_1h = token.get("volume_1h") or 0
    buys = token.get("txns_1h_buys") or 0
    sells = token.get("txns_1h_sells") or 0
    change_1h = token.get("price_change_1h") or 0
    
    # Liquidity component
    liq_score = min(liq / 100000, 1.0) * 30  # up to 30 pts
    
    # Volume / activity
    vol_score = min(vol_1h / 50000, 1.0) * 25
    
    # Buy pressure
    total_tx = buys + sells
    buy_ratio = (buys / total_tx) if total_tx > 0 else 0.5
    pressure_score = buy_ratio * 20
    
    # Not too extended
    extension_penalty = 0
    if change_1h > 80:
        extension_penalty = min((change_1h - 80) / 5, 15)
    
    score = max(0, min(100, liq_score + vol_score + pressure_score - extension_penalty + 15))  # base 15
    
    breakdown = {
        "liquidity": round(liq_score, 1),
        "volume": round(vol_score, 1),
        "buy_pressure": round(pressure_score, 1),
        "extension_penalty": round(extension_penalty, 1),
        "final": round(score, 1)
    }
    return score, breakdown


def skeptic_check(token: Dict, score: float) -> Tuple[bool, List[str]]:
    """Skeptic - reasons NOT to take the trade."""
    reasons = []
    
    if score < MIN_SCORE:
        reasons.append(f"score {score:.0f} < {MIN_SCORE}")
    
    change_1h = token.get("price_change_1h") or 0
    if change_1h > 800:  # Temporarily very high for testing
        reasons.append(f"already up {change_1h:.0f}% in 1h - late")
    
    liq = token.get("liquidity_usd") or 0
    if liq < 25000 and change_1h > 50:
        reasons.append("low liquidity + already moved")
    
    # More skeptical filters can be added
    passed = len(reasons) == 0
    return passed, reasons


def sizer(balance: float, token: Dict) -> Dict:
    """
    Position sizer following original math:
    risk_amount = balance * (RISK_PER_TRADE_PCT / 100)
    size = risk_amount / (STOP_PCT / 100)
    """
    risk_amount = balance * (RISK_PER_TRADE_PCT / 100.0)
    size = risk_amount / (STOP_PCT / 100.0)
    
    # Caps
    size = min(size, MAX_TICKET_USD)
    size = max(size, 0)
    
    if size < MIN_TICKET_USD:
        return {
            "size_usd": 0,
            "risk_usd": 0,
            "reason": f"calculated size ${size:.2f} below minimum ${MIN_TICKET_USD}"
        }
    
    stop_price = token["price_usd"] * (1 - STOP_PCT / 100.0)
    
    return {
        "size_usd": round(size, 2),
        "risk_usd": round(risk_amount, 2),
        "stop_price": stop_price,
        "stop_pct": STOP_PCT,
        "reason": "ok"
    }


def full_evaluation(token: Dict, balance: float) -> Dict:
    """
    Run all agents and return a clear decision.
    """
    results = {
        "mint": token.get("mint") or token.get("base_token_address"),
        "symbol": token.get("symbol") or token.get("name"),
        "name": token.get("name"),
        "price": token.get("price_usd"),
        "liquidity": token.get("liquidity_usd"),
        "passed": False,
        "score": 0,
        "size": None,
        "kill_reasons": [],
        "pass_reasons": [],
        "agent_results": {}
    }
    
    # 1. Scanner
    scan_ok, scan_reasons = scanner_check(token)
    results["agent_results"]["scanner"] = {"passed": scan_ok, "reasons": scan_reasons}
    if not scan_ok:
        results["kill_reasons"].extend(["Scanner: " + r for r in scan_reasons])
        return results
    
    # 2. Auditor
    aud_ok, aud_reasons = auditor_check(token)
    results["agent_results"]["auditor"] = {"passed": aud_ok, "reasons": aud_reasons}
    if not aud_ok:
        results["kill_reasons"].extend(["Auditor: " + r for r in aud_reasons])
        return results
    
    # 3. Holder Watch
    hold_ok, hold_reasons = holder_watch_check(token)
    results["agent_results"]["holder_watch"] = {"passed": hold_ok, "reasons": hold_reasons}
    if not hold_ok:
        results["kill_reasons"].extend(["HolderWatch: " + r for r in hold_reasons])
        return results
    
    # 4. Analyst
    score, breakdown = analyst_score(token)
    results["score"] = score
    results["agent_results"]["analyst"] = {"score": score, "breakdown": breakdown}
    
    # 5. Skeptic
    skep_ok, skep_reasons = skeptic_check(token, score)
    results["agent_results"]["skeptic"] = {"passed": skep_ok, "reasons": skep_reasons}
    if not skep_ok:
        results["kill_reasons"].extend(["Skeptic: " + r for r in skep_reasons])
        return results
    
    # 6. Sizer
    size_info = sizer(balance, token)
    results["size"] = size_info
    results["agent_results"]["sizer"] = size_info
    
    if size_info["size_usd"] <= 0:
        results["kill_reasons"].append("Sizer: " + size_info["reason"])
        return results
    
    # All passed
    results["passed"] = True
    results["pass_reasons"].append(f"Score {score:.0f}")
    results["pass_reasons"].append(f"Liquidity ${token.get('liquidity_usd', 0):,.0f}")
    results["pass_reasons"].append(f"Size ${size_info['size_usd']:.2f} (risk ${size_info['risk_usd']:.2f})")
    
    return results
