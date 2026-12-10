from config import Settings, choose_db_path, env_bool, load_settings


def test_live_trading_defaults_false():
    assert Settings().live_trading is False
    settings = load_settings({"DB_PATH": "paper_desk.db"})
    assert settings.live_trading is False


def test_live_trading_fail_closed_on_garbage():
    assert env_bool({"LIVE_TRADING": "maybe"}, "LIVE_TRADING", False, fail_closed=True) is False
    assert env_bool({}, "LIVE_TRADING", False, fail_closed=True) is False
    assert env_bool({"LIVE_TRADING": "0"}, "LIVE_TRADING", True, fail_closed=True) is False


def test_env_overrides_thresholds():
    settings = load_settings({
        "DB_PATH": "/tmp/bot.db",
        "MIN_LIQUIDITY_USD": "25000",
        "MAX_SOL_PER_TRADE": "0.02",
        "POSITION_POLL_SECONDS": "15",
        "RUGCHECK_ENABLED": "false",
    })
    assert settings.db_path == "/tmp/bot.db"
    assert settings.min_liquidity_usd == 25000
    assert settings.max_sol_per_trade == 0.02
    assert settings.position_poll_seconds == 15
    assert settings.rugcheck_enabled is False


def test_db_path_prefers_env_then_volume():
    assert choose_db_path("/data/custom.db", True) == "/data/custom.db"
    assert choose_db_path(None, True) == "/data/paper_desk.db"
    assert choose_db_path("", False) == "paper_desk.db"
    assert choose_db_path(None, False) == "paper_desk.db"


def test_testing_thresholds_are_gone():
    settings = Settings()
    assert settings.min_liquidity_usd >= 15_000
    assert settings.max_h1_change_pct <= 120
    assert settings.late_h1_change_pct <= 100
    assert settings.min_score >= 75
    assert settings.min_pool_age_min >= 10
    assert settings.max_dev_hold_pct <= 10
    assert settings.trail_pct > 0
    assert settings.tp_sell_pct > 0
