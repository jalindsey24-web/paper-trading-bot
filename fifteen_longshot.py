#!/usr/bin/env python3
"""Long-shot 15-minute bets (Mel, Dec 8 09:56: "a longshot model under 30c that only places trades with enough time in the
window for price to run in the chosen direction"). Kalshi's settled BTC/ETH/SOL 15-minute markets of the last DAYS days and
the ask it quoted each minute, taker fee in. A bet buys the side priced at or under MAX_PRICE, once per window, at the first
minute that meets the rule:
  * time left: at least L minutes (L = 6, 8, 10, 12)
  * reachable: the move needed to cross the strike is at most Z typical moves over the time left (Z = 0.5, 1.0, 1.5, any)
  * optional: 15-minute momentum already points that way, or the bot's model sees a 5c+ edge on it.
Results are split into the first and second half of the days: a rule counts only if it makes money in BOTH halves and
over all bets with t >= 2 (many versions are tried, so one lucky one is expected). Per contract, cents. PAPER research."""
import json, math, os, time, datetime as dt
import fifteen as F

DAYS = int(os.environ.get("STUDY_DAYS", "30"))
MAX_PRICES = (0.20, 0.30)


def stats(xs):
    n = len(xs); mu = sum(xs) / n if n else 0
    sd = (sum((x - mu) ** 2 for x in xs) / (n - 1)) ** 0.5 if n > 1 else 0
    return {"n": n, "avg": round(mu * 100, 2), "t": round(mu / sd * math.sqrt(n), 2) if sd else None, "win": round(sum(1 for x in xs if x > 0) / n, 3) if n else None}


def run():
    now = dt.datetime.now(dt.timezone.utc)
    wins = []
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
            except Exception: continue
            by = {x.get("end_period_ts"): x for x in cs}
            i0 = at.get(start - dt.timedelta(minutes=1))
            target = F.f(m.get("floor_strike")) or (closes[i0] if i0 is not None else None)
            if not target: continue
            looks = []
            for mm in range(1, 14):
                t = start + dt.timedelta(minutes=mm); j = at.get(t - dt.timedelta(minutes=1)); c = by.get(int(t.timestamp()))
                if j is None or j < 121 or not c: continue
                ya = F.f((c.get("yes_ask") or {}).get("close_dollars")); yb = F.f((c.get("yes_bid") or {}).get("close_dollars"))
                if ya is None or yb is None: continue
                cl = closes[:j + 1]; p = cl[-1]; left = 15 - mm
                rets = sorted(abs(math.log(b / a)) for a, b in zip(cl[-121:-1], cl[-120:]))
                sig = max(rets[len(rets) // 2] * 1.4826, 1e-5)
                z = abs(math.log(p / target)) / (sig * math.sqrt(left))  # typical moves needed to reach the strike
                m15 = math.log(p / cl[-16])
                pm, _ = F.model(cl, target, left)
                looks.append({"mm": mm, "left": left, "z": z, "above": p > target, "m15": m15, "pm": pm, "ask": {"yes": ya, "no": 1 - yb}})
            wins.append({"end": end.isoformat(), "result": m["result"], "looks": looks})
    wins.sort(key=lambda w: w["end"])
    cut = wins[len(wins) // 2]["end"] if wins else ""
    res = {}
    for mp in MAX_PRICES:
        for L in (6, 8, 10, 12):
            for Z in (0.5, 1.0, 1.5, 99):
                for extra in ("none", "momentum agrees", "model sees 5c+ edge"):
                    name = f"under {mp * 100:.0f}c, {L}+ min left, needs <= {'any' if Z == 99 else Z} typical moves, {extra}"
                    a, h1, h2 = [], [], []
                    for w in wins:
                        for lk in w["looks"]:
                            if lk["left"] < L: continue
                            # the long-shot side is the one the price has NOT reached yet
                            side = "no" if lk["above"] else "yes"
                            ask = lk["ask"][side]
                            if not 0.02 <= ask <= mp or lk["z"] > Z: continue
                            d = 1 if side == "yes" else -1
                            if extra == "momentum agrees" and lk["m15"] * d <= 0: continue
                            prob = lk["pm"] if side == "yes" else 1 - lk["pm"]
                            if extra == "model sees 5c+ edge" and prob - ask - F.fee(ask) < 0.05: continue
                            r = (1.0 if w["result"] == side else 0.0) - ask - F.fee(ask)
                            a.append(r); (h1 if w["end"] < cut else h2).append(r); break
                    s = stats(a); s["half1"] = stats(h1)["avg"]; s["half2"] = stats(h2)["avg"]
                    s["passed"] = bool(s["n"] >= 100 and s["avg"] > 0 and (s["t"] or 0) >= 2 and s["half1"] > 0 and s["half2"] > 0)
                    res[name] = s
    out = {"generated": now.strftime("%Y-%m-%d %H:%M UTC"), "days": DAYS, "windows": len(wins), "versions": len(res),
           "passed": [k for k, v in res.items() if v["passed"]],
           "rules": dict(sorted(res.items(), key=lambda kv: -(kv[1]["t"] or -99)))}
    print(json.dumps({k: v for k, v in out.items() if k != "rules"}, indent=1))
    for k, v in list(out["rules"].items())[:15]: print(k, v)
    json.dump(out, open(os.path.join(F.HERE, "fifteen_longshot.json"), "w"), indent=1)


if __name__ == "__main__":
    run()
