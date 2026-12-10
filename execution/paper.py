"""Paper fills. Quotes Jupiter when it can, otherwise uses the constant-product model.

This class never signs and never calls sendTransaction.
"""

from __future__ import annotations

from config import Settings
from execution.pricing import jupiter_buy_fill, jupiter_sell_fill, model_buy_fill, model_sell_fill, to_raw
from execution.types import Fill


def quote_matches_amount(quote: dict | None, amount_raw: int) -> bool:
    """True when the quote's input size is the amount we actually intend to sell.

    A mark quote is for the whole position. Reusing it for a partial sale would
    book the full proceeds against half the tokens.
    """
    if not isinstance(quote, dict) or amount_raw <= 0:
        return False
    try:
        quoted = int(quote.get("inAmount") or 0)
    except (TypeError, ValueError):
        return False
    if quoted <= 0:
        return False
    return abs(quoted - int(amount_raw)) <= max(1, int(amount_raw) // 1000)


class PaperExecutor:
    def __init__(self, settings: Settings, jupiter):
        self.settings = settings
        self.jupiter = jupiter

    async def buy(
        self,
        *,
        mint: str,
        symbol: str,
        size_usd: float,
        mid: float,
        liquidity_usd: float,
        sol_price: float,
        decimals: int,
    ) -> Fill:
        fee_usd = (self.settings.priority_fee_lamports + self.settings.network_fee_lamports) / 1e9 * sol_price
        quote_usd = max(size_usd - fee_usd, 0.0)
        lamports = int(quote_usd / sol_price * 1_000_000_000) if sol_price > 0 else 0
        quote = None
        if lamports > 0 and self.jupiter is not None:
            quote = await self.jupiter.quote(
                self.settings.sol_mint,
                mint,
                lamports,
                slippage_bps=self.settings.slippage_bps,
            )
        if quote:
            fill = jupiter_buy_fill(
                quote,
                mint=mint,
                symbol=symbol,
                decimals=decimals,
                mid=mid,
                sol_price=sol_price,
                settings=self.settings,
            )
            if fill and fill.ok:
                return fill
        return model_buy_fill(
            mint=mint,
            symbol=symbol,
            size_usd=size_usd,
            mid=mid,
            liquidity_usd=liquidity_usd,
            sol_price=sol_price,
            decimals=decimals,
            settings=self.settings,
        )

    async def sell(
        self,
        position: dict,
        fraction: float,
        *,
        mid: float,
        liquidity_usd: float,
        sol_price: float,
        quote: dict | None = None,
    ) -> Fill:
        fraction = max(0.0, min(1.0, fraction))
        decimals = int(position.get("decimals") or 0)
        raw_total = int(position.get("tokens_raw") or 0)
        ui_total = float(position.get("tokens") or 0)
        if raw_total > 0:
            sold_raw = raw_total if fraction >= 0.999 else int(raw_total * fraction)
        else:
            sold_raw = to_raw(ui_total * fraction, decimals)
        sold_ui = (sold_raw / (10 ** decimals)) if decimals >= 0 and sold_raw else ui_total * fraction
        mint = position["mint"]
        symbol = position.get("symbol") or ""
        if not quote_matches_amount(quote, sold_raw):
            quote = None
        if quote is None and sold_raw > 0 and self.jupiter is not None:
            quote = await self.jupiter.quote(
                mint,
                self.settings.sol_mint,
                sold_raw,
                slippage_bps=self.settings.slippage_bps,
            )
        if quote:
            fill = jupiter_sell_fill(
                quote,
                mint=mint,
                symbol=symbol,
                decimals=decimals,
                tokens_ui=sold_ui,
                tokens_raw=sold_raw,
                mid=mid,
                sol_price=sol_price,
                settings=self.settings,
            )
            if fill and fill.ok:
                return fill
        return model_sell_fill(
            mint=mint,
            symbol=symbol,
            tokens=sold_ui,
            tokens_raw=sold_raw,
            mid=mid,
            liquidity_usd=liquidity_usd,
            sol_price=sol_price,
            decimals=decimals,
            settings=self.settings,
        )
