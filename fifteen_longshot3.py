#!/usr/bin/env python3
"""Different ways to spot 15-minute long shots that hit (Mel, Dec 10 11:29: "Can you look for different ways?").
Long shot = buying the side priced under 35c. Real Kalshi BTC/ETH/SOL 15-minute prices, minute by minute (minutes 2-14),
Coinbase 1-minute spot. First qualifying look per window, taker fee in, cents per contract. Families:
  A. lead-lag: spot just jumped toward the long shot (last 1 or 3 min, in typical 1-min moves) but Kalshi has not repriced
  B. Kalshi price action: the long shot's own price rising (market repricing toward it) or a volume spike with the move
  C. fast-volatility model: chance from the last 15 minutes' volatility (Brownian, no drift) vs the ask
  D. late window: minutes 10-14, the long shot within half a typical remaining move of the strike
  E. tight spreads only (good liquidity) for A-C
Funding/liquidation data is not reachable from GitHub Actions (BitMEX/Binance blocked), so not tested.
Pass: n >= 100, avg > 0, t >= 2, both halves positive. PAPER research."""
import json, math, os
os.environ.setdefault("LOOK_LAST_MIN", "14")
import fifteen as F
import fifteen_regime as R


def phi(x): return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def longshots(L, pmax=0.35):
    for s in ("yes", "no"):
        a = L["ask"][s]
        if 0.02 <= a < pmax: yield s, a


def first(w, rule, m0=2, m1=14):
    for mm in range(m0, m1 + 1):
        L = w["looks"].get(mm)
        if not L: continue
        P = w["looks"].get(mm - 1); P2 = w["looks"].get(mm - 2)
        for s, a in longshots(L):
            if rule(L, P, P2, s, a, mm): return s, a
    return None


def run():
    now, wins = R.load()
    cut = wins[len(wins) // 2]["end"] if wins else ""
    vols = sorted(L["kvol"] for w in wins if w["end"] < cut for L in w["looks"].values() if L["kvol"])
    vhi = vols[int(len(vols) * 0.9)] if vols else 1e9
    res = {}
    def add(name, rule, **kw):
        rows = [(w, e) for w in wins for e in [first(w, rule, **kw)] if e]
        rows = [(w, R.pnl(w, s, a)) for w, (s, a) in rows]
        v = [x for _, x in rows]; h1 = [x for w, x in rows if w["end"] < cut]; h2 = [x for w, x in rows if w["end"] >= cut]
        st = R.stats(v); st["half1"] = R.stats(h1)["avg"]; st["half2"] = R.stats(h2)["avg"]
        st["passed"] = bool(st["n"] >= 100 and st["avg"] > 0 and (st["t"] or 0) >= 2 and st["half1"] > 0 and st["half2"] > 0)
        res[name] = st
    sgn = lambda s: 1 if s == "yes" else -1
    mid_s = lambda L, s: L["mid"] if s == "yes" else 1 - L["mid"]
    for tight in (False, True):
        sp = (lambda L: L["spread"] <= 0.02) if tight else (lambda L: True)
        tag = ", spread 2c or less" if tight else ""
        # A. lead-lag
        for k in (1.0, 1.5, 2.0, 3.0):
            add(f"A spot jumped {k}+ typical moves toward it in the last minute, Kalshi not repriced{tag}",
                lambda L, P, P2, s, a, mm, k=k: sp(L) and P and sgn(s) * L["r1"] >= k * L["sig"] and mid_s(L, s) <= mid_s(P, s) + 0.01)
            add(f"A spot moved {k * 1.7:.1f}+ typical moves toward it over 3 min, Kalshi up under 3c{tag}",
                lambda L, P, P2, s, a, mm, k=k: sp(L) and P2 and sgn(s) * L["r3"] >= k * 1.7 * L["sig"] and mid_s(L, s) - mid_s(P2, s) < 0.03)
        # B. Kalshi price action
        for d in (0.03, 0.05, 0.08):
            add(f"B its price rose {d * 100:.0f}c+ over 2 min (repricing toward it){tag}",
                lambda L, P, P2, s, a, mm, d=d: sp(L) and P2 and mid_s(L, s) - mid_s(P2, s) >= d)
            add(f"B its price fell {d * 100:.0f}c+ over 2 min (fade the drop){tag}",
                lambda L, P, P2, s, a, mm, d=d: sp(L) and P2 and mid_s(P2, s) - mid_s(L, s) >= d)
        add(f"B Kalshi volume spike (top 10% minute) with spot moving toward it{tag}",
            lambda L, P, P2, s, a, mm: sp(L) and L["kvol"] >= vhi and sgn(s) * L["r1"] > 0)
        # C. fast-volatility model
        for e in (0.05, 0.10, 0.15):
            def c_rule(L, P, P2, s, a, mm, e=e):
                left = 15 - mm; sg = max(L["sig15"], 1e-6) * math.sqrt(max(left, 0.5))
                p_yes = phi(L["dist"] / sg); p = p_yes if s == "yes" else 1 - p_yes
                return sp(L) and p - a - F.fee(a) >= e
            add(f"C 15-min volatility model says {e * 100:.0f}c+ edge{tag}", c_rule)
    # D. late window
    for m0 in (10, 12):
        for zmax in (0.5, 1.0):
            def d_rule(L, P, P2, s, a, mm, zmax=zmax):
                left = 15 - mm; need = -sgn(s) * L["dist"] / (max(L["sig"], 1e-6) * math.sqrt(max(left, 0.5)))
                return 0 < need <= zmax
            add(f"D minute {m0}+, needs under {zmax} typical remaining moves", d_rule, m0=m0)
    out = {"generated": now.strftime("%Y-%m-%d %H:%M UTC"), "days": R.DAYS, "windows": len(wins),
           "passed": [k for k, v in res.items() if v["passed"]], "rules": dict(sorted(res.items(), key=lambda kv: -kv[1]["avg"]))}
    for k, v in out["rules"].items(): print(k, v)
    json.dump(out, open(os.path.join(F.HERE, "fifteen_longshot3.json"), "w"), indent=1)


if __name__ == "__main__":
    run()
