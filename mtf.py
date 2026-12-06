#!/usr/bin/env python3
"""Multi-timeframe research (the owner, Dec 6 2026: "Can the signals use lower time frame charts also", "Add 5 min timeframe
... for timing entries" on all trades, "use the higher time frames for more swings and the lower for quicker trades").

Three questions, all after costs and with no lookahead (a bar's signal is acted on from the next bar):
  A. Entry timing. On every day the daily trend rule is long or short, the bot has to get in during the next 24 hours.
     Baseline: buy (or sell) at the first 5-minute bar of the day. Timing rules wait for a 5m/15m/1h trigger and fall back to
     the day's last bar if none comes. Score = price improvement versus the baseline, in basis points, in the trade's
     favour. Passes if the mean improvement is positive with t >= 2.5 pooled and positive on every coin.
  B. Quicker trades on lower timeframes (4h, 1h, 15m, 5m): momentum, moving-average cross, 20-bar breakout and break of
     structure, each alone and only in the direction of the daily trend (the classic top-down approach).
  C. Swings on higher timeframes: the daily trend rule with and without weekly-trend agreement.
Pass rule for B and C: t-stat >= 2.5, Sharpe >= 0.5, profitable in both halves after costs. Writes mtf.json.
Data: Coinbase public 5-minute candles (about a year, no key) for crypto; Yahoo hourly (2 years) and daily for everything.
PAPER RESEARCH ONLY. Not financial advice.
"""
import json, math, os, time, datetime as dt, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "mtf.json")
NAMES = {"BTC-USD": "Bitcoin", "ETH-USD": "Ether", "SOL-USD": "Solana", "GC=F": "Gold", "SI=F": "Silver", "HG=F": "Copper"}
COST = {"BTC-USD": 0.001, "ETH-USD": 0.001, "SOL-USD": 0.001, "GC=F": 0.0004, "SI=F": 0.0004, "HG=F": 0.0004}
CRYPTO = ["BTC-USD", "ETH-USD", "SOL-USD"]
DAYS_5M = 365


def http_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "mtf-research/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r: return json.loads(r.read().decode())


def coinbase_5m(sym, days=DAYS_5M):
    """[(utc datetime, open, high, low, close)] oldest first."""
    end = dt.datetime.now(dt.timezone.utc).replace(second=0, microsecond=0)
    end -= dt.timedelta(minutes=end.minute % 5)
    start = end - dt.timedelta(days=days); out = {}
    t = start
    while t < end:
        t2 = min(t + dt.timedelta(minutes=5 * 300), end)
        url = f"https://api.exchange.coinbase.com/products/{sym}/candles?granularity=300&start={t.isoformat()}&end={t2.isoformat()}"
        for k in range(4):
            try: rows = http_json(url); break
            except Exception:
                time.sleep(1 + 2 * k); rows = None
        for r in rows or []:
            ts = dt.datetime.fromtimestamp(r[0], dt.timezone.utc); out[ts] = (ts, float(r[3]), float(r[2]), float(r[1]), float(r[4]))
        t = t2; time.sleep(0.15)
    return [out[k] for k in sorted(out)]


def yahoo(sym, interval, period):
    import yfinance as yf
    h = yf.Ticker(sym).history(period=period, interval=interval, auto_adjust=False)
    return [(ts.to_pydatetime(), float(o), float(hh), float(l), float(c)) for ts, o, hh, l, c in
            zip(h.index, h["Open"], h["High"], h["Low"], h["Close"]) if c == c and c > 0 and hh >= l > 0]


def resample(bars, minutes):
    out, cur, key = [], None, None
    for ts, o, h, l, c in bars:
        k = int(ts.timestamp()) // (minutes * 60)
        if k != key:
            if cur: out.append(tuple(cur))
            key = k; cur = [dt.datetime.fromtimestamp(k * minutes * 60, dt.timezone.utc), o, h, l, c]
        else: cur[2] = max(cur[2], h); cur[3] = min(cur[3], l); cur[4] = c
    if cur: out.append(tuple(cur))
    return out[:-1]  # drop the unfinished last bar


# ------------------------------------------------------------------ indicators
def sma(xs, n):
    out, s = [None] * len(xs), 0.0
    for i, x in enumerate(xs):
        s += x
        if i >= n: s -= xs[i - n]
        if i >= n - 1: out[i] = s / n
    return out


