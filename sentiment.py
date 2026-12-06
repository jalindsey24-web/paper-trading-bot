#!/usr/bin/env python3
"""News and sentiment research (the owner, Dec 6 2026: "Can the bot take into account major finance news to get an idea of
market sentiment"). Free sources only. Each idea is tested on daily bars after costs, as a rule by itself and as a filter on the
bot's trend rule (price vs 200-day average and 3-month momentum agree), with no lookahead.

  fear_greed   alternative.me Crypto Fear & Greed index (daily since 2018): trend trades only when the crowd agrees
               (index over 50 for longs, under 50 for shorts), or only when it is NOT at an extreme against the trade.
  funding      Deribit BTC and ETH perpetual funding (8-hour, public API): extreme positive funding = crowded longs.
               Rule: fade the top/bottom 10% of 30-day average funding; filter: skip trend longs when funding is in its top
               10%, shorts when in its bottom 10%.
  fomc         Fed decision days scraped from federalreserve.gov: is a trend position's return on decision days (and the day
               after) worse than on other days? If so, cutting size into events is justified; news.py already lowers strength
               by 10 within 24 hours of FOMC, CPI and jobs reports.
Pass: t >= 2.5, Sharpe >= 0.5, profitable in both halves; for filters, the filtered rule must also beat the trend rule's
Sharpe on every coin. Writes sentiment.json. PAPER RESEARCH ONLY. Not financial advice.
"""
import json, math, os, re, datetime as dt, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "sentiment.json")
NAMES = {"BTC-USD": "Bitcoin", "ETH-USD": "Ether", "SOL-USD": "Solana", "GC=F": "Gold", "SI=F": "Silver"}
COST = {"BTC-USD": 0.001, "ETH-USD": 0.001, "SOL-USD": 0.001, "GC=F": 0.0004, "SI=F": 0.0004}


def http(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (research script)"})
    with urllib.request.urlopen(req, timeout=30) as r: return r.read().decode("utf-8", "replace")


def yahoo(sym):
    import yfinance as yf
    h = yf.Ticker(sym).history(period="max", interval="1d", auto_adjust=False)
    return {ts.date(): float(c) for ts, c in zip(h.index, h["Close"]) if c == c and c > 0}


def fear_greed():
    d = json.loads(http("https://api.alternative.me/fng/?limit=0&format=json"))["data"]
    return {dt.datetime.fromtimestamp(int(x["timestamp"]), dt.timezone.utc).date(): int(x["value"]) for x in d}


def deribit_funding(inst):
    """Daily sum of 8-hour funding from Deribit's public API, in chunks of 30 days."""
    out = {}; end = dt.datetime.now(dt.timezone.utc); start = dt.datetime(2019, 6, 1, tzinfo=dt.timezone.utc)
    t = start
    while t < end:
        t2 = min(t + dt.timedelta(days=30), end)
        url = (f"https://www.deribit.com/api/v2/public/get_funding_rate_history?instrument_name={inst}"
               f"&start_timestamp={int(t.timestamp() * 1000)}&end_timestamp={int(t2.timestamp() * 1000)}")
        for x in json.loads(http(url)).get("result", []):
            d = dt.datetime.fromtimestamp(x["timestamp"] / 1000, dt.timezone.utc).date()
            out[d] = out.get(d, 0.0) + float(x.get("interest_1h") or 0.0)
        t = t2
    return out


def fomc_dates():
    """Decision days (the last day of each meeting) from the Fed's calendar page (about the last 5 years)."""
    html = http("https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm")
    months = {m: i + 1 for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July", "August",
                                               "September", "October", "November", "December"])}
    out = []
    parts = re.split(r'(\d{4}) FOMC Meetings', html)
    for i in range(1, len(parts) - 1, 2):
        year = int(parts[i]); body = parts[i + 1]
        for m, days in re.findall(r'fomc-meeting__month[^>]*>\s*<strong>([A-Za-z/]+)</strong>.*?fomc-meeting__date[^>]*>([^<]+)<', body, re.S):
            mname = m.split("/")[-1]; dd = re.findall(r'\d+', days)
            if mname in months and dd:
                try: out.append(dt.date(year, months[mname], int(dd[-1])))
                except ValueError: pass
    return sorted(set(out))


