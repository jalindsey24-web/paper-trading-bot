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
    base, addon, per_dollar, filt = [], {}, {}, {}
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
            if not entry: continue
            mm0, side, prob, ask = entry
            L = looks[mm0]; won = m["result"] == side
            pnl = (1.0 if won else 0.0) - ask - F.fee(ask)
            base.append(pnl)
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
           "add_to_winner": {k: stats(v) for k, v in addon.items()},
           "filters": {k: {"kept": stats(v["kept"]), "dropped": stats(v["dropped"])} for k, v in filt.items()},
           "return_per_dollar_by_confidence": {k: stats(v) for k, v in per_dollar.items()}}
    print(json.dumps(out, indent=1))
    json.dump(out, open(os.path.join(F.HERE, "fifteen_more.json"), "w"), indent=1)


if __name__ == "__main__":
    run()
