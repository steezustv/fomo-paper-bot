"""Fresh marks for open positions. Stops prefer a Jupiter sell quote over a cached mid."""

from __future__ import annotations

from dataclasses import dataclass

import aiohttp

from config import Settings
from data.fetchers import get_token_info_dexscreener
from data.http_client import HostLimiter
from data.jupiter import JupiterClient
from execution.pricing import jupiter_sell_fill, price_impact_pct


@dataclass
class Mark:
    fetch_ok: bool
    rate_limited: bool
    price: float | None = None
    mid: float | None = None
    liquidity: float | None = None
    quote: dict | None = None
    source: str = ""
    impact_pct: float | None = None


class MarketData:
    def __init__(self, settings: Settings, http: HostLimiter, session: aiohttp.ClientSession, jupiter: JupiterClient):
        self.settings = settings
        self.http = http
        self.session = session
        self.jupiter = jupiter

    async def sol_price(self) -> float | None:
        return await self.jupiter.sol_price_usd()

    async def mark(self, position: dict) -> Mark:
        mint = position["mint"]
        dex, dex_result = await get_token_info_dexscreener(
            self.session, self.http, self.settings, mint, fresh=True,
        )
        liquidity = float(dex["liquidity_usd"]) if dex and dex.get("liquidity_usd") is not None else None
        mid = float(dex["price_usd"]) if dex and dex.get("price_usd") else None
        raw = int(position.get("tokens_raw") or 0)
        quote = None
        if raw > 0:
            quote = await self.jupiter.quote(
                mint, self.settings.sol_mint, raw, slippage_bps=self.settings.slippage_bps,
            )
        sol = await self.sol_price()
        if quote and position.get("decimals") is not None and sol:
            fill = jupiter_sell_fill(
                quote,
                mint=mint,
                symbol=position.get("symbol") or "",
                decimals=int(position.get("decimals") or 0),
                tokens_ui=float(position.get("tokens") or 0),
                tokens_raw=raw,
                mid=mid or 0.0,
                sol_price=sol,
                settings=self.settings,
            )
            if fill and fill.ok:
                return Mark(
                    fetch_ok=True,
                    rate_limited=False,
                    price=fill.price_usd,
                    mid=mid or fill.price_usd,
                    liquidity=liquidity,
                    quote=quote,
                    source="jupiter",
                    impact_pct=price_impact_pct(quote),
                )
        if mid and mid > 0:
            return Mark(
                fetch_ok=True, rate_limited=False, price=mid, mid=mid,
                liquidity=liquidity, source="dex",
            )
        rate_limited = bool(dex_result.rate_limited) and quote is None
        # An explicit empty DexScreener book is a real miss, not a rate limit.
        if dex_result.error == "no pairs":
            rate_limited = False
        return Mark(fetch_ok=False, rate_limited=rate_limited, liquidity=liquidity, source="none")

    async def confirm_spike(self, position: dict, price: float) -> Mark | None:
        """A second fresh sell quote. Large take-profits need it to agree."""
        if price <= 0:
            return None
        raw = int(position.get("tokens_raw") or 0)
        if raw <= 0:
            return None
        quote = await self.jupiter.quote(
            position["mint"], self.settings.sol_mint, raw, slippage_bps=self.settings.slippage_bps,
        )
        sol = await self.sol_price()
        if not quote or not sol:
            return None
        fill = jupiter_sell_fill(
            quote,
            mint=position["mint"],
            symbol=position.get("symbol") or "",
            decimals=int(position.get("decimals") or 0),
            tokens_ui=float(position.get("tokens") or 0),
            tokens_raw=raw,
            mid=price,
            sol_price=sol,
            settings=self.settings,
        )
        if not fill or not fill.ok or fill.price_usd <= 0:
            return None
        divergence = abs(fill.price_usd - price) / price * 100.0
        if divergence > self.settings.spike_divergence_pct:
            return None
        return Mark(
            fetch_ok=True, rate_limited=False, price=fill.price_usd, mid=fill.price_usd,
            quote=quote, source="jupiter", impact_pct=fill.price_impact_pct,
        )
