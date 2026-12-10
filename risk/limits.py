"""Position sizing and hard risk limits. Limits reject; they do not silently resize."""

from __future__ import annotations

from dataclasses import dataclass

from config import Settings


@dataclass(frozen=True)
class SizeDecision:
    size_usd: float
    size_sol: float
    stop_price: float
    reason: str

    @property
    def ok(self) -> bool:
        return self.size_usd > 0 and self.reason == "ok"


@dataclass(frozen=True)
class RiskSnapshot:
    balance_usd: float
    balance_sol: float
    open_count: int
    exposure_usd: float
    exposure_sol: float
    realized_pnl_usd: float
    realized_pnl_sol: float
    consecutive_losses: int
    entries_halted: bool
    halt_reason: str
    kill_switch: bool
    live: bool


def size_order(balance_usd: float, price_usd: float, sol_price: float, settings: Settings, *, balance_sol: float = 0.0, live: bool = False) -> SizeDecision:
    """Risk a fixed percent of equity, then cap by ticket, SOL, and cash."""
    if price_usd <= 0:
        return SizeDecision(0.0, 0.0, 0.0, "invalid price")
    if sol_price <= 0:
        return SizeDecision(0.0, 0.0, 0.0, "sol price unavailable")
    if settings.stop_pct <= 0 or settings.risk_per_trade_pct <= 0:
        return SizeDecision(0.0, 0.0, 0.0, "risk settings invalid")

    risk_amount = balance_usd * (settings.risk_per_trade_pct / 100.0)
    size = risk_amount / (settings.stop_pct / 100.0)
    size = min(size, settings.max_ticket_usd)
    size = min(size, settings.max_sol_per_trade * sol_price)
    if live:
        spendable_sol = max(balance_sol - settings.min_sol_reserve, 0.0)
        size = min(size, spendable_sol * sol_price)
    else:
        size = min(size, balance_usd)

    if size < settings.min_ticket_usd:
        return SizeDecision(0.0, 0.0, 0.0, f"size ${size:.2f} below minimum ${settings.min_ticket_usd:.2f}")

    size = round(size, 2)
    if size < settings.min_ticket_usd:
        return SizeDecision(0.0, 0.0, 0.0, f"size ${size:.2f} below minimum ${settings.min_ticket_usd:.2f}")
    return SizeDecision(
        size_usd=size,
        size_sol=size / sol_price,
        stop_price=price_usd * (1.0 - settings.stop_pct / 100.0),
        reason="ok",
    )


def approve_order(snapshot: RiskSnapshot, size_usd: float, size_sol: float, settings: Settings) -> tuple[bool, str]:
    """Final gate before an entry. A failed check blocks the trade."""
    if snapshot.kill_switch:
        return False, "kill switch"
    if snapshot.entries_halted:
        return False, snapshot.halt_reason or "entries halted"
    if snapshot.realized_pnl_usd <= -settings.daily_loss_limit_usd:
        return False, "daily loss limit"
    if snapshot.realized_pnl_sol <= -settings.daily_loss_limit_sol:
        return False, "daily loss limit (SOL)"
    if snapshot.consecutive_losses >= settings.max_consecutive_losses:
        return False, "consecutive loss limit"
    if snapshot.open_count >= settings.max_open_positions:
        return False, "max open positions"
    if size_usd <= 0 or size_sol <= 0:
        return False, "size is zero"
    if size_usd > settings.max_ticket_usd + 1e-9:
        return False, "above max ticket"
    if size_sol > settings.max_sol_per_trade + 1e-12:
        return False, "above max SOL per trade"
    if snapshot.exposure_usd + size_usd > settings.max_total_exposure_usd + 1e-9:
        return False, "above max USD exposure"
    if snapshot.exposure_sol + size_sol > settings.max_total_exposure_sol + 1e-12:
        return False, "above max SOL exposure"
    if snapshot.live:
        if snapshot.balance_sol - size_sol < settings.min_sol_reserve - 1e-12:
            return False, "SOL reserve"
    else:
        if snapshot.balance_usd + 1e-9 < size_usd:
            return False, "insufficient paper balance"
    return True, "ok"


def bump_risk(state: dict, pnl_usd: float, pnl_sol: float, settings: Settings) -> dict:
    """Apply one realized result and recompute the entry halt."""
    consecutive = int(state.get("consecutive_losses") or 0)
    if pnl_usd < 0:
        consecutive += 1
    elif pnl_usd > 0:
        consecutive = 0
    realized_usd = float(state.get("realized_pnl_usd") or 0) + pnl_usd
    realized_sol = float(state.get("realized_pnl_sol") or 0) + pnl_sol
    halted = False
    reason = ""
    if realized_usd <= -settings.daily_loss_limit_usd or realized_sol <= -settings.daily_loss_limit_sol:
        halted = True
        reason = "daily loss limit"
    elif consecutive >= settings.max_consecutive_losses:
        halted = True
        reason = "consecutive loss limit"
    return {
        "realized_pnl_usd": realized_usd,
        "realized_pnl_sol": realized_sol,
        "consecutive_losses": consecutive,
        "entries_halted": halted,
        "halt_reason": reason,
    }
