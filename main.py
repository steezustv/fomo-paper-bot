"""
FOMO Paper Trading Bot
Fully automated paper trading for Solana tokens.
Follows the core rules from the original specification.
Paper only. No real orders.
"""

import asyncio
import logging
import signal
import sys
from datetime import datetime, timezone
from typing import Set

import aiohttp

from config import (
    SCAN_INTERVAL_SECONDS, POSITION_POLL_SECONDS,
    MAX_OPEN_POSITIONS, PAPER_MODE, STARTING_BALANCE
)
from db import (
    init_db, get_balance, update_balance, open_position,
    get_open_positions, close_position, log_event, get_recent_journal
)
from data.fetchers import (
    get_new_solana_pools, get_trending_solana,
    get_token_info_dexscreener, get_sol_btc_context
)
from agents.checks import full_evaluation

# Logging setup
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
logger = logging.getLogger("paper-bot")

# Track recently seen mints so we don't re-evaluate constantly
seen_mints: Set[str] = set()
running = True


def handle_shutdown(sig, frame):
    global running
    logger.info("Shutdown signal received...")
    running = False


signal.signal(signal.SIGINT, handle_shutdown)
signal.signal(signal.SIGTERM, handle_shutdown)


async def manage_positions(session: aiohttp.ClientSession):
    """Check open positions for stop loss or simple take profit."""
    positions = await get_open_positions()
    if not positions:
        return
    
    balance = await get_balance()
    
    for pos in positions:
        mint = pos["mint"]
        info = await get_token_info_dexscreener(session, mint)
        if not info or not info.get("price_usd"):
            continue
        
        current_price = info["price_usd"]
        entry = pos["entry_price"]
        stop = pos["stop_price"]
        
        pnl_pct = ((current_price - entry) / entry) * 100
        pnl_usd = pos["size_usd"] * (pnl_pct / 100)
        
        # Stop loss
        if current_price <= stop:
            await close_position(
                pos["id"], current_price, pnl_usd, pnl_pct,
                notes=f"Stop hit at {current_price:.8f}"
            )
            new_balance = balance + pos["size_usd"] + pnl_usd
            await update_balance(new_balance)
            await log_event(
                "exit",
                f"STOP {pos['symbol']} | PnL ${pnl_usd:+.2f} ({pnl_pct:+.1f}%) | New balance ${new_balance:.2f}",
                mint=mint, symbol=pos["symbol"],
                data={"pnl_usd": pnl_usd, "pnl_pct": pnl_pct, "reason": "stop"}
            )
            logger.info(f"STOP hit: {pos['symbol']} PnL ${pnl_usd:+.2f}")
            continue
        
        # Simple take-profit: 2x = +100%
        if pnl_pct >= 100:
            await close_position(
                pos["id"], current_price, pnl_usd, pnl_pct,
                notes=f"Take profit 2x at {current_price:.8f}"
            )
            new_balance = balance + pos["size_usd"] + pnl_usd
            await update_balance(new_balance)
            await log_event(
                "exit",
                f"TP {pos['symbol']} | PnL ${pnl_usd:+.2f} ({pnl_pct:+.1f}%) | New balance ${new_balance:.2f}",
                mint=mint, symbol=pos["symbol"],
                data={"pnl_usd": pnl_usd, "pnl_pct": pnl_pct, "reason": "take_profit"}
            )
            logger.info(f"Take Profit: {pos['symbol']} PnL ${pnl_usd:+.2f}")


