"""GeckoTerminal and DexScreener readers. Null liquidity does not raise."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

import aiohttp

from config import Settings
from data.http_client import HostLimiter, HttpResult
from strategy.gates import pair_liquidity_usd

_PRICE_CACHE: dict[str, tuple[float, dict]] = {}


def _num(value, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _nested(obj: dict | None, *keys, default=0.0):
    cur: Any = obj
    for key in keys:
        if not isinstance(cur, dict):
            return default
        cur = cur.get(key)
    return cur


def _iso_from_ms(value) -> str | None:
    try:
        if value is None or value == "":
            return None
        ts = float(value)
        if ts > 10_000_000_000:
            ts /= 1000.0
        return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _mint_from_gecko(item: dict) -> str:
    attrs = item.get("attributes") or {}
    base = attrs.get("base_token_id") or ""
    if not base:
        base = (
            ((item.get("relationships") or {}).get("base_token") or {}).get("data") or {}
        ).get("id") or ""
    return str(base).replace("solana_", "")


def _pool_from_gecko(item: dict) -> dict | None:
    attrs = item.get("attributes") or {}
    mint = _mint_from_gecko(item)
    price = _num(attrs.get("base_token_price_usd"))
    if price <= 0 or not mint:
        return None
    volume = attrs.get("volume_usd") if isinstance(attrs.get("volume_usd"), dict) else {}
    change = attrs.get("price_change_percentage") if isinstance(attrs.get("price_change_percentage"), dict) else {}
    txns = attrs.get("transactions") if isinstance(attrs.get("transactions"), dict) else {}
    h1 = txns.get("h1") if isinstance(txns.get("h1"), dict) else {}
    pool = {
        "pool_address": item.get("id"),
        "name": attrs.get("name"),
        "base_token_address": mint,
        "mint": mint,
        "price_usd": price,
        "liquidity_usd": _num(attrs.get("reserve_in_usd")),
        "volume_1h": _num(volume.get("h1") if isinstance(volume, dict) else 0),
        "price_change_1h": _num(change.get("h1") if isinstance(change, dict) else 0),
        "created_at": attrs.get("pool_created_at"),
        "fdv": _num(attrs.get("fdv_usd")),
    }
    if h1:
        pool["txns_1h_buys"] = int(_num(h1.get("buys")))
        pool["txns_1h_sells"] = int(_num(h1.get("sells")))
    return pool


async def get_new_solana_pools(
    session: aiohttp.ClientSession,
    http: HostLimiter,
    settings: Settings,
    limit: int | None = None,
) -> list[dict]:
    limit = settings.new_pool_limit if limit is None else limit
    url = f"{settings.geckoterminal_base}/networks/solana/new_pools"
    result = await http.request(session, "GET", url, params={"page": "1"})
    if not result.ok or not isinstance(result.data, dict) or "data" not in result.data:
        return []
    pools = []
    for item in result.data.get("data") or []:
        pool = _pool_from_gecko(item)
        if pool:
            pools.append(pool)
        if len(pools) >= limit:
            break
    return pools


async def get_trending_solana(
    session: aiohttp.ClientSession,
    http: HostLimiter,
    settings: Settings,
    limit: int | None = None,
) -> list[dict]:
    limit = settings.trending_limit if limit is None else limit
    url = f"{settings.geckoterminal_base}/networks/solana/trending_pools"
    result = await http.request(session, "GET", url, params={"page": "1"})
    if not result.ok or not isinstance(result.data, dict):
        return []
    pools = []
    for item in result.data.get("data") or []:
        pool = _pool_from_gecko(item)
        if pool:
            pools.append(pool)
        if len(pools) >= limit:
            break
    return pools


def _token_from_pair(mint: str, pair: dict) -> dict | None:
    price = _num(pair.get("priceUsd"))
    if price <= 0:
        return None
    created = pair.get("pairCreatedAt")
    return {
        "mint": mint,
        "symbol": _nested(pair, "baseToken", "symbol", default=None),
        "name": _nested(pair, "baseToken", "name", default=None),
        "price_usd": price,
        "liquidity_usd": pair_liquidity_usd(pair),
        "volume_1h": _num(_nested(pair, "volume", "h1", default=0)),
        "volume_24h": _num(_nested(pair, "volume", "h24", default=0)),
        "price_change_1h": _num(_nested(pair, "priceChange", "h1", default=0)),
        "txns_1h_buys": int(_num(_nested(pair, "txns", "h1", "buys", default=0))),
        "txns_1h_sells": int(_num(_nested(pair, "txns", "h1", "sells", default=0))),
        "fdv": _num(pair.get("fdv")),
        "created_at": _iso_from_ms(created),
        "pair_address": pair.get("pairAddress"),
    }


async def get_token_info_dexscreener(
    session: aiohttp.ClientSession,
    http: HostLimiter,
    settings: Settings,
    mint: str,
    *,
    fresh: bool = False,
) -> tuple[dict | None, HttpResult]:
    now = time.monotonic()
    if not fresh:
        cached = _PRICE_CACHE.get(mint)
        if cached and now - cached[0] < settings.price_cache_seconds:
            return cached[1], HttpResult(status=200, data=cached[1])

    url = f"{settings.dexscreener_base}/tokens/{mint}"
    result = await http.request(session, "GET", url)
    if result.rate_limited or not result.ok or not isinstance(result.data, dict):
        return None, result
    pairs = result.data.get("pairs") or []
    if not pairs:
        return None, HttpResult(status=200, data=None, error="no pairs")
    sol_pairs = [pair for pair in pairs if pair.get("chainId") == "solana"] or list(pairs)
    pair = max(sol_pairs, key=pair_liquidity_usd)
    parsed = _token_from_pair(mint, pair)
    if parsed is None:
        return None, HttpResult(status=200, data=None, error="no price")
    _PRICE_CACHE[mint] = (now, parsed)
    return parsed, result


def clear_price_cache() -> None:
    _PRICE_CACHE.clear()
