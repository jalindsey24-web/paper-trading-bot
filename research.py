#!/usr/bin/env python3
"""Deep research on crypto and metals signals (the owner, Dec 5 2026: "analyze crypto markets to the best of your ability" and
"research metals the same effort as crypto"). Each idea is turned into a simple daily long/short/flat rule, traded on the next
day's return with costs, over the longest free history (Yahoo since 2014 for Bitcoin, 2000s for gold and silver).

A rule PASSES if: t-stat >= 2.5, Sharpe >= 0.5, profitable in both halves and after costs. About 20 ideas are tested at once,
so a t of 2.5 is a deliberately high bar; anything that passes is a candidate for the strength score, not proof.
Writes research.json. PAPER RESEARCH ONLY. Not financial advice.
"""
import json, math, os, csv, io, datetime as dt, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "research.json")
COST = {"BTC-USD": 0.001, "ETH-USD": 0.001, "SOL-USD": 0.001, "GC=F": 0.0004, "SI=F": 0.0004, "HG=F": 0.0004}
NAMES = {"BTC-USD": "Bitcoin", "ETH-USD": "Ether", "SOL-USD": "Solana", "GC=F": "Gold", "SI=F": "Silver", "HG=F": "Copper"}


def yahoo(sym):
    import yfinance as yf
    h = yf.Ticker(sym).history(period="max", interval="1d", auto_adjust=False)
    return {ts.date(): float(c) for ts, c in zip(h.index, h["Close"]) if c == c and c > 0}


