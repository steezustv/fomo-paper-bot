"""Paper fill prices.

Jupiter quotes are preferred. The fallback is a constant-product pool:
execution price moves by trade size versus half the pool's USD liquidity,
then an LP fee and a flat network + priority fee are applied.
"""

from __future__ import annotations

from decimal import Decimal

from config import Settings
from execution.types import Fill


def to_raw(amount_ui: float, decimals: int) -> int:
    if amount_ui <= 0 or decimals < 0:
        return 0
    quant = Decimal(str(amount_ui)) * (Decimal(10) ** decimals)
    return int(quant.to_integral_value(rounding="ROUND_DOWN"))


def price_impact_pct(quote: dict) -> float:
    """Return absolute price impact in percentage points (1.5 means 1.5%)."""
    if not isinstance(quote, dict):
        return 0.0
    if quote.get("priceImpact") is not None:
        try:
            return abs(float(quote["priceImpact"]))
        except (TypeError, ValueError):
            pass
    raw = quote.get("priceImpactPct")
    if raw is None:
        return 0.0
    try:
        # Swap API v2 reports this as a decimal ratio (0.01 == 1%).
        return abs(float(raw)) * 100.0
    except (TypeError, ValueError):
        return 0.0


def landing_fee_sol(quote: dict | None, settings: Settings) -> float:
    included = 0.0
    if isinstance(quote, dict):
        included = (
            int(quote.get("signatureFeeLamports") or 0)
            + int(quote.get("prioritizationFeeLamports") or 0)
            + int(quote.get("rentFeeLamports") or 0)
        ) / 1e9
    if included > 0:
        return included
    lamports = max(0, settings.priority_fee_lamports) + max(0, settings.network_fee_lamports)
    return lamports / 1e9


def _slippage_bps(mid: float, fill_price: float, side: str) -> float:
    if mid <= 0 or fill_price <= 0:
        return 0.0
    if side == "buy":
        return (fill_price / mid - 1.0) * 10_000.0
    return (mid / fill_price - 1.0) * 10_000.0


def jupiter_buy_fill(
    quote: dict,
    *,
    mint: str,
    symbol: str,
    decimals: int,
    mid: float,
    sol_price: float,
    settings: Settings,
) -> Fill | None:
    try:
        out_raw = int(quote.get("outAmount") or 0)
        in_raw = int(quote.get("inAmount") or 0)
    except (TypeError, ValueError):
        return None
    if out_raw <= 0 or in_raw <= 0 or decimals < 0 or sol_price <= 0:
        return None
    tokens = out_raw / (10 ** decimals)
    if tokens <= 0:
        return None
    sol_in = in_raw / 1e9
    if quote.get("inUsdValue") is not None:
        usd_swap = float(quote["inUsdValue"])
    else:
        usd_swap = sol_in * sol_price
    fee_sol = landing_fee_sol(quote, settings)
    fee_usd = fee_sol * sol_price
    usd = usd_swap + fee_usd
    price = usd / tokens
    return Fill(
        ok=True,
        side="buy",
        mint=mint,
        symbol=symbol,
        tokens=tokens,
        tokens_raw=out_raw,
        price_usd=price,
        usd_amount=usd,
        sol_amount=sol_in + fee_sol,
        fee_usd=fee_usd,
        fee_sol=fee_sol,
        slippage_bps=_slippage_bps(mid, price, "buy"),
        price_impact_pct=price_impact_pct(quote),
        source="jupiter",
        decimals=decimals,
        reason="jupiter buy quote",
    )


def jupiter_sell_fill(
    quote: dict,
    *,
    mint: str,
    symbol: str,
    decimals: int,
    tokens_ui: float,
    tokens_raw: int,
    mid: float,
    sol_price: float,
    settings: Settings,
) -> Fill | None:
    try:
        out_raw = int(quote.get("outAmount") or 0)
        in_raw = int(quote.get("inAmount") or 0)
    except (TypeError, ValueError):
        return None
    if out_raw <= 0 or in_raw <= 0 or sol_price <= 0:
        return None
    tokens = tokens_ui if tokens_ui > 0 else in_raw / (10 ** decimals)
    if tokens <= 0:
        return None
    sol_out = out_raw / 1e9
    if quote.get("outUsdValue") is not None:
        usd_swap = float(quote["outUsdValue"])
    else:
        usd_swap = sol_out * sol_price
    fee_sol = landing_fee_sol(quote, settings)
    fee_usd = fee_sol * sol_price
    usd = max(usd_swap - fee_usd, 0.0)
    price = usd / tokens
    return Fill(
        ok=True,
        side="sell",
        mint=mint,
        symbol=symbol,
        tokens=tokens,
        tokens_raw=tokens_raw or in_raw,
        price_usd=price,
        usd_amount=usd,
        sol_amount=max(sol_out - fee_sol, 0.0),
        fee_usd=fee_usd,
        fee_sol=fee_sol,
        slippage_bps=_slippage_bps(mid, price, "sell"),
        price_impact_pct=price_impact_pct(quote),
        source="jupiter",
        decimals=decimals,
        reason="jupiter sell quote",
    )


