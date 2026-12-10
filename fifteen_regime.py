#!/usr/bin/env python3
"""Quiet / choppy day filters for the 15-minute bets (Mel, Dec 8 10:03: "Can the bot take into account a more quiet or choppy
day with something like volume?"). Kalshi's settled BTC/ETH/SOL 15-minute markets of the last DAYS days, the bid/ask quoted
each minute, Coinbase 1-minute price AND volume. Regime measures at the moment of the bet:
  * volume: last 60 min of volume vs the median 60-min volume of the past day
  * volatility: typical 1-min move over the last 60 min vs over the past day
  * trend efficiency: net 60-min move / sum of all 1-min moves (near 0 = choppy, near 1 = clean trend)
Each is cut into low / middle / high thirds, with the cut points set on the FIRST half of the days only (no peeking).
What is tried, for the bot's own entry (first 5c+ edge) and the 45-55c version:
  * skip bets in the low third (quiet / choppy) or the high third
  * shrink the model halfway toward Kalshi's price in the low third (bet only if a 5c edge is left)
  * in the low third, fade 15-min momentum instead (buy the side against a 1+ typical move, priced 25-75c)
A rule counts only if avg > 0, t >= 2, n >= 100 and both halves positive. Taker fee in. Per contract, cents. PAPER research."""
import json, math, os, time, urllib.request, datetime as dt
import fifteen as F

DAYS = int(os.environ.get("STUDY_DAYS", "30"))


def stats(xs):
    n = len(xs); mu = sum(xs) / n if n else 0
    sd = (sum((x - mu) ** 2 for x in xs) / (n - 1)) ** 0.5 if n > 1 else 0
    return {"n": n, "avg": round(mu * 100, 2), "t": round(mu / sd * math.sqrt(n), 2) if sd else None,
            "win": round(sum(1 for x in xs if x > 0) / n, 3) if n else None}


def hist(sym, days):
    end = dt.datetime.now(dt.timezone.utc).replace(second=0, microsecond=0); out = {}; t = end
    while t > end - dt.timedelta(days=days):
        s = t - dt.timedelta(minutes=300)
        req = urllib.request.Request(f"https://api.exchange.coinbase.com/products/{sym}/candles?granularity=60&start={s.isoformat()}&end={t.isoformat()}",
                                     headers={"Accept": "application/json", "User-Agent": "paper-trading-bot"})
        rows = []
        for k in range(4):
            try:
                with urllib.request.urlopen(req, timeout=15) as r: rows = json.load(r); break
            except Exception: time.sleep(1 + k)
        for ts, _l, _h, _o, c, v, *_ in rows: out[int(ts)] = (float(c), float(v))
        t = s; time.sleep(0.12)
    return [(dt.datetime.fromtimestamp(k, dt.timezone.utc), *out[k]) for k in sorted(out)]


def load():
    now = dt.datetime.now(dt.timezone.utc); wins = []
    for sym, series in F.SERIES.items():
        try: bars = hist(sym, DAYS + 2)
        except Exception as e: print(sym, e); continue
        at = {t.replace(second=0, microsecond=0): i for i, (t, _, _) in enumerate(bars)}
        closes = [c for _, c, _ in bars]; vols = [v for _, _, v in bars]
        markets, cursor = [], ""
        while True:
            r = F.get(f"/markets?series_ticker={series}&status=settled&limit=1000" + (f"&cursor={cursor}" if cursor else ""))
            markets += r.get("markets", []); cursor = r.get("cursor") or ""
            oldest = min((m.get("close_time") or "9") for m in r.get("markets", [])) if r.get("markets") else ""
            if not cursor or oldest < (now - dt.timedelta(days=DAYS)).isoformat(): break
        for m in markets:
            try: end = dt.datetime.fromisoformat(m["close_time"].replace("Z", "+00:00"))
            except Exception: continue
            start = end - dt.timedelta(minutes=15)
            if start < now - dt.timedelta(days=DAYS) or m.get("result") not in ("yes", "no"): continue
            try:
                cs = F.get(f"/series/{series}/markets/{m['ticker']}/candlesticks?start_ts={int(start.timestamp())}&end_ts={int(end.timestamp())}&period_interval=1").get("candlesticks", [])
                time.sleep(0.08)
            except Exception: continue
            by = {x.get("end_period_ts"): x for x in cs}
            i0 = at.get(start - dt.timedelta(minutes=1))
            target = F.f(m.get("floor_strike")) or (closes[i0] if i0 is not None else None)
            if not target: continue
            looks = {}
            for mm in range(2, int(os.environ.get("LOOK_LAST_MIN", "12")) + 1):
                t = start + dt.timedelta(minutes=mm); j = at.get(t - dt.timedelta(minutes=1)); c = by.get(int(t.timestamp()))
                if j is None or j < 1500 or not c: continue
                ya = F.f((c.get("yes_ask") or {}).get("close_dollars")); yb = F.f((c.get("yes_bid") or {}).get("close_dollars"))
                if ya is None or yb is None or ya <= 0: continue
                cl = closes[:j + 1]; p = cl[-1]
                r60 = [abs(math.log(b / a)) for a, b in zip(cl[-61:-1], cl[-60:])]
                rday = sorted(abs(math.log(b / a)) for a, b in zip(cl[-1441:-1], cl[-1440:]))
                s60 = sorted(r60)[30]; sday = max(rday[720], 1e-6)
                hv = [sum(vols[j - k * 60 - 59:j - k * 60 + 1]) for k in range(24)]
                volr = hv[0] / max(sorted(hv)[12], 1e-9)
                eff = abs(math.log(p / cl[-61])) / max(sum(r60), 1e-9)
                sig = max(s60 * 1.4826, 1e-5)
                pm, _ = F.model(cl, target, 15 - mm)
                looks[mm] = {"pm": pm, "m15": math.log(p / cl[-16]) / (sig * math.sqrt(15)), "volume": volr, "volatility": s60 / sday,
                             "efficiency": eff, "s60": s60, "sig": sig, "m60": math.log(p / cl[-61]),
                             "r1": math.log(p / cl[-2]), "r3": math.log(p / cl[-4]), "dist": math.log(p / target),
                             "sig15": (sum(x * x for x in [math.log(b / a) for a, b in zip(cl[-16:-1], cl[-15:])]) / 15) ** 0.5,
                             "kvol": F.f(c.get("volume_fp") or c.get("volume")) or 0.0, "spread": ya - yb, "ask": {"yes": ya, "no": 1 - yb}, "mid": (ya + yb) / 2}
            wins.append({"end": end.isoformat(), "result": m["result"], "looks": looks})
    wins.sort(key=lambda w: w["end"]); return now, wins


