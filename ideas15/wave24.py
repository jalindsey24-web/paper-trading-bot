"""Pipeline wave 24 (Claude, Dec 24; last round of Mel's Dec 23 daytime search). Daytime moves are bigger and better
priced; maybe only extreme moves overshoot. Windows ending 08-24 UTC, fade 2.5+ typical 15-min moves, contract 25-75c,
first qualifying minute 2-12, hold to settlement, taker fee + slip.
- extreme daytime move in a quiet hour (vr <= 0.90), any volume;
- extreme daytime move, any hour type, with Coinbase volume below normal."""
import datetime as dt, math
import fifteen_rr3 as M


def versions(wins):
    def run(cond):
        rows = []
        for w in wins:
            if dt.datetime.fromisoformat(w["end"]).hour < 8: continue
            for mm in range(2, 13):
                L = w["looks"].get(mm)
                if not (L and L.get("sig") and L.get("m15") is not None and L.get("vr") is not None): continue
                z = L["m15"] / (L["sig"] * math.sqrt(15))
                if abs(z) < 2.5 or not cond(L): continue
                s = "no" if z > 0 else "yes"
                a = M.asks(L)[s]
                if 0.25 <= a <= 0.75: p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                break
        return rows
    yield "daytime: fade 2.5+ typical 15-min moves in a quiet hour", run(lambda L: L["vr"] <= 0.90)
    yield "daytime: fade 2.5+ typical 15-min moves on below-normal Coinbase volume", run(lambda L: L.get("sv") is not None and L["sv"] < 1.0)