def http(url):
    req = urllib.request.Request(url, headers={"User-Agent": "research-script/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r: return r.read().decode()


def fear_greed():
    d = json.loads(http("https://api.alternative.me/fng/?limit=0&format=json"))["data"]
    return {dt.datetime.fromtimestamp(int(x["timestamp"]), dt.timezone.utc).date(): int(x["value"]) for x in d}


def fred(series):
    rows = list(csv.reader(io.StringIO(http(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}"))))[1:]
    return {dt.date.fromisoformat(a): float(b) for a, b in rows if b not in (".", "")}


def bitmex_funding():
    """XBTUSD funding every 8h since 2016 from BitMEX's public API (no key)."""
    out, start = {}, "2016-05-01"
    for _ in range(40):
        d = json.loads(http(f"https://www.bitmex.com/api/v1/funding?symbol=XBTUSD&count=500&reverse=false&startTime={start}"))
        if not d: break
        for x in d:
            day = dt.date.fromisoformat(x["timestamp"][:10]); out.setdefault(day, []).append(float(x["fundingRate"]))
        start = d[-1]["timestamp"][:19]
        if len(d) < 500: break
    return {k: sum(v) for k, v in out.items()}  # daily total


def series_on(dates, src, ffill=5):
    """Value known at each date (last value on or before it, at most ffill days old)."""
    keys = sorted(src); import bisect; out = {}
    for d in dates:
        i = bisect.bisect_right(keys, d) - 1
        if i >= 0 and (d - keys[i]).days <= ffill: out[d] = src[keys[i]]
    return out


def evaluate(px, pos, cost):
    """pos[d] in {-1, 0, 1} decided at the close of d, earns the return from d to the next date."""
    ds = sorted(px); rets, prev = [], 0
    for a, b in zip(ds, ds[1:]):
        p = pos.get(a, 0)
        r = p * (px[b] / px[a] - 1) - cost * abs(p - prev)
        rets.append((a, r)); prev = p
    rs = [r for _, r in rets]
    active = sum(1 for d, _ in rets if pos.get(d, 0))
    n = len(rs)
    if n < 250 or active < 60: return {"days": n, "active_days": active, "passed": False}
    m = sum(rs) / n; sd = (sum((x - m) ** 2 for x in rs) / (n - 1)) ** 0.5 or 1e-12
    per_year = 365 if any(d.weekday() >= 5 for d in ds[:30]) else 252
    h = n // 2; h1, h2 = sum(rs[:h]), sum(rs[h:])
    eq, peak, dd = 1.0, 1.0, 0.0
    for r in rs: eq *= 1 + r; peak = max(peak, eq); dd = min(dd, eq / peak - 1)
    res = {"from": str(ds[0]), "to": str(ds[-1]), "days": n, "active_days": active, "ann_return_pct": round(m * per_year * 100, 1),
           "sharpe": round(m / sd * math.sqrt(per_year), 2), "t_stat": round(m / sd * math.sqrt(n), 2), "max_drawdown_pct": round(dd * 100, 1),
           "first_half_pct": round(h1 * 100, 1), "second_half_pct": round(h2 * 100, 1)}
    res["passed"] = bool(res["t_stat"] >= 2.5 and res["sharpe"] >= 0.5 and h1 > 0 and h2 > 0)
    return res


def sma(vals, n):
    out, s = [None] * len(vals), 0.0
    for i, v in enumerate(vals):
        s += v
        if i >= n: s -= vals[i - n]
        if i >= n - 1: out[i] = s / n
    return out


def mom_rule(px, look):
    ds = sorted(px); v = [px[d] for d in ds]
    return {ds[i]: (1 if v[i] > v[i - look] else -1) for i in range(look, len(ds))}


def main():
    res = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "tests": [], "errors": []}
    px = {}
    for s in NAMES:
        try: px[s] = yahoo(s)
        except Exception as e: res["errors"].append(f"{s}: {type(e).__name__}")
    ext = {}
    for name, fn in [("fear_greed", fear_greed), ("real_yield", lambda: fred("DFII10")), ("dollar", lambda: yahoo("DX-Y.NYB")),
                     ("funding", bitmex_funding), ("breakeven", lambda: fred("T10YIE"))]:
        try: ext[name] = fn()
        except Exception as e: res["errors"].append(f"{name}: {type(e).__name__}: {str(e)[:80]}")

    def add(family, idea, sym, pos, why):
        r = evaluate(px[sym], pos, COST[sym])
        res["tests"].append({"family": family, "idea": idea, "asset": NAMES[sym], "symbol": sym, "why": why, **r})

    crypto = [s for s in ("BTC-USD", "ETH-USD", "SOL-USD") if s in px]
    metals = [s for s in ("GC=F", "SI=F", "HG=F") if s in px]

    # --- both: time-series momentum at several horizons (Moskowitz, Ooi & Pedersen 2012; Liu & Tsyvinski 2021 for crypto)
    for s in crypto + metals:
        for look in (7, 14, 28, 60, 120, 250):
            add("momentum", f"{look}-day momentum", s, mom_rule(px[s], look), "Long if price is above where it was N days ago, else short.")
    # --- both: moving-average trend, and trend only in calm markets (volatility filter, Moreira & Muir 2017)
    for s in crypto + metals:
        ds = sorted(px[s]); v = [px[s][d] for d in ds]
        for f, sl in ((20, 100), (50, 200)):
            a, b = sma(v, f), sma(v, sl)
            add("trend", f"{f}/{sl}-day average cross", s, {ds[i]: (1 if a[i] > b[i] else -1) for i in range(len(ds)) if b[i]}, "Long when the fast average is above the slow one.")
        rets = [0] + [v[i] / v[i - 1] - 1 for i in range(1, len(v))]
        vol = [None] * len(v)
        for i in range(30, len(v)): vol[i] = (sum(r * r for r in rets[i - 29:i + 1]) / 30) ** 0.5
        b = sma(v, 100)
        pos = {}
        for i in range(400, len(v)):
            if not b[i] or vol[i] is None: continue
            past = sorted(x for x in vol[i - 365:i] if x is not None); med = past[len(past) // 2]
            pos[ds[i]] = (1 if v[i] > b[i] else -1) if vol[i] < med else 0
        add("trend", "100-day trend, only when volatility is below its 1-year median", s, pos, "Trend-following tends to work better in calm markets.")

    # --- crypto-specific
    if "fear_greed" in ext:
        for s in crypto:
            fg = series_on(sorted(px[s]), ext["fear_greed"], 2)
            add("sentiment", "Fear & Greed contrarian (long under 25, short over 75)", s,
                {d: (1 if v < 25 else -1 if v > 75 else 0) for d, v in fg.items()}, "Buy fear, sell greed.")
            add("sentiment", "Fear & Greed with the crowd (long over 55, short under 45)", s,
                {d: (1 if v > 55 else -1 if v < 45 else 0) for d, v in fg.items()}, "Sentiment as momentum.")
            ds = sorted(fg); vals = [fg[d] for d in ds]
            add("sentiment", "Fear & Greed rising vs falling (7-day change)", s,
                {ds[i]: (1 if vals[i] > vals[i - 7] else -1 if vals[i] < vals[i - 7] else 0) for i in range(7, len(ds))}, "Improving sentiment leads price.")
    if "BTC-USD" in px:
        btc = px["BTC-USD"]; bds = sorted(btc); bv = [btc[d] for d in bds]; b50 = sma(bv, 50)
        btrend = {bds[i]: (1 if bv[i] > b50[i] else -1) for i in range(len(bds)) if b50[i]}
        for s in ("ETH-USD", "SOL-USD"):
            if s in px: add("bitcoin lead", "Trade the alt in Bitcoin's 50-day trend direction", s, btrend, "Bitcoin leads the market; alts follow.")
            if s in px:
                own = mom_rule(px[s], 28)
                add("bitcoin lead", "Alt 28-day momentum only when Bitcoin's trend agrees", s,
                    {d: p for d, p in own.items() if btrend.get(d) == p}, "Only take alt trends that Bitcoin confirms.")
    for s in crypto:
        ds = sorted(px[s])
        for wd, name in ((4, "Friday"), (6, "Sunday"), (0, "Monday")):
            add("calendar", f"Long only on the day after {name}'s close", s, {d: 1 for d in ds if d.weekday() == wd}, "Day-of-week effect.")
        add("calendar", "Long over weekends only (Friday close to Sunday close)", s, {d: 1 for d in ds if d.weekday() in (4, 5)}, "Weekend effect.")
    if "funding" in ext and "BTC-USD" in px:
        f = ext["funding"]; fd = sorted(f); avg = {}
        for i in range(7, len(fd)): avg[fd[i]] = sum(f[x] for x in fd[i - 6:i + 1]) / 7
        fo = series_on(sorted(px["BTC-USD"]), avg, 2)
        hi = sorted(fo.values())
        q80, q20 = hi[int(len(hi) * 0.8)], hi[int(len(hi) * 0.2)]
        for s in crypto:
            fs = series_on(sorted(px[s]), avg, 2)
            add("positioning", "Funding contrarian (short when 7-day BTC funding is in its top 20%, long in its bottom 20%)", s,
                {d: (-1 if v >= q80 else 1 if v <= q20 else 0) for d, v in fs.items()}, "Crowded longs pay high funding and tend to unwind.")

    # --- metals-specific
    if "real_yield" in ext:
        for s in metals:
            ry = series_on(sorted(px[s]), ext["real_yield"], 5); ds = sorted(ry); v = [ry[d] for d in ds]
            for look in (20, 60):
                add("macro", f"Real yields falling over {look} days = long (rising = short)", s,
                    {ds[i]: (1 if v[i] < v[i - look] else -1) for i in range(look, len(ds))}, "Gold pays no interest, so lower real yields help it.")
    if "dollar" in ext:
        for s in metals:
            dx = series_on(sorted(px[s]), ext["dollar"], 5); ds = sorted(dx); v = [dx[d] for d in ds]
            for look in (20, 60):
                add("macro", f"Dollar falling over {look} days = long (rising = short)", s,
                    {ds[i]: (1 if v[i] < v[i - look] else -1) for i in range(look, len(ds))}, "Metals are priced in dollars.")
    if "breakeven" in ext:
        for s in metals:
            be = series_on(sorted(px[s]), ext["breakeven"], 5); ds = sorted(be); v = [be[d] for d in ds]
            add("macro", "Inflation expectations rising over 60 days = long", s, {ds[i]: (1 if v[i] > v[i - 60] else -1) for i in range(60, len(ds))}, "Inflation hedge demand.")
    if "GC=F" in px and "SI=F" in px:
        common = sorted(set(px["GC=F"]) & set(px["SI=F"])); ratio = [px["GC=F"][d] / px["SI=F"][d] for d in common]; pos_s, pos_g = {}, {}
        for i in range(250, len(common)):
            w = ratio[i - 250:i]; m = sum(w) / 250; sd = (sum((x - m) ** 2 for x in w) / 249) ** 0.5
            z = (ratio[i] - m) / sd if sd else 0
            pos_s[common[i]] = 1 if z > 1.5 else -1 if z < -1.5 else 0
            pos_g[common[i]] = -pos_s[common[i]]
        add("relative value", "Gold/silver ratio stretched: long silver when the ratio is high, short when low", "SI=F", pos_s, "The ratio tends to mean-revert.")
        add("relative value", "Gold/silver ratio stretched: short gold when the ratio is high, long when low", "GC=F", pos_g, "The ratio tends to mean-revert.")
    for s in metals:
        ds = sorted(px[s])
        for months, name in (({1, 2}, "January-February"), ({8, 9}, "August-September"), ({3, 4, 5, 6}, "March-June")):
            add("seasonality", f"Long only in {name}", s, {d: 1 for d in ds if d.month in months}, "Seasonal demand (Indian festivals and weddings, Chinese New Year).")
        add("calendar", "Long only around month-end (last 3 and first 2 trading days)", s,
            {d: 1 for d in ds if d.day >= 27 or d.day <= 2}, "Month-end rebalancing flows.")

    json.dump(res, open(OUT, "w"), indent=1)
    for t in sorted(res["tests"], key=lambda t: -(t.get("t_stat") or -99)):
        print(f"{'PASS' if t['passed'] else '    '} {t['asset']:8} {t['idea'][:70]:70} t={t.get('t_stat')} sh={t.get('sharpe')} ann={t.get('ann_return_pct')} h1={t.get('first_half_pct')} h2={t.get('second_half_pct')} {t.get('from')}")
    print(res["errors"])


if __name__ == "__main__":
    main()
