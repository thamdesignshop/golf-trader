# Golf Trader (EMA 12/26 Watch) — design and runbook

Daily check of Thai stocks (SET), US stocks and crypto. Computes EMA 12 and EMA 26 on daily
closes, reports crossovers (EMA12 crossing above = "ตัดขึ้น", below = "ตัดลง") and a short
trend summary in Thai. Results show on a dashboard with an editable watchlist.

## Architecture (no user computer, no repo needed)

| Part | Where | What |
|---|---|---|
| Watchlist (source of truth) | Artifact db of the dashboard, collection `watchlist` | one doc per asset, id = symbol upper-cased with non-alnum -> `_` (PTT.BK -> `PTT_BK`). Fields: `symbol, name, market (TH/US/CRYPTO), added` |
| Calculator | `/mnt/project-files/ema-system/ema_check.py` | Python: yfinance + pandas. Writes results JSON and a Thai report |
| Results | files `results.json` and `scan.json` published inside the dashboard artifact | the page fetches `results.json`; republished each run with `publish_files` (bytes never pass through the model) |
| Dashboard | Artifact "Golf Trader" (pages #dash #watch #strat #scan #about), slug `6c9209fb-73bc-4957-a07d-ff30c02c7ae4`, https://claude.ai/artifact/EQbHcDwJmeJXnDjxu2E2iX | source `dashboard/index.html`. Capabilities: `db` (rules read view, write admin) + `user` |
| Scheduler | Claude scheduled task, daily 07:47 Asia/Bangkok | runs the steps below and posts the Thai report in the project thread |
| Telegram alert | `notify_telegram.py` (stdlib only) | sends `report.md` to the user's Telegram. Secrets from env vars `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` set in the cloud environment settings (never in files/chat) |
| Market scan | `scan_market.py`, `universe.json`, `fundamentals.json` (cache) | fundamentals filter + EMA scan -> `scan.json` in the artifact |
| Backup watchlist | `watchlist.json` | refreshed every run from the db |

Why 07:47 Bangkok: US close (04:00 BKK) and the crypto UTC daily candle (07:00 BKK) are final;
SET uses the previous trading day's close.

## Data and method

- Source: Yahoo Finance via `yfinance` (free, no key). Thai = `XXX.BK`, US = ticker, crypto = `BTC-USD` style.
- 1 year of daily bars, `auto_adjust=True`. Crypto drops today's still-forming UTC candle.
- `ema = close.ewm(span=N, adjust=False).mean()`; cross on the latest bar when sign(EMA12-EMA26) flips.
- Output per item: close, change_pct, ema12, ema26, gap_pct, state bull/bear, cross_today up/down/null,
  last_cross {type,date,bars_ago}, trend text, history (90 bars of [date, close, ema12, ema26, open, high, low]; the page draws line or candlestick).
- Cloud network: the environment allowlist must include `query1.finance.yahoo.com`,
  `query2.finance.yahoo.com`, `fc.yahoo.com`, `finance.yahoo.com`, `guce.yahoo.com`, and `api.telegram.org`.
  Package registries (PyPI) are allowed by default.

## Setup (fresh machine or new Claude session)

```bash
pip install -r /mnt/project-files/ema-system/requirements.txt
python3 /mnt/project-files/ema-system/ema_check.py AAPL PTT.BK BTC-USD   # smoke test
```

## Daily run (what the scheduled task does)

1. `pip install -q -r /mnt/project-files/ema-system/requirements.txt`
2. Read the watchlist: `db_list` slug `6c9209fb-73bc-4957-a07d-ff30c02c7ae4`, collection `watchlist`.
   Write it as a JSON array of `{symbol,name,market}` to `/mnt/project-files/ema-system/watchlist.json`.
   Read `db_get` path `config/strategies` and write `{"enabled": {...}}` to `strategies_config.json`
   (missing doc = all strategies on).
3. `bash /mnt/project-files/ema-system/run_daily.sh` — runs `ema_check.py` (watchlist -> `dashboard/results.json`,
   `report.md`), `strategies.py` (5 strategies + 2y backtest -> `dashboard/strategies.json`, `strategy_report.md`), `scan_market.py` (market scan -> `dashboard/scan.json`, `scan_report.md`), joins both into
   `daily_report.md` and sends it to Telegram when `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` are set.
4. Republish data: `get_artifact` for the live version, then `publish_files` with the slug above, that
   `base_version`, files `results.json`, `strategies.json` and `scan.json` from `dashboard/` (patch mode keeps index.html).
5. Post `daily_report.md` to the project thread in Thai. Crossovers lead.
6. If Yahoo or Telegram fails (403 / proxy denial), report the blocked host instead of inventing numbers.

## Strategies (strategies.py)

Daily OHLC, 2 years, long-only. Signal on bar close -> fill next bar open, no costs.
`ema_cross` (EMA12/26), `ema_pullback` (EMA20>50 dip to EMA20), `rsi_reversal` (RSI14 back above 30, exit >70 or 20 bars),
`bb_pullback` (above SMA200, touch BB mid), `breakout20` (20-day high, exit 10-day low).
Output per asset x strategy: trades, win_rate, avg_pct, total_pct, max_dd_pct, in_position, open_pct, signal (buy|exit|null).
"buy" is only reported when not already holding. The dashboard "กลยุทธ์" page toggles alerts per strategy,
saved in db doc `config/strategies` `{enabled:{id:bool}}`; this only filters the Telegram report.
To add a strategy: add an entry to `STRATS` and an (entry, exit, max_hold) tuple in `signals()`; the page renders it automatically.

## Market scan (scan_market.py)

- Universe `universe.json`: ~117 SET large/mid caps (SET100-style, `.BK`) + ~165 US large caps. Edit the file to
  widen or narrow it. Symbols Yahoo has no data for are listed under `missing` and skipped.
- Fundamentals come from Yahoo's `fundamentals-timeseries` endpoint (no crumb needed; `.info`/screener return
  401 from cloud IPs). Cached in `fundamentals.json`, refreshed when older than 7 days (~45 s full refresh).
