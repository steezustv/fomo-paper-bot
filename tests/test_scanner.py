from datetime import datetime, timedelta, timezone

from agents.checks import full_evaluation, skeptic_check
from config import Settings


def _token(**overrides):
    now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    base = {
        "mint": "Mint",
        "symbol": "GOOD",
        "name": "Good",
        "price_usd": 0.001,
        "liquidity_usd": 40_000,
        "volume_1h": 20_000,
        "price_change_1h": 10,
        "txns_1h_buys": 40,
        "txns_1h_sells": 20,
        "created_at": (now - timedelta(minutes=30)).isoformat(),
        "fdv": 80_000,
    }
    base.update(overrides)
    return base


def test_pool_age_blocks_a_brand_new_pool():
    now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    result = full_evaluation(
        _token(created_at=(now - timedelta(minutes=3)).isoformat()),
        100, Settings(), sol_price=100, now=now,
    )
    assert result["passed"] is False
    assert result["reason_code"] == "too_young"
    assert result["symbol"] == "GOOD"


def test_invalid_price_does_not_reference_a_missing_symbol():
    result = full_evaluation({"mint": "MintOnly"}, 100, Settings(), sol_price=100)
    assert result["passed"] is False
    assert result["reason_code"] == "infra"


def test_skeptic_late_threshold_is_not_the_testing_value():
    settings = Settings()
    ok, reasons, code = skeptic_check(
        {"price_change_1h": 90, "liquidity_usd": 100_000}, 90, settings,
    )
    assert ok is False
    assert code == "skeptic"
    assert any("90" in reason for reason in reasons)