def model_buy_fill(
    *,
    mint: str,
    symbol: str,
    size_usd: float,
    mid: float,
    liquidity_usd: float,
    sol_price: float,
    decimals: int,
    settings: Settings,
) -> Fill:
    """Buy `size_usd` of cash against a constant-product pool."""
    if size_usd <= 0 or mid <= 0 or sol_price <= 0 or liquidity_usd <= 0 or decimals < 0:
        return Fill(ok=False, side="buy", mint=mint, symbol=symbol, source="model", reason="unpriceable buy")
    fee_sol = landing_fee_sol(None, settings)
    fee_usd = fee_sol * sol_price
    lp = settings.lp_fee_bps / 10_000.0
    quote_reserve = liquidity_usd / 2.0
    cash_for_pool = (size_usd - fee_usd) * (1.0 - lp)
    if cash_for_pool <= 0 or quote_reserve <= 0:
        return Fill(ok=False, side="buy", mint=mint, symbol=symbol, source="model", reason="fees exceed size")
    token_reserve = quote_reserve / mid
    tokens = token_reserve * cash_for_pool / (quote_reserve + cash_for_pool)
    if tokens <= 0:
        return Fill(ok=False, side="buy", mint=mint, symbol=symbol, source="model", reason="zero tokens")
    price = size_usd / tokens
    raw = to_raw(tokens, decimals)
    return Fill(
        ok=True,
        side="buy",
        mint=mint,
        symbol=symbol,
        tokens=tokens,
        tokens_raw=raw,
        price_usd=price,
        usd_amount=size_usd,
        sol_amount=size_usd / sol_price,
        fee_usd=fee_usd + (size_usd - fee_usd) * lp,
        fee_sol=fee_sol,
        slippage_bps=_slippage_bps(mid, price, "buy"),
        price_impact_pct=(cash_for_pool / quote_reserve) * 100.0,
        source="model",
        decimals=decimals,
        reason="constant-product fallback",
    )


def model_sell_fill(
    *,
    mint: str,
    symbol: str,
    tokens: float,
    tokens_raw: int,
    mid: float,
    liquidity_usd: float,
    sol_price: float,
    decimals: int,
    settings: Settings,
) -> Fill:
    if tokens <= 0:
        return Fill(ok=False, side="sell", mint=mint, symbol=symbol, source="model", reason="no tokens")
    if liquidity_usd <= 0 or mid <= 0:
        return Fill.zero(mint, "sell", "no liquidity", symbol)
    fee_sol = landing_fee_sol(None, settings) if sol_price > 0 else 0.0
    fee_usd = fee_sol * sol_price
    lp = settings.lp_fee_bps / 10_000.0
    quote_reserve = liquidity_usd / 2.0
    token_reserve = quote_reserve / mid
    gross = quote_reserve * tokens / (token_reserve + tokens)
    after_lp = gross * (1.0 - lp)
    usd = max(after_lp - fee_usd, 0.0)
    price = usd / tokens if tokens else 0.0
    return Fill(
        ok=True,
        side="sell",
        mint=mint,
        symbol=symbol,
        tokens=tokens,
        tokens_raw=tokens_raw,
        price_usd=price,
        usd_amount=usd,
        sol_amount=(usd / sol_price) if sol_price > 0 else 0.0,
        fee_usd=fee_usd + gross * lp,
        fee_sol=fee_sol,
        slippage_bps=_slippage_bps(mid, price, "sell"),
        price_impact_pct=(gross / quote_reserve) * 100.0 if quote_reserve else 0.0,
        source="model",
        decimals=decimals,
        reason="constant-product fallback",
    )
