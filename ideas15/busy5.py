"""Busy-market strategies (Mel, Dec 17 02:48 UTC: "Find a busy market strategy that is effective").
Busy = the 60-min typical move is above 0.90x the day's (vr > 0.90, the opposite of the quiet reversal's filter) or the
typical 1-min move is 0.10%+ (the old busy rule). In busy markets the quiet reversal LOSES (-2.3c on 2,111), so momentum
may carry instead. Hold to settlement, taker fee + slip.
1. follow the 15-min move (1/1.5/2 typical moves), contract 25-75c
2. follow when 15-min and 60-min moves agree
3. Kalshi lagging spot: spot moved 1.5+ typical moves toward a side in the last 3 min, that side still 40-65c
4. late favorite: minutes 10-13, spot 1.5+ remaining typical moves past the strike, favorite 75-92c
5. breakout: spot at a new 5-min high/low beyond the strike side, buy that side 45-70c"""
import math
import fifteen_rr3 as M


def busy(L, kind):
    if kind == "vr": return L.get("vr") is not None and L["vr"] > 0.90
    return L["sig"] >= 0.001


def versions(wins):
    sg = lambda s: 1 if s == "yes" else -1
    for kind in ("vr", "1-min move 0.10%+"):
        tag = "busy by vr > 0.90" if kind == "vr" else "busy by typical 1-min move 0.10%+"
        for z in (1.0, 1.5, 2.0):
            rows = []
            for w in wins:
                for mm in range(2, 13):
                    L = w["looks"].get(mm)
                    if not L or L.get("m15") is None or not busy(L, kind): continue
                    zz = L["m15"] / (L["sig"] * math.sqrt(15))
                    if abs(zz) < z: continue
                    s = "yes" if zz > 0 else "no"; a = M.asks(L)[s]
                    if 0.25 <= a <= 0.75: p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                    break
            yield f"{tag}: follow a {z}+ typical 15-min move, 25-75c", rows
        rows = []
        for w in wins:
            for mm in range(2, 13):
                L = w["looks"].get(mm)
                if not L or L.get("m60") is None or not busy(L, kind): continue
                zz = L["m15"] / (L["sig"] * math.sqrt(15)); z6 = L["m60"] / (L["sig"] * math.sqrt(60))
                if abs(zz) < 1.0 or abs(z6) < 1.0 or (zz > 0) != (z6 > 0): continue
                s = "yes" if zz > 0 else "no"; a = M.asks(L)[s]
                if 0.25 <= a <= 0.75: p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                break
        yield f"{tag}: follow when 15-min and 60-min moves agree (1+ each), 25-75c", rows
        rows = []
        for w in wins:
            for mm in range(4, 13):
                L = w["looks"].get(mm)
                if not L or not busy(L, kind): continue
                if abs(L["r3"]) < 1.5 * L["sig"] * math.sqrt(3): continue
                s = "yes" if L["r3"] > 0 else "no"; a = M.asks(L)[s]
                if 0.40 <= a <= 0.65: p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                break
        yield f"{tag}: Kalshi lagging a 1.5+ typical 3-min spot move, side still 40-65c", rows
        rows = []
        for w in wins:
            for mm in range(10, 14):
                L = w["looks"].get(mm)
                if not L or not busy(L, kind): continue
                zz = L["d"] / (L["sig"] * math.sqrt(15 - mm))
                if abs(zz) < 1.5: continue
                s = "yes" if zz > 0 else "no"; a = M.asks(L)[s]
                if 0.75 <= a <= 0.92: p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                break
        yield f"{tag}: late favorite, spot 1.5+ remaining moves past strike, 75-92c", rows
        rows = []
        for w in wins:
            for mm in range(5, 12):
                L = w["looks"].get(mm)
                if not L or not busy(L, kind): continue
                up = L["d"] > 0 and L["d"] >= L["hi5"] - 1e-9; dn = L["d"] < 0 and L["d"] <= L["lo5"] + 1e-9
                if not (up or dn): continue
                s = "yes" if up else "no"; a = M.asks(L)[s]
                if 0.45 <= a <= 0.70: p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                break
        yield f"{tag}: breakout to a new 5-min high/low on the strike's far side, 45-70c", rows


