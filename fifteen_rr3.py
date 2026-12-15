#!/usr/bin/env python3
"""3:1 payoff 15-minute strategies (Mel, Dec 15: buy cheap Kalshi BTC/ETH/SOL 15-min contracts, risk 1 to make 3+).
Real Kalshi prices: each settled market's 1-minute bid/ask candles (minutes 2-14), Coinbase 1-minute spot. PAPER research.

Concept 1, exhaustion fade (hold to expiry): a fast spot move has pushed one side to 75c+, the move has stalled (last
  minute went the other way) and spot is still within reach of the strike. Buy the cheap side at an ask of 25c or less,
  so a win pays 3x or more the stake. Hold to settlement.
Concept 2, convexity bracket (exit early): buy a 12-25c side while spot is pressing toward the strike with 6+ minutes
  left. Take profit when the bid reaches entry + 3R, stop when the bid falls to entry - R, else settle. Exits are sold at
  the minute's bid (taker), fee charged on both legs.

Costs: Kalshi taker fee (0.07 * p * (1 - p), rounded up to 1c) on every fill plus 1c slippage on every fill.
Passing (Claude's own definition, Mel Dec 15): n >= 200, average net > 0 after costs with t >= 2.5, and both halves of
  the period positive. Goal, reported but not required (Mel 11:53): realized reward:risk >= 3:1 and win rate >= 25%."""
import gzip, json, math, os, time, datetime as dt
import fifteen as F
import fifteen_regime as R

HERE = os.path.dirname(os.path.abspath(__file__))
DAYS = int(os.environ.get("STUDY_DAYS", "60"))
CACHE = os.path.join(HERE, "data", "rr3_windows.json.gz")
SLIP = 0.01


def load():
    now = dt.datetime.now(dt.timezone.utc); wins = []
    for sym, series in F.SERIES.items():
        try: bars = R.hist(sym, DAYS + 2)
        except Exception as e: print(sym, e); continue
        at = {t.replace(second=0, microsecond=0): i for i, (t, _, _) in enumerate(bars)}
        closes = [c for _, c, _ in bars]
        markets, cursor = [], ""
        while True:
            try: r = F.get(f"/markets?series_ticker={series}&status=settled&limit=1000" + (f"&cursor={cursor}" if cursor else ""))
            except Exception as e: print(series, e); time.sleep(3); continue
            markets += r.get("markets", []); cursor = r.get("cursor") or ""
            oldest = min((m.get("close_time") or "9") for m in r.get("markets", [])) if r.get("markets") else ""
            if not cursor or oldest < (now - dt.timedelta(days=DAYS)).isoformat(): break
        print(sym, len(bars), "bars", len(markets), "markets", flush=True)
        for m in markets:
            try: end = dt.datetime.fromisoformat(m["close_time"].replace("Z", "+00:00"))
            except Exception: continue
            start = end - dt.timedelta(minutes=15)
            if start < now - dt.timedelta(days=DAYS) or m.get("result") not in ("yes", "no"): continue
            cs = None
            for k in range(3):
                try:
                    cs = F.get(f"/series/{series}/markets/{m['ticker']}/candlesticks?start_ts={int(start.timestamp())}&end_ts={int(end.timestamp())}&period_interval=1").get("candlesticks", [])
                    break
                except Exception: time.sleep(1 + k)
            time.sleep(0.06)
            if not cs: continue
            by = {x.get("end_period_ts"): x for x in cs}
            i0 = at.get(start - dt.timedelta(minutes=1))
            target = F.f(m.get("floor_strike")) or (closes[i0] if i0 is not None else None)
            if not target: continue
            looks = {}
            for mm in range(2, 15):
                t = start + dt.timedelta(minutes=mm); j = at.get(t - dt.timedelta(minutes=1)); c = by.get(int(t.timestamp()))
                if j is None or j < 200 or not c: continue
                ya = F.f((c.get("yes_ask") or {}).get("close_dollars")); yb = F.f((c.get("yes_bid") or {}).get("close_dollars"))
                if ya is None or yb is None or ya <= 0: continue
                cl = closes[:j + 1]; p = cl[-1]
                r120 = sorted(abs(math.log(b / a)) for a, b in zip(cl[-121:-1], cl[-120:]))
                sig = max(r120[60] * 1.4826, 1e-5)
                looks[mm] = {"ya": ya, "yb": yb, "kv": F.f(c.get("volume_fp") or c.get("volume")) or 0.0, "sig": round(sig, 7),
                             "d": round(math.log(p / target), 7), "r1": round(math.log(p / cl[-2]), 7), "r3": round(math.log(p / cl[-4]), 7),
                             "r5": round(math.log(p / cl[-6]), 7), "hi5": round(math.log(max(cl[-6:]) / target), 7),
                             "lo5": round(math.log(min(cl[-6:]) / target), 7)}
            if looks: wins.append({"sym": sym, "end": end.isoformat(), "res": m["result"], "looks": looks})
    wins.sort(key=lambda w: w["end"])
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    with gzip.open(CACHE, "wt") as fh: json.dump({"generated": now.isoformat(), "days": DAYS, "wins": wins}, fh)
    return wins


