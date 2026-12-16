"""Pipeline wave 2 (research agent, Dec 15 15:25 UTC). All hold to settlement, taker fee + slip.
1. streak fade: after 3+ same results in a row for the coin, buy the other side at minute 2 (ask <= 50c, spot near strike)
   (degenhedge.com/research/are-kalshi-bitcoin-15-minute-markets-rigged: 3-streak continued only 46.5%)
2. ETH/SOL lagging BTC in the same window: BTC's mid 80c+ one way, the alt's same-direction ask 45-60c, alt spot near strike
   (strike15.com: ETH/SOL settle with BTC 84%/80%)
3. Kalshi contract momentum: mid moved 12c+ over 2 minutes, spot not reversing, buy that side at 55-78c
4. late quiet-hour favorite: minutes 12-13, weekend or 00-12 UTC weekday, spot clearly one side, that side still 55-70c"""
import math, datetime as dt
import fifteen_rr3 as M


def mid(L): return (L["ya"] + L["yb"]) / 2


def versions(wins):
    sgn = lambda s: 1 if s == "yes" else -1
    # 1. streaks
    for k in (3, 4):
        for band in (0.50, 0.45):
            rows, hist = [], {}
            for w in wins:
                h = hist.setdefault(w["sym"], [])
                if len(h) >= k and len(set(h[-k:])) == 1:
                    L = w["looks"].get(2)
                    if L:
                        s = "no" if h[-1] == "yes" else "yes"; a = M.asks(L)[s]
                        if a <= band and abs(L["d"]) < 0.5 * L["sig"]:
                            p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                h.append(w["res"])
            yield f"streak fade: after {k}+ same results, minute 2, other side ask <= {int(band*100)}c", rows
    # 2. alt lagging BTC
    by = {}
    for w in wins: by.setdefault(w["end"], {})[w["sym"]] = w
    for hi in (0.80, 0.88):
        for near in (0.3, 0.6):
            rows = []
            for end, g in by.items():
                b = g.get("BTC-USD")
                if not b: continue
                for alt in ("ETH-USD", "SOL-USD"):
                    w = g.get(alt)
                    if not w: continue
                    for mm in range(6, 12):
                        Lb, L = b["looks"].get(mm), w["looks"].get(mm)
                        if not Lb or not L: continue
                        m = mid(Lb)
                        if m >= hi: s = "yes"
                        elif m <= 1 - hi: s = "no"
                        else: continue
                        a = M.asks(L)[s]
                        if 0.45 <= a <= 0.60 and abs(L["d"]) < near * L["sig"] * math.sqrt(15 - mm):
                            p, r = M.hold(w, s, a); rows.append((w["end"], p, r)); break
            yield f"alt lags BTC: BTC mid {int(hi*100)}c+, alt same side 45-60c, alt within {near} remaining moves of strike", rows
    # 3. contract momentum
    for jump in (0.12, 0.18):
        rows = []
        for w in wins:
            for mm in range(4, 11):
                L, P = w["looks"].get(mm), w["looks"].get(mm - 2)
                if not L or not P: continue
                dm = mid(L) - mid(P)
                if abs(dm) < jump: continue
                s = "yes" if dm > 0 else "no"
                if sgn(s) * L["r1"] < 0: continue
                a = M.asks(L)[s]
                if 0.55 <= a <= 0.78:
                    p, r = M.hold(w, s, a); rows.append((w["end"], p, r)); break
        yield f"contract momentum: mid moved {int(jump*100)}c+ in 2 min, spot not reversing, buy at 55-78c", rows
    # 4. late quiet-hour favorite
    for z in (0.6, 1.0):
        for quiet in (True, False):
            rows = []
            for w in wins:
                t = dt.datetime.fromisoformat(w["end"])
                if quiet and not (t.weekday() >= 5 or t.hour < 12): continue
                for mm in (12, 13):
                    L = w["looks"].get(mm)
                    if not L: continue
                    zz = L["d"] / (L["sig"] * math.sqrt(15 - mm))
                    if abs(zz) <= z: continue
                    s = "yes" if zz > 0 else "no"; a = M.asks(L)[s]
                    if 0.55 <= a <= 0.70:
                        p, r = M.hold(w, s, a); rows.append((w["end"], p, r)); break
            yield f"late favorite underpriced: minutes 12-13, spot {z}+ remaining moves past strike, ask 55-70c{', quiet hours only' if quiet else ''}", rows