async def discover_and_evaluate(session: aiohttp.ClientSession):
    """Discover new tokens and run full agent evaluation."""
    balance = await get_balance()
    open_pos = await get_open_positions()
    
    if len(open_pos) >= MAX_OPEN_POSITIONS:
        logger.info(f"Max positions ({MAX_OPEN_POSITIONS}) reached. Skipping new entries.")
        return
    
    # Get candidates
    new_pools = await get_new_solana_pools(session, limit=15)
    trending = await get_trending_solana(session)
    
    candidates = []
    for p in new_pools + trending:
        mint = p.get("base_token_address")
        if not mint or mint in seen_mints:
            continue
        seen_mints.add(mint)
        candidates.append(p)
    
    if not candidates:
        return
    
    logger.info(f"Evaluating {len(candidates)} new candidates...")
    
    for cand in candidates[:8]:  # limit per cycle
        mint = cand.get("base_token_address")
        if not mint:
            continue
        
        # Enrich with DexScreener
        info = await get_token_info_dexscreener(session, mint)
        if not info:
            continue
        
        # Merge data
        token = {**cand, **info}
        token["mint"] = mint
        
        # Run full evaluation
        result = full_evaluation(token, balance)
        
        symbol = result.get("symbol") or "UNKNOWN"
        
        if result["passed"]:
            size_usd = result["size"]["size_usd"]
            entry_price = result["price"]
            stop_price = result["size"]["stop_price"]
            tokens = size_usd / entry_price if entry_price > 0 else 0
            
            await open_position(
                mint=mint,
                symbol=symbol,
                name=result.get("name"),
                entry_price=entry_price,
                size_usd=size_usd,
                tokens=tokens,
                stop_price=stop_price,
                trail_pct=40.0,
                strategy="auto",
                notes=f"Score {result['score']:.0f} | {', '.join(result['pass_reasons'])}"
            )
            
            # Deduct from balance (paper)
            new_balance = balance - size_usd
            await update_balance(new_balance)
            balance = new_balance
            
            await log_event(
                "entry",
                f"PAPER BUY {symbol} | ${size_usd:.2f} @ {entry_price:.8f} | Stop {stop_price:.8f} | Score {result['score']:.0f}",
                mint=mint, symbol=symbol,
                data=result
            )
            logger.info(f"PAPER ENTRY: {symbol} size ${size_usd:.2f} score {result['score']:.0f}")
            
            if len(await get_open_positions()) >= MAX_OPEN_POSITIONS:
                break
        else:
            reasons = "; ".join(result["kill_reasons"][:3])
            await log_event(
                "kill",
                f"KILL {symbol} | {reasons}",
                mint=mint, symbol=symbol,
                data=result
            )
            logger.info(f"KILL: {symbol} | {reasons}")


async def status_report():
    """Periodic status."""
    balance = await get_balance()
    positions = await get_open_positions()
    
    logger.info("=" * 50)
    logger.info(f"PAPER BALANCE: ${balance:.2f}")
    logger.info(f"OPEN POSITIONS: {len(positions)}")
    for p in positions:
        logger.info(f"  - {p['symbol']}: ${p['size_usd']:.2f} @ {p['entry_price']:.8f}")
    logger.info("=" * 50)


async def main_loop():
    await init_db()
    await log_event("info", f"Paper bot started. Starting balance ${STARTING_BALANCE:.2f}")
    logger.info("FOMO Paper Bot started (PAPER MODE ONLY)")
    
    async with aiohttp.ClientSession() as session:
        last_scan = 0
        last_pos_check = 0
        last_status = 0
        
        while running:
            now = asyncio.get_event_loop().time()
            
            # Manage open positions frequently
            if now - last_pos_check >= POSITION_POLL_SECONDS:
                try:
                    await manage_positions(session)
                except Exception as e:
                    logger.error(f"Position management error: {e}")
                last_pos_check = now
            
            # Discover new opportunities
            if now - last_scan >= SCAN_INTERVAL_SECONDS:
                try:
                    await discover_and_evaluate(session)
                except Exception as e:
                    logger.error(f"Discovery error: {e}")
                last_scan = now
            
            # Status every 5 minutes
            if now - last_status >= 300:
                await status_report()
                last_status = now
            
            await asyncio.sleep(5)
    
    logger.info("Bot stopped cleanly.")


if __name__ == "__main__":
    if not PAPER_MODE:
        logger.error("LIVE TRADING IS DISABLED. This bot is paper only.")
        sys.exit(1)
    
    try:
        asyncio.run(main_loop())
    except KeyboardInterrupt:
        logger.info("Interrupted by user")
