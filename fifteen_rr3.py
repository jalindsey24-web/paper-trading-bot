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
ROWS = {}  # version name -> [(window end, net pnl, risk)], read by fifteen_pipeline.py


def spot_volr(vols, j):
    """Coinbase volume of the last 60 min vs the median 60-min volume over the past day (None without a day of bars)."""
    if j < 1440: return None
    hv = [sum(vols[j - k * 60 - 59:j - k * 60 + 1]) for k in range(24)]
    return round(hv[0] / max(sorted(hv)[12], 1e-9), 3)


def spot_moves(cl):
    """15- and 60-minute spot log moves and the 60-min/1-day typical-move ratio (the live quiet-reversal's quiet measure)."""
    out = {"m15": round(math.log(cl[-1] / cl[-16]), 7) if len(cl) > 16 else None,
           "m60": round(math.log(cl[-1] / cl[-61]), 7) if len(cl) > 61 else None, "vr": None}
    if len(cl) > 1441:
        r60 = sorted(abs(math.log(b / a)) for a, b in zip(cl[-61:-1], cl[-60:]))
        rd = sorted(abs(math.log(b / a)) for a, b in zip(cl[-1441:-1], cl[-1440:]))
        out["vr"] = round(r60[30] / max(rd[720], 1e-9), 3)
    return out


def trend_fields(bars, j):
    """Price vs 9/20/50-min EMAs (1-min closes), vs 60-min VWAP and vs VWAP since 00:00 UTC, as log ratios
    (Mel, Dec 22: test VWAP and EMAs as 15-min filters). bars = [(time, close, volume)], j = index of the last closed bar."""
    if j is None or j < 300: return {"e9": None, "e20": None, "e50": None, "vw60": None, "vwd": None}
    p = bars[j][1]; out = {}
    for n in (9, 20, 50):
        a = 2 / (n + 1); e = bars[j - 299][1]
        for k in range(j - 298, j + 1): e += a * (bars[k][1] - e)
        out[f"e{n}"] = round(math.log(p / e), 7)
    pv = sum(c * v for _, c, v in bars[j - 59:j + 1]); vv = sum(v for _, _, v in bars[j - 59:j + 1])
    out["vw60"] = round(math.log(p / (pv / vv)), 7) if vv > 0 else None
    day = bars[j][0].date(); k = j; pv = vv = 0.0
    while k >= 0 and bars[k][0].date() == day: pv += bars[k][1] * bars[k][2]; vv += bars[k][2]; k -= 1
    out["vwd"] = round(math.log(p / (pv / vv)), 7) if vv > 0 else None
    return out


def backfill_trend(wins):
    """Add EMA/VWAP fields to cached windows that predate them (one-time Coinbase refetch per coin)."""
    need = [w for w in wins if any("vwd" not in L for L in w["looks"].values())]
    if not need: return
    now = dt.datetime.now(dt.timezone.utc)
    for sym in {w["sym"] for w in need}:
        first = min(dt.datetime.fromisoformat(w["end"]) for w in need if w["sym"] == sym)
        bars = R.hist(sym, (now - first).total_seconds() / 86400 + 1.5)
        at = {t.replace(second=0, microsecond=0): i for i, (t, _, _) in enumerate(bars)}
        for w in need:
            if w["sym"] != sym: continue
            start = dt.datetime.fromisoformat(w["end"]) - dt.timedelta(minutes=15)
            for mm, L in w["looks"].items(): L.update(trend_fields(bars, at.get(start + dt.timedelta(minutes=int(mm) - 1))))
    print("EMA/VWAP fields added to", len(need), "cached windows")


def backfill_sv(wins):
    """Add spot volume (sv) to cached windows that predate it (Mel, Dec 15: is volume a better quiet-market measure?)."""
    need = [w for w in wins if any("sv" not in L or "m15" not in L for L in w["looks"].values())]
    if not need: return
    now = dt.datetime.now(dt.timezone.utc)
    for sym in {w["sym"] for w in need}:
        first = min(dt.datetime.fromisoformat(w["end"]) for w in need if w["sym"] == sym)
        bars = R.hist(sym, (now - first).total_seconds() / 86400 + 1.5)
        at = {t.replace(second=0, microsecond=0): i for i, (t, _, _) in enumerate(bars)}; vols = [v for _, _, v in bars]
        closes = [c for _, c, _ in bars]
        for w in need:
            if w["sym"] != sym: continue
            start = dt.datetime.fromisoformat(w["end"]) - dt.timedelta(minutes=15)
            for mm, L in w["looks"].items():
                j = at.get(start + dt.timedelta(minutes=int(mm) - 1))
                L["sv"] = spot_volr(vols, j) if j is not None else None
                L.update(spot_moves(closes[max(0, j - 1442):j + 1]) if j is not None else {"m15": None, "m60": None, "vr": None})
    print("spot volume/moves added to", len(need), "cached windows")


