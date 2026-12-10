"""Solana meme-coin bot. Paper by default. Live trading signs only when LIVE_TRADING=true."""

from __future__ import annotations

import asyncio
import logging
import signal

import aiohttp

from alerts import Alerter
from config import load_settings
from data.http_client import HostLimiter
from data.jupiter import JupiterClient
from data.market import MarketData
from data.rpc import SolanaRpc
from db import Database
from engine import Bot
from execution.live import LiveExecutor
from execution.paper import PaperExecutor
from logging_setup import install_redaction, log, setup_logging
from wallet import load_keypair, wallet_secret_from_env

logger = logging.getLogger("bot")


async def _sleep(stop: asyncio.Event, seconds: float) -> bool:
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
        return True
    except asyncio.TimeoutError:
        return False


async def amain() -> None:
    settings = load_settings()
    setup_logging(settings.log_level)
    install_redaction([
        wallet_secret_from_env(),
        settings.jupiter_api_key,
        settings.telegram_bot_token,
    ])
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    db = Database(settings.db_path, settings)
    await db.init()

    async with aiohttp.ClientSession() as session:
        http = HostLimiter(settings)
        jupiter = JupiterClient(settings, http, session)
        rpc = SolanaRpc(settings, http, session)
        paper = PaperExecutor(settings, jupiter)
        live = None
        if settings.live_trading:
            live = LiveExecutor(settings, jupiter, rpc, load_keypair())
        market = MarketData(settings, http, session, jupiter)
        alerts = Alerter(settings, http, session)
        bot = Bot(settings, db, market, paper, live, rpc, jupiter, session, http, alerts, stop)
        await bot.startup()
        await alerts.send(f"bot started mode={'live' if settings.live_trading else 'paper'}")

        async def position_loop() -> None:
            while not stop.is_set():
                try:
                    await bot.manage_positions()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log(logger, logging.ERROR, "position_loop_error", error=type(exc).__name__)
                if await _sleep(stop, settings.position_poll_seconds):
                    return

        async def scan_loop() -> None:
            while not stop.is_set():
                try:
                    await bot.scan()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log(logger, logging.ERROR, "scan_loop_error", error=type(exc).__name__)
                if await _sleep(stop, settings.scan_interval_seconds):
                    return

        async def status_loop() -> None:
            while not stop.is_set():
                try:
                    await bot.log_status()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log(logger, logging.ERROR, "status_loop_error", error=type(exc).__name__)
                if await _sleep(stop, settings.status_interval_seconds):
                    return

        tasks = [
            asyncio.create_task(position_loop(), name="positions"),
            asyncio.create_task(scan_loop(), name="scan"),
            asyncio.create_task(status_loop(), name="status"),
        ]
        await stop.wait()
        log(logger, logging.INFO, "shutdown", reason="signal")
        await alerts.send("bot stopping")
        _, pending = await asyncio.wait(tasks, timeout=settings.shutdown_grace_seconds)
        for task in pending:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    log(logger, logging.INFO, "stopped")


if __name__ == "__main__":
    try:
        asyncio.run(amain())
    except KeyboardInterrupt:
        logging.getLogger("bot").info("event=stopped reason=keyboard")