def ema(xs, n):
    out, k, e = [None] * len(xs), 2 / (n + 1), None
    for i, x in enumerate(xs):
        e = x if e is None else e + k * (x - e); out[i] = e if i >= n else None
    return out


def rsi_series(cl, n=14):
    out, g, l = [None] * len(cl), 0.0, 0.0
    for i in range(1, len(cl)):
        d = cl[i] - cl[i - 1]; up, dn = max(d, 0), max(-d, 0)
        if i <= n: g += up / n; l += dn / n
        else: g = (g * (n - 1) + up) / n; l = (l * (n - 1) + dn) / n
        if i >= n: out[i] = 100 - 100 / (1 + g / l) if l else 100
    return out


def bos_series(bars, k=3):
    """+1 after a close above the last confirmed swing high, -1 below the last swing low (confirmed k bars later)."""
    n = len(bars); out = [0] * n; lh = ll = None; d = 0
    for i in range(n):
        p = i - k
        if p >= k:
            if all(bars[p][2] > bars[j][2] for j in range(p - k, p + k + 1) if j != p): lh = bars[p][2]
            if all(bars[p][3] < bars[j][3] for j in range(p - k, p + k + 1) if j != p): ll = bars[p][3]
        c = bars[i][4]
        if lh is not None and c > lh: d = 1
        elif ll is not None and c < ll: d = -1
        out[i] = d
    return out


def daily_trend(daily):
    """The bot's trend rule on daily closes: price vs 200-day average and 63-day momentum agree. {date: -1/0/1}."""
    cl = [b[4] for b in daily]; s = sma(cl, 200); out = {}
    for i in range(len(daily)):
        if s[i] and i >= 63:
            up, mo = cl[i] > s[i], cl[i] > cl[i - 63]
            out[daily[i][0].date()] = 1 if up and mo else -1 if not up and not mo else 0
    return out


def weekly_trend(daily):
    """Weekly close above the 40-week average and above its 10-week average = up. Known at each week's last close."""
    wk = {}
    for b in daily: wk[b[0].date().isocalendar()[:2]] = b
    wb = [wk[k] for k in sorted(wk)]
    cl = [b[4] for b in wb]; s10, s40 = sma(cl, 10), sma(cl, 40); out = {}
    for i in range(len(wb)):
        if s40[i]: out[wb[i][0].date()] = 1 if cl[i] > s40[i] and cl[i] > s10[i] else -1 if cl[i] < s40[i] and cl[i] < s10[i] else 0
    days = sorted(b[0].date() for b in daily); res, cur = {}, 0
    for d in days:
        res[d] = cur
        if d in out: cur = out[d]  # applies from the next day
    return res


# ------------------------------------------------------------------ evaluation
def evaluate(bars, p, cost, per_year, warm=200):
    rs, prev = [], 0
    for i in range(len(bars) - 1):
        r = p[i] * (bars[i + 1][4] / bars[i][4] - 1) - cost * abs(p[i] - prev); prev = p[i]; rs.append(r)
    rs = rs[warm:]; n = len(rs); active = sum(1 for x in p[warm:] if x)
    if n < 200 or active < 40: return {"bars": n, "active_bars": active, "passed": False, "note": "too few"}
    m = sum(rs) / n; sd = (sum((x - m) ** 2 for x in rs) / (n - 1)) ** 0.5 or 1e-12
    h = n // 2; h1, h2 = sum(rs[:h]), sum(rs[h:]); eq = peak = 1.0; dd = 0.0
    for r in rs: eq *= 1 + r; peak = max(peak, eq); dd = min(dd, eq / peak - 1)
    trades = sum(1 for i in range(warm + 1, len(p)) if p[i] and p[i] != p[i - 1])
    out = {"bars": n, "active_bars": active, "trades": trades, "ann_return_pct": round(m * per_year * 100, 1),
           "sharpe": round(m / sd * math.sqrt(per_year), 2), "t_stat": round(m / sd * math.sqrt(n), 2),
           "max_drawdown_pct": round(dd * 100, 1), "first_half_pct": round(h1 * 100, 1), "second_half_pct": round(h2 * 100, 1),
           "total_return_pct": round((eq - 1) * 100, 1)}
    out["passed"] = bool(out["t_stat"] >= 2.5 and out["sharpe"] >= 0.5 and h1 > 0 and h2 > 0)
    return out


