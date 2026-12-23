"""Pipeline wave 20 (Claude, Dec 23; Mel: daytime strategies, think like a day trader). Options-trader idea: Kalshi's
15-min price implies a volatility. Crypto volatility follows the clock (US open, data releases, hour turns), but the
crowd prices off what it just saw. Compare Kalshi's implied volatility with that coin's normal 1-min volatility for
the same UTC hour over the previous 14 days. Daytime windows (ending 08-24 UTC), first qualifying minute 2-12,
spot at least 0.3 remaining moves from the strike, hold to settlement, taker fee + slip.
- implied vol under 0.7x the hour's normal: buy the underdog at 25-45c (the market underrates a swing);
- implied vol over 1.4x the hour's normal: buy the favourite at 55-75c (the market overrates a swing);
- the same underdog rule only in the US-morning hours (windows ending 13-17 UTC), when volatility arrives fastest."""
import bisect, datetime as dt, math
from statistics import NormalDist
import fifteen_rr3 as M

N = NormalDist()


def versions(wins):
    hist = {}
    for w in wins:
        L = w["looks"].get(7)
        if L and L.get("sig"):
            e = dt.datetime.fromisoformat(w["end"]); hist.setdefault((w["sym"], e.hour), []).append((e, L["sig"]))
    norm = {}
    for (sym, _), xs in hist.items():
        xs.sort(); ts = [x[0] for x in xs]
        for i, (e, _) in enumerate(xs):
            j = bisect.bisect_left(ts, e - dt.timedelta(days=14)); prev = sorted(v for _, v in xs[j:i])
            if len(prev) >= 10: norm[(sym, e.isoformat())] = prev[len(prev) // 2]

    def run(when, lo, hi, band, side):
        rows = []
        for w in wins:
            e = dt.datetime.fromisoformat(w["end"])
            if not when(e): continue
            n = norm.get((w["sym"], w["end"]))
            if not n: continue
            for mm in range(2, 13):
                L = w["looks"].get(mm)
                if not (L and L.get("d") is not None and L.get("ya") and L.get("yb") is not None): continue
                left = 15 - mm; mid = (L["ya"] + L["yb"]) / 2
                if not 0.03 < mid < 0.97 or abs(L["d"]) < 0.3 * n * math.sqrt(left): continue
                q = N.inv_cdf(mid)
                if abs(q) < 0.05 or q * L["d"] <= 0: continue
                iv = abs(L["d"]) / (abs(q) * math.sqrt(left)); k = iv / n
                if not lo <= k < hi: continue
                fav = "yes" if L["d"] > 0 else "no"; s = fav if side == "fav" else ("no" if fav == "yes" else "yes")
                a = M.asks(L)[s]
                if band[0] <= a <= band[1]: p, r = M.hold(w, s, a); rows.append((w["end"], p, r)); break
        return rows

    day = lambda e: e.hour >= 8
    yield "daytime: Kalshi implied vol < 0.7x the hour's normal -> underdog 25-45c", run(day, 0, 0.7, (0.25, 0.45), "dog")
    yield "daytime: Kalshi implied vol > 1.4x the hour's normal -> favourite 55-75c", run(day, 1.4, 99, (0.55, 0.75), "fav")
    yield "US morning: Kalshi implied vol < 0.7x the hour's normal -> underdog 25-45c", run(lambda e: 13 <= e.hour < 17, 0, 0.7, (0.25, 0.45), "dog")
