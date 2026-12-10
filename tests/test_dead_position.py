import asyncio

from config import Settings
from data.market import Mark
from db import Database
from engine import Bot


class FailMarket:
    def __init__(self, rate_limited=False):
        self.rate_limited = rate_limited

    async def sol_price(self):
        return 100.0

    async def mark(self, position):
        return Mark(fetch_ok=False, rate_limited=self.rate_limited)

    async def confirm_spike(self, position, price):
        return None


class SilentAlerts:
    async def send(self, text):
        self.text = text


def test_repeated_fetch_failures_close_the_paper_position_at_zero(tmp_path):
    async def go():
        settings = Settings(dead_fetch_failures=2, starting_balance_usd=100)
        db = Database(tmp_path / "t.db", settings)
        await db.init()
        position_id = await db.apply_entry(
            mint="DeadMint", symbol="ALM", name="ALM", mode="paper",
            entry_price=1.0, size_usd=12, tokens=12, tokens_raw=12_000_000, decimals=6,
            stop_price=0.75, trail_pct=40, size_sol=0.12, entry_sol=0.12,
        )
        bot = Bot(
            settings, db, FailMarket(), paper=None, live=None, rpc=None, jupiter=None,
            session=None, http=None, alerts=SilentAlerts(), stop=asyncio.Event(),
        )
        await bot.manage_positions()
        assert (await db.get_position(position_id))["status"] == "open"
        assert (await db.get_position(position_id))["fetch_failures"] == 1
        await bot.manage_positions()
        closed = await db.get_position(position_id)
        assert closed["status"] == "closed"
        assert closed["exit_price"] == 0
        # Cash was debited on entry and nothing comes back from a zero fill.
        assert await db.balance() == 88

    asyncio.run(go())


def test_rate_limits_do_not_kill_a_position(tmp_path):
    async def go():
        settings = Settings(dead_fetch_failures=2, starting_balance_usd=100)
        db = Database(tmp_path / "t.db", settings)
        await db.init()
        position_id = await db.apply_entry(
            mint="Mint", symbol="AAA", name="A", mode="paper",
            entry_price=1.0, size_usd=10, tokens=10, tokens_raw=10, decimals=6,
            stop_price=0.75, trail_pct=40, size_sol=0.1, entry_sol=0.1,
        )
        bot = Bot(
            settings, db, FailMarket(rate_limited=True), paper=None, live=None, rpc=None,
            jupiter=None, session=None, http=None, alerts=SilentAlerts(), stop=asyncio.Event(),
        )
        await bot.manage_positions()
        await bot.manage_positions()
        assert (await db.get_position(position_id))["status"] == "open"
        assert await db.balance() == 90

    asyncio.run(go())
