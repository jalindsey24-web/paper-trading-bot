"""Pipeline wave 14 (Claude, Dec 22): follow-ups to the VWAP pass (wave13 'away from the day's VWAP', live as
fifteen_fadeqv). More setups: the same VWAP-away quiet reversal at any hour (low volume kept), and the 60-minute VWAP
in place of the day's. Hold to settlement, taker fee + slip."""
import datetime as dt, math
import fifteen_rr3 as M


def entry(w, field, sv_max=1.0):
    for mm in range(2, 13):
        L = w["looks"].get(mm)
        if not L or L.get("m15") is None or L.get("vr") is None or not L.get("sig") or L.get(field) is None: continue
        zz = L["m15"] / (L["sig"] * math.sqrt(15))
        if abs(zz) < 1.5 or L["vr"] > 0.90 or L.get("sv") is None or L["sv"] >= sv_max: continue
        if not L[field] * zz > 0: continue
        s = "no" if zz > 0 else "yes"; a = M.asks(L)[s]
        return (s, a) if 0.25 <= a <= 0.75 else None
    return None


def versions(wins):
    asia = lambda w: dt.datetime.fromisoformat(w["end"]).hour < 8
    cfg = {"away from the day's VWAP, any hour, low volume": ("vwd", None),
           "away from the 60-min VWAP, Asia hours, low volume": ("vw60", asia)}
    for name, (field, f) in cfg.items():
        rows = []
        for w in wins:
            if f and not f(w): continue
            e = entry(w, field)
            if e: p, r = M.hold(w, *e); rows.append((w["end"], p, r))
        yield f"quiet reversal, {name}", rows
