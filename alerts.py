"""Optional Telegram and Discord alerts. Both stay silent when their env vars are empty."""

from __future__ import annotations

import logging

import aiohttp

from config import Settings
from data.http_client import HostLimiter

logger = logging.getLogger(__name__)


class Alerter:
    def __init__(self, settings: Settings, http: HostLimiter, session: aiohttp.ClientSession):
        self.settings = settings
        self.http = http
        self.session = session

    @property
    def telegram_on(self) -> bool:
        return bool(self.settings.telegram_bot_token and self.settings.telegram_chat_id)

    @property
    def discord_on(self) -> bool:
        return bool(self.settings.discord_webhook_url)

    async def send(self, text: str) -> None:
        if not self.telegram_on and not self.discord_on:
            return
        message = text[:1800]
        if self.telegram_on:
            url = f"https://api.telegram.org/bot{self.settings.telegram_bot_token}/sendMessage"
            result = await self.http.request(
                self.session, "POST", url,
                json_body={"chat_id": self.settings.telegram_chat_id, "text": message},
            )
            if not result.ok:
                logger.warning("event=alert_failed channel=telegram")
        if self.discord_on:
            result = await self.http.request(
                self.session, "POST", self.settings.discord_webhook_url,
                json_body={"content": message},
            )
            if not result.ok:
                logger.warning("event=alert_failed channel=discord")