def load():
    """Incremental: keeps every window already in the cache and fetches only markets that closed after the cache's last
    window for that coin (full DAYS-day download only when there is no cache)."""
    now = dt.datetime.now(dt.timezone.utc)
    wins = cached() if os.path.exists(CACHE) else []
    try: backfill_sv(wins)
    except Exception as e: print("spot volume backfill failed:", e)
    try: backfill_trend(wins)
    except Exception as e: print("EMA/VWAP backfill failed:", e)
    have = {(w["sym"], w["end"]) for w in wins}
    for sym, series in F.SERIES.items():
        mine = [w["end"] for w in wins if w["sym"] == sym]
        since = dt.datetime.fromisoformat(max(mine)) if mine else now - dt.timedelta(days=DAYS)
        hist_days = min(DAYS + 2, (now - since).total_seconds() / 86400 + 1.2)
        try: bars = R.hist(sym, hist_days)
        except Exception as e: print(sym, e); continue
        at = {t.replace(second=0, microsecond=0): i for i, (t, _, _) in enumerate(bars)}
        closes = [c for _, c, _ in bars]; vols = [v for _, _, v in bars]
        markets, cursor = [], ""
        while True:
            try: r = F.get(f"/markets?series_ticker={series}&status=settled&limit=1000" + (f"&cursor={cursor}" if cursor else ""))
            except Exception as e: print(series, e); time.sleep(3); continue
            markets += r.get("markets", []); cursor = r.get("cursor") or ""
            oldest = min((m.get("close_time") or "9") for m in r.get("markets", [])) if r.get("markets") else ""
            if not cursor or oldest < since.isoformat(): break
        print(sym, len(bars), "bars", len(markets), "markets", flush=True)
        for m in markets:
            try: end = dt.datetime.fromisoformat(m["close_time"].replace("Z", "+00:00"))
            except Exception: continue
            start = end - dt.timedelta(minutes=15)
            if end <= since or (sym, end.isoformat()) in have or m.get("result") not in ("yes", "no"): continue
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
                if j is None or j < 125 or not c: continue
                ya = F.f((c.get("yes_ask") or {}).get("close_dollars")); yb = F.f((c.get("yes_bid") or {}).get("close_dollars"))
                if ya is None or yb is None or ya <= 0: continue
                cl = closes[:j + 1]; p = cl[-1]
                r120 = sorted(abs(math.log(b / a)) for a, b in zip(cl[-121:-1], cl[-120:]))
                sig = max(r120[60] * 1.4826, 1e-5)
                looks[mm] = {"ya": ya, "yb": yb, "kv": F.f(c.get("volume_fp") or c.get("volume")) or 0.0, "sig": round(sig, 7),
                             "d": round(math.log(p / target), 7), "r1": round(math.log(p / cl[-2]), 7), "r3": round(math.log(p / cl[-4]), 7),
                             "r5": round(math.log(p / cl[-6]), 7), "hi5": round(math.log(max(cl[-6:]) / target), 7),
                             "lo5": round(math.log(min(cl[-6:]) / target), 7), "sv": spot_volr(vols, j), **spot_moves(cl[-1443:]), **trend_fields(bars, j)}
            if looks: wins.append({"sym": sym, "end": end.isoformat(), "res": m["result"], "looks": looks}); have.add((sym, end.isoformat()))
    wins.sort(key=lambda w: w["end"])
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    with gzip.open(CACHE, "wt") as fh: json.dump({"generated": now.isoformat(), "days": DAYS, "wins": wins}, fh)
    return wins


