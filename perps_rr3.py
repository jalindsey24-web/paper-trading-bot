"""3:1 reward-to-risk intraday strategies for Kalshi perpetuals (Mel, Dec 16 2026: "Use this for the perps").

Brief: every trade has a hard stop (1R) and a take-profit of at least 3R, set at entry; flat by end of session; at least 150
trades; win rate >= 25%; realized RR >= 3 and positive expectancy after Kalshi fees, 1-2 ticks of taker slippage and funding.

Two families, built to be uncorrelated (one trend-following, one mean-reverting, different hours):

A  "compression breakout" (crypto: BTC, ETH, SOL; 5-minute bars, UTC day)
   Range = high/low from 00:00 UTC to RANGE_END (07:00 = Asia session, or 13:00 = before the US open).
   Only trade days when the range is tight: width <= C x 14-day daily ATR (C = 0.35 / 0.5 / no filter).
   Entry: first 5-minute close outside the range before 20:00 UTC; market order at the next bar's open. One trade a day.
   Stop: range midpoint ("mid") or the far side of the range ("far"). Optional: only trade with the daily trend (close vs 20-day EMA).
   Target: 3R NET of costs (see below). Time stop: market exit at 23:55 UTC.

B  "liquidity sweep reversal" at the US open (indices S&P 500 / Nasdaq 100 / Russell 2000 RTH, and the three coins)
   Level = prior session's high/low ("pd") or the overnight/pre-open range ("on": crypto 00:00-13:30 UTC; indices first 30 min).
   Between the open (09:30 ET indices, 13:30 UTC crypto) and WINDOW minutes later: price trades through the level by at least
   DEPTH x ATR(5m), then within N bars closes back inside -> fade it at the next bar's open.
   Stop: the sweep's extreme + 0.1 ATR(5m). Target: 3R net. Time stop: 15:55 ET (indices) / 20:55 UTC (crypto).

Costs (Kalshi perps fee table, tier 0, from Jul 2026: taker 0.12% of notional, maker 0.05%; coincodecap.com/kalshi-review):
   entry = market: taker + 2 ticks slippage; stop = market: taker + 2 ticks slippage, filled at the bar's open if it gaps through;
   target = resting limit: maker, filled only if price trades THROUGH it; time-stop = market: taker + 2 ticks.
   Funding: 0.01% charged for each 00/08/16 UTC crossing (stress run: 0.03%). Ticks: modelled as 0.01% of price per tick.
   A bar that touches both stop and target counts as the stop.
   The target is placed so that the NET win is 3x the NET loss at the stop, so realized RR >= 3 holds after costs.

Pass (pre-set before seeing results; all must hold):
   n >= 150; win rate >= 25%; avg win / avg loss >= 3.0; E >= +0.15R after costs; t-stat >= Bonferroni bar for every version
   tested (one-sided 5% / number of versions); first and second half both positive; last third (holdout) E > 0;
   still E > 0 with 0.03% funding and 3 ticks slip; >= 10%/yr at 2% risk per trade (Mel's rule), capped by Kalshi leverage
   and keeping liquidation at least 2x the stop distance away.
"""
import datetime as dt, gzip, json, math, os, statistics as st, sys, time, urllib.request
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "perps_rr3.json")
CACHE = os.path.join(HERE, "data", "perps5m")
NY = ZoneInfo("America/New_York")
UTC = dt.timezone.utc
YEARS = 3
TAKER, MAKER, TICK = 0.0012, 0.0005, 0.0001
MAX_LEV = {"BTC": 5.7, "ETH": 4.3, "SOL": 2.5, "S&P 500": 14.2, "Nasdaq 100": 11.4, "Russell 2000": 8.0}


# ---------------------------------------------------------------- data
def http_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "perps-research/1.0"})
    with urllib.request.urlopen(req, timeout=20) as r: return json.loads(r.read())


