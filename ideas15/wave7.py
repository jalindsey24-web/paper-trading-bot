"""Pipeline wave 7 (Claude, Dec 17): combine the quiet reversal's two best filters so far (low Coinbase volume, sv < 1.0;
Asia hours 00-08 UTC). Combining filters picked on the same data is data-mined, so these lean on the holdout and forward
checks. Same core: quiet vr <= 0.90, fade 1.5+ typical 15-min moves, hold to settlement, taker fee + slip."""
import datetime as dt, math
import fifteen_rr3 as M


def entry(w, sv_max=None, lo=0.25, hi=0.75):
    for mm in range(2, 13):
        L = w["looks"].get(mm)
        if not L or L.get("m15") is None or L.get("vr") is None: continue
        zz = L["m15"] / (L["sig"] * math.sqrt(15))
        if abs(zz) < 1.5 or L["vr"] > 0.90: continue
        if sv_max is not None and (L.get("sv") is None or L["sv"] >= sv_max): continue
        s = "no" if zz > 0 else "yes"; a = M.asks(L)[s]
        return (s, a) if lo <= a <= hi else None
    return None


def versions(wins):
    asia = lambda w: dt.datetime.fromisoformat(w["end"]).hour < 8
    cfg = {"low Coinbase volume AND Asia hours": (dict(sv_max=1.0), asia),
           "low Coinbase volume, contract 35-65c": (dict(sv_max=1.0, lo=0.35, hi=0.65), lambda w: True),
           "low Coinbase volume, outside Asia hours": (dict(sv_max=1.0), lambda w: not asia(w))}
    for name, (kw, f) in cfg.items():
        rows = []
        for w in wins:
            if not f(w): continue
            e = entry(w, **kw)
            if e: p, r = M.hold(w, *e); rows.append((w["end"], p, r))
        yield f"quiet reversal, {name}", rows
