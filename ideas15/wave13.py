"""Pipeline wave 13 (Claude, Dec 22; Mel said yes to VWAP and EMA filters on the 15-min strategy): the live rule (quiet
hour, low Coinbase volume, Asia hours, fade 1.5+ typical 15-min moves, 25-75c) plus one VWAP/EMA filter each, from the
cache's e9/e20/e50/vw60/vwd fields (price vs EMA / VWAP as log ratios, added Dec 22):
- away from VWAP: the move pushed price away from the day's VWAP (fade back toward it);
- back to VWAP: the move brought price back toward the day's VWAP;
- stretched from the 20-EMA: price 3+ typical 1-min moves past the 20-min EMA in the move's direction;
- against the 50-EMA trend: the move goes against the 50-min EMA (price on the other side of it).
Windows cached before the fields existed are skipped until the cache backfills them. Hold to settlement."""
import datetime as dt, math
import fifteen_rr3 as M


def entry(w, filt):
    for mm in range(2, 13):
        L = w["looks"].get(mm)
        if not L or L.get("m15") is None or L.get("vr") is None or not L.get("sig") or L.get("vwd") is None: continue
        zz = L["m15"] / (L["sig"] * math.sqrt(15))
        if abs(zz) < 1.5 or L["vr"] > 0.90 or L.get("sv") is None or L["sv"] >= 1.0: continue
        if filt == "away" and not L["vwd"] * zz > 0: continue
        if filt == "back" and not L["vwd"] * zz < 0: continue
        if filt == "ema20" and not (L["e20"] * zz > 0 and abs(L["e20"]) >= 3 * L["sig"]): continue
        if filt == "ema50" and not L["e50"] * zz < 0: continue
        s = "no" if zz > 0 else "yes"; a = M.asks(L)[s]
        return (s, a) if 0.25 <= a <= 0.75 else None
    return None


def versions(wins):
    names = {"away": "move pushed price away from the day's VWAP", "back": "move brought price back toward the day's VWAP",
             "ema20": "price stretched 3+ typical moves past the 20-min EMA", "ema50": "move against the 50-min EMA"}
    for f, label in names.items():
        rows = []
        for w in wins:
            if dt.datetime.fromisoformat(w["end"]).hour >= 8: continue
            e = entry(w, f)
            if e: p, r = M.hold(w, *e); rows.append((w["end"], p, r))
        yield f"live rule + {label}", rows
