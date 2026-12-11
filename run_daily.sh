#!/usr/bin/env bash
# Compute everything for the daily run and (optionally) send Telegram.
# Run from any directory; outputs land next to this script.
#   ./run_daily.sh            # compute + Telegram if TELEGRAM_* env vars are set
#   NO_TELEGRAM=1 ./run_daily.sh
set -euo pipefail
D="$(cd "$(dirname "$0")" && pwd)"

# Load .env (from project dir or parent dir) without overwriting existing env vars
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

# On Windows Git Bash + native Python, convert POSIX path to Windows path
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

cd "${TMPDIR:-/tmp}"
"$PY" "$DW/ema_check.py" --watchlist "$DW/watchlist.json" --out "$DW/dashboard/results.json" --report "$DW/report.md"
"$PY" "$DW/strategies.py" --watchlist "$DW/watchlist.json" --out "$DW/dashboard/strategies.json" --report "$DW/strategy_report.md" --config "$DW/strategies_config.json"
"$PY" "$DW/scan_market.py" --out "$DW/dashboard/scan.json" --report "$DW/scan_report.md"
{ cat "$D/report.md"; printf '\n\n'; cat "$D/strategy_report.md"; printf '\n\n'; cat "$D/scan_report.md"; } > "$D/daily_report.md"
if [[ -z "${NO_TELEGRAM:-}" && -n "${TELEGRAM_BOT_TOKEN:-}" && -n "${TELEGRAM_CHAT_ID:-}" ]]; then
  "$PY" "$DW/notify_telegram.py" --report "$DW/daily_report.md" --dashboard https://claude.ai/artifact/EQbHcDwJmeJXnDjxu2E2iX
else
  echo "Telegram skipped (NO_TELEGRAM set or TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID missing)"
fi
