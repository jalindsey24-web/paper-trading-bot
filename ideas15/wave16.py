"""Pipeline wave 16 (Claude, Dec 23; Mel: "Test if it would work during these hours also" / "Test different versions
of it"): the two live rules outside Asia hours, split into US morning (windows ending 13:00-16:45 UTC, 8 AM-noon ET)
and the rest of the day (08:00-12:45 and 17:00-23:45 UTC), plus two variants for the daytime hours using the other
projects' ideas (graded VWAP distance; move vs that hour's normal). Base: quiet hour, low Coinbase volume, fade
1.5+ typical 15-min moves, contract 25-75c, hold to settlement, taker fee + slip."""
import datetime as dt, importlib.util, math, os
import fifteen_rr3 as M

_s = importlib.util.spec_from_file_location("wave15", os.path.join(os.path.dirname(__file__), "wave15.py"))
_w15 = importlib.util.module_from_spec(_s); _s.loader.exec_module(_w15)


def versions(wins):
    hn = _w15.hour_norm(wins)
    hour = lambda w: dt.datetime.fromisoformat(w["end"]).hour
    us_am = lambda w: 13 <= hour(w) < 17
    rest = lambda w: 8 <= hour(w) < 13 or hour(w) >= 17
    day = lambda w: hour(w) >= 8

    def pick(w, L, mode):
        zz = L["m15"] / (L["sig"] * math.sqrt(15))
        if mode == "hournorm":
            n = hn.get((w["sym"], w["end"]))
            if not n or not 1.5 <= abs(L["m15"]) / n < 3.0: return None
        elif abs(zz) < 1.5: return None
        if mode in ("vwap", "vwapg"):
            if L.get("vwd") is None or L["vwd"] * zz <= 0: return None
            if mode == "vwapg" and abs(L["vwd"]) < L["sig"] * math.sqrt(60): return None
        return "no" if zz > 0 else "yes"

    cfg = {"US morning (8 AM-noon ET)": (us_am, "plain"), "rest of the day outside Asia hours": (rest, "plain"),
           "US morning, away from the day's VWAP": (us_am, "vwap"), "rest of the day, away from the day's VWAP": (rest, "vwap"),
           "all non-Asia hours, 1+ hourly standard move from the day's VWAP": (day, "vwapg"),
           "all non-Asia hours, move 1.5-3x that hour's normal": (day, "hournorm")}
    for name, (f, mode) in cfg.items():
        rows = []
        for w in wins:
            if not f(w): continue
            for mm in range(2, 13):
                L = w["looks"].get(mm)
                if not _w15.base_ok(L): continue
                s = pick(w, L, mode)
                if s is None: continue
                a = M.asks(L)[s]
                if 0.25 <= a <= 0.75: p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                break
        yield f"quiet reversal, low volume, {name}", rows
