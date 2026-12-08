#!/usr/bin/env python3
"""Scalp-and-flip 15-minute bot (Mel, Dec 8 09:58: "a sorta scalping bot ... willing to close a position in profit if it feels
a switch is coming and get on the side it feels is going to win"). Builds on fifteen_flip.py (sell early / flip: all worse
than holding) with new reversal signals. Kalshi's settled BTC/ETH/SOL 15-minute markets of the last DAYS days and the bid/ask
quoted each minute. Entries: the bot's own rule (first 5c+ edge) or the 45-55c version. Each minute after entry, if the
position is in profit by at least P cents (sell at the bid, fees in) AND the reversal signal fires, it sells; "flip" versions
then buy the other side at its ask (up to 3 switches per window). Every buy and sell pays Kalshi's taker fee and crosses the
spread. Reversal signals:
  * fade: 3-minute momentum turns against the position by 1 typical move
  * cross: price is back on the wrong side of the strike
  * model: the bot's model gives the other side a 5c+ edge at its ask
  * fade+model: both
A version counts only if over all windows avg > 0, t >= 2, n >= 100 and both halves positive. Also shown: cents/window versus
holding the same entries. Per contract, in cents. PAPER research."""
import json, math, os, time, datetime as dt
import fifteen as F

DAYS = int(os.environ.get("STUDY_DAYS", "30"))


def stats(xs):
    n = len(xs); mu = sum(xs) / n if n else 0
    sd = (sum((x - mu) ** 2 for x in xs) / (n - 1)) ** 0.5 if n > 1 else 0
    return {"n": n, "avg": round(mu * 100, 2), "t": round(mu / sd * math.sqrt(n), 2) if sd else None,
            "win": round(sum(1 for x in xs if x > 0) / n, 3) if n else None}