def cached():
    with gzip.open(CACHE, "rt") as fh: wins = json.load(fh)["wins"]
    for w in wins: w["looks"] = {int(k): v for k, v in w["looks"].items()}  # JSON turns the minute keys into strings
    return wins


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
                    ROWS[f"C1 fade: push {k}+ typical 3-min moves{', stalled' if stall else ''}, strike within {reach} remaining moves, ask <= {int(cap * 100)}c"] = rows; res[f"C1 fade: push {k}+ typical 3-min moves{', stalled' if stall else ''}, strike within {reach} remaining moves, ask <= {int(cap * 100)}c"] = summarize(rows, cut)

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
                    ROWS[f"C2 bracket: {int(lo * 100)}-{int(hi * 100)}c, spot pressing {mom}+ typical moves, stop -{int(R_ * 100)}c, target +{int(mult * R_ * 100)}c"] = rows; res[f"C2 bracket: {int(lo * 100)}-{int(hi * 100)}c, spot pressing {mom}+ typical moves, stop -{int(R_ * 100)}c, target +{int(mult * R_ * 100)}c"] = summarize(rows, cut)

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
        ROWS[f"baseline: first cheap side <= {int(cap * 100)}c, hold"] = rows; res[f"baseline: first cheap side <= {int(cap * 100)}c, hold"] = summarize(rows, cut)

    out = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "windows": len(wins),
           "first": wins[0]["end"], "last": wins[-1]["end"], "versions": len(res),
           "passed": [k for k, v in res.items() if v.get("passed")],
           "rules": dict(sorted(res.items(), key=lambda kv: -(kv[1].get("avg_c") or -1e9)))}
    json.dump(out, open(os.path.join(HERE, "fifteen_rr3.json"), "w"), indent=1)
    for k, v in list(out["rules"].items())[:25]: print(k, v)
    print("passed:", out["passed"])
    return out


MAKER_FEE = lambda p: math.ceil(0.0175 * p * (1 - p) * 100) / 100