def coinbase_5m(sym):
    os.makedirs(CACHE, exist_ok=True); path = os.path.join(CACHE, f"{sym}.json.gz")
    have = {}
    if os.path.exists(path):
        for r in json.load(gzip.open(path, "rt")): have[r[0]] = r
    end = int(time.time()) // 300 * 300; start = end - YEARS * 365 * 86400
    t = max([start] + [max(have) + 300] if have else [start]); n = 0
    while t < end:
        t2 = min(t + 300 * 300, end)
        url = (f"https://api.exchange.coinbase.com/products/{sym}/candles?granularity=300"
               f"&start={dt.datetime.fromtimestamp(t, UTC).isoformat()}&end={dt.datetime.fromtimestamp(t2, UTC).isoformat()}")
        rows = None
        for k in range(5):
            try: rows = http_json(url); break
            except Exception: time.sleep(1 + 2 * k)
        for r in rows or []:  # [time, low, high, open, close, volume]
            have[int(r[0])] = [int(r[0]), float(r[3]), float(r[2]), float(r[1]), float(r[4])]
        t = t2; n += 1; time.sleep(0.11)
    keep = sorted(k for k in have if k >= start)[:-1]
    data = [have[k] for k in keep]
    with gzip.open(path, "wt") as f: json.dump(data, f, separators=(",", ":"))
    print(f"{sym}: {len(data)} 5m bars ({n} requests)", flush=True)
    return [(dt.datetime.fromtimestamp(r[0], UTC), r[1], r[2], r[3], r[4]) for r in data]


