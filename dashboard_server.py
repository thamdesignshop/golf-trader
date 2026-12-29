#!/usr/bin/env python3
"""Local HTTP server for Golf Trader dashboard with live read-only multi-timeframe OHLCV API.

Serves static files identically to `python -m http.server 8000` (open http://localhost:8000/dashboard/)
and exposes:
  GET /api/health
  GET /api/ohlcv?symbol=PTT.BK&tf=15m|1h|4h|1d|1wk|1mo

Read-only Yahoo Finance market data only — never connects to any broker or sends orders.
"""
import argparse
import datetime as dt
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

# Ensure libcurl/curl_cffi on Windows can read certifi CA bundle even inside non-ASCII paths
try:
    import certifi

    ca_dst = os.path.join(tempfile.gettempdir(), "golf-trader-cacert.pem")
    if not os.path.exists(ca_dst) or os.path.getsize(ca_dst) != os.path.getsize(certifi.where()):
        shutil.copyfile(certifi.where(), ca_dst)
    os.environ.setdefault("CURL_CA_BUNDLE", ca_dst)
    os.environ.setdefault("SSL_CERT_FILE", ca_dst)
    os.environ.setdefault("REQUESTS_CA_BUNDLE", ca_dst)
except Exception:
    pass

_PD = None
_YF = None
_IMPORT_LOCK = threading.Lock()


def _get_data_libs():
    global _PD, _YF
    if _PD is not None and _YF is not None:
        return _PD, _YF
    with _IMPORT_LOCK:
        if _PD is None or _YF is None:
            import pandas as pd_mod
            import yfinance as yf_mod

            _PD = pd_mod
            _YF = yf_mod
    return _PD, _YF


HERE = os.path.dirname(os.path.abspath(__file__))
SYM_RE = re.compile(r"^[A-Z0-9^][A-Z0-9.\-=^]{0,19}$")
BKK_TZ = dt.timezone(dt.timedelta(hours=7))

TF_CFG = {
    "15m": {"period": "60d",  "interval": "15m", "max_bars": 360, "ttl": 60,  "intraday": True},
    "1h":  {"period": "730d", "interval": "60m", "max_bars": 400, "ttl": 120, "intraday": True},
    "4h":  {"period": "730d", "interval": "60m", "max_bars": 400, "ttl": 180, "intraday": True, "resample": "4h"},
    "1d":  {"period": "2y",   "interval": "1d",  "max_bars": 520, "ttl": 300, "intraday": False},
    "1wk": {"period": "5y",   "interval": "1wk", "max_bars": 320, "ttl": 600, "intraday": False},
    "1mo": {"period": "10y",  "interval": "1mo", "max_bars": 180, "ttl": 600, "intraday": False},
}

_CACHE = {}
_LOCK = threading.Lock()