def trend_rule(px):
    ds = sorted(px); v = [px[d] for d in ds]; out = {}; s = 0.0
    for i, x in enumerate(v):
        s += x
        if i >= 200: s -= v[i - 200]
        if i >= 199 and i >= 63:
            up, mo = x > s / 200, x > v[i - 63]
            out[ds[i]] = 1 if up and mo else -1 if not up and not mo else 0
    return out


def evaluate(px, pos, cost):
    ds = sorted(px); rets, prev = [], 0
    for a, b in zip(ds, ds[1:]):
        p = pos.get(a, 0); r = p * (px[b] / px[a] - 1) - cost * abs(p - prev); prev = p; rets.append((a, r))
    rets = [x for x in rets if x[0] >= min(pos) ] if pos else []
    rs = [r for _, r in rets]; n = len(rs); active = sum(1 for d, _ in rets if pos.get(d, 0))
    if n < 250 or active < 60: return {"days": n, "active_days": active, "passed": False}
    m = sum(rs) / n; sd = (sum((x - m) ** 2 for x in rs) / (n - 1)) ** 0.5 or 1e-12
    py = 365 if any(d.weekday() >= 5 for d in ds[-30:]) else 252
    h = n // 2; h1, h2 = sum(rs[:h]), sum(rs[h:]); eq = peak = 1.0; dd = 0.0
    for r in rs: eq *= 1 + r; peak = max(peak, eq); dd = min(dd, eq / peak - 1)
    out = {"from": str(rets[0][0]), "to": str(rets[-1][0]), "days": n, "active_days": active, "sharpe": round(m / sd * math.sqrt(py), 2),
           "t_stat": round(m / sd * math.sqrt(n), 2), "ann_return_pct": round(m * py * 100, 1), "max_drawdown_pct": round(dd * 100, 1),
           "first_half_pct": round(h1 * 100, 1), "second_half_pct": round(h2 * 100, 1)}
    out["passed"] = bool(out["t_stat"] >= 2.5 and out["sharpe"] >= 0.5 and h1 > 0 and h2 > 0)
    return out


def known(series, d, back=3):
    for k in range(back + 1):
        x = series.get(d - dt.timedelta(days=k))
        if x is not None: return x
    return None


