"""Public RugCheck summary. No API key. Callers fail closed when this returns None."""

from __future__ import annotations

import aiohttp

from config import Settings
from data.http_client import HostLimiter


async def fetch_summary(
    session: aiohttp.ClientSession,
    http: HostLimiter,
    settings: Settings,
    mint: str,
) -> dict | None:
    if not settings.rugcheck_enabled:
        return None
    url = f"{settings.rugcheck_base}/tokens/{mint}/report/summary"
    result = await http.request(session, "GET", url)
    if not result.ok or not isinstance(result.data, dict):
        return None
    return result.data
