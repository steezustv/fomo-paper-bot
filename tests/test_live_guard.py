import asyncio

from config import Settings
from execution.live import REFUSAL, LiveExecutor


class Boom:
    def __getattr__(self, name):
        raise AssertionError(f"live path touched {name}")


def test_default_settings_cannot_trade_live():
    assert Settings().live_trading is False


def test_buy_and_sell_refuse_without_touching_the_network():
    executor = LiveExecutor(Settings(live_trading=False), Boom(), Boom(), Boom())

    async def go():
        bought = await executor.buy(
            mint="Mint", symbol="NOPE", size_usd=5, mid=1, sol_price=100, decimals=6,
        )
        sold = await executor.sell(
            {"mint": "Mint", "symbol": "NOPE", "tokens_raw": 100, "decimals": 6, "tokens": 1},
            1.0, mid=1, sol_price=100,
        )
        return bought, sold

    bought, sold = asyncio.run(go())
    assert bought.ok is False and bought.source == "refused"
    assert sold.ok is False and REFUSAL in sold.reason
    assert sold.source == "refused"


def test_send_refuses_before_rpc():
    executor = LiveExecutor(Settings(live_trading=False), Boom(), Boom(), Boom())

    async def go():
        await executor._send_signed(b"not-a-transaction")

    try:
        asyncio.run(go())
    except RuntimeError as exc:
        assert "LIVE_TRADING" in str(exc)
    else:
        raise AssertionError("send should have refused")
