"""Pipeline wave 12 (Claude, Dec 22; Mel: "use some indicators and filters on the 15 min too"): indicator-style
filters on the live rule (quiet hour, low Coinbase volume, Asia hours, fade 1.5+ typical 15-min moves, 25-75c), built
from the cached 1-minute fields:
- turn (RSI-style): the last 3 minutes already moved against the 15-min move;
- slowing: the last 5 minutes hold under a third of the 15-min move (momentum fading);
- off the extreme (stochastic-style): price has pulled back half a typical move from its 5-minute high/low;
- thin Kalshi trading: Kalshi volume under its median (12.8k contracts).
Hold to settlement, taker fee + slip."""
import datetime as dt, math
import fifteen_rr3 as M

KV_MED = 12750


def entry(w, filt):
    for mm in range(2, 13):
        L = w["looks"].get(mm)
        if not L or L.get("m15") is None or L.get("vr") is None or not L.get("sig"): continue
        zz = L["m15"] / (L["sig"] * math.sqrt(15))
        if abs(zz) < 1.5 or L["vr"] > 0.90 or L.get("sv") is None or L["sv"] >= 1.0: continue
        if filt == "turn" and not (L.get("r3") is not None and L["r3"] * zz < 0): continue
        if filt == "slow" and not (L.get("r5") is not None and abs(L["r5"]) < abs(L["m15"]) / 3): continue
        if filt == "off" and not (L.get("hi5") is not None and (L["hi5"] - L["d"] if zz > 0 else L["d"] - L["lo5"]) >= 0.5 * L["sig"]): continue
        if filt == "thin" and not (L.get("kv") is not None and L["kv"] < KV_MED): continue
        s = "no" if zz > 0 else "yes"; a = M.asks(L)[s]
        return (s, a) if 0.25 <= a <= 0.75 else None
    return None


def versions(wins):
    names = {"turn": "last 3 min turned against the move", "slow": "last 5 min under a third of the move",
             "off": "pulled back half a typical move from the 5-min extreme", "thin": "Kalshi volume under median"}
    for f, label in names.items():
        rows = []
        for w in wins:
            if dt.datetime.fromisoformat(w["end"]).hour >= 8: continue
            e = entry(w, f)
            if e: p, r = M.hold(w, *e); rows.append((w["end"], p, r))
        yield f"live rule + {label}", rows
