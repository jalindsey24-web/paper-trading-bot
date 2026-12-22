"""Pipeline wave 8 (Claude, Dec 22; Mel: "Use those setups but with more volume"): loosen the live quiet reversal
(fifteen_fadeqa = wave7 low Coinbase volume AND Asia hours) one knob at a time to get more qualifying bets, plus one
version with every loosening. Same core: fade a big 15-min move in a quiet hour, hold to settlement, taker fee + slip."""
import datetime as dt, math
import fifteen_rr3 as M


def entry(w, z_min=1.5, vr_max=0.90, sv_max=1.0, lo=0.25, hi=0.75):
    for mm in range(2, 13):
        L = w["looks"].get(mm)
        if not L or L.get("m15") is None or L.get("vr") is None: continue
        zz = L["m15"] / (L["sig"] * math.sqrt(15))
        if abs(zz) < z_min or L["vr"] > vr_max: continue
        if L.get("sv") is None or L["sv"] >= sv_max: continue
        s = "no" if zz > 0 else "yes"; a = M.asks(L)[s]
        return (s, a) if lo <= a <= hi else None
    return None


def versions(wins):
    hour = lambda w: dt.datetime.fromisoformat(w["end"]).hour
    asia = lambda w: hour(w) < 8
    wide_h = lambda w: hour(w) < 8 or hour(w) >= 22
    cfg = {"low volume, Asia hours widened to 22-08 UTC": ({}, wide_h),
           "low volume, Asia hours, smaller moves (1.25+ typical)": (dict(z_min=1.25), asia),
           "Asia hours, volume under 1.2x the day's median hour": (dict(sv_max=1.2), asia),
           "low volume, Asia hours, quiet ratio up to 1.0": (dict(vr_max=1.0), asia),
           "low volume, Asia hours, contract 20-80c": (dict(lo=0.20, hi=0.80), asia),
           "all loosened (22-08 UTC, 1.25+ moves, volume <1.2x, ratio <=1.0)": (dict(z_min=1.25, sv_max=1.2, vr_max=1.0), wide_h)}
    for name, (kw, f) in cfg.items():
        rows = []
        for w in wins:
            if not f(w): continue
            e = entry(w, **kw)
            if e: p, r = M.hold(w, *e); rows.append((w["end"], p, r))
        yield f"quiet reversal, {name}", rows
