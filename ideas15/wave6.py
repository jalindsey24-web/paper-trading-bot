"""Pipeline wave 6 (Claude, Dec 17): when does the quiet-market reversal work? Same core (quiet vr <= 0.90, fade 1.5+
typical 15-min moves, 25-75c, hold), split by time: weekends, US hours (13-21 UTC), Asia hours (00-08 UTC), and skipping
the first window of each hour (crypto volatility bursts at :00). Taker fee + slip."""
import datetime as dt, math
import fifteen_rr3 as M


def entry(w):
    for mm in range(2, 13):
        L = w["looks"].get(mm)
        if not L or L.get("m15") is None or L.get("vr") is None: continue
        zz = L["m15"] / (L["sig"] * math.sqrt(15))
        if abs(zz) < 1.5 or L["vr"] > 0.90: continue
        s = "no" if zz > 0 else "yes"; a = M.asks(L)[s]
        return (s, a) if 0.25 <= a <= 0.75 else None
    return None


def versions(wins):
    rules = {
        "weekends only": lambda t: t.weekday() >= 5,
        "weekdays, US hours 13-21 UTC": lambda t: t.weekday() < 5 and 13 <= t.hour < 21,
        "Asia hours 00-08 UTC": lambda t: t.hour < 8,
        "skip the first window of each hour": lambda t: t.minute != 15,
    }
    for name, f in rules.items():
        rows = []
        for w in wins:
            if not f(dt.datetime.fromisoformat(w["end"])): continue
            e = entry(w)
            if e: p, r = M.hold(w, *e); rows.append((w["end"], p, r))
        yield f"quiet reversal, {name}", rows
