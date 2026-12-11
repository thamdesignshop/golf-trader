#!/usr/bin/env python3
"""Trading strategies on daily bars for every watchlist asset, with a simple long-only backtest.

Strategies (daily OHLC from Yahoo, 2 years):
  ema_cross     EMA12 crosses above EMA26 -> buy; crosses below -> exit
  ema_pullback  EMA20 > EMA50 and rising, low touches EMA20 and close back above it (green bar) -> buy;
                close below EMA50 -> exit
  rsi_reversal  RSI14 crosses back above 30 -> buy; RSI14 > 70 or 20 bars held -> exit
  bb_pullback   close above SMA200, low touches the Bollinger mid-band (20, 2) and closes above -> buy;
                close >= upper band or below SMA200 -> exit
  breakout20    close above the prior 20-day high -> buy; close below the prior 10-day low -> exit

Backtest: signal on bar i close -> fill at bar i+1 open. One position at a time, no costs.
Stats per strategy x asset: trades, win rate, avg trade %, total compounded %, max drawdown %,
buy & hold % over the same window.

Usage:
  python strategies.py --watchlist watchlist.json --out dashboard/strategies.json --report strategy_report.md
  [--config strategies_config.json]  # {"enabled": {"ema_cross": true, ...}} limits the Telegram report
"""
import argparse
import datetime as dt
import json
import os

import numpy as np
import pandas as pd
import yfinance as yf

STRATS = {
    "ema_cross": ("EMA 12/26 Cross", "EMA12 ตัดขึ้น EMA26 = ซื้อ · ตัดลง = ขาย"),
    "ema_pullback": ("EMA Trend Pullback", "ขาขึ้น EMA20 > EMA50 ราคาย่อแตะ EMA20 แล้วปิดกลับเหนือ = ซื้อ · ปิดใต้ EMA50 = ขาย"),
    "rsi_reversal": ("RSI Oversold Reversal", "RSI14 ฟื้นกลับขึ้นเหนือ 30 = ซื้อ · RSI > 70 หรือถือครบ 20 แท่ง = ขาย"),
    "bb_pullback": ("Bollinger Pullback", "อยู่เหนือ SMA200 ย่อแตะเส้นกลาง BB แล้วปิดเหนือ = ซื้อ · แตะขอบบน BB หรือหลุด SMA200 = ขาย"),
    "breakout20": ("20-Day Breakout", "ปิดทะลุจุดสูงสุด 20 วัน = ซื้อ · ปิดหลุดจุดต่ำสุด 10 วัน = ขาย"),
}


def rsi(c, n=14):
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def signals(df):
    """Return {strategy: (entry bool Series, exit bool Series, max_hold or None)}."""
    c, h, l, o = df.Close, df.High, df.Low, df.Open
    e12, e26 = c.ewm(span=12, adjust=False).mean(), c.ewm(span=26, adjust=False).mean()
    e20, e50 = c.ewm(span=20, adjust=False).mean(), c.ewm(span=50, adjust=False).mean()
    r = rsi(c)
    mid = c.rolling(20).mean()
    sd = c.rolling(20).std(ddof=0)
    upper = mid + 2 * sd
    s200 = c.rolling(200).mean()
    hh20 = h.rolling(20).max().shift(1)
    ll10 = l.rolling(10).min().shift(1)
    above = e12 > e26
    return {
        "ema_cross": (above & ~above.shift(1, fill_value=False), ~above & above.shift(1, fill_value=False), None),
        "ema_pullback": ((e20 > e50) & (e50 > e50.shift(3)) & (l <= e20) & (c > e20) & (c > o), c < e50, None),
        "rsi_reversal": ((r > 30) & (r.shift(1) <= 30), r > 70, 20),
        "bb_pullback": ((c > s200) & (l <= mid) & (c > mid), (c >= upper) | (c < s200), None),
        "breakout20": (c > hh20, c < ll10, None),
    }


def backtest(df, entry, exit_, max_hold):
    o = df.Open.values
    n = len(df)
    trades, pos, held = [], None, 0
    for i in range(n - 1):
        if pos is None:
            if entry.iloc[i]:
                pos, held = o[i + 1], 0
        else:
            held += 1
            if exit_.iloc[i] or (max_hold and held >= max_hold):
                trades.append(o[i + 1] / pos - 1)
                pos = None
    open_ret = None
    if pos is not None:
        open_ret = df.Close.values[-1] / pos - 1
    eq = np.cumprod([1 + t for t in trades]) if trades else np.array([1.0])
    peak = np.maximum.accumulate(np.concatenate([[1.0], eq]))
    dd = float(((np.concatenate([[1.0], eq]) - peak) / peak).min() * 100)
    return {
        "trades": len(trades),
        "win_rate": round(sum(t > 0 for t in trades) / len(trades) * 100, 1) if trades else None,
        "avg_pct": round(float(np.mean(trades)) * 100, 2) if trades else None,
        "total_pct": round((float(eq[-1]) - 1) * 100, 1),
        "max_dd_pct": round(dd, 1),
        "in_position": pos is not None,
        "open_pct": round(open_ret * 100, 2) if open_ret is not None else None,
    }


