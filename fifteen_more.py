#!/usr/bin/env python3
"""More 15-minute tests on Kalshi's real quotes, fees in (Mel, Dec 7): (1) add to a bet late in the window when the model is
confident it wins, (2) extra indicators as filters on the bot's own entries, (3) bigger stakes on high-confidence bets:
return per dollar by confidence. Same entries as the live bot: the first minute (2-12) with a 5c edge. PAPER research."""
import json, math, os, time, datetime as dt
import fifteen as F

DAYS = int(os.environ.get("STUDY_DAYS", "30"))  # Coinbase 1-minute history goes back further than Yahoo


def stats(xs):
    n = len(xs); mu = sum(xs) / n if n else 0
    sd = (sum((x - mu) ** 2 for x in xs) / (n - 1)) ** 0.5 if n > 1 else 0
    return {"n": n, "avg": round(mu * 100, 2), "t": round(mu / sd * math.sqrt(n), 2) if sd else None}


def run():
    now = dt.datetime.now(dt.timezone.utc)
    base, addon, per_dollar, filt, patient, bands, band_rules = [], {}, {}, {}, {}, {}, {}
    for sym, series in F.SERIES.items():
        try: bars = F.coinbase_hist(sym, DAYS + 1)
        except Exception as e: print(sym, e); continue
        at = {t.replace(second=0, microsecond=0): i for i, (t, _) in enumerate(bars)}
        closes = [c for _, c in bars]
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
            except Exception:
                continue
            by = {x.get("end_period_ts"): x for x in cs}
            i0 = at.get(start - dt.timedelta(minutes=1))
            target = F.f(m.get("floor_strike")) or (closes[i0] if i0 is not None else None)
            if not target: continue
            def look(mm):
                t = start + dt.timedelta(minutes=mm); j = at.get(t - dt.timedelta(minutes=1)); c = by.get(int(t.timestamp()))
                if j is None or j < 121 or not c: return None
                ya = F.f((c.get("yes_ask") or {}).get("close_dollars")); yb = F.f((c.get("yes_bid") or {}).get("close_dollars"))
                if ya is None or yb is None: return None
                p, _ = F.model(closes[:j + 1], target, 15 - mm)
                cl = closes[:j + 1]
                return {"p": p, "ya": ya, "yb": yb, "ask": {"yes": ya, "no": 1 - yb}, "mid": (ya + yb) / 2,
                        "m15": math.log(cl[-1] / cl[-16]), "rsi": F.rsi(cl),
                        "vol": sorted(abs(math.log(b / a)) for a, b in zip(cl[-61:-1], cl[-60:]))[30]}
            looks = {mm: look(mm) for mm in range(1, 14)}
            entry = None
            for mm in range(2, 13):
                L = looks[mm]
                if not L: continue
                opts = [(s, L["p"] if s == "yes" else 1 - L["p"], L["ask"][s]) for s in ("yes", "no")]
                side, prob, ask = max(opts, key=lambda o: o[1] - o[2] - F.fee(o[2]))
                if prob - ask - F.fee(ask) >= F.EDGE_MIN and 0.02 <= ask <= 0.98: entry = (mm, side, prob, ask); break
            # (4) patience (Mel, Dec 7: "look for the best edge not the first"): other entry rules on the same window
            def pick_at(mm):
                L = looks.get(mm)
                if not L: return None
                opts = [(s, L["p"] if s == "yes" else 1 - L["p"], L["ask"][s]) for s in ("yes", "no")]
                sd, pr, ak = max(opts, key=lambda o: o[1] - o[2] - F.fee(o[2]))
                return (mm, sd, pr, ak, pr - ak - F.fee(ak)) if 0.02 <= ak <= 0.98 else None
            picks = {mm: pick_at(mm) for mm in range(2, 13)}
            def first(cond):
                for mm in range(2, 13):
                    x = picks[mm]
                    if x and cond(x): return x
            hist = []
            def record_high(x):
                ok = x[4] >= F.EDGE_MIN and x[1] and all(x[4] >= h for h in hist) and x[0] >= 4
                hist.append(x[4]); return ok
            hist2 = []
            def peaked(x):  # edge was 5c+ last minute and is now no bigger: the edge has stopped growing, take it
                ok = bool(hist2) and hist2[-1] >= F.EDGE_MIN and F.EDGE_MIN <= x[4] <= hist2[-1]
                hist2.append(x[4]); return ok
            rules = {"now: first 5c edge": first(lambda x: x[4] >= F.EDGE_MIN),
                     "first 8c edge": first(lambda x: x[4] >= 0.08), "first 10c edge": first(lambda x: x[4] >= 0.10),
                     "first 15c edge": first(lambda x: x[4] >= 0.15),
                     "wait to minute 5, then first 5c edge": first(lambda x: x[0] >= 5 and x[4] >= F.EDGE_MIN),
                     "wait to minute 7, then first 5c edge": first(lambda x: x[0] >= 7 and x[4] >= F.EDGE_MIN),
                     "wait to minute 5, then first 10c edge": first(lambda x: x[0] >= 5 and x[4] >= 0.10),
                     "5c edge that is the biggest seen so far (from minute 4)": first(record_high),
                     "wait for the edge to stop growing (5c+)": first(peaked),
                     "hindsight: biggest edge of the window (not tradable, upper bound)": max((x for x in picks.values() if x and x[4] >= F.EDGE_MIN), key=lambda x: x[4], default=None)}
            for k, x in rules.items():
                if x: patient.setdefault(k, []).append((1.0 if m["result"] == x[1] else 0.0) - x[3] - F.fee(x[3]))
            if not entry: continue
            mm0, side, prob, ask = entry
            L = looks[mm0]; won = m["result"] == side
            pnl = (1.0 if won else 0.0) - ask - F.fee(ask)
            base.append(pnl)
            # (5) price bands (Mel, Dec 7 12:32: "avoid 45-55c because of uncertainty?")
            band = next(f"{lo}-{hi}c" for lo, hi in ((0, 15), (15, 30), (30, 45), (45, 55), (55, 70), (70, 85), (85, 101)) if lo <= ask * 100 < hi)
            bands.setdefault(band, []).append(pnl)
            for name, lo, hi in (("skip 45-55c", 45, 55), ("skip 40-60c", 40, 60), ("skip under 15c", 0, 15), ("skip over 85c", 85, 101),
                                 ("skip under 15c and over 85c", -1, -1), ("only 30-70c", -2, -2)):
                a = ask * 100
                skip = (a < 15 or a >= 85) if lo == -1 else (not 30 <= a < 70) if lo == -2 else lo <= a < hi
                if not skip: band_rules.setdefault(name, []).append(pnl)
            # (3) return per dollar by the model's confidence in the pick
            b = "under 60%" if prob < 0.6 else "60-75%" if prob < 0.75 else "75-90%" if prob < 0.9 else "90%+"
            per_dollar.setdefault(b, []).append(pnl / (ask + F.fee(ask)))
            # (2) filters: keep the bet only when the indicator agrees
            d = 1 if side == "yes" else -1
            prev = looks.get(mm0 - 2)
            tests = {"15-min momentum agrees": L["m15"] * d > 0,
                     "Kalshi price moved toward the pick (last 2 min)": bool(prev) and (L["mid"] - prev["mid"]) * d > 0,
                     "Kalshi spread 3c or less": L["ya"] - L["yb"] <= 0.03,
                     "1-min RSI not stretched toward the pick (no chasing)": not ((d > 0 and L["rsi"] > 70) or (d < 0 and L["rsi"] < 30)),
                     "calm minute (1-min volatility below median)": None, "busy minute (volatility above median)": None,
                     "model confidence 75%+": prob >= 0.75}
            for k, ok in tests.items():
                if ok is None: continue
                filt.setdefault(k, {"kept": [], "dropped": []})["kept" if ok else "dropped"].append(pnl)
            filt.setdefault("_vol", []).append((L["vol"], pnl))
            # (1) add one more contract late in the window when the model is confident the bet wins
            for name, mins, conf in (("add at 10-13 min if 85%+ sure", range(10, 14), 0.85), ("add at 12-13 min if 90%+ sure", range(12, 14), 0.90),
                                     ("add at 10-13 min if 85%+ sure and still a 5c edge", range(10, 14), 0.85)):
                for mm in mins:
                    if mm <= mm0: continue
                    L2 = looks.get(mm)
                    if not L2: continue
                    p2 = L2["p"] if side == "yes" else 1 - L2["p"]; a2 = L2["ask"][side]
                    if p2 >= conf and a2 <= 0.98 and ("edge" not in name or p2 - a2 - F.fee(a2) >= F.EDGE_MIN):
                        addon.setdefault(name, []).append((1.0 if won else 0.0) - a2 - F.fee(a2)); break
    vols = sorted(v for v, _ in filt.get("_vol", []))
    if vols:
        med = vols[len(vols) // 2]
        filt["calm minute (1-min volatility below median)"] = {"kept": [p for v, p in filt["_vol"] if v < med], "dropped": [p for v, p in filt["_vol"] if v >= med]}
        filt["busy minute (volatility above median)"] = {"kept": [p for v, p in filt["_vol"] if v >= med], "dropped": [p for v, p in filt["_vol"] if v < med]}
    filt.pop("_vol", None)
    out = {"generated": now.strftime("%Y-%m-%d %H:%M UTC"), "days": DAYS, "base": stats(base),
           "patience": {k: stats(v) for k, v in patient.items()},
           "price_bands": {k: stats(v) for k, v in bands.items()}, "price_filters": {k: stats(v) for k, v in band_rules.items()},
           "add_to_winner": {k: stats(v) for k, v in addon.items()},
           "filters": {k: {"kept": stats(v["kept"]), "dropped": stats(v["dropped"])} for k, v in filt.items()},
           "return_per_dollar_by_confidence": {k: stats(v) for k, v in per_dollar.items()}}
    print(json.dumps(out, indent=1))
    json.dump(out, open(os.path.join(F.HERE, "fifteen_more.json"), "w"), indent=1)


if __name__ == "__main__":
    run()
