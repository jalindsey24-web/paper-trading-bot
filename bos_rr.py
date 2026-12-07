#!/usr/bin/env python3
"""Break-of-structure day trades with a fixed risk:reward (Mel, Dec 7 2026: "a day trading type of strategy that trades breaks
of structure at a positive risk reward"). The Dec 6 tests (structure.py, mtf.py) held a position from one break to the next;
here each break is a separate trade with a stop at the last swing and a fixed target, so winners are worth 1.5-3x the losers.

Setup on 15m or 1h bars: swing highs/lows are bars with K lower highs (higher lows) on each side, known K bars later.
  Long: a close above the last swing high (bullish BOS). Enter at the next bar's open. Stop just below the last swing low.
  Short: mirror image. Target = entry + R x risk (R = 1.5, 2, 3). Time stop: close after 1 day (24h) if neither is hit.
  Bias (optional): trade only with the 4h Supertrend, or the daily close vs its 50-day average.
  Stop distance must be between 0.3 and 3 ATR (skips tiny stops that fees eat, and huge ones).
  If the stop and target fall in the same bar, the stop counts (conservative). Costs: crypto 0.1%/side, metals 0.04%/side.
Score per trade in R (risk units) after costs. Pass: >= 100 trades, mean R > 0 with t >= 2.5, both halves positive.
Data: Coinbase hourly and 15-minute candles for BTC/ETH/SOL; Yahoo hourly (2 years) for gold and silver.
Writes bos_rr.json. PAPER RESEARCH ONLY. Not financial advice.
"""
import json, os, math, time, datetime as dt
import mtf, active

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "bos_rr.json")
K = 3
RS = [1.5, 2.0, 3.0]
HOLD_H = 24
FILTERS = {"none": [], "4h Supertrend bias": ["b4"], "daily 50-day bias": ["bd"], "killzone": ["kz"],
           "liquidity sweep first (MSS)": ["sweep"], "premium/discount": ["pd"], "sweep + 4h bias": ["sweep", "b4"],
           "killzone + 4h bias": ["kz", "b4"], "sweep + killzone": ["sweep", "kz"], "4h + daily bias": ["b4", "bd"]}


