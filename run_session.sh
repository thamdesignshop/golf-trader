#!/usr/bin/env bash
# Run a market-specific Golf Trader scan session and (optionally) send Telegram.
# Works on Linux (GitHub Actions / Antigravity Remote), macOS, and Windows Git Bash.
#
# Usage:
#   ./run_session.sh crypto-morning   # 07:05 BKK: Gold & Crypto (closed daily UTC candle)
#   ./run_session.sh th-morning       # 11:30 BKK: Thai stocks (intraday 1H + live daily + TH scan)
#   ./run_session.sh th-afternoon     # 15:30 BKK: Thai stocks (intraday 1H + live daily + TH scan)
#   ./run_session.sh crypto-evening   # 20:00 BKK: Gold & Crypto (intraday 4H + live daily)
#   ./run_session.sh us-premarket     # 20:10 BKK: US stocks (daily + US scan)
#   ./run_session.sh all              # All markets (full daily run)
#
# Env vars:
#   TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID   (loaded automatically from .env if present locally)
#   NO_TELEGRAM=1                          (skip sending Telegram)
#   DASHBOARD_URL=https://...              (optional public dashboard link in Telegram)
set -euo pipefail

SESSION="${1:-all}"
D="$(cd "$(dirname "$0")" && pwd)"

# Load .env (project dir or parent dir) without overwriting already-exported env vars
for env_file in "$D/.env" "$D/../.env"; do
  if [[ -f "$env_file" ]]; then
    while IFS= read -r line || [[ -n "$line" ]]; do
      line="${line%$'\r'}"
      [[ -z "$line" || "$line" == \#* || "$line" != *=* ]] && continue
      key="${line%%=*}"
      val="${line#*=}"
      key="${key#"${key%%[![:space:]]*}"}"
      key="${key%"${key##*[![:space:]]}"}"
      val="${val#"${val%%[![:space:]]*}"}"
      val="${val%"${val##*[![:space:]]}"}"
      if [[ ( "$val" == \"*\" && "$val" == *\" ) || ( "$val" == \'*\' && "$val" == *\' ) ]]; then
        val="${val:1:${#val}-2}"
      fi
      if [[ -z "${!key:-}" ]]; then
        export "$key=$val"
      fi
    done < "$env_file"
    break
  fi
done

# Pick local virtualenv Python (Windows or Unix), falling back to system Python
if [[ -x "$D/.venv/Scripts/python.exe" ]]; then
  PY="$D/.venv/Scripts/python.exe"
elif [[ -x "$D/.venv/bin/python" ]]; then
  PY="$D/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PY="python3"
else
  PY="python"
fi

DW="$D"
if [[ "$PY" == *.exe ]] && command -v cygpath >/dev/null 2>&1; then
  DW="$(cygpath -w "$D")"
fi

export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8

# Work around libcurl (curl_cffi) on Windows failing to open certifi CAfile inside non-ASCII paths
if [[ "$PY" == *.exe ]]; then
  CA_DST="$("$PY" -c "import certifi, os, shutil, tempfile; dst = os.path.join(tempfile.gettempdir(), 'golf-trader-cacert.pem'); shutil.copyfile(certifi.where(), dst); print(dst)" 2>/dev/null | tr -d '\r' || true)"
  if [[ -n "$CA_DST" ]]; then
    export CURL_CA_BUNDLE="$CA_DST"
    export SSL_CERT_FILE="$CA_DST"
    export REQUESTS_CA_BUNDLE="$CA_DST"
  fi
fi

MARKETS=""
SCAN_MARKETS=""
INCLUDE_FORMING=""
INTRADAY_TF=""
MERGE_FLAG="--merge"
TITLE="📈 Golf Trader · รายงานประจำวัน"

case "$SESSION" in
  crypto-morning)
    MARKETS="CRYPTO,COMMODITY"
    TITLE="🪙 Golf Trader · รอบ 07:05 (ทองคำ & คริปโต · ปิดแท่งวัน)"
    ;;
  th-morning)
    MARKETS="TH"
    SCAN_MARKETS="TH"
    INCLUDE_FORMING="--include-forming"
    INTRADAY_TF="1h"
    TITLE="🇹🇭 Golf Trader · รอบ 11:30 (หุ้นไทย · ระหว่างวัน 1H)"
    ;;
  th-afternoon)
    MARKETS="TH"
    SCAN_MARKETS="TH"
    INCLUDE_FORMING="--include-forming"
    INTRADAY_TF="1h"
    TITLE="🇹🇭 Golf Trader · รอบ 15:30 (หุ้นไทย · ก่อนปิดตลาด 1H)"
    ;;
  crypto-evening)
    MARKETS="CRYPTO,COMMODITY"
    INCLUDE_FORMING="--include-forming"
    INTRADAY_TF="4h"
    TITLE="🪙 Golf Trader · รอบ 20:00 (ทองคำ & คริปโต · ระหว่างวัน 4H)"
    ;;
  us-premarket)
    MARKETS="US"
    SCAN_MARKETS="US"
    TITLE="🇺🇸 Golf Trader · รอบ 20:10 (หุ้นอเมริกา)"
    ;;
  all)
    MARKETS=""
    SCAN_MARKETS="TH,US"
    MERGE_FLAG=""
    TITLE="📈 Golf Trader · รายงานประจำวัน (ทุกตลาด)"
    ;;
  *)
    echo "Unknown session: $SESSION" >&2
    echo "Valid sessions: crypto-morning | th-morning | th-afternoon | crypto-evening | us-premarket | all" >&2
    exit 2
    ;;
