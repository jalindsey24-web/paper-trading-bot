#!/usr/bin/env python3
"""VWAP research (Mel, Dec 7 2026: "Use 5, 20, and 200 EMAs, VWAP ... test them"). Daily data has no volume, so VWAP is tested
on Coinbase hourly candles (with volume), 3 years, BTC/ETH/SOL, 0.1% per side, acted on from the next bar.
Rules: long above / short below the UTC-day (session) VWAP; same with a rolling 24-hour VWAP; each alone, only with the daily
50-day trend, and long-only. Pass: t >= 2.5, Sharpe >= 0.5, both halves profitable, and at least 10% a year. Writes vwap.json."""
import json, os, time, datetime as dt
import mtf

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "vwap.json")


def coinbase_1h_v(sym, days=1095):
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
            ts = dt.datetime.fromtimestamp(r[0], dt.timezone.utc); out[ts] = (ts, float(r[3]), float(r[2]), float(r[1]), float(r[4]), float(r[5]))
        t = t2; time.sleep(0.12)
    return [out[k] for k in sorted(out)][:-1]


def main():
    res = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "tests": [], "passed": [], "errors": []}
    for sym in mtf.CRYPTO:
        try: b = coinbase_1h_v(sym)
        except Exception as e: res["errors"].append(f"{sym}: {e}"); continue
        if len(b) < 2000: res["errors"].append(f"{sym}: {len(b)} bars"); continue
        d1 = mtf.resample([x[:5] for x in b] + [b[-1][:5]], 1440); cl = [x[4] for x in d1]; s50 = mtf.sma(cl, 50)
        bias = {x[0].date() + dt.timedelta(days=1): (1 if s50[i] and cl[i] > s50[i] else -1 if s50[i] else 0) for i, x in enumerate(d1)}
        sess, roll, day, pv, vv = [], [], None, 0.0, 0.0
        for i, x in enumerate(b):
            tp = (x[2] + x[3] + x[4]) / 3
            if x[0].date() != day: day, pv, vv = x[0].date(), 0.0, 0.0
            pv += tp * x[5]; vv += x[5]; sess.append(pv / vv if vv else x[4])
            w = b[max(0, i - 23):i + 1]; v = sum(y[5] for y in w); roll.append(sum((y[2] + y[3] + y[4]) / 3 * y[5] for y in w) / v if v else x[4])
        bars = [x[:5] for x in b]
        for vname, vw in (("session VWAP", sess), ("24-hour VWAP", roll)):
            side = [1 if x[4] > vw[i] else -1 for i, x in enumerate(b)]
            rules = {"above/below": side, "with daily 50-day trend": [s if bias.get(b[i][0].date()) == s else 0 for i, s in enumerate(side)],
                     "long only above": [1 if s > 0 else 0 for s in side]}
            for rn, p in rules.items():
                r = {"asset": mtf.NAMES[sym], "rule": f"{vname}: {rn}", "timeframe": "1h", "from": str(b[0][0])[:10], "to": str(b[-1][0])[:10],
                     **mtf.evaluate(bars, p, mtf.COST[sym], 24 * 365, warm=48)}
                r["passed"] = bool(r.get("passed") and (r.get("ann_return_pct") or 0) >= 10)
                res["tests"].append(r)
                if r["passed"]: res["passed"].append(r)
                print(sym, r["rule"], r.get("ann_return_pct"), r.get("sharpe"), r.get("t_stat"), r.get("trades"), r["passed"], flush=True)
    json.dump(res, open(OUT, "w"), indent=1)


if __name__ == "__main__":
    main()
