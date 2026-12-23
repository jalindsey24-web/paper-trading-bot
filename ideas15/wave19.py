"""Pipeline wave 19 (Claude, Dec 23; Mel: think like a day trader / crypto analyst, use any information needed).
During US stock hours crypto trades with the Nasdaq; Nasdaq-100 futures (NQ=F, Yahoo 1-min, ~28 days in
data/nq1m.json) move first on macro news. Windows ending 14:45-21:00 UTC (US cash session), contract 25-75c,
first qualifying minute 2-12, hold to settlement, taker fee + slip. z = move / (typical 1-min move * sqrt(minutes)).
- Nasdaq leads, 5 min: NQ 5-min z >= 1.5, the coin's 5-min z same way but under half of it -> bet the coin follows;
- Nasdaq leads, 15 min: NQ 15-min z >= 1.5, coin's 15-min z within +-0.5 -> bet the coin follows;
- crypto-only move: coin's 15-min z >= 1.5 while NQ is flat or the other way (NQ z under 0.3 in that direction) -> fade;
- against the catch-up: the opposite side of the first version (added after it lost; counted);
- confirmed move: coin and NQ both 15-min z >= 1.5 the same way -> follow."""
import bisect, datetime as dt, json, math, os
import fifteen_rr3 as M

NQ = os.path.join(os.path.dirname(__file__), "..", "data", "nq1m.json")


def versions(wins):
    if not os.path.exists(NQ): return
    raw = sorted((int(t), c) for t, c in json.load(open(NQ)).items())
    ts = [t for t, _ in raw]; cl = [c for _, c in raw]

    def nq(at, k):
        """NQ k-min z at the bar that opens at `at` (needs 120 prior bars and no gap)."""
        t = int(at.timestamp()); i = bisect.bisect_right(ts, t) - 1
        if i < 121 or t - ts[i] > 120 or ts[i] - ts[i - k] > (k + 2) * 60: return None
        r = sorted(abs(math.log(cl[x] / cl[x - 1])) for x in range(i - 119, i + 1))
        sig = max(r[60] * 1.4826, 1e-6)
        return math.log(cl[i] / cl[i - k]) / (sig * math.sqrt(k))

    def run(pick):
        rows = []
        for w in wins:
            e = dt.datetime.fromisoformat(w["end"])
            if not (14, 45) <= (e.hour, e.minute) <= (21, 0): continue
            start = e - dt.timedelta(minutes=15)
            for mm in range(2, 13):
                L = w["looks"].get(mm)
                if not (L and L.get("sig") and L.get("m15") is not None and L.get("r5") is not None): continue
                at = start + dt.timedelta(minutes=mm - 1)
                n5, n15 = nq(at, 5), nq(at, 15)
                if n5 is None or n15 is None: continue
                c5 = L["r5"] / (L["sig"] * math.sqrt(5)); c15 = L["m15"] / (L["sig"] * math.sqrt(15))
                up = pick(n5, n15, c5, c15)
                if up is None: continue
                s = "yes" if up else "no"
                a = M.asks(L)[s]
                if 0.25 <= a <= 0.75: p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                break
        return rows

    def lead5(n5, n15, c5, c15):
        if abs(n5) < 1.5 or c5 * n5 < 0 or abs(c5) >= 0.5 * abs(n5): return None
        return n5 > 0

    def lead15(n5, n15, c5, c15):
        if abs(n15) < 1.5 or abs(c15) > 0.5: return None
        return n15 > 0

    def solo(n5, n15, c5, c15):
        if abs(c15) < 1.5 or n15 * (1 if c15 > 0 else -1) >= 0.3: return None
        return c15 < 0

    def confirmed(n5, n15, c5, c15):
        if abs(c15) < 1.5 or abs(n15) < 1.5 or c15 * n15 < 0: return None
        return c15 > 0

    yield "US hours: coin follows a Nasdaq-futures 5-min move it hasn't matched", run(lead5)
    yield "US hours: bet AGAINST the coin catching up to a Nasdaq 5-min move (added after the follow version lost)", run(lambda *a: None if lead5(*a) is None else not lead5(*a))
    yield "US hours: coin follows a Nasdaq-futures 15-min move while flat itself", run(lead15)
    yield "US hours: fade a crypto-only 15-min move the Nasdaq didn't make", run(solo)
    yield "US hours: follow a 15-min move the Nasdaq confirms", run(confirmed)