def run(watchlist, include_forming=False):
    syms = [w["symbol"].strip().upper() for w in watchlist]
    meta = {w["symbol"].strip().upper(): w for w in watchlist}
    data = yf.download(syms, period="2y", interval="1d", auto_adjust=True, progress=False,
                       group_by="ticker", threads=True)
    today = dt.datetime.now(dt.timezone.utc).date()
    out, errors = {}, []
    for s in syms:
        try:
            df = (data[s] if len(syms) > 1 else data)[["Open", "High", "Low", "Close"]].dropna()
            df.index = pd.to_datetime(df.index).tz_localize(None)
            mk = meta[s].get("market") or ""
            if not include_forming and mk in ("CRYPTO", "COMMODITY") and len(df) and df.index[-1].date() >= today:
                df = df.iloc[:-1]
            if len(df) < 120:
                errors.append(s)
                continue
            bh = round((df.Close.iloc[-1] / df.Open.iloc[0] - 1) * 100, 1)
            res = {"date": df.index[-1].strftime("%Y-%m-%d"), "buy_hold_pct": bh, "bars": len(df), "strategies": {}}
            for sid, (en, ex, mh) in signals(df).items():
                en, ex = en.fillna(False), ex.fillna(False)
                st = backtest(df, en, ex, mh)
                if bool(en.iloc[-1]) and not st["in_position"]:
                    st["signal"] = "buy"
                elif bool(ex.iloc[-1]) and st["in_position"]:
                    st["signal"] = "exit"
                else:
                    st["signal"] = None
                res["strategies"][sid] = st
            out[s] = res
        except Exception:
            errors.append(s)
    return {
        "run_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "strategies": [{"id": k, "name": v[0], "desc": v[1]} for k, v in STRATS.items()],
        "items": out,
        "errors": errors,
    }


def report(res, enabled):
    L = []
    for sid, (name, _) in STRATS.items():
        if enabled and not enabled.get(sid, True):
            continue
        buys = [s for s, it in res["items"].items() if it["strategies"][sid]["signal"] == "buy"]
        exits = [s for s, it in res["items"].items() if it["strategies"][sid]["signal"] == "exit"]
        if buys or exits:
            line = f"- {name}:"
            if buys:
                line += " ซื้อ " + ", ".join(buys)
            if exits:
                line += (" ·" if buys else "") + " ขาย " + ", ".join(exits)
            L.append(line)
    head = "**สัญญาณกลยุทธ์วันนี้ (Watchlist)**"
    return head + "\n" + ("\n".join(L) if L else "- ไม่มีสัญญาณซื้อหรือขายใหม่")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--watchlist", required=True)
    ap.add_argument("--markets", help="comma-separated market filter, e.g. TH or CRYPTO,COMMODITY")
    ap.add_argument("--include-forming", action="store_true")
    ap.add_argument("--merge", action="store_true")
    ap.add_argument("--out", required=True)
    ap.add_argument("--report")
    ap.add_argument("--config")
    a = ap.parse_args()
    with open(a.watchlist, encoding="utf-8") as f:
        wl = json.load(f)
    if a.markets:
        allow = {m.strip().upper() for m in a.markets.split(",") if m.strip()}
        wl = [w for w in wl if (w.get("market") or "").upper() in allow]
    enabled = {}
    if a.config and os.path.exists(a.config):
        with open(a.config, encoding="utf-8") as f:
            enabled = json.load(f).get("enabled", {})
    res = run(wl, include_forming=a.include_forming)
    res["enabled"] = enabled
    out_res = res
    if a.merge and os.path.exists(a.out):
        try:
            with open(a.out, encoding="utf-8") as f:
                prev = json.load(f)
            merged = dict(prev.get("items", {}))
            merged.update(res["items"])
            out_res = {**res, "items": merged}
        except Exception:
            out_res = res
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(out_res, f, ensure_ascii=False)
    txt = report(res, enabled)
    if a.report:
        with open(a.report, "w", encoding="utf-8") as f:
            f.write(txt)
    print(txt)


if __name__ == "__main__":
    main()
