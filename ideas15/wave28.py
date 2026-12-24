"""Pipeline wave 28 (Claude, Dec 24): coin choice on the live rule (quiet hour, low Coinbase volume, Asia hours,
fade 1.5+ typical 15-min moves, 25-75c, minutes 2-12, hold). BTC is the deepest, most-arbitraged market and was the
weakest coin in the robustness split (Dec 23); ETH and SOL are thinner at night.
- live rule on ETH and SOL only;  - live rule on BTC with a bigger move (2+ typical)."""
import datetime as dt, math
import fifteen_rr3 as M


def versions(wins):
    def run(coins, zmin):
        rows = []
        for w in wins:
            if w["sym"] not in coins or dt.datetime.fromisoformat(w["end"]).hour >= 8: continue
            for mm in range(2, 13):
                L = w["looks"].get(mm)
                if not (L and L.get("sig") and L.get("m15") is not None and L.get("vr") is not None and L.get("sv") is not None): continue
                z = L["m15"] / (L["sig"] * math.sqrt(15))
                if abs(z) < zmin or L["vr"] > 0.90 or L["sv"] >= 1.0: continue
                s = "no" if z > 0 else "yes"
                a = M.asks(L)[s]
                if 0.25 <= a <= 0.75: p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                break
        return rows
    yield "live rule on ETH and SOL only", run({"ETH-USD", "SOL-USD"}, 1.5)
    yield "live rule on BTC with a 2+ typical move", run({"BTC-USD"}, 2.0)