def fetch_ohlcv(symbol: str, tf: str):
    cfg = TF_CFG[tf]
    now = time.time()
    cache_key = (symbol, tf)
    with _LOCK:
        hit = _CACHE.get(cache_key)
        if hit and now - hit[0] < cfg["ttl"]:
            return hit[1]

    pd, yf = _get_data_libs()
    df = yf.download(
        symbol,
        period=cfg["period"],
        interval=cfg["interval"],
        auto_adjust=True,
        progress=False,
        threads=False,
    )
    if df is None or df.empty:
        raise ValueError(f"ไม่พบข้อมูล {symbol} ({tf})")

    if isinstance(df.columns, pd.MultiIndex):
        if symbol in df.columns.get_level_values(0):
            df = df.droplevel(0, axis=1)
        elif symbol in df.columns.get_level_values(-1):
            df = df.droplevel(-1, axis=1)

    needed = [c for c in ("Open", "High", "Low", "Close", "Volume") if c in df.columns]
    df = df[needed].dropna(subset=["Open", "High", "Low", "Close"])
    if df.empty:
        raise ValueError(f"ข้อมูลราคา {symbol} ({tf}) ว่างเปล่า")

    idx = pd.to_datetime(df.index)
    if cfg["intraday"]:
        if idx.tz is None:
            idx = idx.tz_localize("UTC")
        idx = idx.tz_convert(BKK_TZ)
        df.index = idx
        if cfg.get("resample"):
            agg = {"Open": "first", "High": "max", "Low": "min", "Close": "last"}
            if "Volume" in df.columns:
                agg["Volume"] = "sum"
            df = df.resample(cfg["resample"]).agg(agg).dropna(subset=["Open", "High", "Low", "Close"])
    else:
        if idx.tz is not None:
            idx = idx.tz_localize(None)
        df.index = idx

    df = df.tail(cfg["max_bars"])
    bars = []
    has_vol = "Volume" in df.columns
    for ts, r in df.iterrows():
        t_str = ts.strftime("%Y-%m-%d %H:%M") if cfg["intraday"] else ts.strftime("%Y-%m-%d")
        vol = int(round(float(r["Volume"]))) if has_vol and not pd.isna(r["Volume"]) else 0
        bars.append([
            t_str,
            round(float(r["Open"]), 6),
            round(float(r["High"]), 6),
            round(float(r["Low"]), 6),
            round(float(r["Close"]), 6),
            vol,
        ])

    payload = {
        "symbol": symbol,
        "tf": tf,
        "intraday": cfg["intraday"],
        "fetched_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "bars": bars,
    }
    with _LOCK:
        _CACHE[cache_key] = (now, payload)
    return payload


PORTFOLIO_PATH = os.path.join(HERE, "portfolio.json")
WATCHLIST_PATH = os.path.join(HERE, "watchlist.json")
STRAT_CFG_PATH = os.path.join(HERE, "strategies_config.json")
RESULTS_PATH = os.path.join(HERE, "dashboard", "results.json")
_QUOTE_CACHE = {}
_PORT_LOCK = threading.Lock()


