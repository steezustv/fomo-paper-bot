"""Environment-driven settings.

Every knob has a default so the process can boot with an empty environment.
LIVE_TRADING defaults to false and only the exact strings true/1/yes/on turn
it on. The wallet key is intentionally not a field on Settings: it is read
from the environment only when a live executor is constructed.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

SOL_MINT = "So11111111111111111111111111111111111111112"
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def env_bool(env: dict, key: str, default: bool, *, fail_closed: bool = False) -> bool:
    raw = env.get(key)
    if raw is None or str(raw).strip() == "":
        return default
    val = str(raw).strip().lower()
    if val in _TRUE:
        return True
    if val in _FALSE:
        return False
    # Ambiguous values must not enable live trading.
    return False if fail_closed else default


def env_float(env: dict, key: str, default: float) -> float:
    raw = env.get(key)
    if raw is None or str(raw).strip() == "":
        return default
    return float(raw)


def env_int(env: dict, key: str, default: int) -> int:
    raw = env.get(key)
    if raw is None or str(raw).strip() == "":
        return default
    return int(raw)


def env_str(env: dict, key: str, default: str) -> str:
    raw = env.get(key)
    if raw is None:
        return default
    return str(raw).strip()


def choose_db_path(env_value: str | None, data_dir_writable: bool) -> str:
    if env_value is not None and str(env_value).strip():
        return str(env_value).strip()
    if data_dir_writable:
        return "/data/paper_desk.db"
    return "paper_desk.db"


def data_dir_is_writable(path: str = "/data") -> bool:
    directory = Path(path)
    return directory.is_dir() and os.access(directory, os.W_OK)


def kill_switch_file_for(db_path: str) -> str:
    return str(Path(db_path).expanduser().resolve().parent / "KILL_SWITCH")


@dataclass(frozen=True)
class Settings:
    live_trading: bool = False
    db_path: str = "paper_desk.db"
    kill_switch: bool = False
    kill_switch_file: str = ""
    kill_switch_mode: str = "flatten"
    log_level: str = "INFO"

    starting_balance_usd: float = 100.0
    risk_per_trade_pct: float = 2.0
    stop_pct: float = 25.0
    trail_pct: float = 40.0
    tp_pct: float = 100.0
    tp_sell_pct: float = 50.0
    max_hold_hours: float = 24.0

    max_open_positions: int = 3
    max_ticket_usd: float = 15.0
    min_ticket_usd: float = 3.0
    max_sol_per_trade: float = 0.1
    max_total_exposure_usd: float = 40.0
    max_total_exposure_sol: float = 0.3
    daily_loss_limit_usd: float = 15.0
    daily_loss_limit_sol: float = 0.1
    max_consecutive_losses: int = 3
    min_sol_reserve: float = 0.03

    min_liquidity_usd: float = 20_000.0
    max_top10_pct: float = 30.0
    max_h1_change_pct: float = 100.0
    late_h1_change_pct: float = 80.0
    low_liq_skeptic_usd: float = 30_000.0
    low_liq_move_pct: float = 40.0
    min_pool_age_min: float = 15.0
    max_pool_age_hours: float = 36.0
    min_score: float = 75.0
    max_dev_hold_pct: float = 5.0
    max_sell_impact_pct: float = 8.0
    honeypot_test_usd: float = 5.0
    min_txns_1h: int = 15
    min_activity_liquidity_usd: float = 100_000.0
    lp_holder_share_pct: float = 15.0

    slippage_bps: int = 150
    lp_fee_bps: float = 25.0
    priority_fee_lamports: int = 100_000
    max_priority_fee_lamports: int = 1_000_000
    network_fee_lamports: int = 5_000
    spike_guard_pct: float = 150.0
    spike_divergence_pct: float = 25.0

    scan_interval_seconds: float = 90.0
    position_poll_seconds: float = 20.0
    status_interval_seconds: float = 300.0
    max_evals_per_scan: int = 6
    seen_ttl_hours: float = 12.0
    dead_fetch_failures: int = 4
    dead_liquidity_usd: float = 500.0
    quote_max_age_seconds: float = 15.0
    price_cache_seconds: float = 8.0

    http_timeout_seconds: float = 20.0
    http_max_retries: int = 3
    http_backoff_base_seconds: float = 1.0
    http_backoff_max_seconds: float = 20.0
    gecko_min_interval_seconds: float = 3.0
    dex_min_interval_seconds: float = 0.5
    jupiter_min_interval_seconds: float = 2.1
    rpc_min_interval_seconds: float = 0.05
    rugcheck_min_interval_seconds: float = 1.0

    rpc_url: str = "https://api.mainnet-beta.solana.com"
    jupiter_api_base: str = "https://api.jup.ag/swap/v2"
    jupiter_api_key: str = ""
    geckoterminal_base: str = "https://api.geckoterminal.com/api/v2"
    dexscreener_base: str = "https://api.dexscreener.com/latest/dex"
    rugcheck_base: str = "https://api.rugcheck.xyz/v1"
    rugcheck_enabled: bool = True
    rugcheck_max_score_normalised: int = 40

    sol_mint: str = SOL_MINT
    usdc_mint: str = USDC_MINT
    sol_price_usd_fallback: float = 0.0

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    discord_webhook_url: str = ""

    live_max_retries: int = 3
    confirm_timeout_seconds: float = 45.0
    shutdown_grace_seconds: float = 75.0
    cu_limit_fallback: int = 400_000
    cu_buffer: float = 1.2
    max_cu: int = 1_400_000
    skip_preflight: bool = False

    new_pool_limit: int = 20
    trending_limit: int = 10


def load_settings(environ: dict | None = None) -> Settings:
    if environ is None:
        load_dotenv(override=False)
        env = os.environ
    else:
        env = environ

    db_path = choose_db_path(env.get("DB_PATH") or env.get("DB_FILE"), data_dir_is_writable())
    if "KILL_SWITCH_FILE" in env:
        kill_file = str(env.get("KILL_SWITCH_FILE") or "").strip()
    else:
        kill_file = kill_switch_file_for(db_path)

    mode = env_str(env, "KILL_SWITCH_MODE", "flatten").lower()
    if mode not in {"flatten", "halt"}:
        mode = "flatten"

    return Settings(
        live_trading=env_bool(env, "LIVE_TRADING", False, fail_closed=True),
        db_path=db_path,
        kill_switch=env_bool(env, "KILL_SWITCH", False, fail_closed=True),
        kill_switch_file=kill_file,
        kill_switch_mode=mode,
        log_level=env_str(env, "LOG_LEVEL", "INFO").upper(),
        starting_balance_usd=env_float(env, "STARTING_BALANCE_USD", 100.0),
        risk_per_trade_pct=env_float(env, "RISK_PER_TRADE_PCT", 2.0),
        stop_pct=env_float(env, "STOP_PCT", 25.0),
        trail_pct=env_float(env, "TRAIL_PCT", 40.0),
        tp_pct=env_float(env, "TP_PCT", 100.0),
        tp_sell_pct=env_float(env, "TP_SELL_PCT", 50.0),
        max_hold_hours=env_float(env, "MAX_HOLD_HOURS", 24.0),
        max_open_positions=env_int(env, "MAX_OPEN_POSITIONS", 3),
        max_ticket_usd=env_float(env, "MAX_TICKET_USD", 15.0),
        min_ticket_usd=env_float(env, "MIN_TICKET_USD", 3.0),
        max_sol_per_trade=env_float(env, "MAX_SOL_PER_TRADE", 0.1),
        max_total_exposure_usd=env_float(env, "MAX_TOTAL_EXPOSURE_USD", 40.0),
        max_total_exposure_sol=env_float(env, "MAX_TOTAL_EXPOSURE_SOL", 0.3),
        daily_loss_limit_usd=env_float(env, "DAILY_LOSS_LIMIT_USD", 15.0),
        daily_loss_limit_sol=env_float(env, "DAILY_LOSS_LIMIT_SOL", 0.1),
        max_consecutive_losses=env_int(env, "MAX_CONSECUTIVE_LOSSES", 3),
        min_sol_reserve=env_float(env, "MIN_SOL_RESERVE", 0.03),
        min_liquidity_usd=env_float(env, "MIN_LIQUIDITY_USD", 20_000.0),
        max_top10_pct=env_float(env, "MAX_TOP10_PCT", 30.0),
        max_h1_change_pct=env_float(env, "MAX_H1_CHANGE_PCT", 100.0),
        late_h1_change_pct=env_float(env, "LATE_H1_CHANGE_PCT", 80.0),
        low_liq_skeptic_usd=env_float(env, "LOW_LIQ_SKEPTIC_USD", 30_000.0),
        low_liq_move_pct=env_float(env, "LOW_LIQ_MOVE_PCT", 40.0),
        min_pool_age_min=env_float(env, "MIN_POOL_AGE_MIN", 15.0),
        max_pool_age_hours=env_float(env, "MAX_POOL_AGE_HOURS", 36.0),
        min_score=env_float(env, "MIN_SCORE", 75.0),
        max_dev_hold_pct=env_float(env, "MAX_DEV_HOLD_PCT", 5.0),
        max_sell_impact_pct=env_float(env, "MAX_SELL_IMPACT_PCT", 8.0),
        honeypot_test_usd=env_float(env, "HONEYPOT_TEST_USD", 5.0),
        min_txns_1h=env_int(env, "MIN_TXNS_1H", 15),
        min_activity_liquidity_usd=env_float(env, "MIN_ACTIVITY_LIQUIDITY_USD", 100_000.0),
        lp_holder_share_pct=env_float(env, "LP_HOLDER_SHARE_PCT", 15.0),
        slippage_bps=env_int(env, "SLIPPAGE_BPS", 150),
        lp_fee_bps=env_float(env, "LP_FEE_BPS", 25.0),
        priority_fee_lamports=env_int(env, "PRIORITY_FEE_LAMPORTS", 100_000),
        max_priority_fee_lamports=env_int(env, "MAX_PRIORITY_FEE_LAMPORTS", 1_000_000),
        network_fee_lamports=env_int(env, "NETWORK_FEE_LAMPORTS", 5_000),
        spike_guard_pct=env_float(env, "SPIKE_GUARD_PCT", 150.0),
        spike_divergence_pct=env_float(env, "SPIKE_DIVERGENCE_PCT", 25.0),
        scan_interval_seconds=env_float(env, "SCAN_INTERVAL_SECONDS", 90.0),
        position_poll_seconds=env_float(env, "POSITION_POLL_SECONDS", 20.0),
        status_interval_seconds=env_float(env, "STATUS_INTERVAL_SECONDS", 300.0),
        max_evals_per_scan=env_int(env, "MAX_EVALS_PER_SCAN", 6),
        seen_ttl_hours=env_float(env, "SEEN_TTL_HOURS", 12.0),
        dead_fetch_failures=env_int(env, "DEAD_FETCH_FAILURES", 4),
        dead_liquidity_usd=env_float(env, "DEAD_LIQUIDITY_USD", 500.0),
        quote_max_age_seconds=env_float(env, "QUOTE_MAX_AGE_SECONDS", 15.0),
        price_cache_seconds=env_float(env, "PRICE_CACHE_SECONDS", 8.0),
        http_timeout_seconds=env_float(env, "HTTP_TIMEOUT_SECONDS", 20.0),
        http_max_retries=env_int(env, "HTTP_MAX_RETRIES", 3),
        http_backoff_base_seconds=env_float(env, "HTTP_BACKOFF_BASE_SECONDS", 1.0),
        http_backoff_max_seconds=env_float(env, "HTTP_BACKOFF_MAX_SECONDS", 20.0),
        gecko_min_interval_seconds=env_float(env, "GECKO_MIN_INTERVAL_SECONDS", 3.0),
        dex_min_interval_seconds=env_float(env, "DEX_MIN_INTERVAL_SECONDS", 0.5),
        jupiter_min_interval_seconds=env_float(env, "JUPITER_MIN_INTERVAL_SECONDS", 2.1),
        rpc_min_interval_seconds=env_float(env, "RPC_MIN_INTERVAL_SECONDS", 0.05),
        rugcheck_min_interval_seconds=env_float(env, "RUGCHECK_MIN_INTERVAL_SECONDS", 1.0),
        rpc_url=env_str(env, "RPC_URL", "https://api.mainnet-beta.solana.com"),
        jupiter_api_base=env_str(env, "JUPITER_API_BASE", "https://api.jup.ag/swap/v2").rstrip("/"),
        jupiter_api_key=env_str(env, "JUPITER_API_KEY", ""),
        geckoterminal_base=env_str(env, "GECKOTERMINAL_BASE", "https://api.geckoterminal.com/api/v2").rstrip("/"),
        dexscreener_base=env_str(env, "DEXSCREENER_BASE", "https://api.dexscreener.com/latest/dex").rstrip("/"),
        rugcheck_base=env_str(env, "RUGCHECK_BASE", "https://api.rugcheck.xyz/v1").rstrip("/"),
        rugcheck_enabled=env_bool(env, "RUGCHECK_ENABLED", True),
        rugcheck_max_score_normalised=env_int(env, "RUGCHECK_MAX_SCORE_NORMALISED", 40),
        sol_mint=env_str(env, "SOL_MINT", SOL_MINT),
        usdc_mint=env_str(env, "USDC_MINT", USDC_MINT),
        sol_price_usd_fallback=env_float(env, "SOL_PRICE_USD_FALLBACK", 0.0),
        telegram_bot_token=env_str(env, "TELEGRAM_BOT_TOKEN", ""),
        telegram_chat_id=env_str(env, "TELEGRAM_CHAT_ID", ""),
        discord_webhook_url=env_str(env, "DISCORD_WEBHOOK_URL", ""),
        live_max_retries=env_int(env, "LIVE_MAX_RETRIES", 3),
        confirm_timeout_seconds=env_float(env, "CONFIRM_TIMEOUT_SECONDS", 45.0),
        shutdown_grace_seconds=env_float(env, "SHUTDOWN_GRACE_SECONDS", 75.0),
        cu_limit_fallback=env_int(env, "CU_LIMIT_FALLBACK", 400_000),
        cu_buffer=env_float(env, "CU_BUFFER", 1.2),
        max_cu=env_int(env, "MAX_CU", 1_400_000),
        skip_preflight=env_bool(env, "SKIP_PREFLIGHT", False),
        new_pool_limit=env_int(env, "NEW_POOL_LIMIT", 20),
        trending_limit=env_int(env, "TRENDING_LIMIT", 10),
    )


def kill_switch_tripped(settings: Settings) -> bool:
    if settings.kill_switch:
        return True
    path = settings.kill_switch_file
    return bool(path) and Path(path).is_file()


def public_settings(settings: Settings) -> dict:
    """Settings safe to log. Secrets are reduced to whether they are set."""
    from dataclasses import asdict

    data = asdict(settings)
    for key in ("jupiter_api_key", "telegram_bot_token", "discord_webhook_url"):
        data[key] = "set" if data.get(key) else ""
    data["live_trading"] = settings.live_trading
    return data
