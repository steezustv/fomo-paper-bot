"""
Free public data fetchers - polite version
"""

import aiohttp
import asyncio
import logging
from typing import Optional, Dict, List
from config import GECKOTERMINAL_BASE, DEXSCREENER_BASE

logger = logging.getLogger(__name__)

headers = {
    "User-Agent": "Mozilla/5.0 (compatible; PaperBot/1.0)",
    "Accept": "application/json"
}


async def fetch_json(session: aiohttp.ClientSession, url: str) -> Optional[Dict]:
    try:
        async with session.get(url, headers=headers, timeout=20) as resp:
            if resp.status == 200:
                return await resp.json()
            elif resp.status == 429:
                logger.warning(f"Rate limited by {url}")
                await asyncio.sleep(60)
            else:
                logger.warning(f"HTTP {resp.status} from {url}")
            return None
    except Exception as e:
        logger.error(f"Fetch error {url}: {e}")
        return None


async def get_new_solana_pools(session: aiohttp.ClientSession, limit=10) -> List[Dict]:
    url = f"{GECKOTERMINAL_BASE}/networks/solana/new_pools?page=1"
    data = await fetch_json(session, url)
    
    if not data or "data" not in data:
        logger.info("No new pools data received from GeckoTerminal")
        return []
    
    pools = []
    for item in data.get("data", [])[:limit]:
        attrs = item.get("attributes", {})
        base_token_id = attrs.get("base_token_id") or item.get("relationships", {}).get("base_token", {}).get("data", {}).get("id", "")
        mint = base_token_id.replace("solana_", "") if base_token_id else ""
        
        pools.append({
            "pool_address": item.get("id"),
            "name": attrs.get("name"),
            "base_token_address": mint,
            "price_usd": float(attrs.get("base_token_price_usd") or 0),
            "liquidity_usd": float(attrs.get("reserve_in_usd") or 0),
            "volume_1h": float(attrs.get("volume_usd", {}).get("h1") or 0),
            "created_at": attrs.get("pool_created_at"),
            "fdv": float(attrs.get("fdv_usd") or 0),
        })
    return pools


async def get_trending_solana(session: aiohttp.ClientSession) -> List[Dict]:
    url = f"{GECKOTERMINAL_BASE}/networks/solana/trending_pools?page=1"
    data = await fetch_json(session, url)
    
    if not data or "data" not in data:
        return []
    
    pools = []
    for item in data.get("data", [])[:10]:
        attrs = item.get("attributes", {})
        base_token_id = attrs.get("base_token_id") or item.get("relationships", {}).get("base_token", {}).get("data", {}).get("id", "")
        mint = base_token_id.replace("solana_", "") if base_token_id else ""
        
        pools.append({
            "pool_address": item.get("id"),
            "name": attrs.get("name"),
            "base_token_address": mint,
            "price_usd": float(attrs.get("base_token_price_usd") or 0),
            "liquidity_usd": float(attrs.get("reserve_in_usd") or 0),
            "volume_1h": float(attrs.get("volume_usd", {}).get("h1") or 0),
            "price_change_1h": float(attrs.get("price_change_percentage", {}).get("h1") or 0),
            "created_at": attrs.get("pool_created_at"),
        })
    return pools


async def get_token_info_dexscreener(session: aiohttp.ClientSession, mint: str) -> Optional[Dict]:
    url = f"{DEXSCREENER_BASE}/tokens/{mint}"
    data = await fetch_json(session, url)
    
    if not data or "pairs" not in data or not data["pairs"]:
        return None
    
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
        "txns_1h_buys": pair.get("txns", {}).get("h1", {}).get("buys", 0),
        "txns_1h_sells": pair.get("txns", {}).get("h1", {}).get("sells", 0),
    }