def _phi(x): return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _zq(p):
    lo, hi = -8.0, 8.0
    for _ in range(60):
        m = (lo + hi) / 2
        if _phi(m) < p: lo = m
        else: hi = m
    return (lo + hi) / 2


_base_versions = versions


def versions(wins):  # noqa: F811  (round 2 from the busy-market research agent, Dec 17)
    yield from _base_versions(wins)
    mid = lambda L: (L["ya"] + L["yb"]) / 2
    # A. favourite while Kalshi still prices more volatility than the market is now showing
    for k in (1.4, 2.0):
        rows = []
        for w in wins:
            for mm in range(6, 13):
                L = w["looks"].get(mm)
                if not L or not busy(L, "vr"): continue
                t = 15 - mm - 2 / 3; m = mid(L)
                if not 0.55 <= m <= 0.95 and not 0.05 <= m <= 0.45: continue
                z = _zq(m)
                if abs(z) < 0.1 or abs(L["d"]) < 1e-7 or (z > 0) != (L["d"] > 0): continue
                implied = abs(L["d"]) / (abs(z) * math.sqrt(t))
                if implied < k * L["sig"]: continue
                s = "yes" if m > 0.5 else "no"; a = M.asks(L)[s]
                fair = _phi(L["d"] / (L["sig"] * math.sqrt(t))); fair = fair if s == "yes" else 1 - fair
                if 0.62 <= a <= 0.88 and fair >= a + M.cost(a) + 0.03:
                    p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                break
        yield f"busy by vr > 0.90: favourite 62-88c while Kalshi's implied volatility is {k}x+ the real one (fair 3c+ over cost)", rows
    # B. fade Kalshi overshoot vs the move spot justifies
    for mult in (1.8, 2.5):
        rows = []
        for w in wins:
            for mm in range(4, 12):
                L, P = w["looks"].get(mm), w["looks"].get(mm - 2)
                if not L or not P or not busy(L, "vr") or L["ya"] - L["yb"] > 0.03: continue
                fn = lambda X, m_: _phi(X["d"] / (X["sig"] * math.sqrt(max(15 - m_ - 2 / 3, 0.3))))
                dfair = fn(L, mm) - fn(P, mm - 2); dact = mid(L) - mid(P)
                if abs(dact) < 0.08 or abs(dact) < mult * abs(dfair) or (dfair != 0 and (dact > 0) != (dfair > 0) and abs(dfair) > 0.02): continue
                s = "no" if dact > 0 else "yes"; a = M.asks(L)[s]
                if 0.25 <= a <= 0.75: p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                break
        yield f"busy by vr > 0.90: fade a Kalshi move of 8c+ that is {mult}x+ what spot justifies, 25-75c", rows
    # C. follow a 1-min jump against the 60-min trend, on a Kalshi volume burst
    rows = []
    for w in wins:
        for mm in range(3, 10):
            J, L = w["looks"].get(mm - 1), w["looks"].get(mm)
            if not J or not L or J.get("m60") is None: continue
            if abs(J["r1"]) < 4 * J["sig"] or (J["r1"] > 0) == (J["m60"] > 0) or abs(J["m60"]) < J["sig"] * math.sqrt(60): continue
            prev = sorted(w["looks"][k]["kv"] for k in w["looks"] if k < mm - 1) or [0]
            if J["kv"] < 3 * max(prev[len(prev) // 2], 1): continue
            s = "yes" if J["r1"] > 0 else "no"; a = M.asks(L)[s]
            if 0.35 <= a <= 0.70: p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
            break
    yield "follow a 4x+ 1-min jump against the 60-min trend on a 3x Kalshi volume burst, enter next minute 35-70c", rows