def cached():
    with gzip.open(CACHE, "rt") as fh: return json.load(fh)["wins"]


def asks(L): return {"yes": L["ya"], "no": round(1 - L["yb"], 4)}
def bids(L): return {"yes": L["yb"], "no": round(1 - L["ya"], 4)}
def cost(p): return F.fee(p) + SLIP


def hold(w, s, a):
    """Buy side s at ask a, hold to settlement: (net pnl, risk)."""
    risk = a + cost(a)
    return (1.0 if w["res"] == s else 0.0) - risk, risk


def bracket(w, s, a, mm, R_, mult=3):
    """Buy at ask a in minute mm; later minutes: sell at bid if bid >= a + mult*R_ (take profit) or bid <= a - R_ (stop); else settle."""
    paid = a + cost(a)
    for k in range(mm + 1, 15):
        L = w["looks"].get(k)
        if not L: continue
        b = bids(L)[s]
        if b >= a + mult * R_ or b <= a - R_:
            return b - cost(b) - paid, paid - max(a - R_ - cost(a - R_), 0)
    return (1.0 if w["res"] == s else 0.0) - paid, paid - max(a - R_ - cost(a - R_), 0)


def summarize(rows, cut):
    xs = [p for _, p, _ in rows]; n = len(xs)
    if not n: return {"n": 0, "passed": False}
    mu = sum(xs) / n; sd = (sum((x - mu) ** 2 for x in xs) / (n - 1)) ** 0.5 if n > 1 else 0
    wins = [p for p in xs if p > 0]; loss = [-p for p in xs if p <= 0]
    rr = (sum(wins) / len(wins)) / (sum(loss) / len(loss)) if wins and loss else None
    risk = sum(r for _, _, r in rows) / n
    eq = peak = dd = 0.0; streak = mx = 0
    for x in xs:
        eq += x; peak = max(peak, eq); dd = min(dd, eq - peak)
        streak = streak + 1 if x <= 0 else 0; mx = max(mx, streak)
    h1 = [p for e, p, _ in rows if e < cut]; h2 = [p for e, p, _ in rows if e >= cut]
    st = {"n": n, "win": round(len(wins) / n, 3), "rr": round(rr, 2) if rr else None, "avg_c": round(mu * 100, 2),
          "per_dollar_risked": round(mu / risk, 3) if risk else None, "t": round(mu / sd * math.sqrt(n), 2) if sd else None,
          "half1_c": round(sum(h1) / len(h1) * 100, 2) if h1 else None, "half2_c": round(sum(h2) / len(h2) * 100, 2) if h2 else None,
          "max_loss_streak": mx, "max_dd_c": round(dd * 100, 1), "total_c": round(sum(xs) * 100, 1)}
    st["meets_goal"] = bool((rr or 0) >= 3 and st["win"] >= 0.25)
    st["passed"] = bool(n >= 200 and mu > 0 and (st["t"] or 0) >= 2.5 and (st["half1_c"] or 0) > 0 and (st["half2_c"] or 0) > 0)
    return st