def hydrate_symbol(sym: str, name: str = "", market: str = ""):
    sym = str(sym or "").strip().upper()
    if not SYM_RE.match(sym):
        raise ValueError("invalid symbol")
    _get_data_libs()
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import ema_check

    mk = str(market or "").strip().upper()
    if mk not in ("TH", "US", "CRYPTO", "COMMODITY"):
        mk = ema_check.guess_market(sym)
    closes = ema_check.fetch_closes([sym])
    if sym not in closes:
        raise ValueError(f"ไม่พบข้อมูลราคาของ {sym} บน Yahoo Finance")
    item = ema_check.analyze(sym, closes[sym], mk, name or sym, ema_check.OHLC.get(sym))
    with _PORT_LOCK:
        prev = {"run_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "items": [], "errors": []}
        if os.path.exists(RESULTS_PATH):
            try:
                with open(RESULTS_PATH, encoding="utf-8") as f:
                    prev = json.load(f)
            except Exception:
                pass
        by_sym = {it["symbol"]: it for it in prev.get("items", []) if isinstance(it, dict) and "symbol" in it}
        order = [it["symbol"] for it in prev.get("items", []) if isinstance(it, dict) and "symbol" in it]
        by_sym[sym] = item
        if sym not in order:
            order.append(sym)
        prev["items"] = [by_sym[s] for s in order if s in by_sym]
        prev["run_at"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        tmp = RESULTS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(prev, f, ensure_ascii=False)
        os.replace(tmp, RESULTS_PATH)
    return {"ok": True, "item": item, "run_at": prev["run_at"]}


def save_watchlist(items):
    if not isinstance(items, list):
        raise ValueError("watchlist must be a JSON array")
    clean = []
    seen = set()
    for w in items:
        if not isinstance(w, dict):
            continue
        sym = str(w.get("symbol") or "").strip().upper()
        if not SYM_RE.match(sym) or sym in seen:
            continue
        seen.add(sym)
        mk = str(w.get("market") or "").strip().upper()
        if mk not in ("TH", "US", "CRYPTO", "COMMODITY"):
            mk = "TH" if sym.endswith(".BK") else "CRYPTO" if sym.endswith(("-USD", "-USDT", "-THB", "-EUR")) else "COMMODITY" if sym.endswith("=F") else "US"
        clean.append({
            "symbol": sym,
            "name": str(w.get("name") or sym).strip()[:60],
            "market": mk,
        })
    with _PORT_LOCK:
        tmp = WATCHLIST_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(clean, f, ensure_ascii=False, indent=2)
        os.replace(tmp, WATCHLIST_PATH)
    return clean


def save_strat_config(data):
    if not isinstance(data, dict) or not isinstance(data.get("enabled"), dict):
        raise ValueError("expected {enabled: {...}}")
    clean = {
        "enabled": {str(k): bool(v) for k, v in data["enabled"].items()},
        "updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    with _PORT_LOCK:
        tmp = STRAT_CFG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(clean, f, ensure_ascii=False, indent=2)
        os.replace(tmp, STRAT_CFG_PATH)
    return clean


def default_portfolio():
    return {
        "display_ccy": "THB",
        "cash_thb": 0.0,
        "cash_usd": 0.0,
        "usd_thb_fallback": 34.0,
        "positions": [],
        "trades": [],
        "updated_at": None,
    }


def load_portfolio():
    with _PORT_LOCK:
        if not os.path.exists(PORTFOLIO_PATH):
            return default_portfolio()
        with open(PORTFOLIO_PATH, encoding="utf-8") as f:
            data = json.load(f)
        base = default_portfolio()
        if isinstance(data, dict):
            base.update(data)
        return base


def save_portfolio(data: dict):
    if not isinstance(data, dict):
        raise ValueError("portfolio must be a JSON object")
    clean = default_portfolio()
    clean["display_ccy"] = "USD" if data.get("display_ccy") == "USD" else "THB"
    clean["cash_thb"] = max(0.0, float(data.get("cash_thb") or 0.0))
    clean["cash_usd"] = max(0.0, float(data.get("cash_usd") or 0.0))
    clean["usd_thb_fallback"] = max(1.0, float(data.get("usd_thb_fallback") or 34.0))
    positions = []
    for p in data.get("positions") or []:
        if not isinstance(p, dict):
            continue
        sym = str(p.get("symbol") or "").strip().upper()
        if not SYM_RE.match(sym):
            continue
        qty = float(p.get("qty") or 0)
        avg_cost = float(p.get("avg_cost") or 0)
        if qty <= 0 or avg_cost < 0:
            continue
        ccy = str(p.get("currency") or ("THB" if sym.endswith(".BK") else "USD")).upper()
        if ccy not in ("THB", "USD"):
            ccy = "THB" if sym.endswith(".BK") else "USD"
        positions.append({
            "id": str(p.get("id") or sym)[:40],
            "symbol": sym,
            "name": str(p.get("name") or sym).strip()[:60],
            "market": str(p.get("market") or "").strip().upper()[:16],
            "currency": ccy,
            "qty": round(qty, 8),
            "avg_cost": round(avg_cost, 6),
            "note": str(p.get("note") or "").strip()[:120],
            "added_at": str(p.get("added_at") or "")[:32],
        })
    trades = []
    for t in (data.get("trades") or [])[:500]:
        if not isinstance(t, dict):
            continue
        sym = str(t.get("symbol") or "").strip().upper()
        if not sym:
            continue
        trades.append({
            "id": str(t.get("id") or "")[:40],
            "date": str(t.get("date") or "")[:32],
            "action": str(t.get("action") or "BUY").upper()[:12],
            "symbol": sym,
            "name": str(t.get("name") or sym)[:60],
            "currency": "THB" if str(t.get("currency") or "").upper() == "THB" else "USD",
            "qty": round(float(t.get("qty") or 0), 8),
            "price": round(float(t.get("price") or 0), 6),
            "realized_pl": None if t.get("realized_pl") is None else round(float(t.get("realized_pl")), 4),
            "note": str(t.get("note") or "").strip()[:120],
        })
    clean["positions"] = positions
    clean["trades"] = trades
    clean["updated_at"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with _PORT_LOCK:
        tmp = PORTFOLIO_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(clean, f, ensure_ascii=False, indent=2)
        os.replace(tmp, PORTFOLIO_PATH)
    return clean


def fetch_quotes(symbols):
    clean_syms = []
    for s in symbols:
        s = s.strip().upper()
        if SYM_RE.match(s) and s not in clean_syms:
            clean_syms.append(s)
    if not clean_syms:
        return {"quotes": {}, "fetched_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}

    now = time.time()
    out = {}
    need = []
    with _LOCK:
        for s in clean_syms:
            hit = _QUOTE_CACHE.get(s)
            if hit and now - hit[0] < 60:
                out[s] = hit[1]
            else:
                need.append(s)

    if need:
        pd, yf = _get_data_libs()
        df = yf.download(
            need,
            period="7d",
            interval="1d",
            auto_adjust=True,
            progress=False,
            group_by="ticker",
            threads=True,
        )
        for s in need:
            try:
                sub = df[s] if len(need) > 1 else df
                if isinstance(sub.columns, pd.MultiIndex):
                    if s in sub.columns.get_level_values(0):
                        sub = sub.droplevel(0, axis=1)
                    elif s in sub.columns.get_level_values(-1):
                        sub = sub.droplevel(-1, axis=1)
                closes = sub["Close"].dropna()
                if not len(closes):
                    continue
                price = float(closes.iloc[-1])
                prev = float(closes.iloc[-2]) if len(closes) >= 2 else price
                chg = round((price / prev - 1.0) * 100.0, 2) if prev else 0.0
                q = {
                    "price": round(price, 6),
                    "prev_close": round(prev, 6),
                    "change_pct": chg,
                    "date": pd.to_datetime(closes.index[-1]).strftime("%Y-%m-%d"),
                }
                out[s] = q
                with _LOCK:
                    _QUOTE_CACHE[s] = (now, q)
            except Exception:
                pass
    return {
        "quotes": out,
        "fetched_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


_SEARCH_CACHE = {}


def search_yahoo(query: str):
    q = (query or "").strip()
    if len(q) < 1 or len(q) > 40:
        return {"results": []}
    key = q.lower()
    now = time.time()
    with _LOCK:
        hit = _SEARCH_CACHE.get(key)
        if hit and now - hit[0] < 300:
            return hit[1]
    url = (
        "https://query1.finance.yahoo.com/v1/finance/search?"
        + urllib.parse.urlencode({"q": q, "quotesCount": 10, "newsCount": 0, "listsCount": 0})
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        raw = json.load(r)
    out = []
    seen = set()
    for it in raw.get("quotes") or []:
        sym = str(it.get("symbol") or "").strip().upper()
        if not sym or sym in seen or not SYM_RE.match(sym):
            continue
        qtype = str(it.get("quoteType") or "").upper()
        if qtype in ("OPTION", "MUTUALFUND"):
            continue
        seen.add(sym)
        name = str(it.get("shortname") or it.get("longname") or sym).strip()
        exch = str(it.get("exchDisp") or it.get("exchange") or "").strip()
        if sym.endswith(".BK"):
            mk = "TH"
        elif qtype == "CRYPTOCURRENCY" or sym.endswith(("-USD", "-USDT", "-THB", "-EUR")):
            mk = "CRYPTO"
        elif qtype == "FUTURE" or sym.endswith("=F"):
            mk = "COMMODITY"
        else:
            mk = "US"
        out.append({"symbol": sym, "name": name[:60], "exchange": exch[:24], "type": qtype, "market": mk})
    payload = {"results": out[:10]}
    with _LOCK:
        _SEARCH_CACHE[key] = (now, payload)
    return payload


PUBLIC_ONLY = os.environ.get("PUBLIC_ONLY", "").strip().lower() in ("1", "true", "yes")


class DashboardHandler(SimpleHTTPRequestHandler):
    def send_json(self, code: int, obj):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path in ("/", ""):
            self.send_response(302)
            self.send_header("Location", "/dashboard/")
            self.end_headers()
            return
        if parsed.path in ("/api/health", "/healthz"):
            self.send_json(200, {"ok": True, "timeframes": list(TF_CFG.keys()), "public_only": PUBLIC_ONLY, "search": True})
            return
        if parsed.path == "/api/search":
            qs = urllib.parse.parse_qs(parsed.query)
            q = (qs.get("q") or [""])[0]
            try:
                self.send_json(200, search_yahoo(q))
            except Exception as e:
                self.send_json(502, {"error": str(e), "results": []})
            return
        if parsed.path == "/api/ohlcv":
            qs = urllib.parse.parse_qs(parsed.query)
            sym = (qs.get("symbol") or [""])[0].strip().upper()
            tf = (qs.get("tf") or ["1d"])[0].strip().lower()
            if not SYM_RE.match(sym):
                self.send_json(400, {"error": "invalid symbol"})
                return
            if tf not in TF_CFG:
                self.send_json(400, {"error": f"unsupported timeframe: {tf}"})
                return
            try:
                data = fetch_ohlcv(sym, tf)
                self.send_json(200, data)
            except Exception as e:
                self.send_json(502, {"error": str(e)})
            return
        if parsed.path == "/api/portfolio":
            if PUBLIC_ONLY:
                self.send_json(404, {"error": "portfolio is disabled in public mode"})
                return
            try:
                self.send_json(200, load_portfolio())
            except Exception as e:
                self.send_json(500, {"error": str(e)})
            return
        if parsed.path == "/api/quotes":
            qs = urllib.parse.parse_qs(parsed.query)
            raw = (qs.get("symbols") or [""])[0]
            syms = [x for x in raw.split(",") if x.strip()][:60]
            try:
                self.send_json(200, fetch_quotes(syms))
            except Exception as e:
                self.send_json(502, {"error": str(e)})
            return
        super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path in ("/api/portfolio", "/api/watchlist", "/api/watchlist/hydrate", "/api/strategies-config"):
            if PUBLIC_ONLY:
                self.send_json(404, {"error": "write APIs are disabled in public mode"})
                return
            try:
                length = int(self.headers.get("Content-Length") or "0")
                if length <= 0 or length > 2_000_000:
                    self.send_json(400, {"error": "invalid payload size"})
                    return
                body = self.rfile.read(length)
                data = json.loads(body.decode("utf-8"))
                if parsed.path == "/api/portfolio":
                    saved = save_portfolio(data)
                elif parsed.path == "/api/watchlist":
                    saved = save_watchlist(data)
                elif parsed.path == "/api/watchlist/hydrate":
                    saved = hydrate_symbol(data.get("symbol"), data.get("name", ""), data.get("market", ""))
                else:
                    saved = save_strat_config(data)
                self.send_json(200, saved)
            except Exception as e:
                self.send_json(400, {"error": str(e)})
            return
        self.send_json(404, {"error": "not found"})

    def log_message(self, fmt, *args):
        sys.stderr.write(f"[server] {self.address_string()} - {fmt % args}\n")


def main():
    global PUBLIC_ONLY
    default_port = int(os.environ.get("PORT", "8000"))
    default_host = "0.0.0.0" if os.environ.get("PORT") else "127.0.0.1"
    p = argparse.ArgumentParser()
    p.add_argument("--host", default=default_host)
    p.add_argument("--port", type=int, default=default_port)
    p.add_argument("--public-only", action="store_true", help="disable /api/portfolio for cloud deployment")
    a = p.parse_args()
    if a.public_only:
        PUBLIC_ONLY = True
    handler = partial(DashboardHandler, directory=HERE)
    srv = ThreadingHTTPServer((a.host, a.port), handler)
    mode = "PUBLIC (no portfolio)" if PUBLIC_ONLY else "LOCAL (full)"
    print(f"Golf Trader server [{mode}] listening on http://{a.host}:{a.port}/dashboard/", flush=True)
    threading.Thread(target=_get_data_libs, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
