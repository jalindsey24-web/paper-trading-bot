"""Pipeline wave 23 (Claude, Dec 23; daytime search continues). The edge appears when trading is thin (Asia hours,
weekend days). Find thin daytime hours directly: Coinbase volume in the last hour under 0.6x normal (very thin), any
weekday or weekend, windows ending 08-24 UTC. Quiet hour (vr <= 0.90), fade 1.5+ typical 15-min moves, contract 25-75c,
first qualifying minute 2-12, hold to settlement, taker fee + slip.
- very thin daytime: the above;
- very thin daytime + move pushed price away from the day's VWAP."""
import datetime as dt, math
import fifteen_rr3 as M


def versions(wins):
    def run(vw):
        rows = []
        for w in wins:
            if dt.datetime.fromisoformat(w["end"]).hour < 8: continue
            for mm in range(2, 13):
                L = w["looks"].get(mm)
                if not (L and L.get("sig") and L.get("m15") is not None and L.get("vr") is not None and L.get("sv") is not None): continue
                z = L["m15"] / (L["sig"] * math.sqrt(15))
                if abs(z) < 1.5 or L["vr"] > 0.90 or L["sv"] >= 0.6: continue
                if vw and (L.get("vwd") is None or L["vwd"] * z <= 0): continue
                s = "no" if z > 0 else "yes"
                a = M.asks(L)[s]
                if 0.25 <= a <= 0.75: p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                break
        return rows
    yield "very thin daytime: Coinbase volume < 0.6x normal, quiet-hour reversal", run(False)
    yield "very thin daytime + move pushed price away from the day's VWAP", run(True)
