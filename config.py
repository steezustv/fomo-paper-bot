"""
Configuration - All key numbers from the original 20-page rules.
Paper trading only.
"""

# === ACCOUNT & RISK ===
STARTING_BALANCE = 100.00          # Simulated USD
RISK_PER_TRADE_PCT = 3.0           # Max risk per trade (% of free cash)
STOP_PCT = 25.0                    # Default stop loss %
TRAIL_PCT = 40.0                   # Trail after take
TP_SELL_PCT = 50.0                 # Take 50% at 2x by default
MAX_OPEN_POSITIONS = 3             # Max concurrent paper positions
MAX_TICKET_USD = 25.0              # Soft cap per trade (original)
MIN_TICKET_USD = 2.0               # FOMO minimum-style

# === SCANNER KILLS (hard filters) ===
MIN_LIQUIDITY_USD = 2000           # Very low for testing – so it can take trades
MAX_TOP10_PCT = 25.0               # Top 10 holders over this = kill
MAX_H1_CHANGE_PCT = 500.0          # Allow more extended moves during testing
MIN_POOL_AGE_MIN = 10              # Too new = snipers
MAX_POOL_AGE_HOURS = 48            # Very old for most strats
MIN_SCORE = 55                     # Lower score requirement for testing

# === AUDITOR ===
HONEYPOT_TEST_USD = 5.0
MAX_SELL_IMPACT_PCT = 10.0

# === HOLDER WATCH ===
MAX_DEV_HOLD_PCT = 5.0
MAX_BUNDLE_WALLETS = 5
MAX_INSIDERS_PCT = 15.0
HOLDER_EXIT_PCT = 8.0              # Top holder dumps this % in 5 min = exit

# === MARKET MODE ===
RED_BTC_1H = -2.5
RED_SOL_1H = -4.0
RED_4H = -7.0
QUIET_GRADUATIONS_1H = 15
NIGHT_LOSS_STOP_PCT = 30.0

# === TIMING ===
SCAN_INTERVAL_SECONDS = 90         # How often to look for new coins
POSITION_POLL_SECONDS = 30         # How often to check open positions
DIP_WAIT_MIN = 30                  # Max wait for dip entry

# === DATA SOURCES (free public) ===
GECKOTERMINAL_BASE = "https://api.geckoterminal.com/api/v2"
DEXSCREENER_BASE = "https://api.dexscreener.com/latest/dex"
# Note: Some endpoints have rate limits. We stay polite.

# === PAPER ONLY ===
PAPER_MODE = True
LIVE_TRADING = False               # Never turn on without explicit later approval

# === LOGGING ===
LOG_LEVEL = "INFO"
JOURNAL_FILE = "journal.jsonl"
DB_FILE = "paper_desk.db"