def edge(prob, a): return prob - a - F.fee(a)


def first_entry(w, kind, shrink=None):
    """shrink = (measure, low_cut): in the low third, pull the model halfway to Kalshi's mid before looking for the 5c edge."""
    for mm in range(2, 13):
        L = w["looks"].get(mm)
        if not L: continue
        pm = L["pm"]
        if shrink and L[shrink[0]] <= shrink[1]: pm = (pm + L["mid"]) / 2
        s = max(("yes", "no"), key=lambda s: edge(pm if s == "yes" else 1 - pm, L["ask"][s])); a = L["ask"][s]
        if edge(pm if s == "yes" else 1 - pm, a) < F.EDGE_MIN or not 0.02 <= a <= 0.98: continue
        if kind == "45-55c" and not 0.45 <= a <= 0.55: continue
        return L, s, a
    return None


def pnl(w, s, a): return (1.0 if w["result"] == s else 0.0) - a - F.fee(a)


def run():
    now, wins = load()
    cut = wins[len(wins) // 2]["end"] if wins else ""
    first = [w for w in wins if w["end"] < cut]
    cuts = {}
    for k in ("volume", "volatility", "efficiency"):
        xs = sorted(L[k] for w in first for L in w["looks"].values())
        cuts[k] = (xs[len(xs) // 3], xs[2 * len(xs) // 3]) if xs else (0, 0)
    res = {}
    def add(name, rows):
        xs = [x for _, x in rows]; h1 = [x for w, x in rows if w["end"] < cut]; h2 = [x for w, x in rows if w["end"] >= cut]
        s = stats(xs); s["half1"] = stats(h1)["avg"]; s["half2"] = stats(h2)["avg"]
        s["passed"] = bool(s["n"] >= 100 and s["avg"] > 0 and (s["t"] or 0) >= 2 and s["half1"] > 0 and s["half2"] > 0)
        res[name] = s
    for kind in ("first 5c edge", "45-55c"):
        base = [(w, first_entry(w, kind)) for w in wins]; base = [(w, e) for w, e in base if e]
        add(f"{kind}: no filter", [(w, pnl(w, s, a)) for w, (L, s, a) in base])
        for k, (lo, hi) in cuts.items():
            add(f"{kind}: {k} low third only", [(w, pnl(w, s, a)) for w, (L, s, a) in base if L[k] <= lo])
            add(f"{kind}: {k} middle third only", [(w, pnl(w, s, a)) for w, (L, s, a) in base if lo < L[k] <= hi])
            add(f"{kind}: {k} high third only", [(w, pnl(w, s, a)) for w, (L, s, a) in base if L[k] > hi])
            add(f"{kind}: skip {k} low third", [(w, pnl(w, s, a)) for w, (L, s, a) in base if L[k] > lo])
            sh = [(w, first_entry(w, kind, (k, lo))) for w in wins]
            add(f"{kind}: shrink model toward Kalshi price when {k} is low", [(w, pnl(w, s, a)) for w, e in sh if e for L, s, a in [e]])
    for k, (lo, hi) in cuts.items():
        for z in (1.0, 1.5):
            rows = []
            for w in wins:
                for mm in range(2, 13):
                    L = w["looks"].get(mm)
                    if not L or L[k] > lo or abs(L["m15"]) < z: continue
                    s = "no" if L["m15"] > 0 else "yes"; a = L["ask"][s]
                    if 0.25 <= a <= 0.75: rows.append((w, pnl(w, s, a)))
                    break
            add(f"fade 15-min momentum ({z}+ typical moves) when {k} is low", rows)
    out = {"generated": now.strftime("%Y-%m-%d %H:%M UTC"), "days": DAYS, "windows": len(wins), "versions": len(res),
           "cuts": {k: [round(x, 3) for x in v] for k, v in cuts.items()},
           "passed": [k for k, v in res.items() if v["passed"]],
           "rules": dict(sorted(res.items(), key=lambda kv: -kv[1]["avg"]))}
    print(json.dumps({k: v for k, v in out.items() if k != "rules"}, indent=1))
    for k, v in out["rules"].items(): print(k, v)
    json.dump(out, open(os.path.join(F.HERE, "fifteen_regime.json"), "w"), indent=1)


if __name__ == "__main__":
    run()
