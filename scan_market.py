#!/usr/bin/env python3
"""Market scan: find fundamentally solid stocks (SET large/mid caps + US large caps) and
report their EMA 12/26 crossovers.

Universe: universe.json ({"TH": [...".BK"], "US": [...]}) — SET100-style list + US large caps.
Fundamentals: Yahoo "fundamentals-timeseries" endpoint (works without a crumb, also from cloud IPs).
  Cached in fundamentals.json and refreshed when older than --max-age-days (default 7).
Filters ("หุ้นพื้นฐานดี"), a stock passes when ALL available checks pass:
  1. Net income > 0 in each of the last 3 fiscal years
  2. ROE (trailing net income / latest equity) >= 12%
  3. P/E (price x shares / trailing net income) between 3 and 25 (TH) or 35 (US)
     (skipped when the statements are in another currency, e.g. ADRs)
  4. Debt / equity <= 2.0 (skipped when no debt data)
  5. Latest annual net income >= previous year (not shrinking)
EMA: same method as ema_check.py on daily closes.

Usage:
  python scan_market.py --out dashboard/scan.json --report scan_report.md
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import yfinance as yf

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from ema_check import analyze  # noqa: E402

TS_URL = ("https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{s}"
          "?type=annualNetIncome,trailingNetIncome,quarterlyStockholdersEquity,annualTotalDebt,"
          "annualOrdinarySharesNumber&period1={p1}&period2={p2}")
PE_MAX = {"TH": 25, "US": 35}
CCY = {"TH": "THB", "US": "USD"}


def fetch_fund(sym):
    p2 = int(time.time()) + 86400
    p1 = p2 - 5 * 365 * 86400
    req = urllib.request.Request(TS_URL.format(s=sym, p1=p1, p2=p2), headers={"User-Agent": "Mozilla/5.0"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                d = json.load(r)
            break
        except Exception as e:
            if attempt == 2:
                return {"error": str(e)[:120]}
            time.sleep(2 + attempt * 3)
    out = {}
    for res in d.get("timeseries", {}).get("result", []) or []:
        t = res["meta"]["type"][0]
        vals = [x for x in (res.get(t) or []) if x]
        out[t] = [(x["asOfDate"], x["reportedValue"]["raw"], x.get("currencyCode")) for x in vals]
    return out


def load_fundamentals(symbols, path, max_age_days):
    cache = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            cache = json.load(f)
    now = time.time()
    stale = [s for s in symbols if s not in cache or now - cache[s].get("_ts", 0) > max_age_days * 86400]
    if stale:
        print(f"fetching fundamentals for {len(stale)} symbols…", file=sys.stderr)

        def job(s):
            time.sleep(0.2)
            return s, fetch_fund(s)
        with ThreadPoolExecutor(max_workers=4) as ex:
            for s, fd in ex.map(job, stale):
                if "error" not in fd:
                    fd["_ts"] = now
                    cache[s] = fd
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cache, f)
    return cache


def last(series, n=1):
    return [v for _, v, _ in series[-n:]] if series else []


def evaluate(market, fd, price):
    ni_a = fd.get("annualNetIncome", [])
    ni_t = last(fd.get("trailingNetIncome", [])) or last(ni_a)
    eq = last(fd.get("quarterlyStockholdersEquity", []))
    debt = last(fd.get("annualTotalDebt", []))
    sh = last(fd.get("annualOrdinarySharesNumber", []))
    ccy = (ni_a[-1][2] if ni_a else None)
    m = {"roe": None, "pe": None, "de": None, "ni_growth": None, "ni_3y_positive": None, "currency": ccy}
    checks = {}
    if len(ni_a) >= 3:
        m["ni_3y_positive"] = all(v > 0 for v in last(ni_a, 3))
        checks["profit_3y"] = m["ni_3y_positive"]
    if len(ni_a) >= 2 and ni_a[-2][1] > 0:
        m["ni_growth"] = round((ni_a[-1][1] / ni_a[-2][1] - 1) * 100, 1)
        checks["growth"] = m["ni_growth"] >= 0
    if ni_t and eq and eq[0] > 0:
        m["roe"] = round(ni_t[0] / eq[0] * 100, 1)
        checks["roe"] = m["roe"] >= 12
    if ni_t and sh and price and ccy == CCY[market] and ni_t[0] > 0:
        m["pe"] = round(price * sh[0] / ni_t[0], 1)
        checks["pe"] = 3 <= m["pe"] <= PE_MAX[market]  # <3 is usually a data glitch
    elif ni_t and ni_t[0] <= 0:
        checks["pe"] = False
    if debt and eq and eq[0] > 0:
        m["de"] = round(debt[0] / eq[0], 2)
        checks["de"] = m["de"] <= 2.0
    # need the core checks present to call it a pass
    core = all(k in checks for k in ("profit_3y", "roe"))
    m["checks"] = checks
    m["pass"] = bool(core and all(checks.values()))
    m["score"] = sum(checks.values())
    return m


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", default=os.path.join(HERE, "universe.json"))
    ap.add_argument("--cache", default=os.path.join(HERE, "fundamentals.json"))
    ap.add_argument("--max-age-days", type=float, default=7)
    ap.add_argument("--markets", help="comma-separated market filter: TH,US")
    ap.add_argument("--include-forming", action="store_true")
    ap.add_argument("--merge", action="store_true")
    ap.add_argument("--out", required=True)
    ap.add_argument("--report")
    a = ap.parse_args()

    with open(a.universe, encoding="utf-8") as f:
        uni_full = json.load(f)
    if a.markets:
        allow = {m.strip().upper() for m in a.markets.split(",") if m.strip()}
        uni = {k: v for k, v in uni_full.items() if k.upper() in allow}
    else:
        uni = uni_full
    syms = [(s, m) for m, lst in uni.items() for s in lst]
    if not syms:
        if a.report:
            with open(a.report, "w", encoding="utf-8") as f:
                f.write("")
        return
    fund = load_fundamentals([s for s, _ in syms], a.cache, a.max_age_days)

    data = yf.download([s for s, _ in syms], period="1y", interval="1d", auto_adjust=True,
                       progress=False, group_by="ticker", threads=True)
    passed, failed_data = [], []
    for s, m in syms:
        try:
            c = data[s]["Close"].dropna()
            if len(c) < 40 or s not in fund:
                failed_data.append(s)
                continue
            it = analyze(s, c, m, s.replace(".BK", ""), include_forming=a.include_forming)
            ev = evaluate(m, fund[s], it["close"])
            if not ev["pass"]:
                continue
            it.pop("history", None)
            it.update({k: ev[k] for k in ("roe", "pe", "de", "ni_growth", "score")})
            passed.append(it)
        except Exception:
            failed_data.append(s)

    passed.sort(key=lambda x: (x["market"], -(x["roe"] or 0)))
    out_items = passed
    out_uni = {k: len(v) for k, v in uni_full.items()}
    if a.merge and os.path.exists(a.out):
        try:
            with open(a.out, encoding="utf-8") as f:
                prev = json.load(f)
            scanned_mkts = set(uni.keys())
            kept = [it for it in prev.get("items", []) if it.get("market") not in scanned_mkts]
            out_items = kept + passed
            out_items.sort(key=lambda x: (x["market"], -(x["roe"] or 0)))
        except Exception:
            out_items = passed
    res = {
        "run_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "universe": out_uni,
        "criteria": "กำไรบวก 3 ปีติด · ROE ≥ 12% · P/E 3–25 (ไทย) / 3–35 (US) · หนี้/ทุน ≤ 2 · กำไรปีล่าสุดไม่ลดลง",
        "items": out_items,
        "missing": failed_data,
    }
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False)

    ups = [i for i in passed if i["cross_today"] == "up"]
    dns = [i for i in passed if i["cross_today"] == "down"]
    near = [i for i in passed if not i["cross_today"] and i["state"] == "bear" and -1.0 <= i["gap_pct"] < 0
            and i["ema12"] > 0]
    mkt_lbl = "/".join(uni.keys())
    total_scanned = sum(len(v) for v in uni.values())
    L = [f"**สแกนหุ้นพื้นฐานดี ({mkt_lbl}): ผ่านเกณฑ์ {len(passed)} ตัว จาก {total_scanned} ตัว**"]
    if ups or dns:
        for i in ups:
            L.append(f"- ▲ ตัดขึ้น **{i['symbol']}** ปิด {i['close']:,.2f} · ROE {i['roe']}% · P/E {i['pe']}")
        for i in dns:
            L.append(f"- ▼ ตัดลง **{i['symbol']}** ปิด {i['close']:,.2f} · ROE {i['roe']}% · P/E {i['pe']}")
    else:
        L.append("- วันนี้ไม่มีหุ้นพื้นฐานดีตัวไหน EMA 12/26 ตัดกัน")
    if near:
        L.append("ใกล้ตัดขึ้น (EMA12 ต่ำกว่า EMA26 ไม่ถึง 1%): " + ", ".join(i["symbol"] for i in near[:12]))
    if a.report:
        with open(a.report, "w", encoding="utf-8") as f:
            f.write("\n".join(L))
    print("\n".join(L))
    if failed_data:
        print(f"no data: {len(failed_data)} symbols: {' '.join(failed_data[:30])}", file=sys.stderr)


if __name__ == "__main__":
    main()
