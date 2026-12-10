from datetime import datetime, timedelta, timezone

from config import Settings
from strategy.gates import (
    judge_authorities,
    judge_holders,
    judge_pool_age,
    judge_rugcheck,
    judge_sell_quote,
    pair_liquidity_usd,
)


def test_null_liquidity_does_not_raise():
    assert pair_liquidity_usd({"liquidity": None}) == 0.0
    assert pair_liquidity_usd({"liquidity": {"usd": None}}) == 0.0
    assert pair_liquidity_usd({"liquidity": {"usd": "12.5"}}) == 12.5
    pairs = [
        {"liquidity": None},
        {"liquidity": {"usd": 4}},
    ]
    assert pair_liquidity_usd(max(pairs, key=pair_liquidity_usd)) == 4


def test_authorities_fail_closed():
    ok, code = judge_authorities({"mintAuthority": None, "freezeAuthority": None, "decimals": 6})
    assert ok == [] and code == "ok"
    reasons, code = judge_authorities({"mintAuthority": "MintAuth111", "freezeAuthority": None, "decimals": 6})
    assert code == "authority"
    assert any("mint authority" in reason for reason in reasons)
    reasons, code = judge_authorities(None)
    assert code == "infra"


def test_holder_concentration():
    settings = Settings()
    reasons, code, top10, dev = judge_holders(1000, [400, 40, 10], settings)
    assert code == "ok"
    assert dev == 4.0
    reasons, code, _, dev = judge_holders(1000, [400, 80, 10], settings)
    assert code == "holders"
    assert dev == 8.0
    reasons, code, _, _ = judge_holders(None, None, settings)
    assert code == "infra"


def test_pool_age_is_enforced():
    settings = Settings()
    moment = datetime(2026, 6, 1, tzinfo=timezone.utc)
    reasons, code = judge_pool_age((moment - timedelta(minutes=2)).isoformat(), moment, settings)
    assert code == "too_young"
    reasons, code = judge_pool_age(None, moment, settings)
    assert code == "unknown_age"
    reasons, code = judge_pool_age((moment - timedelta(minutes=20)).isoformat(), moment, settings)
    assert code == "ok"
    reasons, code = judge_pool_age((moment - timedelta(hours=48)).isoformat(), moment, settings)
    assert code == "pool_age"


def test_sell_quote_and_rugcheck_fail_closed():
    settings = Settings()
    reasons, code, _ = judge_sell_quote(None, settings)
    assert code == "infra"
    reasons, code, impact = judge_sell_quote({"outAmount": "10", "priceImpact": 12}, settings)
    assert code == "sell"
    assert impact == 12
    reasons, code, _ = judge_sell_quote({"outAmount": "10", "priceImpact": 1}, settings)
    assert code == "ok"

    reasons, code = judge_rugcheck(None, settings)
    assert code == "infra"
    reasons, code = judge_rugcheck(None, Settings(rugcheck_enabled=False))
    assert reasons == []
    reasons, code = judge_rugcheck(
        {"score_normalised": 90, "risks": [{"level": "danger", "name": "Freeze Authority still enabled"}]},
        settings,
    )
    assert code == "rug"
    assert any("danger" in reason for reason in reasons)