def lower_tf_rules(bars, dtrend):
    cl = [b[4] for b in bars]; n = len(bars)
    e20, e50 = ema(cl, 20), ema(cl, 50); bos = bos_series(bars)
    hi20 = [max(b[2] for b in bars[i - 20:i]) if i >= 20 else None for i in range(n)]
    lo20 = [min(b[3] for b in bars[i - 20:i]) if i >= 20 else None for i in range(n)]
    rules = {}
    rules["momentum_48"] = [(1 if cl[i] > cl[i - 48] else -1) if i >= 48 else 0 for i in range(n)]
    rules["ema_20_50"] = [(1 if e20[i] > e50[i] else -1) if e50[i] else 0 for i in range(n)]
    don, d = [0] * n, 0
    for i in range(n):
        if hi20[i] is not None:
            if cl[i] > hi20[i]: d = 1
            elif cl[i] < lo20[i]: d = -1
        don[i] = d
    rules["breakout_20"] = don
    rules["break_of_structure"] = bos
    # daily trend known for each bar: yesterday's (completed) daily signal
    dt_for = []
    for b in bars:
        y = b[0].date() - dt.timedelta(days=1); v = 0
        for back in range(4):
            if (y - dt.timedelta(days=back)) in dtrend: v = dtrend[y - dt.timedelta(days=back)]; break
        dt_for.append(v)
    for k in list(rules):
        rules[k + "_with_daily"] = [x if x and x == dt_for[i] else 0 for i, x in enumerate(rules[k])]
    rules["daily_trend_held"] = dt_for
    return rules


def entry_timing(b5, dtrend):
    """Improvement in bps vs entering at the first 5m bar of the day, for each day with an active daily signal."""
    days = {}
    for b in b5: days.setdefault(b[0].date(), []).append(b)
    b15 = resample(b5, 15); b60 = resample(b5, 60)
    bos15 = dict(zip([b[0] for b in b15], bos_series(b15))); bos5 = dict(zip([b[0] for b in b5], bos_series(b5)))
    r5 = dict(zip([b[0] for b in b5], rsi_series([b[4] for b in b5])))
    e60 = ema([b[4] for b in b60], 20); e60m = {b[0]: e60[i] for i, b in enumerate(b60)}
    res = {k: [] for k in ("pullback_0.5pct_limit", "pullback_1pct_limit", "rsi5m_extreme", "bos15m_with_trend",
                           "bos5m_with_trend", "below_1h_ema20", "wait_4h", "wait_12h")}
    for d, bars in days.items():
        if len(bars) < 280: continue
        side = dtrend.get(d - dt.timedelta(days=1), 0)
        if not side: continue
        base = bars[0][1]  # open of the day's first 5m bar
        last = bars[-1][4]

        def first(cond, limit=None):
            for j, b in enumerate(bars):
                if limit is not None:
                    lv = base * (1 - side * limit)
                    if (side == 1 and b[3] <= lv) or (side == -1 and b[2] >= lv): return lv
                elif cond(j, b) and j + 1 < len(bars): return bars[j + 1][1]
            return last
        px = {
            "pullback_0.5pct_limit": first(None, 0.005),
            "pullback_1pct_limit": first(None, 0.01),
            "rsi5m_extreme": first(lambda j, b: r5.get(b[0]) is not None and (r5[b[0]] < 30 if side == 1 else r5[b[0]] > 70)),
            "bos15m_with_trend": first(lambda j, b: b[0].minute % 15 == 10 and bos15.get(b[0] - dt.timedelta(minutes=10)) == side),
            "bos5m_with_trend": first(lambda j, b: bos5.get(b[0]) == side and j > 0),
            "below_1h_ema20": first(lambda j, b: (lambda e: e is not None and (b[4] < e if side == 1 else b[4] > e))(
                e60m.get(b[0].replace(minute=0) - dt.timedelta(hours=1)))),
            "wait_4h": bars[min(48, len(bars) - 1)][1],
            "wait_12h": bars[min(144, len(bars) - 1)][1],
        }
        for k, p in px.items(): res[k].append(side * (base - p) / base * 1e4)
    out = {}
    for k, v in res.items():
        n = len(v)
        if n < 30: out[k] = {"days": n}; continue
        m = sum(v) / n; sd = (sum((x - m) ** 2 for x in v) / (n - 1)) ** 0.5 or 1e-12
        out[k] = {"days": n, "avg_improvement_bps": round(m, 1), "t_stat": round(m / sd * math.sqrt(n), 2),
                  "better_pct": round(100 * sum(1 for x in v if x > 0) / n)}
    return out


