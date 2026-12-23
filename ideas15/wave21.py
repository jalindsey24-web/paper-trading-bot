"""Pipeline wave 21 (Claude, Dec 23; daytime search). Weekend daytime trades thin like Asia hours, and the live rule
showed +4.4c / +6.5c there (wave18). Two weekend-daytime variants (Sat/Sun windows ending 08-24 UTC), fade 1.5+
typical 15-min moves, contract 25-75c, first qualifying minute 2-12, hold to settlement, taker fee + slip:
- live rule + the move pushed price away from the day's VWAP (the night VWAP version);
- quiet hour only (vr <= 0.90), any Coinbase volume (weekend volume is low anyway)."""
import datetime as dt, math
import fifteen_rr3 as M


def versions(wins):
    def run(cond):
        rows = []
        for w in wins:
            e = dt.datetime.fromisoformat(w["end"])
            if e.weekday() < 5 or e.hour < 8: continue
            for mm in range(2, 13):
                L = w["looks"].get(mm)
                if not (L and L.get("sig") and L.get("m15") is not None and L.get("vr") is not None): continue
                z = L["m15"] / (L["sig"] * math.sqrt(15))
                if abs(z) < 1.5 or L["vr"] > 0.90 or not cond(L, z): continue
                s = "no" if z > 0 else "yes"
                a = M.asks(L)[s]
                if 0.25 <= a <= 0.75: p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                break
        return rows
    yield "weekend daytime: live rule + move pushed price away from the day's VWAP",\
        run(lambda L, z: L.get("sv") is not None and L["sv"] < 1.0 and L.get("vwd") is not None and L["vwd"] * z > 0)
    yield "weekend daytime: quiet-hour reversal, any volume", run(lambda L, z: True)
