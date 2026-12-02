"""
Free public data fetchers.
We stay polite with rate limits.
"""

import aiohttp
import asyncio
import logging
from typing import Optional, Dict, Any, List
from config import GECKOTERMINAL_BASE, DEXSCREENER_BASE

logger = logging.getLogger(__name__)

headers = {
    "User-Agent": "FOMO-Paper-Bot/1.0 (educational paper trading)",
    "Accept": "application/json"
}


async def fetch_json(session: aiohttp.ClientSession, url: str, params=None) -> Optional[Dict]:
    try:
        async with session.get(url, params=params, headers=headers, timeout=15) as resp:
            if resp.status == 200:
                return await resp.json()
            elif resp.status == 429:
                logger.warning(f"Rate limited on {url}")
                await asyncio.sleep(10)
            else:
                logger.warning(f"HTTP {resp.status} for {url}")
            return None
    except Exception as e:
        logger.error(f"Fetch error {url}: {e}")
        return None


async def get_new_solana_pools(session: aiohttp.ClientSession, limit=20) -> List[Dict]:
    """Get recently created Solana pools from GeckoTerminal."""
    url = f"{GECKOTERMINAL_BASE}/networks/solana/new_pools"
    data = await fetch_json(session, url)
    if not data or "data" not in data:
        return []
    
    pools = []
    for item in data.get("data", [])[:limit]:
        attrs = item.get("attributes", {})
        pools.append({
            "pool_address": item.get("id"),
            "name": attrs.get("name"),
            "address": attrs.get("address"),
            "base_token_address": attrs.get("base_token_id", "").replace("solana_", ""),
            "price_usd": float(attrs.get("base_token_price_usd") or 0),
            "liquidity_usd": float(attrs.get("reserve_in_usd") or 0),
            "volume_1h": float(attrs.get("volume_usd", {}).get("h1") or 0),
            "volume_24h": float(attrs.get("volume_usd", {}).get("h24") or 0),
            "created_at": attrs.get("pool_created_at"),
            "fdv": float(attrs.get("fdv_usd") or 0),
        })
    return pools


async def get_trending_solana(session: aiohttp.ClientSession) -> List[Dict]:
    """Trending pools."""
    url = f"{GECKOTERMINAL_BASE}/networks/solana/trending_pools"
    data = await fetch_json(session, url)
    if not data or "data" not in data:
        return []
    
    pools = []
    for item in data.get("data", [])[:15]:
        attrs = item.get("attributes", {})
        pools.append({
            "pool_address": item.get("id"),
            "name": attrs.get("name"),
            "address": attrs.get("address"),
            "base_token_address": attrs.get("base_token_id", "").replace("solana_", ""),
            "price_usd": float(attrs.get("base_token_price_usd") or 0),
            "liquidity_usd": float(attrs.get("reserve_in_usd") or 0),
            "volume_1h": float(attrs.get("volume_usd", {}).get("h1") or 0),
            "price_change_1h": float(attrs.get("price_change_percentage", {}).get("h1") or 0),
            "created_at": attrs.get("pool_created_at"),
        })
    return pools


async def get_token_info_dexscreener(session: aiohttp.ClientSession, mint: str) -> Optional[Dict]:
    """Get pair info from DexScreener."""
    url = f"{DEXSCREENER_BASE}/tokens/{mint}"
    data = await fetch_json(session, url)
    if not data or "pairs" not in data or not data["pairs"]:
        return None
    
    # Prefer Solana pairs, highest liquidity
    pairs = [p for p in data["pairs"] if p.get("chainId") == "solana"]
    if not pairs:
        pairs = data["pairs"]
    
    pair = max(pairs, key=lambda x: float(x.get("liquidity", {}).get("usd") or 0))
    
    return {
        "mint": mint,
        "symbol": pair.get("baseToken", {}).get("symbol"),
        "name": pair.get("baseToken", {}).get("name"),
        "price_usd": float(pair.get("priceUsd") or 0),
        "liquidity_usd": float(pair.get("liquidity", {}).get("usd") or 0),
        "volume_1h": float(pair.get("volume", {}).get("h1") or 0),
        "volume_24h": float(pair.get("volume", {}).get("h24") or 0),
        "price_change_1h": float(pair.get("priceChange", {}).get("h1") or 0),
        "price_change_24h": float(pair.get("priceChange", {}).get("h24") or 0),
        "txns_1h_buys": pair.get("txns", {}).get("h1", {}).get("buys", 0),
        "txns_1h_sells": pair.get("txns", {}).get("h1", {}).get("sells", 0),
        "pair_address": pair.get("pairAddress"),
        "dex": pair.get("dexId"),
        "url": pair.get("url"),
    }


async def get_sol_btc_context(session: aiohttp.ClientSession) -> Dict:
    """Simple market context for RED/QUIET mode."""
    try:
        url = "https://api.coingecko.com/api/v3/simple/price"
        params = {
            "ids": "solana,bitcoin",
            "vs_currencies": "usd",
            "include_24hr_change": "true"
        }
        data = await fetch_json(session, url, params)
        if data:
            return {
                "sol_price": data.get("solana", {}).get("usd"),
                "sol_24h_change": data.get("solana", {}).get("usd_24h_change"),
                "btc_price": data.get("bitcoin", {}).get("usd"),
                "btc_24h_change": data.get("bitcoin", {}).get("usd_24h_change"),
            }
    except Exception as e:
        logger.error(f"Context fetch failed: {e}")
    return {}