def main():
    res = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "errors": [],
           "entry_timing": [], "lower_tf": [], "higher_tf": [], "pass_rule": "t >= 2.5, Sharpe >= 0.5, both halves profitable after costs"}
    daily = {}
    for s in NAMES:
        try: daily[s] = yahoo(s, "1d", "max")
        except Exception as e: res["errors"].append(f"{s} 1d: {type(e).__name__}")
    trend = {s: daily_trend(b) for s, b in daily.items()}
    # C. higher timeframe: daily trend with weekly agreement
    for s, b in daily.items():
        crypto = s in CRYPTO; py = 365 if crypto else 252
        wt = weekly_trend(b); dts = [x[0].date() for x in b]
        prev_d = [trend[s].get(dts[i], 0) for i in range(len(b))]
        both = [x if x and x == wt.get(dts[i], 0) else 0 for i, x in enumerate(prev_d)]
        for name, p in (("daily_trend", prev_d), ("daily_trend_with_weekly", both), ("weekly_trend", [wt.get(d, 0) for d in dts])):
            res["higher_tf"].append({"rule": name, "asset": NAMES[s], "timeframe": "1d", **evaluate(b, p, COST[s], py, warm=300)})
    # B. lower timeframes
    five = {}
    for s in CRYPTO:
        try: five[s] = coinbase_5m(s)
        except Exception as e: res["errors"].append(f"{s} 5m: {type(e).__name__}: {str(e)[:60]}")
        if s in five and len(five[s]) < 5000: res["errors"].append(f"{s} 5m: only {len(five[s])} bars"); five.pop(s)
    for s in NAMES:
        crypto = s in CRYPTO
        sets = []
        try:
            h1 = yahoo(s, "1h", "729d"); sets += [("1h", h1), ("4h", resample(h1, 240))]
        except Exception as e: res["errors"].append(f"{s} 1h: {type(e).__name__}")
        if s in five: sets += [("15m", resample(five[s], 15)), ("5m", five[s])]
        for tf, bars in sets:
            if len(bars) < 600: continue
            per_bar_h = {"5m": 1 / 12, "15m": 0.25, "1h": 1, "4h": 4}[tf]
            py = (365 * 24 if crypto else 252 * 23) / per_bar_h
            for rule, p in lower_tf_rules(bars, trend.get(s, {})).items():
                res["lower_tf"].append({"rule": rule, "asset": NAMES[s], "timeframe": tf, "from": str(bars[200][0])[:10],
                                        "to": str(bars[-1][0])[:10], **evaluate(bars, p, COST[s], py)})
    # A. entry timing on 5m (crypto)
    pooled = {}
    for s, b5 in five.items():
        r = entry_timing(b5, trend.get(s, {}))
        for k, v in r.items():
            res["entry_timing"].append({"rule": k, "asset": NAMES[s], **v})
    for k in {x["rule"] for x in res["entry_timing"]}:
        xs = [x for x in res["entry_timing"] if x["rule"] == k and "avg_improvement_bps" in x]
        if not xs: continue
        n = sum(x["days"] for x in xs); m = sum(x["avg_improvement_bps"] * x["days"] for x in xs) / n
        # pooled t from per-asset t (independent samples)
        t = sum(x["t_stat"] * math.sqrt(x["days"]) for x in xs) / math.sqrt(n)
        pooled[k] = {"days": n, "avg_improvement_bps": round(m, 1), "t_stat": round(t, 2),
                     "passed": bool(t >= 2.5 and all(x["avg_improvement_bps"] > 0 for x in xs))}
    res["entry_timing_pooled"] = pooled
    res["passed"] = [f"{x['rule']} {x['asset']} {x['timeframe']} (t {x['t_stat']})" for x in res["lower_tf"] + res["higher_tf"] if x.get("passed")] + \
                    [f"entry timing: {k} (+{v['avg_improvement_bps']} bps, t {v['t_stat']})" for k, v in pooled.items() if v["passed"]]
    json.dump(res, open(OUT, "w"), indent=1, default=str)
    print("errors:", res["errors"]); print("passed:", res["passed"]); print(json.dumps(pooled, indent=1))


if __name__ == "__main__":
    main()