def index_5m(instr):
    """Dukascopy 1-minute RTH cache from orb.py -> 5-minute bars (prices unscaled; only ratios matter)."""
    import orb
    rows, cov = orb.load(instr)
    out, cur = [], None
    for t, o, h, l, c in rows:
        lt = t.astimezone(NY)
        if (lt.hour, lt.minute) < (9, 30) or (lt.hour, lt.minute) >= (16, 0): continue
        k = t.replace(minute=t.minute // 5 * 5, second=0)
        if cur and cur[0] == k: cur[2] = max(cur[2], h); cur[3] = min(cur[3], l); cur[4] = c
        else:
            if cur: out.append(tuple(cur))
            cur = [k, o, h, l, c]
    if cur: out.append(tuple(cur))
    print(f"{instr}: {len(out)} 5m bars, coverage {cov:.0%}", flush=True)
    return out


def atr5(bars, n=14):
    out, a = [], None
    for i, b in enumerate(bars):
        tr = b[2] - b[3] if i == 0 else max(b[2], bars[i - 1][4]) - min(b[3], bars[i - 1][4])
        a = tr if a is None else a + (tr - a) / n
        out.append(a)
    return out


def by_day(bars, tz):
    d = {}
    for i, b in enumerate(bars): d.setdefault(b[0].astimezone(tz).date(), []).append(i)
    return d


def daily_stats(bars, days):
    """day -> (prior-day 14 ATR, prior-day close above 20 EMA?, prior-day high, prior-day low)."""
    ks = sorted(days); out = {}; atr = ema = None; prev = None
    for d in ks:
        idx = days[d]; h = max(bars[i][2] for i in idx); l = min(bars[i][3] for i in idx); c = bars[idx[-1]][4]
        if prev: out[d] = (atr, prev[2] > ema if ema else None, prev[0], prev[1])
        tr = h - l if not prev else max(h, prev[2]) - min(l, prev[2])
        atr = tr if atr is None else atr + (tr - atr) / 14
        ema = c if ema is None else ema + (c - ema) * 2 / 21
        prev = (h, l, c)
    return out


# ---------------------------------------------------------------- trade simulation
FUND_HOURS = (0, 8, 16)


def run_trade(bars, i0, side, stop, cutoff, slip_ticks, fund, fk=1.0):
    """Enter at bars[i0] open. Returns net R, or None if the setup is degenerate."""
    if i0 >= len(bars): return None
    TAKER_, MAKER_ = TAKER * fk, MAKER * fk
    e_raw = bars[i0][1]; slip = slip_ticks * TICK
    entry = e_raw * (1 + side * slip)
    dist = side * (entry - stop) / entry
    if dist <= 0.0005: return None  # stop under 0.05%: costs would swamp it
    loss = dist + TAKER_ + slip + TAKER_  # net loss at the stop (entry fee + stop fee + stop slip)
    tgt_dist = 3 * loss + TAKER_ + MAKER_  # net win = 3 x net loss
    tgt = entry * (1 + side * tgt_dist)
    t_in = bars[i0][0]; pnl = None
    for j in range(i0, len(bars)):
        t, o, h, l, c = bars[j]
        if t >= cutoff:
            px = bars[j - 1][4] if j > i0 else o
            pnl = side * (px * (1 - side * slip) - entry) / entry - 2 * TAKER_; t_out = t; break
        hit_stop = l <= stop if side > 0 else h >= stop
        hit_tgt = h > tgt * (1 + TICK) if side > 0 else l < tgt * (1 - TICK)
        if hit_stop:
            px = min(stop, o) if side > 0 else max(stop, o)
            pnl = side * (px * (1 - side * slip) - entry) / entry - 2 * TAKER_; t_out = t; break
        if hit_tgt:
            pnl = tgt_dist - TAKER_ - MAKER_; t_out = t; break
    if pnl is None: return None
    hrs = 0; x = t_in
    while x < t_out:
        x = (x + dt.timedelta(hours=1)).replace(minute=0, second=0)
        if x <= t_out and x.hour in FUND_HOURS: hrs += 1
    pnl -= hrs * fund
    return {"t": t_in.isoformat()[:16], "r": pnl / loss, "dist": dist, "loss": loss}


def fam_a(bars, a5, days, dstat, p, slip, fund, fk=1.0):
    out = []
    for d, idx in sorted(days.items()):
        if d not in dstat or dstat[d][0] is None: continue
        datr, up, _, _ = dstat[d]
        rng = [i for i in idx if bars[i][0].hour < p["range_end"]]
        if len(rng) < p["range_end"] * 10: continue
        hi = max(bars[i][2] for i in rng); lo = min(bars[i][3] for i in rng)
        if p["c"] and (hi - lo) > p["c"] * datr: continue
        cutoff = dt.datetime(d.year, d.month, d.day, 23, 55, tzinfo=UTC)
        for i in idx:
            t = bars[i][0]
            if t.hour < p["range_end"] or t.hour >= 20: continue
            side = 1 if bars[i][4] > hi else -1 if bars[i][4] < lo else 0
            if not side: continue
            if p["trend"] and up is not None and (side > 0) != up: break
            stop = (hi + lo) / 2 if p["stop"] == "mid" else (lo if side > 0 else hi)
            tr = run_trade(bars, i + 1, side, stop, cutoff, slip, fund, fk)
            if tr: tr["side"] = side; out.append(tr)
            break
    return out


def fam_b(bars, a5, days, dstat, p, slip, fund, crypto, fk=1.0):
    out = []
    for d, idx in sorted(days.items()):
        if d not in dstat: continue
        _, _, pdh, pdl = dstat[d]
        if crypto:
            open_t = dt.datetime(d.year, d.month, d.day, 13, 30, tzinfo=UTC)
            cutoff = dt.datetime(d.year, d.month, d.day, 20, 55, tzinfo=UTC)
            pre = [i for i in idx if bars[i][0] < open_t]
            sess = [i for i in idx if bars[i][0] >= open_t]
        else:
            open_t = bars[idx[0]][0]
            cutoff = dt.datetime.combine(d, dt.time(15, 55), NY).astimezone(UTC)
            pre = idx[:6]; sess = idx[6:]
        if not pre or not sess: continue
        if p["level"] == "pd": hi, lo = pdh, pdl
        else: hi = max(bars[i][2] for i in pre); lo = min(bars[i][3] for i in pre)
        end_t = open_t + dt.timedelta(minutes=p["window"])
        swept = None  # (side_to_trade, extreme, bar number)
        for k, i in enumerate(sess):
            t, o, h, l, c = bars[i]
            if t >= end_t and swept is None: break
            a = a5[i - 1] if i else a5[i]
            if swept is None:
                if t >= end_t: break
                if h > hi + p["depth"] * a: swept = [-1, h, k]
                elif l < lo - p["depth"] * a: swept = [1, l, k]
                else: continue
            side, ext, k0 = swept
            ext = max(ext, h) if side < 0 else min(ext, l); swept[1] = ext
            if k - k0 > p["n"]: break
            back = c < hi if side < 0 else c > lo
            if back:
                stop = ext + 0.1 * a if side < 0 else ext - 0.1 * a
                ii = sess[k + 1] if k + 1 < len(sess) else None
                if ii is None: break
                tr = run_trade(bars, ii, side, stop, cutoff, slip, fund, fk)
                if tr: tr["side"] = side; out.append(tr)
                break
    return out


# ---------------------------------------------------------------- scoring
def score(trs, lev_cap, risk=0.02):
    if not trs: return {"n": 0}
    rs = [t["r"] for t in trs]; n = len(rs)
    wins = [r for r in rs if r > 0]; losses = [-r for r in rs if r <= 0]
    m = st.mean(rs); sd = st.pstdev(rs) or 1e-9
    eq = peak = 1.0; mdd_r = cur_r = peak_r = 0.0; streak = mx = 0
    for t in trs:
        # equity fraction lost at the stop; leverage = f / loss, capped at Kalshi's max and so liquidation (~1/lev) is >= 2x the stop
        f = min(risk, lev_cap * t["loss"], t["loss"] / (2 * t["dist"]))
        eq *= 1 + f * t["r"]; peak = max(peak, eq)
        cur_r += t["r"]; peak_r = max(peak_r, cur_r); mdd_r = max(mdd_r, peak_r - cur_r)
        streak = streak + 1 if t["r"] <= 0 else 0; mx = max(mx, streak)
    y0 = dt.datetime.fromisoformat(trs[0]["t"]); y1 = dt.datetime.fromisoformat(trs[-1]["t"])
    yrs = max((y1 - y0).days / 365.25, 0.25)
    h = n // 2; third = n * 2 // 3
    return {"n": n, "win_rate": round(len(wins) / n * 100, 1), "avg_rr": round(st.mean(wins) / st.mean(losses), 2) if wins and losses else None,
            "E_R": round(m, 3), "t": round(m / sd * math.sqrt(n), 2), "pf": round(sum(wins) / sum(losses), 2) if losses else None,
            "mdd_R": round(mdd_r, 1), "max_loss_streak": mx, "first_half_E": round(st.mean(rs[:h]), 3) if h else None,
            "second_half_E": round(st.mean(rs[h:]), 3) if n - h else None, "insample_E": round(st.mean(rs[:third]), 3) if third else None,
            "holdout_E": round(st.mean(rs[third:]), 3) if n - third else None,
            "holdout_t": round(st.mean(rs[third:]) / (st.pstdev(rs[third:]) or 1e-9) * math.sqrt(n - third), 2) if n - third > 1 else None,
            "cagr_2pct": round((eq ** (1 / yrs) - 1) * 100, 1), "trades_per_yr": round(n / yrs), "avg_stop_pct": round(st.mean(t["dist"] for t in trs) * 100, 3)}


def z_bonf(n_tests, alpha=0.05):
    p = alpha / max(n_tests, 1); lo, hi = 0.0, 10.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if 0.5 * math.erfc(mid / math.sqrt(2)) > p: lo = mid
        else: hi = mid
    return hi


def main():
    assets = {}
    for sym, name in (() if os.environ.get("SKIP_CRYPTO") else (("BTC-USD", "BTC"), ("ETH-USD", "ETH"), ("SOL-USD", "SOL"))):
        try: assets[name] = (coinbase_5m(sym), True)
        except Exception as e: print(sym, "failed", e)
    for instr, name in (("USA500IDXUSD", "S&P 500"), ("USATECHIDXUSD", "Nasdaq 100"), ("USSC2000IDXUSD", "Russell 2000")):
        try:
            b = index_5m(instr)
            if b: assets[name] = (b, False)
        except Exception as e: print(instr, "failed", e)
    grid_a = [{"range_end": re, "c": c, "stop": s, "trend": tr} for re in (7, 13) for c in (0.35, 0.5, None)
              for s in ("mid", "far") for tr in (False, True)]
    grid_b = [{"level": lv, "depth": dp, "n": n, "window": w} for lv in ("pd", "on") for dp in (0.0, 0.5)
              for n in (3, 6) for w in (60, 120)]
    rows = []
    for name, (bars, crypto) in assets.items():
        tz = UTC if crypto else NY
        days = by_day(bars, tz); dstat = daily_stats(bars, days); a5 = atr5(bars); cap = MAX_LEV[name]
        fams = ([("A compression breakout", g) for g in grid_a] if crypto else []) + [("B sweep reversal", g) for g in grid_b]
        for fam, p in fams:
            f = (lambda s, fu, fk=1.0: fam_a(bars, a5, days, dstat, p, s, fu, fk)) if fam[0] == "A" else \
                (lambda s, fu, fk=1.0: fam_b(bars, a5, days, dstat, p, s, fu, crypto, fk))
            base = f(2, 0.0001); stress = f(3, 0.0003); gross = f(0, 0.0, 0.0); maker = f(0, 0.0001, MAKER / TAKER)
            sc = score(base, cap); ss = score(stress, cap)
            rows.append({"family": fam, "asset": name, "params": p, **sc, "stress_E": ss.get("E_R"),
                         "gross_E_no_costs": score(gross, cap).get("E_R"), "E_if_all_maker_no_slip": score(maker, cap).get("E_R"), "_daily": {t["t"][:10]: t["r"] for t in base}})
        print(name, "done", flush=True)
    zb = z_bonf(len(rows))
    for r in rows:
        r["pass"] = bool(r["n"] >= 150 and r["win_rate"] >= 25 and (r["avg_rr"] or 0) >= 3 and r["E_R"] >= 0.15 and r["t"] >= zb
                         and r["first_half_E"] > 0 and r["second_half_E"] > 0 and r["holdout_E"] > 0 and (r["stress_E"] or -1) > 0
                         and r["cagr_2pct"] >= 10)
    # best per family chosen on the in-sample 2/3 only, then judged on the holdout
    best = {}
    for fam in ("A compression breakout", "B sweep reversal"):
        cand = [r for r in rows if r["family"] == fam and r["n"] >= 150 * 2 // 3]
        if cand: best[fam] = max(cand, key=lambda r: r["insample_E"])
    corr = None
    if len(best) == 2:
        a, b = (best[k]["_daily"] for k in best); common = sorted(set(a) & set(b))
        if len(common) > 20:
            xa = [a[d] for d in common]; xb = [b[d] for d in common]
            corr = round(st.correlation(xa, xb), 2) if st.pstdev(xa) and st.pstdev(xb) else None
    for r in rows: r.pop("_daily", None)
    rows.sort(key=lambda r: -r["E_R"] if r["n"] else 9)
    res = {"generated": dt.datetime.now(UTC).isoformat()[:16], "versions": len(rows), "bonferroni_t": round(zb, 2),
           "costs": {"taker": TAKER, "maker": MAKER, "slip_ticks": 2, "tick_pct": TICK * 100, "funding_per_8h": 0.0001},
           "passed": [r for r in rows if r["pass"]], "best_in_sample": {k: {kk: vv for kk, vv in v.items() if kk != "_daily"} for k, v in best.items()},
           "best_pair_daily_corr": corr, "all": rows}
    with open(OUT, "w") as f: json.dump(res, f, indent=1)
    print(json.dumps({k: res[k] for k in ("versions", "bonferroni_t", "best_in_sample", "best_pair_daily_corr")}, indent=1))
    print("passed:", len(res["passed"]))
    for r in rows[:15]: print(r["family"][:1], r["asset"], r["params"], r["n"], r["win_rate"], r["avg_rr"], r["E_R"], r["t"], r["holdout_E"], r["stress_E"], r["cagr_2pct"], r["gross_E_no_costs"], r["E_if_all_maker_no_slip"])


if __name__ == "__main__":
    main()