esac

cd "${TMPDIR:-/tmp}"

EMA_ARGS=(--watchlist "$DW/watchlist.json" --out "$DW/dashboard/results.json" --report "$DW/report.md")
STRAT_ARGS=(--watchlist "$DW/watchlist.json" --out "$DW/dashboard/strategies.json" --report "$DW/strategy_report.md" --config "$DW/strategies_config.json")
[[ -n "$MARKETS" ]] && EMA_ARGS+=(--markets "$MARKETS") && STRAT_ARGS+=(--markets "$MARKETS")
[[ -n "$INCLUDE_FORMING" ]] && EMA_ARGS+=("$INCLUDE_FORMING") && STRAT_ARGS+=("$INCLUDE_FORMING")
[[ -n "$INTRADAY_TF" ]] && EMA_ARGS+=(--intraday-tf "$INTRADAY_TF")
[[ -n "$MERGE_FLAG" ]] && EMA_ARGS+=("$MERGE_FLAG") && STRAT_ARGS+=("$MERGE_FLAG")

"$PY" "$DW/ema_check.py" "${EMA_ARGS[@]}"
"$PY" "$DW/strategies.py" "${STRAT_ARGS[@]}"

: > "$D/scan_report.md"
if [[ -n "$SCAN_MARKETS" ]]; then
  SCAN_ARGS=(--out "$DW/dashboard/scan.json" --report "$DW/scan_report.md" --markets "$SCAN_MARKETS")
  [[ -n "$INCLUDE_FORMING" ]] && SCAN_ARGS+=("$INCLUDE_FORMING")
  [[ -n "$MERGE_FLAG" ]] && SCAN_ARGS+=("$MERGE_FLAG")
  "$PY" "$DW/scan_market.py" "${SCAN_ARGS[@]}"
fi

{
  cat "$D/report.md"
  printf '\n\n'
  cat "$D/strategy_report.md"
  if [[ -s "$D/scan_report.md" ]]; then
    printf '\n\n'
    cat "$D/scan_report.md"
  fi
} > "$D/daily_report.md"

if [[ -z "${NO_TELEGRAM:-}" && -n "${TELEGRAM_BOT_TOKEN:-}" && -n "${TELEGRAM_CHAT_ID:-}" ]]; then
  TG_ARGS=(--report "$DW/daily_report.md" --title "$TITLE")
  if [[ -n "${DASHBOARD_URL:-}" ]]; then
    TG_ARGS+=(--dashboard "$DASHBOARD_URL")
  fi
  "$PY" "$DW/notify_telegram.py" "${TG_ARGS[@]}"
else
  echo "Telegram skipped (NO_TELEGRAM set or TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID missing)"
fi
