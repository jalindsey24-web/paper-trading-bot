#!/usr/bin/env python3
"""Active lower-timeframe sleeve research (Mel, Dec 7 2026: keep the daily swings, but add more active trades on lower
timeframes so fast moves like a 10% Bitcoin bounce aren't missed; use a Supertrend-style indicator for direction; the daily
chart is the bias, not the be-all and end-all).

Rules, tested on 1h and 4h bars (and daily for reference), each acted on from the next bar, after costs:
  st          follow the Supertrend direction, long or short, always in
  st_dbias    follow it only when the daily Supertrend agrees (daily chart as the bias), else flat
  st_sma50    follow it only when the last daily close is on the same side of the 50-day average, else flat
  st_long     long when the Supertrend is up, flat otherwise (no shorts)
Supertrend settings: (10, 3), (10, 2), (14, 2.5). Pass: t >= 2.5, Sharpe >= 0.5, both halves profitable. Writes active.json
with every result and today's Supertrend readings on 1h, 4h and daily. PAPER RESEARCH ONLY. Not financial advice.
"""
import json, os, datetime as dt
import mtf

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "active.json")
SETTINGS = [(10, 3.0), (10, 2.0), (14, 2.5)]
DAYS = int(os.environ.get("ACTIVE_DAYS", "1095"))


def coinbase_1h(sym, days=DAYS):
    import time
    end = dt.datetime.now(dt.timezone.utc).replace(minute=0, second=0, microsecond=0)
    t = end - dt.timedelta(days=days); out = {}
    while t < end:
        t2 = min(t + dt.timedelta(hours=300), end)
        url = f"https://api.exchange.coinbase.com/products/{sym}/candles?granularity=3600&start={t.isoformat()}&end={t2.isoformat()}"
        rows = None
        for k in range(4):
            try: rows = mtf.http_json(url); break
            except Exception: time.sleep(1 + 2 * k)
        for r in rows or []:
            ts = dt.datetime.fromtimestamp(r[0], dt.timezone.utc); out[ts] = (ts, float(r[3]), float(r[2]), float(r[1]), float(r[4]))
        t = t2; time.sleep(0.15)
    return [out[k] for k in sorted(out)][:-1]  # drop the unfinished hour


def st_series(bars, n=10, mult=3.0):
    """Supertrend direction (+1/-1) per bar; bars (ts, o, h, l, c)."""
    out = [0] * len(bars)
    if len(bars) < n + 2: return out
    trs = [bars[0][2] - bars[0][3]] + [max(bars[i][2] - bars[i][3], abs(bars[i][2] - bars[i - 1][4]), abs(bars[i][3] - bars[i - 1][4])) for i in range(1, len(bars))]
    a = sum(trs[:n]) / n; up = dn = None; d = 1
    for i in range(n, len(bars)):
        a = (a * (n - 1) + trs[i]) / n
        mid = (bars[i][2] + bars[i][3]) / 2; bu, bd = mid + mult * a, mid - mult * a; pc = bars[i - 1][4]
        up = bu if up is None or bu < up or pc > up else up
        dn = bd if dn is None or bd > dn or pc < dn else dn
        d = 1 if bars[i][4] > up else (-1 if bars[i][4] < dn else d); out[i] = d
    return out


def daily_maps(daily):
    """Per completed day: daily Supertrend direction and close vs 50-day average; applied from the next day on."""
    cl = [b[4] for b in daily]; s50 = mtf.sma(cl, 50); st = st_series(daily, 10, 3.0)
    nxt = lambda d: d + dt.timedelta(days=1)
    return ({nxt(b[0].date()): st[i] for i, b in enumerate(daily)},
            {nxt(b[0].date()): (1 if s50[i] and cl[i] > s50[i] else -1 if s50[i] else 0) for i, b in enumerate(daily)})


def rules(bars, dst, d50, n, mult):
    st = st_series(bars, n, mult); day = [b[0].date() for b in bars]
    return {"st": st,
            "st_dbias": [s if dst.get(d) == s else 0 for s, d in zip(st, day)],
            "st_sma50": [s if d50.get(d) == s else 0 for s, d in zip(st, day)],
            "st_long": [1 if s > 0 else 0 for s in st]}


def main():
    res = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "tests": [], "passed": [], "now": {}, "errors": []}
    for sym in mtf.CRYPTO:
        try: h1 = coinbase_1h(sym)
        except Exception as e: res["errors"].append(f"{sym}: {e}"); continue
        if len(h1) < 2000: res["errors"].append(f"{sym}: only {len(h1)} hourly bars"); continue
        h4, d1 = mtf.resample(h1 + [h1[-1]], 240), mtf.resample(h1 + [h1[-1]], 1440)
        dst, d50 = daily_maps(d1)
        res["now"][sym] = {tf: ("up" if st_series(b)[-1] > 0 else "down") for tf, b in (("1h", h1), ("4h", h4), ("1d", d1))}
        for tf, bars, py in (("1h", h1, 24 * 365), ("4h", h4, 6 * 365), ("1d", d1, 365)):
            for n, mult in SETTINGS:
                for name, p in rules(bars, dst, d50, n, mult).items():
                    r = {"asset": mtf.NAMES[sym], "symbol": sym, "timeframe": tf, "rule": name, "setting": f"{n},{mult}",
                         "from": str(bars[0][0])[:10], "to": str(bars[-1][0])[:10], **mtf.evaluate(bars, p, mtf.COST[sym], py, warm=60)}
                    res["tests"].append(r)
                    if r.get("passed"): res["passed"].append(r)
                    print(sym, tf, name, n, mult, r.get("total_return_pct"), r.get("sharpe"), r.get("t_stat"), r.get("passed"), flush=True)
    json.dump(res, open(OUT, "w"), indent=1)
    print("passed:", [(r["asset"], r["timeframe"], r["rule"], r["setting"]) for r in res["passed"]])


if __name__ == "__main__":
    main()
