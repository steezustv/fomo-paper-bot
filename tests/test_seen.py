from datetime import datetime, timedelta, timezone

from config import Settings
from strategy.seen import retry_after


def test_unevaluated_and_infra_are_not_remembered():
    now = datetime(2026, 6, 1, tzinfo=timezone.utc)
    assert retry_after("infra", now, Settings(), None) is None
    assert retry_after("risk", now, Settings(), None) is None


def test_too_young_retries_when_the_pool_is_old_enough():
    now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    created = now - timedelta(minutes=10)
    when = retry_after("too_young", now, Settings(min_pool_age_min=15), created)
    assert when == created + timedelta(minutes=15)


def test_hard_kills_wait_out_the_ttl():
    now = datetime(2026, 6, 1, tzinfo=timezone.utc)
    when = retry_after("liquidity", now, Settings(seen_ttl_hours=12), None)
    assert when == now + timedelta(hours=12)
