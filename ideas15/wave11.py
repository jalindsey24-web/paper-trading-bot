"""Pipeline wave 11 (Claude, Dec 22; Mel: "Test different strategies using all you've learned"). What held up so far:
Kalshi prices are well calibrated; the only edge found is fading big 15-min spot moves when markets are quiet (strongest
with low volume). Two new reasons a move should revert, each in a quiet hour, with and without the low-volume filter:
A) counter-trend spike: the 15-min move goes against the last hour's direction (a spike, not a trend);
C) stretched: the hour already moved the same way by 1.5x+ the 15-min move (added after A lost: moves WITH the hour
   reverted better), low volume only;
B) one-coin spike: this coin moved 1.5+ typical moves while the other two coins barely moved (|z| < 0.5), so it is
   coin-specific flow rather than market news. Contract 25-75c, hold to settlement, taker fee + slip."""
import math
import fifteen_rr3 as M


def z(L):
    return L["m15"] / (L["sig"] * math.sqrt(15)) if L and L.get("m15") is not None and L.get("sig") else None


def entry(w, others, kind, sv_max):
    for mm in range(2, 13):
        L = w["looks"].get(mm); zz = z(L)
        if zz is None or abs(zz) < 1.5 or L.get("vr") is None or L["vr"] > 0.90: continue
        if sv_max is not None and (L.get("sv") is None or L["sv"] >= sv_max): continue
        if kind == "counter":
            if L.get("m60") is None or L["m60"] * zz >= 0: continue
        elif kind == "stretch":
            if L.get("m60") is None or L["m60"] * zz <= 0 or abs(L["m60"]) < abs(L["m15"]) * 1.5: continue
        else:
            oz = [z(o["looks"].get(mm)) for o in others]
            if len(oz) < 2 or any(x is None or abs(x) >= 0.5 for x in oz): continue
        s = "no" if zz > 0 else "yes"; a = M.asks(L)[s]
        return (s, a) if 0.25 <= a <= 0.75 else None
    return None


def versions(wins):
    by_end = {}
    for w in wins: by_end.setdefault(w["end"], []).append(w)
    for kind, label in (("counter", "15-min spike against the hour's direction"), ("solo", "one-coin spike, other coins quiet"), ("stretch", "stretched: hour moved the same way, 1.5x+ the 15-min move")):
        for sv_max, vl in ((1.0, ", low volume"), (None, "")):
            if kind == "stretch" and sv_max is None: continue
            rows = []
            for w in wins:
                e = entry(w, [o for o in by_end[w["end"]] if o is not w], kind, sv_max)
                if e: p, r = M.hold(w, *e); rows.append((w["end"], p, r))
            yield f"quiet reversal, {label}{vl}", rows