def run2(wins):
    """Round 2, from the research agent's sources (Dec 15): maker entries, high-volatility hours, settlement-averaging
    fair value late in the window, favorites control, reversal after a big previous window."""
    import bisect
    cut = wins[len(wins) // 2]["end"]; res = {}
    sgn = lambda s: 1 if s == "yes" else -1
    phi = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))
    def put(name, rows): ROWS[name] = rows; res[name] = summarize(rows, cut)
    def cheap(L, lo, hi):
        A = asks(L); s = "yes" if A["yes"] < A["no"] else "no"
        return (s, A[s]) if lo <= A[s] <= hi else (None, None)

    # 1. maker entry: rest a bid at the cheap side's bid; filled only if a later minute's ask comes down to it (within 3 min)
    def maker_rows(sig_rule, lo, hi, wait=3):
        rows = []
        for w in wins:
            for mm in range(2, 11):
                L = w["looks"].get(mm)
                if not L: continue
                A = asks(L); s = "yes" if A["yes"] < A["no"] else "no"
                b = bids(L)[s]
                if not (lo <= b <= hi) or not sig_rule(L, s, mm): continue
                filled = any(w["looks"].get(k) and asks(w["looks"][k])[s] <= b for k in range(mm + 1, min(mm + wait, 14) + 1))
                if filled:
                    paid = b + MAKER_FEE(b) + 0.0
                    rows.append((w["end"], (1.0 if w["res"] == s else 0.0) - paid, paid))
                break
            # one attempt per window
        return rows
    rules = {"any": lambda L, s, mm: True,
             "spot pressing 1+ typical moves toward it": lambda L, s, mm: sgn(s) * L["r3"] >= L["sig"] * math.sqrt(3),
             "spot pushed 1.5+ moves away then stalled": lambda L, s, mm: -sgn(s) * L["r3"] >= 1.5 * L["sig"] * math.sqrt(3) and sgn(s) * L["r1"] > 0}
    for nm, f in rules.items():
        for lo, hi in ((0.05, 0.12), (0.12, 0.25)):
            put(f"R2 maker bid, cheap side {int(lo*100)}-{int(hi*100)}c, {nm}, hold", maker_rows(f, lo, hi))

    # trailing 7-day median volatility per coin (for the high-volatility filter)
    hist = {}
    def vol_ratio(w, L):
        h = hist.setdefault(w["sym"], [])
        if len(h) < 300: return None
        xs = sorted(h[-672:]); return L["sig"] / xs[len(xs) // 2]
    def is_wkday_hot(w):
        t = dt.datetime.fromisoformat(w["end"]); return t.weekday() < 5 and t.hour in (13, 14, 15, 16, 0)

    hot = {k: [] for k in ("any hour", "hot hours")}
    late_rows = {e: [] for e in (0.04, 0.08)}
    fav = []
    for w in wins:
        L3 = w["looks"].get(3)
        if L3:
            vr = vol_ratio(w, L3)
            for mm in range(3, 12):
                L = w["looks"].get(mm)
                if not L: continue
                s, a = cheap(L, 0.12, 0.25)
                if s is None: continue
                if vr is not None and vr >= 1.3:
                    p_, r_ = hold(w, s, a); hot["any hour"].append((w["end"], p_, r_))
                    if is_wkday_hot(w): hot["hot hours"].append((w["end"], p_, r_))
                break
            hist.setdefault(w["sym"], []).append(L3["sig"])
        # 4. settlement-averaging fair value, last minutes (11-14)
        for mm in range(11, 15):
            L = w["looks"].get(mm)
            if not L: continue
            t = 15 - mm; se = L["sig"] * math.sqrt(max(t - 2 / 3, 0.1))
            pu = phi(L["d"] / se); A = asks(L)
            done = False
            for e in late_rows:
                for s in ("yes", "no"):
                    pr = pu if s == "yes" else 1 - pu; a = A[s]
                    if 0.03 <= a <= 0.25 and pr - a - F.fee(a) >= e:
                        p_, r_ = hold(w, s, a); late_rows[e].append((w["end"], p_, r_)); done = True; break
            if done: break
        # 2. favorites control: 2-5 min left, ask 75-92c
        for mm in range(10, 14):
            L = w["looks"].get(mm)
            if not L: continue
            A = asks(L); s = "yes" if A["yes"] > A["no"] else "no"
            if 0.75 <= A[s] <= 0.92:
                p_, r_ = hold(w, s, A[s]); fav.append((w["end"], p_, r_)); break
    put("R2 cheap side 12-25c when volatility 1.3x+ its 7-day median, hold", hot["any hour"])
    put("R2 cheap side 12-25c when volatility 1.3x+ AND weekday 13-16/00 UTC, hold", hot["hot hours"])
    for e, rows in late_rows.items(): put(f"R2 averaging-adjusted fair value, minutes 11-14, cheap side <=25c with {int(e*100)}c+ edge, hold", rows)
    put("R2 control: favorite 75-92c with 2-5 min left, hold (not 3:1)", fav)

    # 5. reversal after a big previous window (same coin), first 3 minutes, ask <= 45c (not 3:1)
    prev = {}; moves = {}
    for w in wins:
        last = max(w["looks"]) if w["looks"] else None
        moves.setdefault(w["sym"], []).append(abs(w["looks"][last]["d"]) / w["looks"][last]["sig"] if last else 0)
    thr = {k: sorted(v[:len(v) // 2])[int(len(v) // 2 * 0.9)] for k, v in moves.items() if len(v) > 20}
    rows = []
    for w in wins:
        pw = prev.get(w["sym"]); prev[w["sym"]] = w
        if not pw or not pw["looks"] or w["sym"] not in thr: continue
        Lp = pw["looks"][max(pw["looks"])]
        if abs(Lp["d"]) / Lp["sig"] < thr[w["sym"]]: continue
        s = "no" if Lp["d"] > 0 else "yes"
        for mm in (2, 3):
            L = w["looks"].get(mm)
            if L and asks(L)[s] <= 0.45:
                p_, r_ = hold(w, s, asks(L)[s]); rows.append((w["end"], p_, r_)); break
    put("R2 fade a top-10% previous window move, first 3 min, ask <= 45c (not 3:1)", rows)

    out = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "windows": len(wins),
           "passed": [k for k, v in res.items() if v.get("passed")], "rules": dict(sorted(res.items(), key=lambda kv: -(kv[1].get("avg_c") or -1e9)))}
    json.dump(out, open(os.path.join(HERE, "fifteen_rr3_round2.json"), "w"), indent=1)
    for k, v in out["rules"].items(): print(k, v)
    print("passed:", out["passed"])
    return out


if __name__ == "__main__":
    import sys
    W = cached() if "--cached" in sys.argv else load()
    run(W); run2(W)
