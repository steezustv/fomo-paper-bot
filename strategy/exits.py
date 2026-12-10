"""Exit decisions: hard stop, trailing high-water, partial take-profit, max hold, dead books."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from config import Settings


def parse_time(value: str | datetime | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        if not text:
            return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def pool_age_minutes(created_at, now: datetime) -> float | None:
    created = parse_time(created_at)
    if created is None and isinstance(created_at, (int, float)):
        ts = float(created_at)
        if ts > 10_000_000_000:
            ts /= 1000.0
        try:
            created = datetime.fromtimestamp(ts, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if created is None:
        return None
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return (now - created).total_seconds() / 60.0


@dataclass(frozen=True)
class ExitDecision:
    action: str
    fraction: float
    reason: str
    mark_price: float
    pnl_pct: float
    high_water: float
    effective_stop: float
    needs_spike_confirm: bool = False
    fetch_failures: int = 0
    force_zero: bool = False


def _hold(reason: str, mark: float, pnl: float, hw: float, stop: float, failures: int, spike: bool = False) -> ExitDecision:
    return ExitDecision(
        action="hold",
        fraction=0.0,
        reason=reason,
        mark_price=mark,
        pnl_pct=pnl,
        high_water=hw,
        effective_stop=stop,
        needs_spike_confirm=spike,
        fetch_failures=failures,
    )


def evaluate_exit(
    position: dict,
    *,
    mark_price: float | None,
    liquidity: float | None,
    fetch_ok: bool,
    rate_limited: bool,
    now: datetime,
    settings: Settings,
    mark_confirmed: bool = False,
) -> ExitDecision:
    """Decide what to do with one open position.

    High-water is not moved on an unconfirmed print that jumps by
    `spike_guard_pct`. Large take-profits also wait for a second quote.
    Fetch failures that are only rate limits do not count toward a dead close.
    """
    entry = float(position["entry_price"] or 0)
    stop_price = float(position["stop_price"] or 0)
    hw = float(position.get("high_water_price") or entry or 0)
    failures = int(position.get("fetch_failures") or 0)
    partial_done = bool(position.get("partial_tp_done"))

    if not fetch_ok or mark_price is None or mark_price <= 0:
        if rate_limited:
            return _hold("rate limited; price unchanged", 0.0, 0.0, hw, stop_price, failures)
        failures += 1
        if failures >= settings.dead_fetch_failures:
            return ExitDecision(
                action="dead",
                fraction=1.0,
                reason=f"{failures} consecutive fetch failures",
                mark_price=0.0,
                pnl_pct=-100.0,
                high_water=hw,
                effective_stop=stop_price,
                fetch_failures=failures,
                force_zero=True,
            )
        return _hold(f"fetch failed ({failures})", 0.0, 0.0, hw, stop_price, failures)

    failures = 0
    mark = float(mark_price)
    pnl = ((mark - entry) / entry * 100.0) if entry > 0 else 0.0

    if liquidity is not None and liquidity <= settings.dead_liquidity_usd:
        if liquidity <= 0 or mark <= 0:
            return ExitDecision(
                action="dead",
                fraction=1.0,
                reason=f"liquidity collapsed to ${liquidity:,.0f}",
                mark_price=0.0,
                pnl_pct=-100.0,
                high_water=hw,
                effective_stop=stop_price,
                fetch_failures=0,
                force_zero=True,
            )
        return ExitDecision(
            action="dead",
            fraction=1.0,
            reason=f"liquidity collapsed to ${liquidity:,.0f}",
            mark_price=mark,
            pnl_pct=pnl,
            high_water=max(hw, mark),
            effective_stop=stop_price,
            fetch_failures=0,
            force_zero=False,
        )

    jump_pct = ((mark - hw) / hw * 100.0) if hw > 0 else 0.0
    large_tp = (not partial_done) and pnl >= settings.tp_pct and pnl >= settings.spike_guard_pct
    spiked = (jump_pct >= settings.spike_guard_pct) or large_tp
    if spiked and not mark_confirmed:
        return _hold(
            "spike unconfirmed; not booking",
            mark,
            pnl,
            hw,
            stop_price,
            0,
            spike=True,
        )

    new_hw = max(hw, mark)
    trail_stop = new_hw * (1.0 - settings.trail_pct / 100.0)
    effective_stop = max(stop_price, trail_stop)

    if mark <= stop_price:
        return ExitDecision(
            action="stop",
            fraction=1.0,
            reason=f"stop {stop_price:.8g} hit at {mark:.8g}",
            mark_price=mark,
            pnl_pct=pnl,
            high_water=new_hw,
            effective_stop=effective_stop,
            fetch_failures=0,
        )
    if trail_stop > stop_price and mark <= trail_stop:
        return ExitDecision(
            action="trail",
            fraction=1.0,
            reason=f"trail {trail_stop:.8g} from high {new_hw:.8g}",
            mark_price=mark,
            pnl_pct=pnl,
            high_water=new_hw,
            effective_stop=effective_stop,
            fetch_failures=0,
        )

    if not partial_done and pnl >= settings.tp_pct:
        fraction = max(0.0, min(1.0, settings.tp_sell_pct / 100.0))
        return ExitDecision(
            action="partial_tp",
            fraction=fraction if fraction > 0 else 1.0,
            reason=f"partial take-profit at {pnl:.1f}%",
            mark_price=mark,
            pnl_pct=pnl,
            high_water=new_hw,
            effective_stop=effective_stop,
            fetch_failures=0,
        )

    entry_time = parse_time(position.get("entry_time"))
    if entry_time is not None:
        held_hours = (now - entry_time).total_seconds() / 3600.0
        if held_hours >= settings.max_hold_hours:
            return ExitDecision(
                action="max_hold",
                fraction=1.0,
                reason=f"max hold {held_hours:.1f}h >= {settings.max_hold_hours:.1f}h",
                mark_price=mark,
                pnl_pct=pnl,
                high_water=new_hw,
                effective_stop=effective_stop,
                fetch_failures=0,
            )

    return _hold("within stops", mark, pnl, new_hw, effective_stop, 0)
