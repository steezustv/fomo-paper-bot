from config import Settings
from execution.paper import quote_matches_amount
from execution.pricing import (
    jupiter_buy_fill,
    model_buy_fill,
    model_sell_fill,
    price_impact_pct,
)


def test_model_buy_is_worse_than_mid_and_worse_in_a_thin_pool():
    settings = Settings()
    liquid = model_buy_fill(
        mint="m", symbol="A", size_usd=10, mid=1.0, liquidity_usd=50_000,
        sol_price=100, decimals=6, settings=settings,
    )
    thin = model_buy_fill(
        mint="m", symbol="A", size_usd=10, mid=1.0, liquidity_usd=1_000,
        sol_price=100, decimals=6, settings=settings,
    )
    assert liquid.ok and thin.ok
    assert liquid.price_usd > 1.0
    assert thin.price_usd > liquid.price_usd
    assert thin.tokens < liquid.tokens
    assert liquid.fee_usd > 0
    assert liquid.source == "model"


def test_model_sell_into_zero_liquidity_is_worthless():
    fill = model_sell_fill(
        mint="m", symbol="A", tokens=10, tokens_raw=10, mid=1.0, liquidity_usd=0,
        sol_price=100, decimals=6, settings=Settings(),
    )
    assert fill.ok
    assert fill.usd_amount == 0
    assert fill.price_usd == 0
    assert fill.source == "dead"


def test_model_sell_pays_fees_and_impact():
    settings = Settings()
    small = model_sell_fill(
        mint="m", symbol="A", tokens=10, tokens_raw=10, mid=1.0, liquidity_usd=50_000,
        sol_price=100, decimals=6, settings=settings,
    )
    large = model_sell_fill(
        mint="m", symbol="A", tokens=200, tokens_raw=200, mid=1.0, liquidity_usd=1_000,
        sol_price=100, decimals=6, settings=settings,
    )
    assert small.price_usd < 1.0
    assert large.price_usd < small.price_usd


def test_jupiter_buy_uses_out_amount_and_adds_landing_fee():
    quote = {
        "inAmount": "20000000",
        "outAmount": "1000000",
        "inUsdValue": 2.0,
        "priceImpact": 0.4,
        "signatureFeeLamports": 0,
        "prioritizationFeeLamports": 0,
        "rentFeeLamports": 0,
    }
    fill = jupiter_buy_fill(
        quote, mint="m", symbol="A", decimals=6, mid=1.9, sol_price=100, settings=Settings(),
    )
    assert fill is not None and fill.ok
    assert fill.tokens == 1.0
    assert fill.tokens_raw == 1_000_000
    assert fill.source == "jupiter"
    assert fill.usd_amount > 2.0  # configured priority + network fee on top of the quote
    assert fill.price_usd > 2.0
    assert fill.price_impact_pct == 0.4


def test_partial_sell_does_not_reuse_a_full_position_quote():
    full = {"inAmount": "1000000", "outAmount": "500"}
    assert quote_matches_amount(full, 1_000_000)
    assert not quote_matches_amount(full, 500_000)
    assert not quote_matches_amount(None, 1_000_000)


def test_price_impact_accepts_both_jupiter_fields():
    assert price_impact_pct({"priceImpact": -1.5}) == 1.5
    assert abs(price_impact_pct({"priceImpactPct": "0.01"}) - 1.0) < 1e-9