def run(wins):
    cut = wins[len(wins) // 2]["end"]
    res = {}
    sgn = lambda s: 1 if s == "yes" else -1

    # Concept 1: exhaustion fade, hold to expiry
    for k in (1.5, 2.5, 3.5):              # size of the 3-minute push, in typical 3-min moves
        for reach in (0.5, 1.0, 1.5):      # cheap side's strike within this many typical remaining moves
            for cap in (0.15, 0.20, 0.25):
                for stall in (True, False):
                    rows = []
                    for w in wins:
                        for mm in range(3, 12):
                            L = w["looks"].get(mm)
                            if not L: continue
                            A = asks(L); sig = L["sig"]; left = 15 - mm
                            s = "yes" if A["yes"] < A["no"] else "no"; a = A[s]
                            if not (0.03 <= a <= cap): continue
                            push = -sgn(s) * L["r3"]                     # spot moved AWAY from the cheap side
                            if push < k * sig * math.sqrt(3): continue
                            if stall and sgn(s) * L["r1"] <= 0: continue  # last minute turned back toward the cheap side
                            if abs(L["d"]) > reach * sig * math.sqrt(left): continue
                            p, r = hold(w, s, a); rows.append((w["end"], p, r)); break
                    res[f"C1 fade: push {k}+ typical 3-min moves{', stalled' if stall else ''}, strike within {reach} remaining moves, ask <= {int(cap * 100)}c"] = summarize(rows, cut)

    # Concept 2: convexity bracket, exit early
    for lo, hi in ((0.12, 0.20), (0.15, 0.25), (0.18, 0.25)):
        for mom in (0.0, 1.0, 2.0):            # spot pressing toward the cheap side over 3 min, typical 3-min moves
            for R_ in (0.03, 0.05, 0.07):
                for mult in (3, 4):
                    rows = []
                    for w in wins:
                        for mm in range(2, 10):    # 6+ minutes left after entry
                            L = w["looks"].get(mm)
                            if not L: continue
                            A = asks(L); s = "yes" if A["yes"] < A["no"] else "no"; a = A[s]
                            if not (lo <= a <= hi) or a - R_ < 0.02: continue
                            if sgn(s) * L["r3"] < mom * L["sig"] * math.sqrt(3): continue
                            p, r = bracket(w, s, a, mm, R_, mult); rows.append((w["end"], p, r)); break
                    res[f"C2 bracket: {int(lo * 100)}-{int(hi * 100)}c, spot pressing {mom}+ typical moves, stop -{int(R_ * 100)}c, target +{int(mult * R_ * 100)}c"] = summarize(rows, cut)

    # baselines: every cheap side, hold
    for cap in (0.10, 0.15, 0.20, 0.25):
        rows = []
        for w in wins:
            for mm in range(3, 12):
                L = w["looks"].get(mm)
                if not L: continue
                A = asks(L); s = "yes" if A["yes"] < A["no"] else "no"; a = A[s]
                if 0.03 <= a <= cap:
                    p, r = hold(w, s, a); rows.append((w["end"], p, r)); break
        res[f"baseline: first cheap side <= {int(cap * 100)}c, hold"] = summarize(rows, cut)

    out = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "windows": len(wins),
           "first": wins[0]["end"], "last": wins[-1]["end"], "versions": len(res),
           "passed": [k for k, v in res.items() if v.get("passed")],
           "rules": dict(sorted(res.items(), key=lambda kv: -(kv[1].get("avg_c") or -1e9)))}
    json.dump(out, open(os.path.join(HERE, "fifteen_rr3.json"), "w"), indent=1)
    for k, v in list(out["rules"].items())[:25]: print(k, v)
    print("passed:", out["passed"])
    return out


if __name__ == "__main__":
    import sys
    run(cached() if "--cached" in sys.argv else load())
