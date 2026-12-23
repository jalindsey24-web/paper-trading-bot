"""Pipeline wave 17 (Claude, Dec 23; Mel: "use the same type of strategy but with adjustments for more volume as there
is during the day"). Daytime = windows ending 08:00-23:45 UTC (outside the live Asia-hours rule). Contract 25-75c,
first qualifying minute 2-12, hold to settlement, taker fee + slip.
- hour-relative quiet: fade 1.5+ typical 15-min moves when Coinbase volume is below that coin's normal for that UTC
  hour (median of the previous 14 days) instead of below the 24-hour normal;
- failed breakout: 15-min move 1.5+ typical, price pushed to a new 5-min extreme, then the last minute turned back and
  price sits half a typical move off that extreme; fade;
- volume climax: busy hour (volume 1.5x+ normal), move 2+ typical, last minute turned back, volume now fading
  (below its level 3 minutes earlier); fade;
- volume building: move 1.5+ typical, volume up 10%+ over 3 minutes, last minute still with the move; FOLLOW;
- hour-scaled VWAP: price 2x+ further from the day's VWAP than usual for that coin and hour (14 days) in the move's
  direction, move 1.5+ typical; fade."""
import bisect, datetime as dt, math
import fifteen_rr3 as M


def _hour_median(wins, key):
    hist = {}
    for w in wins:
        L = w["looks"].get(7)
        if L and L.get(key) is not None:
            e = dt.datetime.fromisoformat(w["end"]); hist.setdefault((w["sym"], e.hour), []).append((e, abs(L[key])))
    out = {}
    for xs in hist.values():
        xs.sort(); ts = [x[0] for x in xs]
        for i, (e, _) in enumerate(xs):
            j = bisect.bisect_left(ts, e - dt.timedelta(days=14))
            prev = sorted(v for _, v in xs[j:i])
            if len(prev) >= 10: out[e.isoformat()] = prev[len(prev) // 2]
    return out


def versions(wins):
    hsv = {}
    for w in wins:  # keep per-coin separation: key by (sym, end)
        pass
    by_sym = {}
    for w in wins: by_sym.setdefault(w["sym"], []).append(w)
    sv_n, vw_n = {}, {}
    for s, ws in by_sym.items():
        for k, v in _hour_median(ws, "sv").items(): sv_n[(s, k)] = v
        for k, v in _hour_median(ws, "vwd").items(): vw_n[(s, k)] = v
    day = lambda w: dt.datetime.fromisoformat(w["end"]).hour >= 8
    z = lambda L: L["m15"] / (L["sig"] * math.sqrt(15))
    ok = lambda L: L and L.get("sig") and L.get("m15") is not None and L.get("sv") is not None and L.get("r1") is not None
    fade = lambda L: "no" if L["m15"] > 0 else "yes"
    follow = lambda L: "yes" if L["m15"] > 0 else "no"

    def run(pick):
        rows = []
        for w in wins:
            if not day(w): continue
            for mm in range(2, 13):
                L = w["looks"].get(mm)
                if not ok(L): continue
                s = pick(w, L, w["looks"].get(mm - 3))
                if s is None: continue
                a = M.asks(L)[s]
                if 0.25 <= a <= 0.75: p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                break
        return rows

    def hour_quiet(w, L, P):
        n = sv_n.get((w["sym"], w["end"]))
        return fade(L) if n and abs(z(L)) >= 1.5 and L["sv"] < n else None

    def failed_breakout(w, L, P):
        zz = z(L)
        if abs(zz) < 1.5 or L.get("hi5") is None: return None
        half = 0.5 * L["sig"]
        if zz > 0 and L["r1"] < 0 and L["hi5"] - L["d"] >= half: return "no"
        if zz < 0 and L["r1"] > 0 and L["d"] - L["lo5"] >= half: return "yes"
        return None

    def climax(w, L, P):
        zz = z(L)
        if abs(zz) < 2 or L["sv"] < 1.5 or not ok(P) or L["sv"] >= P["sv"]: return None
        return fade(L) if L["r1"] * zz < 0 else None

    def building(w, L, P):
        zz = z(L)
        if abs(zz) < 1.5 or not ok(P) or L["sv"] < 1.10 * P["sv"]: return None
        return follow(L) if L["r1"] * zz > 0 else None

    def vwap_hour(w, L, P):
        n = vw_n.get((w["sym"], w["end"]))
        zz = z(L)
        if not n or L.get("vwd") is None or abs(zz) < 1.5 or L["vwd"] * zz <= 0: return None
        return fade(L) if abs(L["vwd"]) >= 2 * n else None

    yield "daytime: fade 1.5+ moves when volume is below that hour's normal", run(hour_quiet)
    yield "daytime: fade a failed breakout of the 5-min high/low", run(failed_breakout)
    yield "daytime: fade a volume-climax move once volume starts fading", run(climax)
    yield "daytime: follow a 1.5+ move while volume keeps building", run(building)
    def building_fade(w, L, P):
        r = building(w, L, P)
        return None if r is None else ("no" if r == "yes" else "yes")

    yield "daytime: FADE a 1.5+ move while volume keeps building (added after the follow version lost)", run(building_fade)
    yield "daytime: fade when price is 2x further from VWAP than usual for that hour", run(vwap_hour)
