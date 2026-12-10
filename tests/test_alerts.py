import asyncio
import io
import logging

from alerts import Alerter
from config import Settings
from logging_setup import RedactFilter


class Boom:
    async def request(self, *args, **kwargs):
        raise AssertionError("alert transport was called")


def test_alerts_are_off_when_unset():
    alerter = Alerter(Settings(), Boom(), None)
    asyncio.run(alerter.send("hello"))


def test_redaction_strips_a_secret():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(RedactFilter(["supersecretvalue"]))
    logger = logging.getLogger("redact-test")
    logger.handlers = [handler]
    logger.propagate = False
    logger.setLevel(logging.INFO)
    logger.info("wallet supersecretvalue should not appear")
    text = stream.getvalue()
    assert "supersecretvalue" not in text
    assert "[REDACTED]" in text
