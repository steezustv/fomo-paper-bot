from config import Settings
from risk.limits import RiskSnapshot, approve_order, bump_risk, size_order


def snap(**overrides) -> RiskSnapshot:
    base = dict(
        balance_usd=100.0,
        balance_sol=1.0,
        open_count=0,
        exposure_usd=0.0,
        exposure_sol=0.0,
        realized_pnl_usd=0.0,
        realized_pnl_sol=0.0,
        consecutive_losses=0,
        entries_halted=False,
        halt_reason="",
        kill_switch=False,
        live=False,
    )
    base.update(overrides)
    return RiskSnapshot(**base)


def test_size_respects_risk_ticket_and_sol_cap():
    settings = Settings()
    sized = size_order(100, 1.0, 100.0, settings)
    # 2% risk / 25% stop = $8, under the $15 ticket and under 0.1 SOL ($10).
    assert sized.ok
    assert sized.size_usd == 8.0
    assert sized.stop_price == 0.75

    capped = size_order(100, 1.0, 50.0, settings)
    assert capped.ok
    assert capped.size_usd == 5.0  # 0.1 SOL * $50

    too_small = size_order(100, 1.0, 20.0, settings)
    assert not too_small.ok
    assert too_small.size_usd == 0


def test_size_requires_a_sol_price():
    sized = size_order(100, 1.0, 0.0, Settings())
    assert not sized.ok
    assert "sol price" in sized.reason


def test_live_size_keeps_the_reserve():
    settings = Settings()
    sized = size_order(100, 1.0, 100.0, settings, balance_sol=0.05, live=True)
    # Spendable SOL is 0.05 - 0.03 reserve = 0.02 SOL = $2, under the $3 minimum.
    assert not sized.ok


def test_risk_limits_reject():
    settings = Settings()
    assert approve_order(snap(), 8, 0.08, settings)[0]

    assert approve_order(snap(kill_switch=True), 8, 0.08, settings)[1] == "kill switch"
    assert approve_order(snap(open_count=3), 8, 0.08, settings)[1] == "max open positions"
    assert approve_order(snap(exposure_usd=35), 8, 0.08, settings)[1] == "above max USD exposure"
    assert approve_order(snap(exposure_sol=0.25), 8, 0.08, settings)[1] == "above max SOL exposure"
    assert approve_order(snap(realized_pnl_usd=-15), 8, 0.08, settings)[1] == "daily loss limit"
    assert approve_order(snap(realized_pnl_sol=-0.1), 8, 0.08, settings)[1] == "daily loss limit (SOL)"
    assert approve_order(snap(consecutive_losses=3), 8, 0.08, settings)[1] == "consecutive loss limit"
    assert approve_order(snap(entries_halted=True, halt_reason="halted"), 8, 0.08, settings)[1] == "halted"
    assert approve_order(snap(balance_usd=5), 8, 0.05, settings)[1] == "insufficient paper balance"
    assert approve_order(snap(), 8, 0.2, settings)[1] == "above max SOL per trade"
    assert approve_order(snap(live=True, balance_sol=0.05), 8, 0.03, settings)[1] == "SOL reserve"
    assert approve_order(snap(live=True, balance_sol=1.0), 8, 0.04, settings)[0]


def test_bump_risk_halts_and_a_win_clears_a_streak_inside_the_daily_limit():
    settings = Settings()
    state = {"realized_pnl_usd": 0, "realized_pnl_sol": 0, "consecutive_losses": 0}
    state = bump_risk(state, -4, -0.02, settings)
    state = bump_risk(state, -4, -0.02, settings)
    assert state["consecutive_losses"] == 2
    assert state["entries_halted"] is False
    state = bump_risk(state, -4, -0.02, settings)
    assert state["consecutive_losses"] == 3
    assert state["entries_halted"] is True
    assert state["halt_reason"] == "consecutive loss limit"
    state = bump_risk(state, 1, 0.01, settings)
    assert state["consecutive_losses"] == 0
    assert state["entries_halted"] is False

    crushed = bump_risk(
        {"realized_pnl_usd": 0, "realized_pnl_sol": 0, "consecutive_losses": 0},
        -16, -0.2, settings,
    )
    assert crushed["halt_reason"] == "daily loss limit"
