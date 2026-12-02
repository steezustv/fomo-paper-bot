"""
Simple SQLite storage for paper portfolio and journal.
"""

import aiosqlite
import json
from datetime import datetime, timezone
from config import DB_FILE

async def init_db():
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS portfolio (
                id INTEGER PRIMARY KEY,
                balance REAL NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS positions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mint TEXT NOT NULL,
                symbol TEXT,
                name TEXT,
                entry_price REAL NOT NULL,
                size_usd REAL NOT NULL,
                tokens REAL,
                stop_price REAL,
                trail_pct REAL,
                strategy TEXT,
                status TEXT DEFAULT 'open',  -- open, closed
                entry_time TEXT NOT NULL,
                exit_time TEXT,
                exit_price REAL,
                pnl_usd REAL,
                pnl_pct REAL,
                notes TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS journal (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                event_type TEXT NOT NULL,  -- scan, pass, kill, entry, exit, info
                mint TEXT,
                symbol TEXT,
                message TEXT,
                data TEXT
            )
        """)
        # Initialize balance if empty
        async with db.execute("SELECT COUNT(*) FROM portfolio") as cursor:
            row = await cursor.fetchone()
            if row[0] == 0:
                from config import STARTING_BALANCE
                now = datetime.now(timezone.utc).isoformat()
                await db.execute(
                    "INSERT INTO portfolio (balance, updated_at) VALUES (?, ?)",
                    (STARTING_BALANCE, now)
                )
        await db.commit()


async def get_balance():
    async with aiosqlite.connect(DB_FILE) as db:
        async with db.execute("SELECT balance FROM portfolio ORDER BY id DESC LIMIT 1") as cursor:
            row = await cursor.fetchone()
            return row[0] if row else 100.0


async def update_balance(new_balance: float):
    now = datetime.now(timezone.utc).isoformat()
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "UPDATE portfolio SET balance = ?, updated_at = ? WHERE id = (SELECT id FROM portfolio ORDER BY id DESC LIMIT 1)",
            (new_balance, now)
        )
        await db.commit()


async def open_position(mint, symbol, name, entry_price, size_usd, tokens, stop_price, trail_pct, strategy, notes=""):
    now = datetime.now(timezone.utc).isoformat()
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("""
            INSERT INTO positions 
            (mint, symbol, name, entry_price, size_usd, tokens, stop_price, trail_pct, strategy, status, entry_time, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)
        """, (mint, symbol, name, entry_price, size_usd, tokens, stop_price, trail_pct, strategy, now, notes))
        await db.commit()


async def get_open_positions():
    async with aiosqlite.connect(DB_FILE) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM positions WHERE status = 'open'") as cursor:
            rows = await cursor.fetchall()
            return [dict(row) for row in rows]


async def close_position(position_id, exit_price, pnl_usd, pnl_pct, notes=""):
    now = datetime.now(timezone.utc).isoformat()
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("""
            UPDATE positions 
            SET status = 'closed', exit_time = ?, exit_price = ?, pnl_usd = ?, pnl_pct = ?, notes = ?
            WHERE id = ?
        """, (now, exit_price, pnl_usd, pnl_pct, notes, position_id))
        await db.commit()


async def log_event(event_type: str, message: str, mint=None, symbol=None, data=None):
    now = datetime.now(timezone.utc).isoformat()
    data_str = json.dumps(data) if data else None
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("""
            INSERT INTO journal (ts, event_type, mint, symbol, message, data)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (now, event_type, mint, symbol, message, data_str))
        await db.commit()


async def get_recent_journal(limit=50):
    async with aiosqlite.connect(DB_FILE) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM journal ORDER BY id DESC LIMIT ?", (limit,)
        ) as cursor:
            rows = await cursor.fetchall()
            return [dict(row) for row in rows]
