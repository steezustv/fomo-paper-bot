# Solana meme-coin bot

Paper trading by default, with an optional live executor that stays unable to sign until `LIVE_TRADING=true`.

The Railway log this was rebuilt against showed the old book was not a usable track record: stops configured at -25% filled around -76% to -99.9% because prices were polled every three minutes at the raw mid, a take-profit booked about +5100% off one DexScreener print, ALM and Shitcoin sat open for days when DexScreener returned nothing, and GeckoTerminal 429s blocked the whole loop for 45 seconds. Entries also skipped mint, freeze, holder, pool-age, and sellability checks.

## Run locally

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
# leave LIVE_TRADING=false and WALLET_PRIVATE_KEY empty
python main.py
```

Tests:

```bash
pytest
```

Python is pinned to 3.12 (`runtime.txt`, `.python-version`).

## What it does

* Discovers Solana pools on GeckoTerminal and enriches them from DexScreener.
* Refuses an entry unless the mint and freeze authorities are revoked, holder concentration is inside the caps, the pool is old enough, liquidity is high enough, a Jupiter sell quote for the position (at least `HONEYPOT_TEST_USD`) has acceptable impact, and RugCheck is under its score cap. Any missing safety input rejects the trade.
* Sizes from account risk, then applies hard caps: SOL per trade, ticket, open positions, total exposure, daily realized loss, consecutive losses, and a SOL reserve.
* Paper fills use a Jupiter quote (`GET /swap/v2/order` with no wallet). If the quote is missing, the fill is a constant-product price: size versus pool liquidity, plus the LP fee and a flat network + priority fee. The source is logged either way.
* A take-profit larger than `SPIKE_GUARD_PCT` is not booked until a second fresh Jupiter quote agrees. Take-profits are not booked off DexScreener alone.
* Open positions are polled on their own loop (default 20s), separate from the scan loop. Stops, a 40% trail off the high-water mark, a 50% take-profit at 2x, and a 24h max hold are all live. After the partial sale the stop moves to breakeven.
* A position with N failed price reads, or liquidity under `DEAD_LIQUIDITY_USD`, is closed. Paper closes at 0 when there is no market. Rate limits do not count as failures.
* Seen mints are stored only after a real evaluation. Tokens skipped because of the per-scan cap, a dead RPC, or a risk halt are tried again. A pool that is too young is retried once it is old enough.
* `SIGINT` / `SIGTERM` stop new work and let an in-flight swap finish. They do not flatten the book. Flattening is the kill switch.

## Live trading

`LIVE_TRADING` defaults to false. While it is false the process constructs only `PaperExecutor`. `LiveExecutor.buy`, `sell`, and the send path return before any signature or `sendTransaction`.

When `LIVE_TRADING=true`:

1. `WALLET_PRIVATE_KEY` (base58) is loaded. It is never written to logs. A logging filter redacts it if it ever appears in a message.
2. Startup reads the wallet's SOL and token accounts. Open live rows with a zero balance are closed. Tokens the database does not know about (above about $1) are adopted so a restart cannot forget a real bag.
3. Buys and sells call Jupiter `GET /swap/v2/build`, compile a versioned transaction with `PRIORITY_FEE_LAMPORTS` (capped by `MAX_PRIORITY_FEE_LAMPORTS`), sign it locally, and send it with `sendTransaction` to `RPC_URL`. Confirmation is polled, with a rebuild retry. If `/build` fails, the fallback is `GET /swap/v2/order` with the wallet as taker and JupiterZ excluded, still submitted to `RPC_URL`.
4. The recorded size, price, and fee come from the confirmed transaction's balance deltas, or from the wallet's before/after balances if the parsed transaction is missing. They do not come from the quote.

Use a small hot wallet. The public RPC rate-limits the safety checks; set `RPC_URL` to Helius or another paid endpoint before live, and set `JUPITER_API_KEY` so quotes are not stuck at the keyless 0.5 requests/second cap.

## Railway

The service is still a worker:

```
worker: python main.py
```

1. Create a volume and mount it at `/data`.
2. Set `DB_PATH=/data/paper_desk.db`. If `DB_PATH` is unset and `/data` is writable, that path is chosen automatically. Without a volume, every deploy starts a new SQLite file and the book is wiped.
3. Leave `LIVE_TRADING` unset or `false` for the paper run.
4. Set `RPC_URL`. Optional: `JUPITER_API_KEY`, Telegram (`TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`), or `DISCORD_WEBHOOK_URL`. Alerts are off when those are empty.
5. The kill switch file defaults to the database directory, so on Railway it is `/data/KILL_SWITCH`. Creating that file flattens (`KILL_SWITCH_MODE=flatten`) or stops new entries (`halt`). `KILL_SWITCH=true` does the same without a file.
6. Deploy. Logs look like `event=entry ... slippage_bps=... fee_usd=... source=jupiter` and `event=status` every five minutes.

## Go-live checklist

1. Run paper with this build for long enough to see stops, a partial take-profit, and a dead close in the journal. Do not treat the previous Railway log as evidence the strategy makes money.
2. Read a few `source=jupiter` fills and compare them with the quote. `source=model` means Jupiter was down and the constant-product fallback was used.
3. Confirm stops are no longer hours late, and that a single wild DexScreener print does not book a four-digit take-profit (`event=spike_suppressed`).
4. Create a new hot wallet. Fund it with only what you can lose, plus `MIN_SOL_RESERVE` for fees.
5. Set tight limits first: `MAX_SOL_PER_TRADE`, `MAX_OPEN_POSITIONS`, `MAX_TOTAL_EXPOSURE_SOL`, `DAILY_LOSS_LIMIT_SOL`.
6. Set `RPC_URL`, `WALLET_PRIVATE_KEY`, and only then `LIVE_TRADING=true`.
7. Watch the first signature in the logs and on an explorer. The filled token amount should match the wallet, not the quote.
8. Know how to stop it: create `/data/KILL_SWITCH` or set `KILL_SWITCH=true`. Flatten sells. Halt blocks new entries and leaves stops running. A normal Railway redeploy sends `SIGTERM` and does not flatten.

## Environment

Defaults are the code defaults. `LIVE_TRADING` turns on only for `true`, `1`, `yes`, or `on`.

| Variable | Default | Role |
| --- | --- | --- |
| `LIVE_TRADING` | `false` | Allow signing and sending |
| `DB_PATH` | `paper_desk.db`, or `/data/paper_desk.db` if `/data` is writable | SQLite file. `DB_FILE` is accepted as an alias |
| `KILL_SWITCH` | `false` | Halt or flatten immediately |
| `KILL_SWITCH_FILE` | `<db dir>/KILL_SWITCH` | File switch. Set empty to disable the file |
| `KILL_SWITCH_MODE` | `flatten` | `flatten` sells the book; `halt` blocks entries only |
| `LOG_LEVEL` | `INFO` | |
| `STARTING_BALANCE_USD` | `100` | Paper cash on a new database |
| `RISK_PER_TRADE_PCT` | `2` | Equity risked per trade |
| `STOP_PCT` | `25` | Initial stop |
| `TRAIL_PCT` | `40` | Trail distance from the high-water mark |
| `TP_PCT` | `100` | Partial take-profit trigger (2x) |
| `TP_SELL_PCT` | `50` | Fraction sold at the take-profit |
| `MAX_HOLD_HOURS` | `24` | Force an exit |
| `MAX_OPEN_POSITIONS` | `3` | |
| `MAX_TICKET_USD` | `15` | |
| `MIN_TICKET_USD` | `3` | |
| `MAX_SOL_PER_TRADE` | `0.1` | Hard cap. The tighter of this and the USD ticket wins |
| `MAX_TOTAL_EXPOSURE_USD` | `40` | |
| `MAX_TOTAL_EXPOSURE_SOL` | `0.3` | |
| `DAILY_LOSS_LIMIT_USD` | `15` | Realized. Blocks new entries until the next UTC day |
| `DAILY_LOSS_LIMIT_SOL` | `0.1` | Same, in SOL |
| `MAX_CONSECUTIVE_LOSSES` | `3` | Blocks new entries. A win, or the next UTC day, clears it |
| `MIN_SOL_RESERVE` | `0.03` | SOL that live sizing will not spend |
| `MIN_LIQUIDITY_USD` | `20000` | |
| `MAX_TOP10_PCT` | `30` | Top holders after the likely LP vault is removed |
| `MAX_H1_CHANGE_PCT` | `100` | |
| `LATE_H1_CHANGE_PCT` | `80` | Skeptic "already ran" threshold |
| `LOW_LIQ_SKEPTIC_USD` | `30000` | |
| `LOW_LIQ_MOVE_PCT` | `40` | |
| `MIN_POOL_AGE_MIN` | `15` | |
| `MAX_POOL_AGE_HOURS` | `36` | |
| `MIN_SCORE` | `75` | |
| `MAX_DEV_HOLD_PCT` | `5` | Largest non-LP holder |
| `MAX_SELL_IMPACT_PCT` | `8` | Jupiter sell-quote impact |
| `HONEYPOT_TEST_USD` | `5` | Minimum notional of the sell quote |
| `MIN_TXNS_1H` | `15` | |
| `MIN_ACTIVITY_LIQUIDITY_USD` | `100000` | Low-activity rule applies below this liquidity |
| `LP_HOLDER_SHARE_PCT` | `15` | Largest account at least this big is treated as the pool |
| `SLIPPAGE_BPS` | `150` | Jupiter slippage tolerance |
| `LP_FEE_BPS` | `25` | Fallback model LP fee |
| `PRIORITY_FEE_LAMPORTS` | `100000` | Live priority fee and paper fee model |
| `MAX_PRIORITY_FEE_LAMPORTS` | `1000000` | Cap |
| `NETWORK_FEE_LAMPORTS` | `5000` | Base fee in the paper model |
| `SPIKE_GUARD_PCT` | `150` | Confirm quotes before booking a gain this large |
| `SPIKE_DIVERGENCE_PCT` | `25` | Max disagreement between the two quotes |
| `SCAN_INTERVAL_SECONDS` | `90` | |
| `POSITION_POLL_SECONDS` | `20` | |
| `STATUS_INTERVAL_SECONDS` | `300` | |
| `MAX_EVALS_PER_SCAN` | `6` | Unevaluated names are not marked seen |
| `SEEN_TTL_HOURS` | `12` | How long a hard reject stays skipped |
| `DEAD_FETCH_FAILURES` | `4` | |
| `DEAD_LIQUIDITY_USD` | `500` | |
| `QUOTE_MAX_AGE_SECONDS` | `15` | |
| `PRICE_CACHE_SECONDS` | `8` | Dex cache for scans. Position marks bypass it |
| `HTTP_TIMEOUT_SECONDS` | `20` | |
| `HTTP_MAX_RETRIES` | `3` | |
| `HTTP_BACKOFF_BASE_SECONDS` | `1` | |
| `HTTP_BACKOFF_MAX_SECONDS` | `20` | Per-host cap. Not a process-wide 45s sleep |
| `GECKO_MIN_INTERVAL_SECONDS` | `3` | |
| `DEX_MIN_INTERVAL_SECONDS` | `0.5` | |
| `JUPITER_MIN_INTERVAL_SECONDS` | `2.1` | Keeps keyless Jupiter under 0.5 rps |
| `RPC_MIN_INTERVAL_SECONDS` | `0.05` | |
| `RUGCHECK_MIN_INTERVAL_SECONDS` | `1` | |
| `RPC_URL` | public mainnet-beta | Used for gates and for live sends |
| `JUPITER_API_BASE` | `https://api.jup.ag/swap/v2` | |
| `JUPITER_API_KEY` | empty | Sent as `x-api-key` when set |
| `GECKOTERMINAL_BASE` | GeckoTerminal v2 | |
| `DEXSCREENER_BASE` | DexScreener | |
| `RUGCHECK_BASE` | `https://api.rugcheck.xyz/v1` | |
| `RUGCHECK_ENABLED` | `true` | Fail closed while enabled, including when the API errors |
| `RUGCHECK_MAX_SCORE_NORMALISED` | `40` | Reject when the normalised score is above this. A danger-level risk also rejects |
| `SOL_MINT` / `USDC_MINT` | wrapped SOL / USDC | |
| `SOL_PRICE_USD_FALLBACK` | `0` | `0` means "do not invent a price"; entries wait |
| `TELEGRAM_BOT_TOKEN` | empty | |
| `TELEGRAM_CHAT_ID` | empty | |
| `DISCORD_WEBHOOK_URL` | empty | |
| `WALLET_PRIVATE_KEY` | empty | Required only for live. Never log it |
| `LIVE_MAX_RETRIES` | `3` | Rebuild and resend |
| `CONFIRM_TIMEOUT_SECONDS` | `45` | |
| `SHUTDOWN_GRACE_SECONDS` | `75` | |
| `CU_LIMIT_FALLBACK` | `400000` | Used when simulation fails |
| `CU_BUFFER` | `1.2` | Applied to simulated compute units |
| `MAX_CU` | `1400000` | |
| `SKIP_PREFLIGHT` | `false` | |
| `NEW_POOL_LIMIT` | `20` | |
| `TRENDING_LIMIT` | `10` | |
