"""Pipeline wave 25 (Claude, Dec 24): Kalshi bid-ask spread on the live rule (quiet hour, low Coinbase volume, Asia
hours, fade 1.5+ typical 15-min moves, 25-75c, minutes 2-12, hold). A wide spread means market makers have stepped
back (more mispricing, but a costlier entry); a tight one means a fair, cheap entry.
- live rule, spread 2c or less;  - live rule, spread 3c or more."""
import datetime as dt, math
import fifteen_rr3 as M


def versions(wins):
    def run(cond):
        rows = []
        for w in wins:
            if dt.datetime.fromisoformat(w["end"]).hour >= 8: continue
            for mm in range(2, 13):
                L = w["looks"].get(mm)
                if not (L and L.get("sig") and L.get("m15") is not None and L.get("vr") is not None and L.get("sv") is not None): continue
                z = L["m15"] / (L["sig"] * math.sqrt(15))
                if abs(z) < 1.5 or L["vr"] > 0.90 or L["sv"] >= 1.0: continue
                s = "no" if z > 0 else "yes"
                a = M.asks(L)[s]
                if not 0.25 <= a <= 0.75: continue
                if cond(L["ya"] - L["yb"]): p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                break
        return rows
    yield "live rule + Kalshi spread 2c or less", run(lambda sp: sp <= 0.0201)
    yield "live rule + Kalshi spread 3c or more", run(lambda sp: sp >= 0.0299)
