#!/usr/bin/env python3
"""EMA 12/26 crossover checker for Thai stocks (.BK), US stocks and crypto.

Data: yfinance (Yahoo Finance, free, no API key). Crypto uses Yahoo pairs such as BTC-USD.
EMA: pandas ewm(span=N, adjust=False) on daily closes.

Usage:
  python ema_check.py --watchlist watchlist.json --out results.json
  python ema_check.py AAPL PTT.BK BTC-USD          # quick check, prints a table

watchlist.json: [{"symbol": "PTT.BK", "name": "PTT", "market": "TH"}, ...]
market is one of TH, US, CRYPTO, COMMODITY (futures like GC=F) (guessed from the symbol when missing).

Output JSON: {"run_at": ISO-UTC, "items": [ ... one per symbol ... ], "errors": [...]}
Each item: symbol, name, market, date (last completed bar), close, change_pct,
ema12, ema26, gap_pct, state (bull|bear), cross_today (up|down|null),
last_cross {type, date, bars_ago}, trend (Thai text), history (last 90 bars of
date/close/ema12/ema26 for the dashboard chart).
"""
import argparse
import datetime as dt
import json
import os
import sys

import pandas as pd
import yfinance as yf

HISTORY_BARS = 500


def guess_market(sym: str) -> str:
    s = sym.upper()
    if s.endswith(".BK"):
        return "TH"
    if s.endswith(("-USD", "-USDT", "-THB", "-EUR")):
        return "CRYPTO"
    if s.endswith("=F"):
        return "COMMODITY"
    return "US"


OHLC = {}  # symbol -> DataFrame of Open/High/Low aligned with the closes (for candlestick charts)


def fetch_closes(symbols):
    """Return {symbol: pd.Series of daily closes} using one batched download."""
    data = yf.download(symbols, period="2y", interval="1d", auto_adjust=True,
                       progress=False, group_by="ticker", threads=True)
    out = {}
    for s in symbols:
        try:
            df = data[s] if len(symbols) > 1 else data
            if isinstance(df.columns, pd.MultiIndex):
                df = df.droplevel(0, axis=1) if s in df.columns.get_level_values(0) else df
            c = df["Close"].dropna()
            if len(c):
                out[s] = c
                cols = [k for k in ("Open", "High", "Low", "Volume") if k in df.columns]
                OHLC[s] = df[cols].reindex(c.index)
        except Exception:
            pass
    return out


def analyze(sym, closes, market, name=None, ohlc=None, include_forming=False):
    closes = closes.copy()
    closes.index = pd.to_datetime(closes.index).tz_localize(None)
    # Crypto and futures trade nearly 24h: drop today's still-forming UTC candle unless include_forming=True.
    if not include_forming and market in ("CRYPTO", "COMMODITY") and closes.index[-1].date() >= dt.datetime.now(dt.timezone.utc).date():
        closes = closes.iloc[:-1]
    if len(closes) < 40:
        raise ValueError(f"not enough history ({len(closes)} bars)")
    e12 = closes.ewm(span=12, adjust=False).mean()
    e26 = closes.ewm(span=26, adjust=False).mean()
    diff = e12 - e26
    sign = (diff > 0).astype(int)
    crosses = sign.diff().fillna(0)  # +1 = golden (up), -1 = death (down)

    cross_today = None
    if crosses.iloc[-1] > 0:
        cross_today = "up"
    elif crosses.iloc[-1] < 0:
        cross_today = "down"

    last_cross = None
    idx = crosses[crosses != 0].index
    if len(idx):
        d = idx[-1]
        last_cross = {
            "type": "up" if crosses[d] > 0 else "down",
            "date": d.strftime("%Y-%m-%d"),
            "bars_ago": int(len(closes) - 1 - closes.index.get_loc(d)),
        }

    close = float(closes.iloc[-1])
    prev = float(closes.iloc[-2])
    ema12, ema26 = float(e12.iloc[-1]), float(e26.iloc[-1])
    gap_pct = (ema12 - ema26) / ema26 * 100
    slope = float(diff.iloc[-1] - diff.iloc[-4])  # is the gap widening over 3 bars?

    if ema12 > ema26:
        trend = "ขาขึ้น" if close >= ema12 else "ขาขึ้น แต่ราคาย่อตัวต่ำกว่า EMA12"
        if slope < 0:
            trend += " (แรงส่งเริ่มอ่อน)"
    else:
        trend = "ขาลง" if close <= ema12 else "ขาลง แต่ราคาเด้งขึ้นเหนือ EMA12"
        if slope > 0:
            trend += " (แรงขายเริ่มอ่อน)"

    hist = pd.DataFrame({"c": closes, "a": e12, "b": e26})
    if ohlc is not None:
        o = ohlc.copy()
        o.index = pd.to_datetime(o.index).tz_localize(None)
        hist = hist.join(o, how="left")
    hist = hist.tail(HISTORY_BARS)

    def bar(d, r):
        row = [d.strftime("%Y-%m-%d"), round(float(r.c), 6), round(float(r.a), 6), round(float(r.b), 6)]
        if ohlc is not None and all(k in r and not pd.isna(r[k]) for k in ("Open", "High", "Low")):
            row += [round(float(r.Open), 6), round(float(r.High), 6), round(float(r.Low), 6)]
            if "Volume" in r and not pd.isna(r.Volume):
                row.append(int(round(float(r.Volume))))
        return row
    return {
        "symbol": sym,
        "name": name or sym,
        "market": market,
        "date": closes.index[-1].strftime("%Y-%m-%d"),
        "close": round(close, 6),
        "change_pct": round((close / prev - 1) * 100, 2),
        "ema12": round(ema12, 6),
        "ema26": round(ema26, 6),
        "gap_pct": round(gap_pct, 2),
        "state": "bull" if ema12 > ema26 else "bear",
        "cross_today": cross_today,
        "last_cross": last_cross,
        "trend": trend,
        # each bar: [date, close, ema12, ema26] + [open, high, low] when known
        "history": [bar(d, r) for d, r in hist.iterrows()],
    }