def coinbase(sym, gran, days):
    end = dt.datetime.now(dt.timezone.utc).replace(second=0, microsecond=0)
    end -= dt.timedelta(minutes=end.minute % (gran // 60))
    t = end - dt.timedelta(days=days); out = {}
    while t < end:
        t2 = min(t + dt.timedelta(seconds=gran * 300), end)
        url = f"https://api.exchange.coinbase.com/products/{sym}/candles?granularity={gran}&start={t.isoformat()}&end={t2.isoformat()}"
        rows = None
        for k in range(4):
            try: rows = mtf.http_json(url); break
            except Exception: time.sleep(1 + 2 * k)
        for r in rows or []:
            ts = dt.datetime.fromtimestamp(r[0], dt.timezone.utc); out[ts] = (ts, float(r[3]), float(r[2]), float(r[1]), float(r[4]))
        t = t2; time.sleep(0.12)
    return [out[k] for k in sorted(out)][:-1]


def atr_series(b, n=14):
    out, a = [None] * len(b), None
    for i in range(1, len(b)):
        tr = max(b[i][2] - b[i][3], abs(b[i][2] - b[i - 1][4]), abs(b[i][3] - b[i - 1][4]))
        a = tr if a is None else (a * (n - 1) + tr) / n
        if i >= n: out[i] = a
    return out


def bias_maps(h1):
    """Per bar timestamp -> 4h Supertrend direction (last completed 4h bar) and daily close vs 50-day (last completed day)."""
    h4 = mtf.resample(h1 + [h1[-1]], 240); st4 = active.st_series(h4)
    d1 = mtf.resample(h1 + [h1[-1]], 1440); cl = [b[4] for b in d1]; s50 = mtf.sma(cl, 50)
    m4 = {b[0] + dt.timedelta(hours=4): st4[i] for i, b in enumerate(h4)}
    md = {b[0].date() + dt.timedelta(days=1): (1 if s50[i] and cl[i] > s50[i] else -1 if s50[i] else 0) for i, b in enumerate(d1)}
    k4 = sorted(m4)
    return m4, k4, md


def _exit(bars, start, side, e, stop, tgt, hold):
    end = min(len(bars) - 1, start + hold)
    for x in range(start, end + 1):
        h, l = bars[x][2], bars[x][3]
        if (side > 0 and l <= stop) or (side < 0 and h >= stop): return -1.0, x
        if (side > 0 and h >= tgt) or (side < 0 and l <= tgt): return (tgt - e) * side / ((e - stop) * side), x
    return (bars[end][4] - e) * side / ((e - stop) * side), end


def simulate(bars, cost, bias, bars_per_h):
    """Every bullish/bearish break of structure, traded several ways. Each trade carries ICT-style tags used as filters:
    b4/bd (bias agrees), kz (London 07-10 or New York 12-15 UTC killzone), sweep (a liquidity sweep of the opposite swing
    in the 12 bars before the break, i.e. a market structure shift), pd (long from discount / short from premium of the last
    100 bars' range). Entries: "market" (next bar open) or "fvg" (limit at the fair value gap the break left, if price comes
    back within 12 bars). Targets: fixed R, or "liq" = the nearest opposing liquidity (prior swing high for longs, swing low
    for shorts) if it is at least 1.5R away."""
    import bisect
    m4, k4, md = bias
    at = atr_series(bars); hold = HOLD_H * bars_per_h
    sh = sl = None; highs, lows = [], []  # confirmed swing levels (price, bar)
    last_sweep_dn = last_sweep_up = -999
    keys = [(en, r) for en in ("market", "fvg") for r in RS + ["liq"]]
    trades = {k: [] for k in keys}; busy = {k: -1 for k in keys}
    for i in range(K * 2 + 1, len(bars) - 1):
        j = i - K
        if all(bars[j][2] > bars[x][2] if x < j else bars[j][2] >= bars[x][2] for x in range(j - K, j + K + 1) if x != j):
            sh = bars[j][2]; highs.append((sh, j))
        if all(bars[j][3] < bars[x][3] if x < j else bars[j][3] <= bars[x][3] for x in range(j - K, j + K + 1) if x != j):
            sl = bars[j][3]; lows.append((sl, j))
        if sh is None or sl is None or not at[i]: continue
        if bars[i][3] < sl and bars[i][4] > sl: last_sweep_dn = i  # wick below the swing low, close back above: sell-side liquidity taken
        if bars[i][2] > sh and bars[i][4] < sh: last_sweep_up = i
        c, pc = bars[i][4], bars[i - 1][4]
        side = 1 if (c > sh and pc <= sh) else -1 if (c < sl and pc >= sl) else 0
        if not side: continue
        stop = sl if side > 0 else sh
        ts = bars[i][0]; p = bisect.bisect_right(k4, ts) - 1
        lo100 = min(b[3] for b in bars[max(0, i - 100):i + 1]); hi100 = max(b[2] for b in bars[max(0, i - 100):i + 1])
        mid = (lo100 + hi100) / 2
        tags = {"b4": (m4[k4[p]] if p >= 0 else 0) == side, "bd": md.get(ts.date(), 0) == side,
                "kz": ts.hour in (7, 8, 9, 12, 13, 14), "sweep": (i - (last_sweep_dn if side > 0 else last_sweep_up)) <= 12}
        # nearest opposing liquidity beyond the break: recent swing highs above (longs) / lows below (shorts)
        pool = [h for h, jj in highs[-40:] if h > c] if side > 0 else [l for l, jj in lows[-40:] if l < c]
        liq = (min(pool) if side > 0 else max(pool)) if pool else None
        # fair value gap left by the breakout leg (last 5 bars)
        fvg = None
        for x in range(i, i - 5, -1):
            if side > 0 and bars[x - 2][2] < bars[x][3]: fvg = bars[x][3]; break   # top of a bullish gap
            if side < 0 and bars[x - 2][3] > bars[x][2]: fvg = bars[x][2]; break
        for en in ("market", "fvg"):
            if en == "market": e, start = bars[i + 1][1], i + 1
            else:
                if fvg is None: continue
                e = start = None
                for x in range(i + 1, min(len(bars) - 1, i + 13)):
                    if (side > 0 and bars[x][3] <= fvg) or (side < 0 and bars[x][2] >= fvg): e, start = fvg, x; break
                    if (side > 0 and bars[x][3] <= stop) or (side < 0 and bars[x][2] >= stop): break
                if e is None: continue
            risk = (e - stop) * side
            if risk <= 0 or not (0.3 * at[i] <= risk <= 3 * at[i]): continue
            tg = {**tags, "pd": (e < mid) if side > 0 else (e > mid)}
            for r in RS + ["liq"]:
                k = (en, r)
                if start <= busy[k]: continue
                if r == "liq":
                    if liq is None or (liq - e) * side < 1.5 * risk: continue
                    tgt = liq
                else: tgt = e + side * r * risk
                res, x = _exit(bars, start, side, e, stop, tgt, hold)
                res -= 2 * cost * e / risk
                busy[k] = x
                trades[k].append({"t": ts, "R": res, **tg})
    return trades


def score(tr):
    n = len(tr)
    if n < 30: return {"trades": n, "passed": False, "note": "too few"}
    rs = [t["R"] for t in tr]; m = sum(rs) / n; sd = (sum((x - m) ** 2 for x in rs) / (n - 1)) ** 0.5 or 1e-9
    h = n // 2; h1, h2 = sum(rs[:h]) / h, sum(rs[h:]) / (n - h)
    days = max(1, (tr[-1]["t"] - tr[0]["t"]).days)
    eq = peak = 1.0; dd = 0.0
    for x in rs: eq *= 1 + 0.01 * x; peak = max(peak, eq); dd = min(dd, eq / peak - 1)
    out = {"trades": n, "trades_per_week": round(n / days * 7, 1), "win_rate": round(sum(1 for x in rs if x > 0) / n, 3),
           "avg_R": round(m, 3), "t_stat": round(m / sd * math.sqrt(n), 2), "half1_avg_R": round(h1, 3), "half2_avg_R": round(h2, 3),
           "return_at_1pct_risk": round((eq - 1) * 100, 1), "max_drawdown_pct": round(dd * 100, 1),
           "from": str(tr[0]["t"])[:10], "to": str(tr[-1]["t"])[:10]}
    out["passed"] = bool(n >= 100 and m > 0 and out["t_stat"] >= 2.5 and h1 > 0 and h2 > 0)
    return out


def main():
    res = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "tests": [], "passed": [], "errors": []}
    data = {}
    for sym in mtf.CRYPTO:
        try:
            h1 = coinbase(sym, 3600, 1095); m15 = coinbase(sym, 900, 365)
            data[sym] = (h1, {"1h": (h1, 1), "15m": (m15, 4)})
        except Exception as e: res["errors"].append(f"{sym}: {e}")
    for sym in ("GC=F", "SI=F"):
        try:
            h1 = mtf.yahoo(sym, "1h", "730d")
            h1 = [(ts.astimezone(dt.timezone.utc), o, h, l, c) for ts, o, h, l, c in h1]
            data[sym] = (h1, {"1h": (h1, 1)})
        except Exception as e: res["errors"].append(f"{sym}: {e}")
    for sym, (h1, tfs) in data.items():
        if len(h1) < 2000: res["errors"].append(f"{sym}: only {len(h1)} hourly bars"); continue
        bias = bias_maps(h1)
        for tf, (bars, bph) in tfs.items():
            if len(bars) < 2000: continue
            trades = simulate(bars, mtf.COST[sym], bias, bph)
            for (en, r), tr in trades.items():
                for filt in FILTERS:
                    keep = [t for t in tr if all(t[f] for f in FILTERS[filt])]
                    sc = {"asset": mtf.NAMES[sym], "symbol": sym, "timeframe": tf, "entry": en, "target": r, "filter": filt, **score(keep)}
                    res["tests"].append(sc)
                    if sc["passed"]: res["passed"].append(sc)
                print(sym, tf, en, r, max((x.get("t_stat") or -9) for x in res["tests"][-len(FILTERS):]), flush=True)
    json.dump(res, open(OUT, "w"), indent=1)
    print("passed:", [(x["asset"], x["timeframe"], x["entry"], x["target"], x["filter"]) for x in res["passed"]])


if __name__ == "__main__":
    main()
