#!/usr/bin/env python3
"""Kalshi 15-minute metals markets (Mel, Dec 7: "Is 15 min on metals any better?"). Same model and entry rules as the crypto
15-minute bot, on Kalshi's own settled gold/silver 15-minute markets and the bid/ask it quoted each minute, fees in.
Prices: Yahoo 1-minute futures (GC=F, SI=F, HG=F), last ~28 days in 7-day pieces. Futures trade at a premium to spot, so the
target is the futures price at the window start (the market asks: does the price finish above where it started), not
Kalshi's spot strike. PAPER research."""
import json, math, os, time, datetime as dt
import fifteen as F

DAYS = int(os.environ.get("STUDY_DAYS", "28"))
MARKETS = {"GC=F": ["KXGOLD15M"], "SI=F": ["KXSILVER15M", "KXSILV15M"], "HG=F": ["KXCOPPER15M"], "PL=F": ["KXPLATINUM15M"], "PA=F": ["KXPALLADIUM15M"], "CL=F": ["KXWTI15M"], "BZ=F": ["KXBRENT15M"]}


def stats(xs):
    n = len(xs); mu = sum(xs) / n if n else 0
    sd = (sum((x - mu) ** 2 for x in xs) / (n - 1)) ** 0.5 if n > 1 else 0
    return {"n": n, "avg": round(mu * 100, 2), "t": round(mu / sd * math.sqrt(n), 2) if sd else None, "total_c": round(sum(xs) * 100, 1)}


def yahoo_hist(sym, days):
    import yfinance as yf
    end = dt.datetime.now(dt.timezone.utc); out = {}
    s = end - dt.timedelta(days=days)
    while s < end:
        e = min(s + dt.timedelta(days=7), end)
        try:
            h = yf.Ticker(sym).history(start=s, end=e, interval="1m")
            for ts, c in zip(h.index, h["Close"]):
                if c == c: out[ts.to_pydatetime().astimezone(dt.timezone.utc).replace(second=0, microsecond=0)] = float(c)
        except Exception as ex: print(sym, "yahoo", type(ex).__name__, ex)
        s = e
    return sorted(out.items())


def run():
    now = dt.datetime.now(dt.timezone.utc)
    out = {"generated": now.strftime("%Y-%m-%d %H:%M UTC"), "days": DAYS, "by_market": {}}
    allr = {}
    for sym, names in MARKETS.items():
        series, markets = None, []
        for nm in names:
            cursor = ""
            while True:
                try: r = F.get(f"/markets?series_ticker={nm}&status=settled&limit=1000" + (f"&cursor={cursor}" if cursor else ""))
                except Exception as e: print(nm, e); break
                markets += r.get("markets", []); cursor = r.get("cursor") or ""
                oldest = min((m.get("close_time") or "9") for m in r.get("markets", [])) if r.get("markets") else ""
                if not cursor or oldest < (now - dt.timedelta(days=DAYS)).isoformat(): break
            if markets: series = nm; break
        if not series: out["by_market"][sym] = {"note": f"no settled markets found under {names}"}; continue
        bars = yahoo_hist(sym, DAYS + 1)
        at = {t: i for i, (t, _) in enumerate(bars)}; closes = [c for _, c in bars]
        res = {}
        for m in markets:
            try: end = dt.datetime.fromisoformat(m["close_time"].replace("Z", "+00:00"))
            except Exception: continue
            start = end - dt.timedelta(minutes=15)
            if start < now - dt.timedelta(days=DAYS) or m.get("result") not in ("yes", "no"): continue
            i0 = at.get(start - dt.timedelta(minutes=1)) or at.get(start)
            if i0 is None: continue
            try:
                cs = F.get(f"/series/{series}/markets/{m['ticker']}/candlesticks?start_ts={int(start.timestamp())}&end_ts={int(end.timestamp())}&period_interval=1").get("candlesticks", [])
                time.sleep(0.08)
            except Exception: continue
            by = {x.get("end_period_ts"): x for x in cs}
            target = closes[i0]
            picks = {}
            for mm in range(2, 13):
                t = start + dt.timedelta(minutes=mm); j = at.get(t - dt.timedelta(minutes=1)); c = by.get(int(t.timestamp()))
                if j is None or j < 121 or not c: continue
                ya = F.f((c.get("yes_ask") or {}).get("close_dollars")); yb = F.f((c.get("yes_bid") or {}).get("close_dollars"))
                if ya is None or yb is None: continue
                p, _ = F.model(closes[:j + 1], target, 15 - mm)
                opts = [(s, p if s == "yes" else 1 - p, ya if s == "yes" else 1 - yb) for s in ("yes", "no")]
                sd, pr, ak = max(opts, key=lambda o: o[1] - o[2] - F.fee(o[2]))
                if 0.02 <= ak <= 0.98: picks[mm] = (sd, ak, pr - ak - F.fee(ak))
            def first(minm, need):
                for mm in sorted(picks):
                    if mm >= minm and picks[mm][2] >= need: return picks[mm]
            x5 = first(2, 0.05)
            band_x = {}
            if x5:
                a = x5[1] * 100
                band_x[next(f"price {lo}-{hi}c" for lo, hi in ((0, 15), (15, 30), (30, 45), (45, 55), (55, 70), (70, 85), (85, 101)) if lo <= a < hi)] = x5
                if 45 <= a < 55: band_x["only 45-55c (first 5c edge)"] = x5
            for name, x in list(band_x.items()) + [("first 5c edge (crypto bot's rule)", first(2, 0.05)), ("first 10c edge", first(2, 0.10)),
                            ("wait to minute 7, then 5c edge", first(7, 0.05)), ("hold at minute 7 only (old rule)", picks.get(7) if picks.get(7) and picks[7][2] >= 0.05 else None)]:
                if x:
                    r = (1.0 if m["result"] == x[0] else 0.0) - x[1] - F.fee(x[1])
                    res.setdefault(name, []).append(r); allr.setdefault(name, []).append(r)
        out["by_market"][sym] = {"series": series, "settled_windows": len(markets), **{k: stats(v) for k, v in res.items()}}
    out["all_metals"] = {k: stats(v) for k, v in allr.items()}  # metals and oil together
    b = out["all_metals"].get("first 5c edge (crypto bot's rule)", {})
    out["passed"] = bool(b.get("n", 0) >= 100 and b.get("avg", 0) > 0 and (b.get("t") or 0) >= 2)
    print(json.dumps(out, indent=1))
    json.dump(out, open(os.path.join(F.HERE, "fifteen_metals.json"), "w"), indent=1)


if __name__ == "__main__":
    run()
