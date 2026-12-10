"""Which evaluations are remembered, and when a mint may be tried again."""

from __future__ import annotations

from datetime import datetime, timedelta

from config import Settings

# Infrastructure and risk-limit skips are not "seen": the next scan should retry.
RETRY_NEXT_SCAN = {"infra", "risk"}


def retry_after(
    reason_code: str,
    now: datetime,
    settings: Settings,
    created_at: datetime | None = None,
) -> datetime | None:
    """Return when the mint may be evaluated again.

    None means do not persist, so the mint stays eligible on the next scan.
    """
    if reason_code in RETRY_NEXT_SCAN:
        return None
    if reason_code == "too_young":
        if created_at is not None:
            eligible = created_at + timedelta(minutes=settings.min_pool_age_min)
            earliest = now + timedelta(minutes=1)
            return max(eligible, earliest)
        return now + timedelta(minutes=10)
    if reason_code == "unknown_age":
        return now + timedelta(minutes=10)
    return now + timedelta(hours=settings.seen_ttl_hours)
