"""Pipeline wave 9 (Claude, Dec 22; Mel: "Test high confidence reversals but make the reversal be anything under 50c"):
fade a 15-min move, buying the reversal side only when it costs under 50c, with stricter "high confidence" signals:
bigger moves (2+ / 2.5+ typical), the move stalling (last minute flat or turning back), quiet hour, low Coinbase volume.
Hold to settlement, taker fee + slip."""
import datetime as dt, math
import fifteen_rr3 as M


def entry(w, z_min=2.0, vr_max=0.90, sv_max=None, stall=False, hi=0.50, lo=0.02):
    for mm in range(2, 13):
        L = w["looks"].get(mm)
        if not L or L.get("m15") is None or not L.get("sig"): continue
        zz = L["m15"] / (L["sig"] * math.sqrt(15))
        if abs(zz) < z_min: continue
        if vr_max is not None and (L.get("vr") is None or L["vr"] > vr_max): continue
        if sv_max is not None and (L.get("sv") is None or L["sv"] >= sv_max): continue
        if stall and (L.get("r1") is None or (L["r1"] * zz > 0 and abs(L["r1"]) > 0.5 * L["sig"])): continue
        s = "no" if zz > 0 else "yes"; a = M.asks(L)[s]
        if lo <= a < hi: return s, a
    return None


def versions(wins):
    asia = lambda w: dt.datetime.fromisoformat(w["end"]).hour < 8
    cfg = {"2+ typical moves, quiet hour": (dict(), None),
           "2.5+ typical moves, quiet hour": (dict(z_min=2.5), None),
           "1.5+ moves, quiet hour, low volume": (dict(z_min=1.5, sv_max=1.0), None),
           "1.5+ moves, quiet hour, low volume, Asia hours": (dict(z_min=1.5, sv_max=1.0), asia),
           "2+ moves, quiet hour, move stalled": (dict(stall=True), None),
           "2+ moves, any market, move stalled": (dict(stall=True, vr_max=None), None)}
    for name, (kw, f) in cfg.items():
        rows = []
        for w in wins:
            if f and not f(w): continue
            e = entry(w, **kw)
            if e: p, r = M.hold(w, *e); rows.append((w["end"], p, r))
        yield f"high-confidence reversal, side under 50c, {name}", rows