- "หุ้นพื้นฐานดี" = net income > 0 for 3 fiscal years, ROE >= 12%, P/E 3-25 (TH) / 3-35 (US), debt/equity <= 2,
  latest annual net income not lower than the year before. P/E is skipped when statements are in another
  currency (ADRs such as TSM, ASML). Banks often fail D/E by design.
- Only passing stocks are kept; the report lists their EMA crosses today plus those within 1% below a golden cross.

## Commodities

Gold `GC=F`, silver `SI=F`, WTI oil `CL=F` (Yahoo front-month futures) are in the watchlist with market
`COMMODITY`. Like crypto, today's still-forming bar is dropped.

## Changing the dashboard

Edit `dashboard/index.html`, then `publish_files` it (and results.json if needed). Keep the db
paths and doc-id rule unchanged so the saved watchlist still loads.

## Telegram setup (one time, done by the user)

1. In Telegram open @BotFather, send `/newbot`, pick a name and a username ending in `bot`. Copy the token.
2. Open the new bot and press Start (send any message) so it may message you.
3. In claude.ai: Project settings > Cloud environment > gear on "Default" > Environment variables:
   `TELEGRAM_BOT_TOKEN=<token>`. Never paste the token in chat.
4. Claude runs `notify_telegram.py --find-chat-id` (needs the token) and the user adds
   `TELEGRAM_CHAT_ID=<id>` the same way. Then `notify_telegram.py --test`.
Variables reach a session when it starts or resumes.

## Running locally (e.g. in Antigravity)

```bash
unzip ema-system.zip && cd ema-system
python3 -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
export TELEGRAM_BOT_TOKEN=...  TELEGRAM_CHAT_ID=...     # optional; Windows PowerShell: $env:TELEGRAM_BOT_TOKEN="..."
bash run_daily.sh                                       # or NO_TELEGRAM=1 bash run_daily.sh
python3 -m http.server 8000                             # then open http://localhost:8000/dashboard/
```
Locally the page has no claude.ai database: it reads `../watchlist.json` (edit that file to add or remove assets)
and the JSON files that `run_daily.sh` writes into `dashboard/`. Strategy alert toggles come from `strategies_config.json`.
Schedule `run_daily.sh` with cron (macOS/Linux) or Task Scheduler (Windows, via Git Bash or WSL) at 07:47 Asia/Bangkok.
