"""Pipeline wave 15 (Claude, Dec 23): ideas from Mel's Futures and Da hood projects (their suggestions, untested by
them on crypto/Kalshi), on the live rule's base (quiet hour, low Coinbase volume, Asia hours, contract 25-75c):
- 5-minute fade: fade a 2+ typical move over the last 5 minutes instead of the 15-minute one;
- time-of-day sized move (both projects): the 15-min move vs that coin's median 15-min move for the same UTC hour over
  the previous 14 days; fade when 1.5-3x the hour's normal;
- follow a move beyond 3x the hour's normal (Da hood: following outsized moves worked for them on QQQ);
- graded VWAP: fade 1.5+ typical moves only when price is 1+ hourly standard move away from the day's VWAP.
Hold to settlement, taker fee + slip."""
import bisect, datetime as dt, math
import fifteen_rr3 as M


def base_ok(L):
    return L and L.get("vr") is not None and L["vr"] <= 0.90 and L.get("sv") is not None and L["sv"] < 1.0 and L.get("sig") and L.get("m15") is not None


def hour_norm(wins):
    """(sym, end) -> median |15-min move| for that coin and UTC hour over the previous 14 days (minute-7 look)."""
    hist = {}
    for w in wins:
        L = w["looks"].get(7)
        if L and L.get("m15") is not None:
            e = dt.datetime.fromisoformat(w["end"]); hist.setdefault((w["sym"], e.hour), []).append((e, abs(L["m15"])))
    out = {}
    for (sym, h), xs in hist.items():
        xs.sort(); ts = [x[0] for x in xs]
        for i, (e, _) in enumerate(xs):
            j = bisect.bisect_left(ts, e - dt.timedelta(days=14))
            prev = sorted(v for _, v in xs[j:i])
            if len(prev) >= 20: out[(sym, e.isoformat())] = prev[len(prev) // 2]
    return out


def versions(wins):
    hn = hour_norm(wins)
    asia = lambda w: dt.datetime.fromisoformat(w["end"]).hour < 8
    def run(pick):
        rows = []
        for w in wins:
            if not asia(w): continue
            for mm in range(2, 13):
                L = w["looks"].get(mm)
                if not base_ok(L): continue
                s = pick(w, L)
                if s is None: continue
                a = M.asks(L)[s]
                if 0.25 <= a <= 0.75: p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                break
        return rows

    def fade5(w, L):
        if L.get("r5") is None: return None
        z = L["r5"] / (L["sig"] * math.sqrt(5))
        return ("no" if z > 0 else "yes") if abs(z) >= 2 else None

    def hour_fade(w, L, lo=1.5, hi=3.0):
        n = hn.get((w["sym"], w["end"]))
        if not n: return None
        k = abs(L["m15"]) / n
        return ("no" if L["m15"] > 0 else "yes") if lo <= k < hi else None

    def hour_follow(w, L):
        n = hn.get((w["sym"], w["end"]))
        if not n or abs(L["m15"]) / n < 3.0: return None
        return "yes" if L["m15"] > 0 else "no"

    def vwap_graded(w, L):
        zz = L["m15"] / (L["sig"] * math.sqrt(15))
        if abs(zz) < 1.5 or L.get("vwd") is None: return None
        g = L["vwd"] / (L["sig"] * math.sqrt(60))
        return ("no" if zz > 0 else "yes") if g * zz > 0 and abs(g) >= 1.0 else None

    yield "live base + fade a 2+ typical 5-min move", run(fade5)
    yield "live base + fade a 15-min move 1.5-3x that hour's normal (14 days)", run(hour_fade)
    yield "live base + FOLLOW a 15-min move beyond 3x that hour's normal", run(hour_follow)
    yield "live rule + price 1+ hourly standard move away from the day's VWAP", run(vwap_graded)
