"""Pipeline wave 27 (Claude, Dec 24): on the live rule (quiet hour, low Coinbase volume, Asia hours, fade 1.5+ typical
15-min moves, 25-75c, minutes 2-12, hold), compare the faded side's ask with a plain random-walk fair value (spot vs
strike, the coin's typical 1-min move, minutes left). Does the edge come from Kalshi overpricing the move's side?
- live rule + faded side's ask 5c+ under random-walk fair value;
- live rule + faded side's ask at or above fair value (the edge is mean reversion beyond a random walk)."""
import datetime as dt, math
from statistics import NormalDist
import fifteen_rr3 as M

N = NormalDist()


def versions(wins):
    def run(cond):
        rows = []
        for w in wins:
            if dt.datetime.fromisoformat(w["end"]).hour >= 8: continue
            for mm in range(2, 13):
                L = w["looks"].get(mm)
                if not (L and L.get("sig") and L.get("m15") is not None and L.get("d") is not None and L.get("vr") is not None and L.get("sv") is not None): continue
                z = L["m15"] / (L["sig"] * math.sqrt(15))
                if abs(z) < 1.5 or L["vr"] > 0.90 or L["sv"] >= 1.0: continue
                s = "no" if z > 0 else "yes"
                a = M.asks(L)[s]
                if not 0.25 <= a <= 0.75: continue
                py = N.cdf(L["d"] / (L["sig"] * math.sqrt(15 - mm)))
                fair = py if s == "yes" else 1 - py
                if cond(fair - a): p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                break
        return rows
    yield "live rule + faded side 5c+ under random-walk fair value", run(lambda e: e >= 0.05)
    yield "live rule + faded side at or above random-walk fair value", run(lambda e: e <= 0.0)
