"""Pipeline wave 29 (Claude, Dec 27): spike clustering on the live rule (quiet hour, low Coinbase volume, Asia hours,
fade 1.5+ typical 15-min moves, 25-75c, minutes 2-12, hold). After the Dec 24 loss (the rule faded the same rally in
back-to-back windows), check whether a second spike in a row is a trend rather than noise.
- live rule, first spike: the coin's previous two windows had no 1.5+ move at minute 7;
- live rule, repeat spike: the coin's previous window also had a 1.5+ move the same way at minute 7."""
import datetime as dt, math
import fifteen_rr3 as M


def versions(wins):
    zs = {}
    for w in wins:
        L = w["looks"].get(7)
        if L and L.get("sig") and L.get("m15") is not None: zs[(w["sym"], w["end"])] = L["m15"] / (L["sig"] * math.sqrt(15))
    prev = lambda w, k: zs.get((w["sym"], (dt.datetime.fromisoformat(w["end"]) - dt.timedelta(minutes=15 * k)).isoformat()))

    def run(cond):
        rows = []
        for w in wins:
            if dt.datetime.fromisoformat(w["end"]).hour >= 8: continue
            for mm in range(2, 13):
                L = w["looks"].get(mm)
                if not (L and L.get("sig") and L.get("m15") is not None and L.get("vr") is not None and L.get("sv") is not None): continue
                z = L["m15"] / (L["sig"] * math.sqrt(15))
                if abs(z) < 1.5 or L["vr"] > 0.90 or L["sv"] >= 1.0: continue
                if not cond(w, z): continue
                s = "no" if z > 0 else "yes"
                a = M.asks(L)[s]
                if 0.25 <= a <= 0.75: p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                break
        return rows

    def first(w, z):
        p1, p2 = prev(w, 1), prev(w, 2)
        return p1 is not None and p2 is not None and abs(p1) < 1.5 and abs(p2) < 1.5

    def repeat(w, z):
        p1 = prev(w, 1)
        return p1 is not None and abs(p1) >= 1.5 and p1 * z > 0

    yield "live rule, first spike (no 1.5+ move in the coin's previous two windows)", run(first)
    yield "live rule, repeat spike (previous window moved 1.5+ the same way)", run(repeat)