def run(watchlist, include_forming=False):
    syms = [w["symbol"].strip().upper() for w in watchlist]
    meta = {w["symbol"].strip().upper(): w for w in watchlist}
    closes = fetch_closes(syms)
    items, errors = [], []
    for s in syms:
        m = meta[s].get("market") or guess_market(s)
        if s not in closes:
            errors.append({"symbol": s, "error": "no data from Yahoo (check the symbol)"})
            continue
        try:
            items.append(analyze(s, closes[s], m, meta[s].get("name"), OHLC.get(s), include_forming=include_forming))
        except Exception as e:  # keep going for the other symbols
            errors.append({"symbol": s, "error": str(e)})
    return {"run_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "items": items, "errors": errors}


def intraday_report(watchlist, tf):
    """Compute live intraday EMA 12/26 (1h or 4h) and return a Thai markdown section."""
    tf = tf.lower()
    period = "120d" if tf == "4h" else "60d"
    syms = [w["symbol"].strip().upper() for w in watchlist]
    if not syms:
        return ""
    data = yf.download(syms, period=period, interval="60m", auto_adjust=True,
                       progress=False, group_by="ticker", threads=True)
    bkk = dt.timezone(dt.timedelta(hours=7))
    ups, dns, rows = [], [], []
    for w in watchlist:
        s = w["symbol"].strip().upper()
        try:
            df = data[s] if len(syms) > 1 else data
            if isinstance(df.columns, pd.MultiIndex):
                df = df.droplevel(0, axis=1) if s in df.columns.get_level_values(0) else df
            c = df["Close"].dropna()
            if len(c) < 35:
                continue
            idx = pd.to_datetime(c.index)
            if idx.tz is None:
                idx = idx.tz_localize("UTC")
            c.index = idx.tz_convert(bkk)
            if tf == "4h":
                c = c.resample("4h").last().dropna()
            if len(c) < 35:
                continue
            e12 = c.ewm(span=12, adjust=False).mean()
            e26 = c.ewm(span=26, adjust=False).mean()
            diff = e12 - e26
            sign = (diff > 0).astype(int)
            crosses = sign.diff().fillna(0)
            last_c = float(c.iloc[-1])
            gap = (float(e12.iloc[-1]) - float(e26.iloc[-1])) / float(e26.iloc[-1]) * 100
            ts = c.index[-1].strftime("%d/%m %H:%M")
            st = "ขาขึ้น" if float(e12.iloc[-1]) > float(e26.iloc[-1]) else "ขาลง"
            rec = {"symbol": s, "close": last_c, "gap": gap, "ts": ts, "st": st}
            if crosses.iloc[-1] > 0:
                ups.append(rec)
            elif crosses.iloc[-1] < 0:
                dns.append(rec)
            rows.append(rec)
        except Exception:
            pass
    lbl = tf.upper()
    L = [f"**เช็กระหว่างวัน EMA 12/26 (TF {lbl})**"]
    if ups or dns:
        for i in ups:
            L.append(f"- ▲ ตัดขึ้น {lbl} **{i['symbol']}** ราคา {i['close']:,.2f} ({i['ts']})")
        for i in dns:
            L.append(f"- ▼ ตัดลง {lbl} **{i['symbol']}** ราคา {i['close']:,.2f} ({i['ts']})")
    else:
        L.append(f"- รอบนี้ยังไม่มีตัวไหนตัดกันบน TF {lbl}")
    for i in rows:
        L.append(f"- {i['symbol']} {i['close']:,.2f} · {i['st']} (ห่าง {i['gap']:+.2f}% · {i['ts']})")
    return "\n".join(L)


MK = {"TH": "หุ้นไทย", "US": "หุ้นอเมริกา", "CRYPTO": "คริปโต", "COMMODITY": "สินค้าโภคภัณฑ์"}


def thai_report(res):
    """Short Thai markdown summary: crossovers on the latest bar first, then trend per market."""
    items = res["items"]
    ups = [i for i in items if i["cross_today"] == "up"]
    dns = [i for i in items if i["cross_today"] == "down"]
    L = []
    if ups or dns:
        L.append(f"**สัญญาณ EMA 12/26 วันนี้: ตัดขึ้น {len(ups)} ตัว · ตัดลง {len(dns)} ตัว**")
        for i in ups:
            L.append(f"- ▲ ตัดขึ้น **{i['symbol']}** ({i['name']}) ปิด {i['close']:,.2f} แท่ง {i['date']}")
        for i in dns:
            L.append(f"- ▼ ตัดลง **{i['symbol']}** ({i['name']}) ปิด {i['close']:,.2f} แท่ง {i['date']}")
    else:
        L.append("**วันนี้ไม่มีตัวไหน EMA 12/26 ตัดกัน**")
    for m in ("TH", "US", "CRYPTO", "COMMODITY"):
        g = [i for i in items if i["market"] == m]
        if not g:
            continue
        bull = sum(i["state"] == "bull" for i in g)
        L.append(f"\n{MK[m]}: ขาขึ้น {bull}/{len(g)} ตัว")
        for i in g:
            L.append(f"- {i['symbol']} {i['change_pct']:+.2f}% · {i['trend']}")
    if res["errors"]:
        L.append("\nดึงข้อมูลไม่ได้: " + ", ".join(e["symbol"] for e in res["errors"]))
    return "\n".join(L)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("symbols", nargs="*")
    p.add_argument("--watchlist")
    p.add_argument("--markets", help="comma-separated market filter, e.g. TH or CRYPTO,COMMODITY")
    p.add_argument("--include-forming", action="store_true", help="include today's still-forming bar for 24h markets")
    p.add_argument("--intraday-tf", choices=["1h", "4h"], help="also append intraday EMA 12/26 check to report")
    p.add_argument("--merge", action="store_true", help="merge updated symbols into existing --out JSON")
    p.add_argument("--out")
    p.add_argument("--report", help="write a Thai markdown summary to this file")
    a = p.parse_args()
    if a.watchlist:
        with open(a.watchlist, encoding="utf-8") as f:
            wl = json.load(f)
    else:
        wl = [{"symbol": s} for s in a.symbols]
    if a.markets:
        allow = {m.strip().upper() for m in a.markets.split(",") if m.strip()}
        wl = [w for w in wl if (w.get("market") or guess_market(w["symbol"])).upper() in allow]
    if not wl:
        p.error("give symbols or --watchlist (or check --markets filter)")
    res = run(wl, include_forming=a.include_forming)
    out_res = res
    if a.out and a.merge and os.path.exists(a.out):
        try:
            with open(a.out, encoding="utf-8") as f:
                prev = json.load(f)
            by_sym = {it["symbol"]: it for it in prev.get("items", []) if isinstance(it, dict) and "symbol" in it}
            for it in res["items"]:
                by_sym[it["symbol"]] = it
            order = [it["symbol"] for it in prev.get("items", []) if isinstance(it, dict) and "symbol" in it]
            for it in res["items"]:
                if it["symbol"] not in order:
                    order.append(it["symbol"])
            out_res = {
                "run_at": res["run_at"],
                "items": [by_sym[s] for s in order if s in by_sym],
                "errors": res["errors"],
            }
        except Exception:
            out_res = res
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(out_res, f, ensure_ascii=False)
    rep_txt = thai_report(res)
    if a.intraday_tf:
        intra = intraday_report(wl, a.intraday_tf)
        if intra:
            rep_txt = intra + "\n\n" + rep_txt
    if a.report:
        with open(a.report, "w", encoding="utf-8") as f:
            f.write(rep_txt)
    for it in res["items"]:
        flag = {"up": "▲ ตัดขึ้น", "down": "▼ ตัดลง"}.get(it["cross_today"], "")
        print(f'{it["symbol"]:<10} {it["date"]} close={it["close"]:<12} gap={it["gap_pct"]:>6}% {it["state"]:<4} {flag} | {it["trend"]}')
    for e in res["errors"]:
        print(f'{e["symbol"]:<10} ERROR {e["error"]}', file=sys.stderr)


if __name__ == "__main__":
    main()
