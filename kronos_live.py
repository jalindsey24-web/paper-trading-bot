#!/usr/bin/env python3
"""Kronos forecaster for the paper 15-minute wallet "fifteen_kronos" (Mel, Dec 7: test Kronos, and if it isn't clearly
better, paper trade it like the other strategies; the promoter moves it to real money only if its paper record beats the
original). Runs in the background of the 15-minute bot's job: about once a minute, for BTC/ETH/SOL, samples SAMPLES future
1-minute paths with Kronos-small from the last LOOKBACK Coinbase candles and writes the share of paths that finish above
the window's target to /tmp/kronos_live.json. fifteen.py reads it when it is fresh. PAPER ONLY."""
import json, os, sys, time, datetime as dt, urllib.request
import fifteen as F
import kronos15 as K

OUT = "/tmp/kronos_live.json"


def candles(sym):
    req = urllib.request.Request(f"https://api.exchange.coinbase.com/products/{sym}/candles?granularity=60",
                                 headers={"Accept": "application/json", "User-Agent": "paper-trading-bot"})
    with urllib.request.urlopen(req, timeout=10) as r: rows = json.load(r)
    return [(dt.datetime.fromtimestamp(int(t), dt.timezone.utc), float(o), float(h), float(l), float(c), float(v))
            for t, l, h, o, c, v, *_ in sorted(rows)]


def main():
    pred = K.load_kronos()
    print("kronos forecaster ready", flush=True)
    while True:
        t0 = time.time(); now = dt.datetime.now(dt.timezone.utc)
        start, end = F.window_bounds(now); left = max(1, round((end - now).total_seconds() / 60))
        out = json.load(open(OUT)) if os.path.exists(OUT) else {}
        for sym, series in F.SERIES.items():
            try:
                bars = candles(sym)[-K.LOOKBACK:]
                ms = F.get(f"/markets?series_ticker={series}&status=open&limit=20").get("markets", [])
                ms = [m for m in ms if m.get("close_time") and abs((dt.datetime.fromisoformat(m["close_time"].replace("Z", "+00:00")) - end).total_seconds()) < 90]
                target = F.f((ms[0] if ms else {}).get("floor_strike")) or next((b[4] for b in reversed(bars) if b[0] < start), None)
                if not target or len(bars) < 100: continue
                bars5 = [(b[0], b[1], b[2], b[3], b[4], b[5]) for b in bars]
                p = K.kronos_probs(pred, [([(b[0], b[1], b[2], b[3], b[4], b[5]) for b in bars5], float(target))], left)[0]
                out[sym] = {"p_up": p, "at": now.isoformat(), "window_end": end.isoformat(), "target": float(target)}
            except Exception as e:
                print(sym, "kronos error", type(e).__name__, e, flush=True)
        json.dump(out, open(OUT + ".tmp", "w")); os.replace(OUT + ".tmp", OUT)
        time.sleep(max(5, 60 - (time.time() - t0)))


if __name__ == "__main__":
    main()
