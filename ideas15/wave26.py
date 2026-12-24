"""Pipeline wave 26 (Claude, Dec 24): range vs trend on the live rule (quiet hour, low Coinbase volume, Asia hours,
fade 1.5+ typical 15-min moves, 25-75c, minutes 2-12, hold). A spike inside a flat hour is noise in a range; a spike
that is part of a 60-min drift may keep going.
- live rule, last 60 min net move under 1 typical 60-min move (ranging hour);
- live rule, last 60 min net move 1+ typical 60-min moves (drifting hour)."""
import datetime as dt, math
import fifteen_rr3 as M


def versions(wins):
    def run(cond):
        rows = []
        for w in wins:
            if dt.datetime.fromisoformat(w["end"]).hour >= 8: continue
            for mm in range(2, 13):
                L = w["looks"].get(mm)
                if not (L and L.get("sig") and L.get("m15") is not None and L.get("m60") is not None and L.get("vr") is not None and L.get("sv") is not None): continue
                z = L["m15"] / (L["sig"] * math.sqrt(15))
                if abs(z) < 1.5 or L["vr"] > 0.90 or L["sv"] >= 1.0: continue
                if not cond(abs(L["m60"]) / (L["sig"] * math.sqrt(60))): continue
                s = "no" if z > 0 else "yes"
                a = M.asks(L)[s]
                if 0.25 <= a <= 0.75: p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                break
        return rows
    yield "live rule + ranging hour (60-min net move under 1 typical)", run(lambda k: k < 1.0)
    yield "live rule + drifting hour (60-min net move 1+ typical)", run(lambda k: k >= 1.0)
