"""Pipeline wave 4 (Claude, Dec 16): refinements of the quiet-market reversal, the only version positive in both halves
(quiet only, fade 1.5+ typical 15-min moves, 25-75c: +2.3c on 1,111). Each keeps that core and adds one condition:
stricter quiet (vr <= 0.75), the move stalling (last minute back toward the strike), contract band 35-65c, entry by
minute 6 (more time to revert), and Coinbase volume low (sv < 1.0). Hold to settlement, taker fee + slip."""
import math
import fifteen_rr3 as M


def core(w, extra, vr_max=0.90, lo=0.25, hi=0.75, m_last=12):
    for mm in range(2, m_last + 1):
        L = w["looks"].get(mm)
        if not L or L.get("m15") is None or L.get("vr") is None: continue
        zz = L["m15"] / (L["sig"] * math.sqrt(15))
        if abs(zz) < 1.5 or L["vr"] > vr_max: continue
        s = "no" if zz > 0 else "yes"
        if not extra(L, s): continue
        a = M.asks(L)[s]
        if lo <= a <= hi: return s, a
        return None
    return None


def versions(wins):
    sg = lambda s: 1 if s == "yes" else -1
    cfg = {
        "stricter quiet (vr <= 0.75)": dict(extra=lambda L, s: True, vr_max=0.75),
        "move stalling (last minute back toward strike)": dict(extra=lambda L, s: sg(s) * L["r1"] > 0),
        "contract 35-65c": dict(extra=lambda L, s: True, lo=0.35, hi=0.65),
        "entry by minute 6": dict(extra=lambda L, s: True, m_last=6),
        "Coinbase volume under day median (sv < 1.0)": dict(extra=lambda L, s: L.get("sv") is not None and L["sv"] < 1.0),
    }
    for name, kw in cfg.items():
        rows = []
        for w in wins:
            e = core(w, **kw)
            if e:
                p, r = M.hold(w, e[0], e[1]); rows.append((w["end"], p, r))
        yield f"quiet reversal + {name}", rows
