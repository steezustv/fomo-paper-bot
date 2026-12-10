"""SQLite journal, positions, and paper cash. Money moves happen inside one transaction."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

import aiosqlite

from config import Settings
from risk.limits import bump_risk


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(moment: datetime | None = None) -> str:
    return (moment or utcnow()).isoformat()


class Database:
    def __init__(self, path: str, settings: Settings | None = None):
        self.path = str(path)
        self.settings = settings
        Path(self.path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)

    async def _connect(self) -> aiosqlite.Connection:
        db = await aiosqlite.connect(self.path, isolation_level=None)
        db.row_factory = aiosqlite.Row
        await db.execute("PRAGMA busy_timeout=5000")
        await db.execute("PRAGMA journal_mode=WAL")
        return db

    async def init(self) -> None:
        db = await self._connect()
        try:
            await db.execute("BEGIN IMMEDIATE")
            await self._migrate(db)
            await db.execute("COMMIT")
        except Exception:
            await db.execute("ROLLBACK")
            raise
        finally:
            await db.close()

    async def _migrate(self, db: aiosqlite.Connection) -> None:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS portfolio (
                id INTEGER PRIMARY KEY,
                balance_usd REAL NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        cols = await self._columns(db, "portfolio")
        if "balance" in cols and "balance_usd" not in cols:
            await db.execute("ALTER TABLE portfolio RENAME COLUMN balance TO balance_usd")
        starting = self.settings.starting_balance_usd if self.settings else 100.0
        async with db.execute("SELECT COUNT(*) AS n FROM portfolio") as cursor:
            row = await cursor.fetchone()
            if row["n"] == 0:
                await db.execute(
                    "INSERT INTO portfolio (id, balance_usd, updated_at) VALUES (1, ?, ?)",
                    (starting, iso()),
                )

        await db.execute("""
            CREATE TABLE IF NOT EXISTS positions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mint TEXT NOT NULL,
                symbol TEXT,
                name TEXT,
                mode TEXT NOT NULL DEFAULT 'paper',
                entry_price REAL NOT NULL,
                size_usd REAL NOT NULL,
                remaining_cost_usd REAL NOT NULL,
                tokens REAL NOT NULL,
                original_tokens REAL NOT NULL,
                tokens_raw INTEGER NOT NULL DEFAULT 0,
                decimals INTEGER,
                stop_price REAL NOT NULL,
                high_water_price REAL NOT NULL,
                trail_pct REAL,
                partial_tp_done INTEGER NOT NULL DEFAULT 0,
                strategy TEXT,
                status TEXT NOT NULL DEFAULT 'open',
                entry_time TEXT NOT NULL,
                exit_time TEXT,
                exit_price REAL,
                pnl_usd REAL,
                pnl_pct REAL,
                realized_pnl_usd REAL NOT NULL DEFAULT 0,
                fees_usd REAL NOT NULL DEFAULT 0,
                fees_sol REAL NOT NULL DEFAULT 0,
                entry_slippage_bps REAL,
                exit_slippage_bps REAL,
                entry_signature TEXT,
                exit_signature TEXT,
                fetch_failures INTEGER NOT NULL DEFAULT 0,
                last_price REAL,
                last_price_at TEXT,
                last_liquidity_usd REAL,
                size_sol REAL,
                entry_sol REAL,
                notes TEXT
            )
        """)
        await self._add_missing_position_columns(db)
        await db.execute("""
            UPDATE positions
            SET remaining_cost_usd = size_usd
            WHERE remaining_cost_usd IS NULL
        """)
        await db.execute("""
            UPDATE positions
            SET original_tokens = COALESCE(tokens, 0)
            WHERE original_tokens IS NULL
        """)
        await db.execute("""
            UPDATE positions
            SET high_water_price = entry_price
            WHERE high_water_price IS NULL
        """)
        await db.execute("UPDATE positions SET mode = 'paper' WHERE mode IS NULL OR mode = ''")
        try:
            await db.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS idx_positions_open_mint
                ON positions(mint) WHERE status = 'open'
            """)
        except Exception as exc:
            # A legacy database with two open rows for one mint cannot take the index.
            # Trading still runs; entry checks reject a mint that is already open.
            logging.getLogger(__name__).warning("event=open_mint_index_skipped error=%s", type(exc).__name__)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS journal (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                event_type TEXT NOT NULL,
                mint TEXT,
                symbol TEXT,
                message TEXT,
                data TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS seen_mints (
                mint TEXT PRIMARY KEY,
                symbol TEXT,
                decision TEXT,
                reason TEXT,
                evaluated_at TEXT NOT NULL,
                retry_after TEXT NOT NULL
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS risk_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                day TEXT NOT NULL,
                realized_pnl_usd REAL NOT NULL DEFAULT 0,
                realized_pnl_sol REAL NOT NULL DEFAULT 0,
                consecutive_losses INTEGER NOT NULL DEFAULT 0,
                entries_halted INTEGER NOT NULL DEFAULT 0,
                halt_reason TEXT
            )
        """)
        async with db.execute("SELECT COUNT(*) AS n FROM risk_state") as cursor:
            row = await cursor.fetchone()
            if row["n"] == 0:
                await db.execute(
                    """INSERT INTO risk_state
                       (id, day, realized_pnl_usd, realized_pnl_sol, consecutive_losses, entries_halted, halt_reason)
                       VALUES (1, ?, 0, 0, 0, 0, '')""",
                    (utcnow().date().isoformat(),),
                )

    async def _add_missing_position_columns(self, db: aiosqlite.Connection) -> None:
        existing = await self._columns(db, "positions")
        additions = {
            "mode": "TEXT DEFAULT 'paper'",
            "remaining_cost_usd": "REAL",
            "original_tokens": "REAL",
            "tokens_raw": "INTEGER DEFAULT 0",
            "decimals": "INTEGER",
            "high_water_price": "REAL",
            "partial_tp_done": "INTEGER DEFAULT 0",
            "realized_pnl_usd": "REAL DEFAULT 0",
            "fees_usd": "REAL DEFAULT 0",
            "fees_sol": "REAL DEFAULT 0",
            "entry_slippage_bps": "REAL",
            "exit_slippage_bps": "REAL",
            "entry_signature": "TEXT",
            "exit_signature": "TEXT",
            "fetch_failures": "INTEGER DEFAULT 0",
            "last_price": "REAL",
            "last_price_at": "TEXT",
            "last_liquidity_usd": "REAL",
            "size_sol": "REAL",
            "entry_sol": "REAL",
        }
        for name, decl in additions.items():
            if name not in existing:
                await db.execute(f"ALTER TABLE positions ADD COLUMN {name} {decl}")

    async def _columns(self, db: aiosqlite.Connection, table: str) -> set[str]:
        async with db.execute(f"PRAGMA table_info({table})") as cursor:
            rows = await cursor.fetchall()
        return {row["name"] for row in rows}

    async def balance(self) -> float:
        db = await self._connect()
        try:
            async with db.execute("SELECT balance_usd FROM portfolio WHERE id = 1") as cursor:
                row = await cursor.fetchone()
            if row:
                return float(row["balance_usd"])
            async with db.execute("SELECT balance_usd FROM portfolio ORDER BY id DESC LIMIT 1") as cursor:
                row = await cursor.fetchone()
            return float(row["balance_usd"]) if row else 0.0
        finally:
            await db.close()

    async def log_event(self, event_type: str, message: str, mint: str | None = None,
                        symbol: str | None = None, data: dict | None = None) -> None:
        db = await self._connect()
        try:
            await db.execute("BEGIN IMMEDIATE")
            await self._journal(db, event_type, message, mint, symbol, data)
            await db.execute("COMMIT")
        except Exception:
            await db.execute("ROLLBACK")
            raise
        finally:
            await db.close()

    async def _journal(self, db, event_type, message, mint=None, symbol=None, data=None) -> None:
        await db.execute(
            "INSERT INTO journal (ts, event_type, mint, symbol, message, data) VALUES (?, ?, ?, ?, ?, ?)",
            (iso(), event_type, mint, symbol, message, json.dumps(data, default=str) if data is not None else None),
        )

    async def open_positions(self) -> list[dict]:
        db = await self._connect()
        try:
            async with db.execute("SELECT * FROM positions WHERE status = 'open' ORDER BY id") as cursor:
                rows = await cursor.fetchall()
            return [dict(row) for row in rows]
        finally:
            await db.close()

    async def get_position(self, position_id: int) -> dict | None:
        db = await self._connect()
        try:
            async with db.execute("SELECT * FROM positions WHERE id = ?", (position_id,)) as cursor:
                row = await cursor.fetchone()
            return dict(row) if row else None
        finally:
            await db.close()

    async def count_journal(self) -> int:
        db = await self._connect()
        try:
            async with db.execute("SELECT COUNT(*) AS n FROM journal") as cursor:
                row = await cursor.fetchone()
            return int(row["n"])
        finally:
            await db.close()

    async def apply_entry(self, **fields) -> int | None:
        """Insert an open position and, for paper mode, debit cash. Returns the new id."""
        db = await self._connect()
        try:
            await db.execute("BEGIN IMMEDIATE")
            mode = fields.get("mode") or "paper"
            debit = float(fields["size_usd"])
            if mode == "paper":
                async with db.execute("SELECT balance_usd FROM portfolio WHERE id = 1") as cursor:
                    row = await cursor.fetchone()
                balance = float(row["balance_usd"]) if row else 0.0
                if balance + 1e-9 < debit:
                    await db.execute("ROLLBACK")
                    return None
                await db.execute(
                    "UPDATE portfolio SET balance_usd = balance_usd - ?, updated_at = ? WHERE id = 1",
                    (debit, iso()),
                )
            cursor = await db.execute(
                """
                INSERT INTO positions (
                    mint, symbol, name, mode, entry_price, size_usd, remaining_cost_usd,
                    tokens, original_tokens, tokens_raw, decimals, stop_price, high_water_price,
                    trail_pct, partial_tp_done, strategy, status, entry_time, fees_usd, fees_sol,
                    entry_slippage_bps, entry_signature, size_sol, entry_sol, notes, realized_pnl_usd
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, 'open', ?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    fields["mint"], fields.get("symbol"), fields.get("name"), mode,
                    fields["entry_price"], debit, debit,
                    fields["tokens"], fields["tokens"], int(fields.get("tokens_raw") or 0),
                    fields.get("decimals"), fields["stop_price"], fields["entry_price"],
                    fields.get("trail_pct"), fields.get("strategy") or "auto", iso(),
                    float(fields.get("fee_usd") or 0), float(fields.get("fee_sol") or 0),
                    fields.get("slippage_bps"), fields.get("signature"),
                    fields.get("size_sol"), fields.get("entry_sol"), fields.get("notes") or "",
                ),
            )
            position_id = cursor.lastrowid
            await self._journal(
                db, "entry", fields.get("message") or f"entry {fields.get('symbol')}",
                fields["mint"], fields.get("symbol"), fields.get("data"),
            )
            await db.execute("COMMIT")
            return int(position_id)
        except Exception:
            try:
                await db.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            await db.close()

    async def update_mark(self, position_id: int, *, price: float | None, high_water: float,
                          failures: int, liquidity: float | None) -> None:
        db = await self._connect()
        try:
            await db.execute("BEGIN IMMEDIATE")
            await db.execute(
                """
                UPDATE positions
                SET last_price = ?, last_price_at = ?, high_water_price = ?,
                    fetch_failures = ?, last_liquidity_usd = ?
                WHERE id = ? AND status = 'open'
                """,
                (price, iso(), high_water, int(failures), liquidity, position_id),
            )
            await db.execute("COMMIT")
        except Exception:
            await db.execute("ROLLBACK")
            raise
        finally:
            await db.close()

    async def apply_exit(
        self,
        position_id: int,
        *,
        exit_price: float,
        proceeds_usd: float,
        sold_tokens: float,
        sold_raw: int,
        fee_usd: float = 0.0,
        fee_sol: float = 0.0,
        slippage_bps: float | None = None,
        signature: str | None = None,
        reason: str = "",
        fraction: float = 1.0,
        sol_price: float = 0.0,
        high_water: float | None = None,
        message: str = "",
        data: dict | None = None,
    ) -> dict | None:
        """Close or partially reduce a position and credit paper cash once.

        A second call for an already-closed id returns None and does not move cash.
        """
        settings = self.settings
        db = await self._connect()
        try:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute("SELECT * FROM positions WHERE id = ?", (position_id,)) as cursor:
                row = await cursor.fetchone()
            if row is None or row["status"] != "open":
                await db.execute("ROLLBACK")
                return None
            pos = dict(row)
            tokens_raw = int(pos.get("tokens_raw") or 0)
            tokens = float(pos.get("tokens") or 0)
            remaining_cost = float(pos.get("remaining_cost_usd") or 0)
            if tokens_raw > 0 and sold_raw > 0:
                share = min(1.0, sold_raw / tokens_raw)
            elif tokens > 0 and sold_tokens > 0:
                share = min(1.0, sold_tokens / tokens)
            else:
                share = 1.0 if fraction >= 0.999 else max(0.0, min(1.0, fraction))
            full = share >= 0.999 or fraction >= 0.999
            cost_released = remaining_cost * share
            pnl = float(proceeds_usd) - cost_released
            base = cost_released if cost_released > 0 else float(pos.get("size_usd") or 0)
            pnl_pct = (pnl / base * 100.0) if base > 0 else 0.0
            new_cost = 0.0 if full else remaining_cost - cost_released
            new_tokens = 0.0 if full else max(0.0, tokens - float(sold_tokens))
            new_raw = 0 if full else max(0, tokens_raw - int(sold_raw))
            realized = float(pos.get("realized_pnl_usd") or 0) + pnl
            fees_usd = float(pos.get("fees_usd") or 0) + float(fee_usd)
            fees_sol = float(pos.get("fees_sol") or 0) + float(fee_sol)
            notes = " | ".join(part for part in (pos.get("notes") or "", reason) if part)[:2000]
            now = iso()

            if full:
                await db.execute(
                    """
                    UPDATE positions
                    SET status = 'closed', exit_time = ?, exit_price = ?, pnl_usd = ?, pnl_pct = ?,
                        realized_pnl_usd = ?, remaining_cost_usd = 0, tokens = 0, tokens_raw = 0,
                        fees_usd = ?, fees_sol = ?, exit_slippage_bps = ?, exit_signature = ?,
                        notes = ?, fetch_failures = 0, last_price = ?, last_price_at = ?
                    WHERE id = ? AND status = 'open'
                    """,
                    (
                        now, exit_price, realized, pnl_pct, realized, fees_usd, fees_sol,
                        slippage_bps, signature, notes, exit_price, now, position_id,
                    ),
                )
            else:
                breakeven = max(float(pos["stop_price"] or 0), float(pos["entry_price"] or 0))
                await db.execute(
                    """
                    UPDATE positions
                    SET partial_tp_done = 1, remaining_cost_usd = ?, tokens = ?, tokens_raw = ?,
                        realized_pnl_usd = ?, stop_price = ?, fees_usd = ?, fees_sol = ?,
                        exit_slippage_bps = ?, notes = ?, last_price = ?, last_price_at = ?,
                        high_water_price = ?, fetch_failures = 0
                    WHERE id = ? AND status = 'open'
                    """,
                    (
                        new_cost, new_tokens, new_raw, realized, breakeven, fees_usd, fees_sol,
                        slippage_bps, notes, exit_price, now,
                        high_water if high_water is not None else pos.get("high_water_price"),
                        position_id,
                    ),
                )

            if pos.get("mode", "paper") == "paper":
                await db.execute(
                    "UPDATE portfolio SET balance_usd = balance_usd + ?, updated_at = ? WHERE id = 1",
                    (float(proceeds_usd), now),
                )

            if settings is not None:
                await self._apply_risk_locked(db, pnl, sol_price, settings)

            payload = dict(data or {})
            payload.update({
                "pnl_usd": pnl,
                "pnl_pct": pnl_pct,
                "proceeds_usd": proceeds_usd,
                "exit_price": exit_price,
                "full": full,
                "reason": reason,
            })
            await self._journal(
                db, "exit", message or reason, pos.get("mint"), pos.get("symbol"), payload,
            )
            await db.execute("COMMIT")
            return {
                "pnl_usd": pnl,
                "pnl_pct": pnl_pct,
                "full": full,
                "realized_pnl_usd": realized,
                "symbol": pos.get("symbol"),
                "mint": pos.get("mint"),
                "mode": pos.get("mode") or "paper",
            }
        except Exception:
            try:
                await db.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            await db.close()

    async def _apply_risk_locked(self, db, pnl_usd: float, sol_price: float, settings: Settings) -> None:
        async with db.execute("SELECT * FROM risk_state WHERE id = 1") as cursor:
            row = await cursor.fetchone()
        today = utcnow().date().isoformat()
        state = dict(row) if row else {
            "day": today, "realized_pnl_usd": 0.0, "realized_pnl_sol": 0.0,
            "consecutive_losses": 0, "entries_halted": 0, "halt_reason": "",
        }
        if state.get("day") != today:
            state = {
                "day": today, "realized_pnl_usd": 0.0, "realized_pnl_sol": 0.0,
                "consecutive_losses": 0, "entries_halted": 0, "halt_reason": "",
            }
        pnl_sol = (pnl_usd / sol_price) if sol_price and sol_price > 0 else 0.0
        updated = bump_risk(state, pnl_usd, pnl_sol, settings)
        await db.execute(
            """
            UPDATE risk_state
            SET day = ?, realized_pnl_usd = ?, realized_pnl_sol = ?,
                consecutive_losses = ?, entries_halted = ?, halt_reason = ?
            WHERE id = 1
            """,
            (
                today, updated["realized_pnl_usd"], updated["realized_pnl_sol"],
                updated["consecutive_losses"], 1 if updated["entries_halted"] else 0,
                updated["halt_reason"],
            ),
        )

    async def risk_state(self) -> dict:
        db = await self._connect()
        try:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute("SELECT * FROM risk_state WHERE id = 1") as cursor:
                row = await cursor.fetchone()
            today = utcnow().date().isoformat()
            if row is None:
                await db.execute(
                    """INSERT INTO risk_state
                       (id, day, realized_pnl_usd, realized_pnl_sol, consecutive_losses, entries_halted, halt_reason)
                       VALUES (1, ?, 0, 0, 0, 0, '')""",
                    (today,),
                )
                await db.execute("COMMIT")
                return {
                    "day": today, "realized_pnl_usd": 0.0, "realized_pnl_sol": 0.0,
                    "consecutive_losses": 0, "entries_halted": False, "halt_reason": "",
                }
            state = dict(row)
            if state["day"] != today:
                await db.execute(
                    """UPDATE risk_state
                       SET day = ?, realized_pnl_usd = 0, realized_pnl_sol = 0,
                           consecutive_losses = 0, entries_halted = 0, halt_reason = ''
                       WHERE id = 1""",
                    (today,),
                )
                state = {
                    "day": today, "realized_pnl_usd": 0.0, "realized_pnl_sol": 0.0,
                    "consecutive_losses": 0, "entries_halted": 0, "halt_reason": "",
                }
            await db.execute("COMMIT")
            state["entries_halted"] = bool(state.get("entries_halted"))
            return state
        except Exception:
            try:
                await db.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            await db.close()

    async def mark_seen(self, mint: str, symbol: str | None, decision: str, reason: str, retry_after: datetime) -> None:
        db = await self._connect()
        try:
            await db.execute("BEGIN IMMEDIATE")
            await db.execute(
                """
                INSERT INTO seen_mints (mint, symbol, decision, reason, evaluated_at, retry_after)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(mint) DO UPDATE SET
                    symbol = excluded.symbol,
                    decision = excluded.decision,
                    reason = excluded.reason,
                    evaluated_at = excluded.evaluated_at,
                    retry_after = excluded.retry_after
                """,
                (mint, symbol, decision, reason[:500], iso(), retry_after.isoformat()),
            )
            await db.execute("COMMIT")
        except Exception:
            await db.execute("ROLLBACK")
            raise
        finally:
            await db.close()

    async def blocked_mints(self, now: datetime | None = None) -> set[str]:
        moment = now or utcnow()
        db = await self._connect()
        try:
            async with db.execute(
                "SELECT mint, retry_after FROM seen_mints",
            ) as cursor:
                rows = await cursor.fetchall()
            blocked = set()
            for row in rows:
                retry = row["retry_after"]
                try:
                    when = datetime.fromisoformat(retry)
                    if when.tzinfo is None:
                        when = when.replace(tzinfo=timezone.utc)
                except (TypeError, ValueError):
                    continue
                if when > moment:
                    blocked.add(row["mint"])
            return blocked
        finally:
            await db.close()

    async def adjust_tokens(self, position_id: int, tokens: float, tokens_raw: int) -> None:
        db = await self._connect()
        try:
            await db.execute("BEGIN IMMEDIATE")
            await db.execute(
                "UPDATE positions SET tokens = ?, tokens_raw = ? WHERE id = ? AND status = 'open'",
                (tokens, int(tokens_raw), position_id),
            )
            await db.execute("COMMIT")
        except Exception:
            await db.execute("ROLLBACK")
            raise
        finally:
            await db.close()

    async def exposure(self) -> tuple[float, float]:
        rows = await self.open_positions()
        usd = 0.0
        sol = 0.0
        for row in rows:
            usd += float(row.get("remaining_cost_usd") or 0)
            original = float(row.get("original_tokens") or 0)
            remaining = float(row.get("tokens") or 0)
            size_sol = float(row.get("size_sol") or 0)
            if original > 0:
                sol += size_sol * (remaining / original)
            else:
                sol += size_sol
        return usd, sol
