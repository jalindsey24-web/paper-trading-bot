"""Pipeline wave 18 (Claude, Dec 23; Mel: "Try new daytime strategies until you find one today"). The night edge looks
like it comes from thin, quiet trading; look for daytime hours that share that, plus the US-open shock.
- weekend daytime: the live rule (quiet hour, low Coinbase volume, fade 1.5+ moves) on Sat/Sun windows ending 08-24 UTC;
- Europe morning: the live rule on windows ending 08:00-12:45 UTC (before US traders arrive);
- very quiet daytime: fade 1.5+ moves when the last hour is very quiet vs the day (vr <= 0.75), any volume;
- US open fade: fade a 1.5+ move in the windows ending 14:45-15:30 UTC (first 45 min of the US stock session).
Contract 25-75c, first qualifying minute 2-12, hold to settlement, taker fee + slip."""
import datetime as dt, math
import fifteen_rr3 as M


def versions(wins):
    def run(when, cond):
        rows = []
        for w in wins:
            e = dt.datetime.fromisoformat(w["end"])
            if not when(e): continue
            for mm in range(2, 13):
                L = w["looks"].get(mm)
                if not (L and L.get("sig") and L.get("m15") is not None and L.get("vr") is not None): continue
                z = L["m15"] / (L["sig"] * math.sqrt(15))
                if abs(z) < 1.5 or not cond(L): continue
                s = "no" if z > 0 else "yes"
                a = M.asks(L)[s]
                if 0.25 <= a <= 0.75: p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                break
        return rows
    live = lambda L: L["vr"] <= 0.90 and L.get("sv") is not None and L["sv"] < 1.0
    yield "weekend daytime: live rule on Sat/Sun 08-24 UTC", run(lambda e: e.weekday() >= 5 and e.hour >= 8, live)
    yield "Europe morning: live rule, windows ending 08-12:45 UTC", run(lambda e: 8 <= e.hour < 13, live)
    yield "very quiet daytime: fade 1.5+ moves when last hour vr <= 0.75", run(lambda e: e.hour >= 8, lambda L: L["vr"] <= 0.75)
    yield "US open: fade 1.5+ moves, windows ending 14:45-15:30 UTC", run(lambda e: (14, 45) <= (e.hour, e.minute) <= (15, 30), lambda L: True)
