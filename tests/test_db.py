import asyncio
from datetime import datetime, timedelta, timezone

import aiosqlite

from config import Settings
from db import Database


def _run(coro):
    return asyncio.run(coro)


async def _seed(db: Database, **overrides) -> int:
    fields = dict(
        mint="MintA",
        symbol="AAA",
        name="Aaa",
        mode="paper",
        entry_price=1.0,
        size_usd=10.0,
        tokens=10.0,
        tokens_raw=10_000_000,
        decimals=6,
        stop_price=0.75,
        trail_pct=40.0,
        size_sol=0.1,
        entry_sol=0.1,
        fee_usd=0.01,
        fee_sol=0.0001,
        slippage_bps=12.0,
    )
    fields.update(overrides)
    position_id = await db.apply_entry(**fields)
    assert position_id
    return position_id


def test_log_event_writes_a_journal_row(tmp_path):
    async def go():
        db = Database(tmp_path / "t.db", Settings())
        await db.init()
        await db.log_event("info", "hello", mint="m", symbol="S", data={"ok": True})
        assert await db.count_journal() == 1

    _run(go())


def test_two_exits_credit_cash_once_each(tmp_path):
    async def go():
        db = Database(tmp_path / "t.db", Settings(starting_balance_usd=100))
        await db.init()
        first = await _seed(db, mint="MintA", symbol="AAA")
        second = await _seed(db, mint="MintB", symbol="BBB")
        assert await db.balance() == 80
        await db.apply_exit(
            first, exit_price=1.5, proceeds_usd=15, sold_tokens=10, sold_raw=10_000_000,
            reason="tp", fraction=1, sol_price=100,
        )
        await db.apply_exit(
            second, exit_price=0.4, proceeds_usd=4, sold_tokens=10, sold_raw=10_000_000,
            reason="stop", fraction=1, sol_price=100,
        )
        # 80 + 15 + 4. A stale balance reused across both closes would land on 95 or 84.
        assert await db.balance() == 99
        again = await db.apply_exit(
            first, exit_price=9, proceeds_usd=50, sold_tokens=10, sold_raw=10_000_000,
            reason="again", fraction=1, sol_price=100,
        )
        assert again is None
        assert await db.balance() == 99

    _run(go())


def test_partial_moves_stop_to_breakeven(tmp_path):
    async def go():
        db = Database(tmp_path / "t.db", Settings(starting_balance_usd=100))
        await db.init()
        position_id = await _seed(db)
        result = await db.apply_exit(
            position_id, exit_price=2.0, proceeds_usd=10, sold_tokens=5, sold_raw=5_000_000,
            reason="partial", fraction=0.5, sol_price=100, high_water=2.0,
        )
        assert result["full"] is False
        pos = await db.get_position(position_id)
        assert pos["status"] == "open"
        assert pos["partial_tp_done"] == 1
        assert pos["stop_price"] == 1.0
        assert pos["tokens_raw"] == 5_000_000
        assert await db.balance() == 100  # 90 after entry + 10 proceeds

    _run(go())


def test_seen_mints_expire(tmp_path):
    async def go():
        db = Database(tmp_path / "t.db", Settings())
        await db.init()
        later = datetime.now(timezone.utc) + timedelta(hours=2)
        await db.mark_seen("Mint", "A", "liquidity", "too thin", later)
        assert "Mint" in await db.blocked_mints(datetime.now(timezone.utc))
        assert "Mint" not in await db.blocked_mints(later + timedelta(minutes=1))

    _run(go())


def test_legacy_schema_migrates(tmp_path):
    async def go():
        path = tmp_path / "legacy.db"
        async with aiosqlite.connect(path) as raw:
            await raw.execute(
                "CREATE TABLE portfolio (id INTEGER PRIMARY KEY, balance REAL NOT NULL, updated_at TEXT)"
            )
            await raw.execute("INSERT INTO portfolio VALUES (1, 88.0, 't')")
            await raw.execute("""
                CREATE TABLE positions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mint TEXT, symbol TEXT, name TEXT,
                    entry_price REAL, size_usd REAL, tokens REAL, stop_price REAL,
                    trail_pct REAL, strategy TEXT, status TEXT, entry_time TEXT,
                    exit_time TEXT, exit_price REAL, pnl_usd REAL, pnl_pct REAL, notes TEXT
                )
            """)
            await raw.execute("""
                INSERT INTO positions (mint, symbol, entry_price, size_usd, tokens, stop_price, status, entry_time)
                VALUES ('MintLegacy', 'ALM', 0.01, 12, 100, 0.007, 'open', 't')
            """)
            await raw.commit()
        db = Database(path, Settings())
        await db.init()
        assert await db.balance() == 88
        rows = await db.open_positions()
        assert len(rows) == 1
        assert rows[0]["remaining_cost_usd"] == 12
        assert rows[0]["high_water_price"] == 0.01
        assert rows[0]["mode"] == "paper"
        assert rows[0]["symbol"] == "ALM"

    _run(go())
