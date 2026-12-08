#!/usr/bin/env python3
"""Quiet-market reversal on the metals 15-minute markets (Mel, Dec 8 10:53). Same rule as the live crypto version
(fifteen_fadeq): when the last hour's typical 1-min move is low versus the past day's, bet AGAINST a 15-minute move of 1.5+
typical moves, contract 25-75c, at least 3 minutes left, first qualifying minute per window. Kalshi's settled gold, silver,
copper, platinum and palladium 15-minute markets and the bid/ask quoted each minute, taker fee in; Yahoo 1-minute futures
prices. "Quiet" = the crypto cut (0.90) and, separately, the low third per market set on the first half of the days.
Pass bar as for crypto: n >= 100, avg > 0, t >= 2, both halves positive. Per contract, cents. PAPER research."""
import json, math, os, time, datetime as dt
import fifteen as F
from fifteen_metals import yahoo_hist, MARKETS

DAYS = int(os.environ.get("STUDY_DAYS", "28"))
METALS = ["GC=F", "SI=F", "HG=F", "PL=F", "PA=F"]


def stats(xs):
    n = len(xs); mu = sum(xs) / n if n else 0
    sd = (sum((x - mu) ** 2 for x in xs) / (n - 1)) ** 0.5 if n > 1 else 0
    return {"n": n, "avg": round(mu * 100, 2), "t": round(mu / sd * math.sqrt(n), 2) if sd else None}


def run():
    now = dt.datetime.now(dt.timezone.utc); out = {}; allrows = {}
    for sym in METALS:
        bars = yahoo_hist(sym, DAYS + 2)
        at = {t: i for i, (t, _) in enumerate(bars)}; closes = [c for _, c in bars]
        markets, series = [], None
        for s in MARKETS[sym]:
            cursor = ""
            while True:
                try: r = F.get(f"/markets?series_ticker={s}&status=settled&limit=1000" + (f"&cursor={cursor}" if cursor else ""))
                except Exception as e: print(s, e); break
                ms = r.get("markets", []); markets += [(s, m) for m in ms]; cursor = r.get("cursor") or ""
                oldest = min((m.get("close_time") or "9") for m in ms) if ms else ""
                if not cursor or oldest < (now - dt.timedelta(days=DAYS)).isoformat(): break
        looks = []
        for s, m in markets:
            try: end = dt.datetime.fromisoformat(m["close_time"].replace("Z", "+00:00"))
            except Exception: continue
            start = end - dt.timedelta(minutes=15)
            if start < now - dt.timedelta(days=DAYS) or m.get("result") not in ("yes", "no"): continue
            i0 = at.get(start - dt.timedelta(minutes=1)) or at.get(start)
            if i0 is None: continue
            try:
                cs = F.get(f"/series/{s}/markets/{m['ticker']}/candlesticks?start_ts={int(start.timestamp())}&end_ts={int(end.timestamp())}&period_interval=1").get("candlesticks", [])
                time.sleep(0.08)
            except Exception: continue
            by = {x.get("end_period_ts"): x for x in cs}
            w = []
            for mm in range(2, 13):
                t = start + dt.timedelta(minutes=mm); j = at.get(t - dt.timedelta(minutes=1)); c = by.get(int(t.timestamp()))
                if j is None or j < 1441 or not c: continue
                ya = F.f((c.get("yes_ask") or {}).get("close_dollars")); yb = F.f((c.get("yes_bid") or {}).get("close_dollars"))
                if ya is None or yb is None or ya <= 0: continue
                cl = closes[:j + 1]
                r60 = sorted(abs(math.log(b / a)) for a, b in zip(cl[-61:-1], cl[-60:]))
                rday = sorted(abs(math.log(b / a)) for a, b in zip(cl[-1441:-1], cl[-1440:]))
                if not rday[720] or not r60[30]: continue
                z = math.log(cl[-1] / cl[-16]) / (r60[30] * 1.4826 * math.sqrt(15))
                w.append({"vr": r60[30] / rday[720], "z": z, "ask": {"yes": ya, "no": 1 - yb}})
            looks.append({"end": end.isoformat(), "result": m["result"], "looks": w})
        looks.sort(key=lambda x: x["end"])
        if not looks: out[sym] = {"windows": 0}; continue
        cut = looks[len(looks) // 2]["end"]
        vrs = sorted(L["vr"] for x in looks if x["end"] < cut for L in x["looks"])
        low = vrs[len(vrs) // 3] if vrs else 0
        o = {"windows": len(looks), "low_third_cut": round(low, 3)}
        for name, vmax, zmin in (("quiet (crypto cut 0.90), 1.5+ moves", 0.90, 1.5), ("quiet (own low third), 1.5+ moves", low, 1.5),
                                 ("quiet (crypto cut 0.90), 1.0+ moves", 0.90, 1.0), ("any market, 1.5+ moves", 99, 1.5)):
            rows = []
            for x in looks:
                for L in x["looks"]:
                    if L["vr"] > vmax or abs(L["z"]) < zmin: continue
                    side = "no" if L["z"] > 0 else "yes"; a = L["ask"][side]
                    if not 0.25 <= a <= 0.75: continue
                    rows.append((x["end"], (1.0 if x["result"] == side else 0.0) - a - F.fee(a))); break
            st = stats([r for _, r in rows]); st["half1"] = stats([r for e, r in rows if e < cut])["avg"]; st["half2"] = stats([r for e, r in rows if e >= cut])["avg"]
            st["passed"] = bool(st["n"] >= 100 and st["avg"] > 0 and (st["t"] or 0) >= 2 and st["half1"] > 0 and st["half2"] > 0)
            o[name] = st; allrows.setdefault(name, []).extend(rows)
        out[sym] = o; print(sym, o)
    comb = {}
    for name, rows in allrows.items():
        st = stats([r for _, r in rows]); comb[name] = st
    res = {"generated": now.strftime("%Y-%m-%d %H:%M UTC"), "days": DAYS, "by_market": out, "all_metals": comb,
           "passed": [f"{s}: {k}" for s, o in out.items() for k, v in o.items() if isinstance(v, dict) and v.get("passed")]}
    print(json.dumps(res["all_metals"]), res["passed"])
    json.dump(res, open(os.path.join(F.HERE, "fifteen_quiet_metals.json"), "w"), indent=1)


if __name__ == "__main__":
    run()
