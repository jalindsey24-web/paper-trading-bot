"""Pipeline wave 3 (Claude, Dec 16; Mel 19:28: "proactively think of 15 minute strategies that are potentially profitable").
Uses spot moves m15/m60 and vr (60-min vs 1-day typical move) added to the cache on Dec 16. Hold to settlement, taker fee + slip.
1. quiet-market reversal as it trades live (fade a 15-min move of 1.5+ typical moves, contract 25-75c), with and without the
   quiet filter (vr <= 0.90): checks Mel's Dec 16 change to take it in busy markets too
2. early entry: the model's edge at minute 2 only (real record: bets in the first 45 s won 55%, +14% per $1 on 124)
3. edge band: the model's first edge of 10-15c (real record +13% per $1 on 109), vs 5-10c and 15c+
4. trend agreement: 60-min trend, 15-min move and spot-vs-strike all on one side at minutes 4-8, buy that side at 50-70c
5. all three coins agree: at minute 5-8 all three coins' Kalshi mids lean the same way (60c+), buy the coin still nearest 50c"""
import math
import fifteen as F
import fifteen_rr3 as M

phi = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))
mid = lambda L: (L["ya"] + L["yb"]) / 2


def model_edge(L, mm):
    pu = phi(L["d"] / (L["sig"] * math.sqrt(15 - mm))); A = M.asks(L)
    s = max(("yes", "no"), key=lambda s: (pu if s == "yes" else 1 - pu) - A[s] - F.fee(A[s]))
    return s, A[s], (pu if s == "yes" else 1 - pu) - A[s] - F.fee(A[s])


def versions(wins):
    # 1. quiet reversal replica
    for z in (1.0, 1.5, 2.0):
        for quiet in ("quiet only", "busy only", "any"):
            rows = []
            for w in wins:
                for mm in range(2, 13):
                    L = w["looks"].get(mm)
                    if not L or L.get("m15") is None: continue
                    zz = L["m15"] / (L["sig"] * math.sqrt(15))
                    if abs(zz) < z: continue
                    vr = L.get("vr")
                    if quiet == "quiet only" and (vr is None or vr > 0.90): continue
                    if quiet == "busy only" and (vr is None or vr <= 0.90): continue
                    s = "no" if zz > 0 else "yes"; a = M.asks(L)[s]
                    if 0.25 <= a <= 0.75:
                        p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                    break
            yield f"quiet reversal replica: fade {z}+ typical 15-min moves, 25-75c, {quiet}", rows
    # 2. early entry
    for e in (0.05, 0.10):
        rows = []
        for w in wins:
            L = w["looks"].get(2)
            if not L: continue
            s, a, ed = model_edge(L, 2)
            if ed >= e and 0.05 <= a <= 0.95:
                p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
        yield f"early entry: minute 2 only, model edge {int(e*100)}c+", rows
    # 3. edge bands
    for lo, hi in ((0.05, 0.10), (0.10, 0.15), (0.15, 1.0)):
        rows = []
        for w in wins:
            for mm in range(2, 13):
                L = w["looks"].get(mm)
                if not L: continue
                s, a, ed = model_edge(L, mm)
                if ed >= 0.05 and 0.02 <= a <= 0.98:
                    if lo <= ed < hi:
                        p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                    break
        yield f"model first edge in band {int(lo*100)}-{int(min(hi,0.99)*100)}c", rows
    # 4. trend agreement
    for lo, hi in ((0.50, 0.70), (0.55, 0.80)):
        rows = []
        for w in wins:
            for mm in range(4, 9):
                L = w["looks"].get(mm)
                if not L or L.get("m60") is None: continue
                sg = (L["m60"] > 0) + 0
                if not ((L["m60"] > 0) == (L["m15"] > 0) == (L["d"] > 0)): continue
                if abs(L["m60"]) < 2 * L["sig"] * math.sqrt(60): continue
                s = "yes" if L["d"] > 0 else "no"; a = M.asks(L)[s]
                if lo <= a <= hi:
                    p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                break
        yield f"trend agreement: 60m trend 2+ typical moves, 15m move and spot all same side, {int(lo*100)}-{int(hi*100)}c", rows
    # 5. all three coins agree
    by = {}
    for w in wins: by.setdefault(w["end"], {})[w["sym"]] = w
    for lean in (0.60, 0.70):
        rows = []
        for end, g in by.items():
            if len(g) < 3: continue
            for mm in range(5, 9):
                Ls = {k: w["looks"].get(mm) for k, w in g.items()}
                if any(v is None for v in Ls.values()): continue
                ms = {k: mid(v) for k, v in Ls.items()}
                ups = [k for k, m in ms.items() if m >= 0.5]
                if len(ups) not in (0, 3): continue
                side = "yes" if ups else "no"
                strong = [k for k, m in ms.items() if (m if side == "yes" else 1 - m) >= lean]
                if len(strong) < 2: continue
                k = min(g, key=lambda k: abs(ms[k] - 0.5))
                a = M.asks(Ls[k])[side]
                if 0.50 <= a <= 0.65:
                    p, r = M.hold(g[k], side, a); rows.append((end, p, r))
                break
        yield f"all three coins lean the same way (2+ at {int(lean*100)}c+), buy the one nearest 50c at 50-65c", rows
