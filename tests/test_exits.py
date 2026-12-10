from datetime import datetime, timedelta, timezone

from config import Settings
from strategy.exits import evaluate_exit


def now():
    return datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)


def position(**overrides):
    base = {
        "entry_price": 1.0,
        "stop_price": 0.75,
        "high_water_price": 1.0,
        "partial_tp_done": 0,
        "fetch_failures": 0,
        "entry_time": now().isoformat(),
        "tokens": 10.0,
        "tokens_raw": 10_000_000,
    }
    base.update(overrides)
    return base


def test_stop_on_a_fresh_price():
    decision = evaluate_exit(
        position(), mark_price=0.70, liquidity=50_000, fetch_ok=True, rate_limited=False,
        now=now(), settings=Settings(),
    )
    assert decision.action == "stop"
    assert decision.fraction == 1.0


def test_trailing_stop_uses_the_high_water():
    decision = evaluate_exit(
        position(high_water_price=2.0, partial_tp_done=1, stop_price=1.0),
        mark_price=1.15, liquidity=50_000, fetch_ok=True, rate_limited=False,
        now=now(), settings=Settings(),
    )
    # High 2.0 and a 40% trail arms a stop at 1.20, above the hard stop.
    assert decision.action == "trail"
    assert decision.effective_stop == 1.2


def test_partial_take_profit_once():
    settings = Settings()
    first = evaluate_exit(
        position(high_water_price=1.8),
        mark_price=2.05, liquidity=50_000, fetch_ok=True, rate_limited=False,
        now=now(), settings=settings,
    )
    assert first.action == "partial_tp"
    assert first.fraction == 0.5
    assert first.needs_spike_confirm is False

    second = evaluate_exit(
        position(high_water_price=2.2, partial_tp_done=1, stop_price=1.0),
        mark_price=2.3, liquidity=50_000, fetch_ok=True, rate_limited=False,
        now=now(), settings=settings,
    )
    assert second.action == "hold"


def test_large_tp_requires_confirmation_and_does_not_move_the_high():
    decision = evaluate_exit(
        position(), mark_price=3.0, liquidity=50_000, fetch_ok=True, rate_limited=False,
        now=now(), settings=Settings(),
    )
    assert decision.action == "hold"
    assert decision.needs_spike_confirm is True
    assert decision.high_water == 1.0

    confirmed = evaluate_exit(
        position(), mark_price=3.0, liquidity=50_000, fetch_ok=True, rate_limited=False,
        now=now(), settings=Settings(), mark_confirmed=True,
    )
    assert confirmed.action == "partial_tp"
    assert confirmed.high_water == 3.0


def test_max_hold():
    old = (now() - timedelta(hours=25)).isoformat()
    decision = evaluate_exit(
        position(entry_time=old, partial_tp_done=1, high_water_price=1.05),
        mark_price=1.04, liquidity=50_000, fetch_ok=True, rate_limited=False,
        now=now(), settings=Settings(),
    )
    assert decision.action == "max_hold"
    assert decision.fraction == 1.0


def test_fetch_failures_close_at_zero_but_rate_limits_do_not_count():
    settings = Settings(dead_fetch_failures=4)
    counting = evaluate_exit(
        position(fetch_failures=3), mark_price=None, liquidity=None, fetch_ok=False,
        rate_limited=False, now=now(), settings=settings,
    )
    assert counting.action == "dead"
    assert counting.force_zero is True
    assert counting.mark_price == 0

    limited = evaluate_exit(
        position(fetch_failures=3), mark_price=None, liquidity=None, fetch_ok=False,
        rate_limited=True, now=now(), settings=settings,
    )
    assert limited.action == "hold"
    assert limited.fetch_failures == 3


def test_liquidity_collapse():
    gone = evaluate_exit(
        position(), mark_price=0.2, liquidity=0, fetch_ok=True, rate_limited=False,
        now=now(), settings=Settings(),
    )
    assert gone.action == "dead"
    assert gone.force_zero is True

    thin = evaluate_exit(
        position(), mark_price=0.4, liquidity=100, fetch_ok=True, rate_limited=False,
        now=now(), settings=Settings(),
    )
    assert thin.action == "dead"
    assert thin.force_zero is False
    assert thin.mark_price == 0.4