def main():
    res = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "errors": [], "tests": [], "fomc": []}
    px = {}
    for s in NAMES:
        try: px[s] = yahoo(s)
        except Exception as e: res["errors"].append(f"{s}: {type(e).__name__}")
    ext = {}
    for k, fn in [("fear_greed", fear_greed), ("funding_BTC-USD", lambda: deribit_funding("BTC-PERPETUAL")),
                  ("funding_ETH-USD", lambda: deribit_funding("ETH-PERPETUAL")), ("fomc", fomc_dates)]:
        try: ext[k] = fn()
        except Exception as e: res["errors"].append(f"{k}: {type(e).__name__}: {str(e)[:80]}")

    def add(idea, sym, pos, base=None):
        r = evaluate(px[sym], pos, COST[sym])
        if base is not None and "sharpe" in r and "sharpe" in base: r["trend_alone_sharpe"] = base["sharpe"]; r["beats_trend"] = r["sharpe"] > base["sharpe"]
        res["tests"].append({"idea": idea, "asset": NAMES[sym], **r})
        return r

    for s in [x for x in ("BTC-USD", "ETH-USD", "SOL-USD") if x in px]:
        tr = trend_rule(px[s]); fg = ext.get("fear_greed", {})
        start = min(fg) if fg else None
        tr_c = {d: v for d, v in tr.items() if start and d >= start}
        base = add("trend alone (same dates as Fear & Greed)", s, tr_c)
        if fg:
            add("trend only when Fear & Greed agrees (over 50 long, under 50 short)", s,
                {d: (v if v and known(fg, d) is not None and (known(fg, d) - 50) * v > 0 else 0) for d, v in tr_c.items()}, base)
            add("trend, but skip longs over 80 and shorts under 20", s,
                {d: (0 if (known(fg, d) is not None and ((v > 0 and known(fg, d) > 80) or (v < 0 and known(fg, d) < 20))) else v) for d, v in tr_c.items()}, base)
        fu = ext.get(f"funding_{s}")
        if fu:
            ds = sorted(fu); avg = {}
            for i, d in enumerate(ds):
                if i >= 29: avg[d] = sum(fu[x] for x in ds[i - 29:i + 1]) / 30
            ks = sorted(avg); pos_f, filt = {}, {}
            tr_f = {d: v for d, v in tr.items() if d >= ks[0]} if ks else {}
            base_f = add("trend alone (same dates as funding)", s, tr_f) if tr_f else None
            for i, d in enumerate(ks):
                if i < 365: continue
                past = sorted(avg[x] for x in ks[i - 365:i]); hi, lo = past[int(0.9 * len(past))], past[int(0.1 * len(past))]
                a = avg[d]; pos_f[d] = -1 if a > hi else 1 if a < lo else 0
                v = tr.get(d, 0); filt[d] = 0 if (v > 0 and a > hi) or (v < 0 and a < lo) else v
            add("fade extreme funding (top/bottom 10% of the past year)", s, pos_f)
            add("trend, skipping longs into crowded funding (and shorts into negative)", s, filt, base_f)
    # FOMC: trend position returns on decision days and the next day vs other days
    fomc = set(ext.get("fomc", []))
    if fomc:
        for s in px:
            tr = trend_rule(px[s]); ds = sorted(px[s]); ev, other = [], []
            for a, b in zip(ds, ds[1:]):
                v = tr.get(a, 0)
                if not v or b < min(fomc): continue
                r = v * (px[s][b] / px[s][a] - 1)
                (ev if (b in fomc or (b - dt.timedelta(days=1)) in fomc) else other).append(r)
            if len(ev) >= 10 and len(other) >= 100:
                me, mo = sum(ev) / len(ev), sum(other) / len(other)
                sd = (sum((x - me) ** 2 for x in ev) / (len(ev) - 1)) ** 0.5 or 1e-12
                res["fomc"].append({"asset": NAMES[s], "event_days": len(ev), "trend_ret_on_event_days_bps": round(me * 1e4, 1),
                                    "trend_ret_other_days_bps": round(mo * 1e4, 1), "t_diff": round((me - mo) / sd * math.sqrt(len(ev)), 2),
                                    "event_day_vol_vs_normal": round(sd / ((sum((x - mo) ** 2 for x in other) / (len(other) - 1)) ** 0.5 or 1e-12), 2)})
        res["fomc_dates_found"] = len(fomc)
    filters = [t for t in res["tests"] if "beats_trend" in t]
    by_idea = {}
    for t in filters: by_idea.setdefault(t["idea"], []).append(t)
    res["filters_that_beat_trend_on_every_coin"] = [k for k, v in by_idea.items() if v and all(x["beats_trend"] for x in v) and all(x["passed"] for x in v)]
    res["passed_rules"] = [f"{t['idea']} {t['asset']} (t {t['t_stat']})" for t in res["tests"] if t.get("passed") and "trend alone" not in t["idea"] and "beats_trend" not in t]
    json.dump(res, open(OUT, "w"), indent=1, default=str)
    print("errors:", res["errors"])
    for t in res["tests"]: print(t["asset"], t["idea"], t.get("t_stat"), t.get("sharpe"), t.get("trend_alone_sharpe"), t.get("passed"))
    for f in res["fomc"]: print(f)
    print("filters:", res["filters_that_beat_trend_on_every_coin"], "rules:", res["passed_rules"])


if __name__ == "__main__":
    main()
