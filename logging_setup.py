"""Readable structured logs. Secret values passed to `install_redaction` are stripped."""

from __future__ import annotations

import logging
from typing import Iterable

_SECRET_KEYS = {
    "private_key",
    "wallet_private_key",
    "secret",
    "authorization",
    "x-api-key",
    "api_key",
}


class RedactFilter(logging.Filter):
    def __init__(self, secrets: Iterable[str]):
        super().__init__()
        self._secrets = tuple(s for s in secrets if s)

    def filter(self, record: logging.LogRecord) -> bool:
        if not self._secrets:
            return True
        message = record.getMessage()
        redacted = message
        for secret in self._secrets:
            if secret in redacted:
                redacted = redacted.replace(secret, "[REDACTED]")
        if redacted != message:
            record.msg = redacted
            record.args = ()
        return True


def setup_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    root.handlers.clear()
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter(
        "%(asctime)s | %(levelname)s | %(message)s",
        "%Y-%m-%d %H:%M:%S",
    ))
    root.addHandler(handler)
    root.setLevel(getattr(logging, level.upper(), logging.INFO))


def install_redaction(secrets: Iterable[str]) -> None:
    redactor = RedactFilter(secrets)
    root = logging.getLogger()
    for handler in root.handlers:
        handler.addFilter(redactor)
    root.addFilter(redactor)


def format_fields(event: str, **fields) -> str:
    parts = [f"event={event}"]
    for key, value in fields.items():
        if key.lower() in _SECRET_KEYS or value is None:
            continue
        if isinstance(value, float):
            text = f"{value:.6g}"
        else:
            text = str(value).replace("\n", " ").replace("\r", " ")
        if text == "" or any(ch.isspace() for ch in text) or "=" in text or '"' in text:
            escaped = text.replace('"', "'")
            parts.append(f'{key}="{escaped}"')
        else:
            parts.append(f"{key}={text}")
    return " ".join(parts)


def log(logger: logging.Logger, level: int, event: str, **fields) -> None:
    logger.log(level, format_fields(event, **fields))
