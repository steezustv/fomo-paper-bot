"""Jupiter Swap API v2 quotes. No taker means quote only: nothing is signed."""

from __future__ import annotations

import time
from typing import Any

import aiohttp

from config import Settings
from data.http_client import HostLimiter

_SOL_CACHE: dict[str, float] = {"price": 0.0, "at": 0.0}


class JupiterClient:
    def __init__(self, settings: Settings, http: HostLimiter, session: aiohttp.ClientSession):
        self.settings = settings
        self.http = http
        self.session = session

    def _headers(self) -> dict:
        if self.settings.jupiter_api_key:
            return {"x-api-key": self.settings.jupiter_api_key}
        return {}

    async def quote(
        self,
        input_mint: str,
        output_mint: str,
        amount_raw: int,
        *,
        taker: str | None = None,
        slippage_bps: int | None = None,
        exclude_routers: str | None = None,
    ) -> dict | None:
        if amount_raw <= 0:
            return None
        params: dict[str, Any] = {
            "inputMint": input_mint,
            "outputMint": output_mint,
            "amount": str(int(amount_raw)),
        }
        if slippage_bps is not None:
            params["slippageBps"] = str(int(slippage_bps))
        if taker:
            params["taker"] = taker
        if exclude_routers:
            params["excludeRouters"] = exclude_routers
        result = await self.http.request(
            self.session,
            "GET",
            f"{self.settings.jupiter_api_base}/order",
            params=params,
            headers=self._headers(),
        )
        if not result.ok or not isinstance(result.data, dict):
            return None
        if not result.data.get("outAmount"):
            return None
        return result.data

    async def build(
        self,
        input_mint: str,
        output_mint: str,
        amount_raw: int,
        taker: str,
        slippage_bps: int,
    ) -> dict | None:
        params = {
            "inputMint": input_mint,
            "outputMint": output_mint,
            "amount": str(int(amount_raw)),
            "taker": taker,
            "slippageBps": str(int(slippage_bps)),
        }
        result = await self.http.request(
            self.session,
            "GET",
            f"{self.settings.jupiter_api_base}/build",
            params=params,
            headers=self._headers(),
        )
        if not result.ok or not isinstance(result.data, dict):
            return None
        if not result.data.get("swapInstruction"):
            return None
        return result.data

    async def sol_price_usd(self) -> float | None:
        now = time.monotonic()
        cached = _SOL_CACHE.get("price") or 0.0
        if cached > 0 and now - _SOL_CACHE.get("at", 0.0) < 30:
            return cached
        quote = await self.quote(self.settings.sol_mint, self.settings.usdc_mint, 1_000_000_000)
        price = None
        if quote:
            try:
                sol = int(quote.get("inAmount") or 0) / 1e9
                if quote.get("inUsdValue") is not None and sol > 0:
                    price = float(quote["inUsdValue"]) / sol
                elif quote.get("outAmount"):
                    price = int(quote["outAmount"]) / 1e6 / max(sol, 1e-9)
            except (TypeError, ValueError):
                price = None
        if price is None or price <= 0:
            if self.settings.sol_price_usd_fallback > 0:
                price = self.settings.sol_price_usd_fallback
            else:
                return cached or None
        _SOL_CACHE["price"] = price
        _SOL_CACHE["at"] = now
        return price


def clear_sol_price_cache() -> None:
    _SOL_CACHE["price"] = 0.0
    _SOL_CACHE["at"] = 0.0
