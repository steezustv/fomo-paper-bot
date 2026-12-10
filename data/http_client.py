"""Per-host async backoff. A 429 on GeckoTerminal does not stall DexScreener or Jupiter."""

from __future__ import annotations

import asyncio
import logging
import random
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

import aiohttp

from config import Settings

logger = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; PaperBot/2.0)",
    "Accept": "application/json",
}


def backoff_seconds(attempt: int, retry_after: float | None, base: float, cap: float) -> float:
    """Seconds to wait before the next try. Retry-After is honored but capped."""
    if retry_after is not None and retry_after > 0:
        return min(cap, retry_after)
    return min(cap, base * (2 ** max(0, attempt)))


def parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return float(value.strip())
    except (TypeError, ValueError):
        return None


@dataclass
class HttpResult:
    status: int | None
    data: dict | list | None
    rate_limited: bool = False
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.status == 200 and self.data is not None


class HostLimiter:
    """One lock and one next-allowed time per host."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._locks: dict[str, asyncio.Lock] = {}
        self._next_ok: dict[str, float] = {}
        self._meta = asyncio.Lock()

    async def _lock(self, host: str) -> asyncio.Lock:
        async with self._meta:
            lock = self._locks.get(host)
            if lock is None:
                lock = asyncio.Lock()
                self._locks[host] = lock
            return lock

    def min_interval(self, url: str) -> float:
        host = urlsplit(url).netloc
        settings = self.settings
        rpc_host = urlsplit(settings.rpc_url).netloc
        if "geckoterminal" in host:
            return settings.gecko_min_interval_seconds
        if "dexscreener" in host:
            return settings.dex_min_interval_seconds
        if "jup.ag" in host:
            return settings.jupiter_min_interval_seconds
        if "rugcheck" in host:
            return settings.rugcheck_min_interval_seconds
        if host and host == rpc_host:
            return settings.rpc_min_interval_seconds
        return 0.0

    async def request(
        self,
        session: aiohttp.ClientSession,
        method: str,
        url: str,
        *,
        params: dict | None = None,
        json_body: dict | None = None,
        headers: dict | None = None,
    ) -> HttpResult:
        host = urlsplit(url).netloc or url
        lock = await self._lock(host)
        timeout = aiohttp.ClientTimeout(total=self.settings.http_timeout_seconds)
        merged = dict(HEADERS)
        if headers:
            merged.update(headers)
        async with lock:
            interval = self.min_interval(url)
            wait = self._next_ok.get(host, 0.0) - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            last = HttpResult(status=None, data=None, error="no attempt")
            for attempt in range(max(1, self.settings.http_max_retries)):
                try:
                    async with session.request(
                        method,
                        url,
                        params=params,
                        json=json_body,
                        headers=merged,
                        timeout=timeout,
                    ) as resp:
                        if resp.status == 429:
                            delay = backoff_seconds(
                                attempt,
                                parse_retry_after(resp.headers.get("Retry-After")),
                                self.settings.http_backoff_base_seconds,
                                self.settings.http_backoff_max_seconds,
                            )
                            delay += random.uniform(0, min(0.25, delay * 0.1))
                            self._next_ok[host] = time.monotonic() + delay
                            logger.warning(
                                "event=rate_limited host=%s status=429 delay_s=%.2f attempt=%s",
                                host, delay, attempt + 1,
                            )
                            last = HttpResult(status=429, data=None, rate_limited=True, error="rate limited")
                            if attempt + 1 >= self.settings.http_max_retries:
                                return last
                            await asyncio.sleep(delay)
                            continue
                        if resp.status >= 500:
                            delay = backoff_seconds(
                                attempt, None,
                                self.settings.http_backoff_base_seconds,
                                self.settings.http_backoff_max_seconds,
                            )
                            logger.warning("event=http_retry host=%s status=%s delay_s=%.2f", host, resp.status, delay)
                            last = HttpResult(status=resp.status, data=None, error=f"HTTP {resp.status}")
                            if attempt + 1 >= self.settings.http_max_retries:
                                return last
                            await asyncio.sleep(delay)
                            continue
                        if resp.status != 200:
                            logger.warning("event=http_error host=%s status=%s", host, resp.status)
                            self._next_ok[host] = time.monotonic() + interval
                            return HttpResult(status=resp.status, data=None, error=f"HTTP {resp.status}")
                        data = await resp.json(content_type=None)
                        self._next_ok[host] = time.monotonic() + interval
                        return HttpResult(status=200, data=data)
                except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                    delay = backoff_seconds(
                        attempt, None,
                        self.settings.http_backoff_base_seconds,
                        self.settings.http_backoff_max_seconds,
                    )
                    logger.warning("event=http_exception host=%s error=%s delay_s=%.2f", host, type(exc).__name__, delay)
                    last = HttpResult(status=None, data=None, error=type(exc).__name__)
                    if attempt + 1 >= self.settings.http_max_retries:
                        return last
                    await asyncio.sleep(delay)
            return last