def load():
    now = dt.datetime.now(dt.timezone.utc); wins = []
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
            looks = {}
            for mm in range(1, 15):
                t = start + dt.timedelta(minutes=mm); j = at.get(t - dt.timedelta(minutes=1)); c = by.get(int(t.timestamp()))
                if j is None or j < 121 or not c: continue
                ya = F.f((c.get("yes_ask") or {}).get("close_dollars")); yb = F.f((c.get("yes_bid") or {}).get("close_dollars"))
                if ya is None or yb is None or ya <= 0 or yb < 0: continue
                cl = closes[:j + 1]; p = cl[-1]
                rets = sorted(abs(math.log(b / a)) for a, b in zip(cl[-121:-1], cl[-120:]))
                sig = max(rets[len(rets) // 2] * 1.4826, 1e-5)
                pm, _ = F.model(cl, target, 15 - mm)
                looks[mm] = {"pm": pm, "above": p > target, "m3": math.log(p / cl[-4]) / (sig * math.sqrt(3)), "m15": math.log(p / cl[-16]) / (sig * math.sqrt(15)),
                             "ask": {"yes": ya, "no": 1 - yb}, "bid": {"yes": yb, "no": 1 - ya}}
            wins.append({"end": end.isoformat(), "result": m["result"], "looks": looks})
    wins.sort(key=lambda w: w["end"]); return now, wins


def edge(L, s):
    prob = L["pm"] if s == "yes" else 1 - L["pm"]; a = L["ask"][s]
    return prob - a - F.fee(a)


def entry(w, kind):
    for mm in range(2, 13):
        L = w["looks"].get(mm)
        if not L: continue
        if kind == "reversal":
            if abs(L["m15"]) < 1.0: continue
            s = "no" if L["m15"] > 0 else "yes"; a = L["ask"][s]
            if 0.25 <= a <= 0.75: return mm, s, a
            continue
        s = max(("yes", "no"), key=lambda s: edge(L, s)); a = L["ask"][s]
        if edge(L, s) < F.EDGE_MIN or not 0.02 <= a <= 0.98: continue
        if kind == "45-55c" and not 0.45 <= a <= 0.55: continue
        if kind == "15c+" and edge(L, s) < 0.15: continue
        return mm, s, a
    return None


def signal(L, s, kind):
    other = "no" if s == "yes" else "yes"; d = 1 if s == "yes" else -1
    fade = L["m3"] * d <= -1.0
    cross = L["above"] != (s == "yes")
    mod = edge(L, other) >= 0.05
    return {"fade": fade, "cross": cross, "model": mod, "fade+model": fade and mod, "none": True}[kind]


def play(w, e, P, sig, flip, rel=None):
    """rel: sell only when the bid (after its fee) is at least rel x what was paid, e.g. 1.5 = up 50%+."""
    mm0, s, a = e; pnl = -a - F.fee(a); switches = 0
    for mm in range(mm0 + 1, 15):
        L = w["looks"].get(mm)
        if not L: continue
        b = L["bid"][s]
        if rel is not None:
            if b - F.fee(b) < rel * (a + F.fee(a)) or not signal(L, s, sig): continue
        elif b - F.fee(b) - a - F.fee(a) < P or not signal(L, s, sig): continue
        pnl += b - F.fee(b); switches += 1
        if not flip: return pnl
        s = "no" if s == "yes" else "yes"; a = L["ask"][s]
        if not 0.02 <= a <= 0.98 or switches > 3: return pnl
        pnl += -a - F.fee(a)
    return pnl + (1.0 if w["result"] == s else 0.0)


def run():
    now, wins = load()
    cut = wins[len(wins) // 2]["end"] if wins else ""
    res = {}
    for kind in ("first 5c edge", "45-55c", "15c+", "reversal"):
        es = [(w, entry(w, kind)) for w in wins]; es = [(w, e) for w, e in es if e]
        hold = [play(w, e, 9, "fade", False) for w, e in es]
        res[f"{kind}: hold to the end"] = stats(hold) | {"vs_hold": 0.0}
        for rel in (1.5, 2.0):
            for sig in ("none", "fade", "cross", "model"):
                xs = [play(w, e, 0, sig, False, rel) for w, e in es]
                h1 = [x for (w, _), x in zip(es, xs) if w["end"] < cut]; h2 = [x for (w, _), x in zip(es, xs) if w["end"] >= cut]
                diff = [x - y for x, y in zip(xs, hold)]
                s_ = stats(xs); s_["half1"] = stats(h1)["avg"]; s_["half2"] = stats(h2)["avg"]
                s_["vs_hold"] = stats(diff)["avg"]; s_["vs_hold_t"] = stats(diff)["t"]
                s_["passed"] = bool(s_["n"] >= 100 and s_["avg"] > 0 and (s_["t"] or 0) >= 2 and s_["half1"] > 0 and s_["half2"] > 0)
                res[f"{kind}: sell when up {int((rel - 1) * 100)}%+" + ("" if sig == "none" else f" and {sig} signal")] = s_
        for P in (0.0, 0.05, 0.10, 0.20):
            for sig in ("fade", "cross", "model", "fade+model"):
                for flip in (False, True):
                    xs = [play(w, e, P, sig, flip) for w, e in es]
                    h1 = [x for (w, _), x in zip(es, xs) if w["end"] < cut]; h2 = [x for (w, _), x in zip(es, xs) if w["end"] >= cut]
                    diff = [x - y for x, y in zip(xs, hold)]
                    s = stats(xs); s["half1"] = stats(h1)["avg"]; s["half2"] = stats(h2)["avg"]
                    s["vs_hold"] = stats(diff)["avg"]; s["vs_hold_t"] = stats(diff)["t"]
                    s["passed"] = bool(s["n"] >= 100 and s["avg"] > 0 and (s["t"] or 0) >= 2 and s["half1"] > 0 and s["half2"] > 0)
                    res[f"{kind}: {'sell and flip' if flip else 'sell'} when {P * 100:.0f}c+ up and {sig} signal"] = s
    out = {"generated": now.strftime("%Y-%m-%d %H:%M UTC"), "days": DAYS, "windows": len(wins), "versions": len(res),
           "passed": [k for k, v in res.items() if v.get("passed")],
           "rules": dict(sorted(res.items(), key=lambda kv: -(kv[1]["avg"])))}
    print(json.dumps({k: v for k, v in out.items() if k != "rules"}, indent=1))
    for k, v in out["rules"].items(): print(k, v)
    json.dump(out, open(os.path.join(F.HERE, "fifteen_scalp.json"), "w"), indent=1)


if __name__ == "__main__":
    run()
