#!/usr/bin/env python3
"""Reversal research (the owner, Dec 6 2026: "Can it retry new ways to trade reversals?", asked about Bitcoin's bear market
ending). Earlier reversal ideas (2-day RSI dips, fading liquidity sweeps) failed, so these focus on bear-market BOTTOMS with
confirmation, plus the mirror-image tops where it makes sense. Daily bars, longest free history, after costs, no lookahead.

Long rules (each holds until its own exit; stop at 3 ATR below entry):
  weekly_rsi_recover   weekly RSI(14) was under 30 and the week closes back above 35: long 13 weeks
  divergence_bos       bullish RSI divergence (lower price low, higher RSI low, RSI under 35) then a close above the last
                       swing high: long 40 days
  capitulation         a down day of more than 2.5 ATR on volume over 2.5x its 50-day average, then a close above that day's
                       high within 5 days: long 30 days
  reclaim_200d         first close above the 200-day average after at least 60 days below it: long until a close back under
                       the 200-day less 1 ATR
  mayer_deep           price under 0.65x its 200-day average (Mayer multiple): long until it is back over 1.0x
  mvrv_under_1         (Bitcoin, Ether) Coin Metrics community MVRV under 1.0: long until it is over 1.5
Short mirrors: weekly_rsi_fade (over 75 then back under 65), divergence_bos_top, mayer_high (over 2.4x, until under 1.5).

A rule PASSES only if, after costs: t >= 2.5, Sharpe >= 0.5, profitable in both halves, AND its days in the market beat
simply holding the coin over the same period (edge t >= 2), since a long-only rule in a rising market looks good for free.
Writes reversals.json. PAPER RESEARCH ONLY. Not financial advice.
"""
import json, math, os, datetime as dt, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "reversals.json")
NAMES = {"BTC-USD": "Bitcoin", "ETH-USD": "Ether", "SOL-USD": "Solana", "GC=F": "Gold", "SI=F": "Silver"}
COST = {"BTC-USD": 0.001, "ETH-USD": 0.001, "SOL-USD": 0.001, "GC=F": 0.0004, "SI=F": 0.0004}


def http_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "reversal-research/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r: return json.loads(r.read().decode())


def yahoo(sym):
    import yfinance as yf
    h = yf.Ticker(sym).history(period="max", interval="1d", auto_adjust=False)
    return [(ts.date(), float(o), float(hh), float(l), float(c), float(v or 0)) for ts, o, hh, l, c, v in
            zip(h.index, h["Open"], h["High"], h["Low"], h["Close"], h["Volume"]) if c == c and c > 0 and hh >= l > 0]


def mvrv(asset):
    out, url = {}, f"https://community-api.coinmetrics.io/v4/timeseries/asset-metrics?assets={asset}&metrics=CapMVRVCur&frequency=1d&page_size=10000"
    while url:
        d = http_json(url)
        for x in d.get("data", []):
            if x.get("CapMVRVCur"): out[dt.date.fromisoformat(x["time"][:10])] = float(x["CapMVRVCur"])
        url = d.get("next_page_url")
    return out


def rsi(cl, n=14):
    out, g, l = [None] * len(cl), 0.0, 0.0
    for i in range(1, len(cl)):
        d = cl[i] - cl[i - 1]; up, dn = max(d, 0), max(-d, 0)
        if i <= n: g += up / n; l += dn / n
        else: g = (g * (n - 1) + up) / n; l = (l * (n - 1) + dn) / n
        if i >= n: out[i] = 100 - 100 / (1 + g / l) if l else 100
    return out


def sma(xs, n):
    out, s = [None] * len(xs), 0.0
    for i, x in enumerate(xs):
        s += x
        if i >= n: s -= xs[i - n]
        if i >= n - 1: out[i] = s / n
    return out


def atr(b, n=14):
    tr = [b[0][2] - b[0][3]] + [max(b[i][2] - b[i][3], abs(b[i][2] - b[i - 1][4]), abs(b[i][3] - b[i - 1][4])) for i in range(1, len(b))]
    return sma(tr, n)


def weekly_rsi_daily(b):
    """Weekly RSI known at each day = RSI of completed weeks (week ends Sunday for crypto, Friday for metals)."""
    wk = {}
    for i, x in enumerate(b): wk[x[0].isocalendar()[:2]] = i
    keys = sorted(wk); idx = [wk[k] for k in keys]; r = rsi([b[i][4] for i in idx])
    out = [None] * len(b); j = -1
    for i in range(len(b)):
        while j + 1 < len(idx) and idx[j + 1] <= i: j += 1
        if j >= 0 and idx[j] == i: out[i] = r[j]  # value at the week's last day
        elif j >= 0: out[i] = None
    return out, idx, r


def run_rule(b, entries, exit_fn, max_hold, side, a):
    """entries: set of bar indexes where a signal fires at the close. Returns per-bar position (enter next bar)."""
    pos = [0] * len(b); i = 0
    while i < len(b) - 1:
        if i in entries and a[i]:
            e = b[i][4]; stop = e - side * 3 * a[i]; j = i + 1
            while j < len(b):
                pos[j - 1] = side  # held over bar j-1 -> j
                lo, hi, c = b[j][3], b[j][2], b[j][4]
                if (side == 1 and lo <= stop) or (side == -1 and hi >= stop): break
                if j - i >= max_hold or (exit_fn and exit_fn(j)): break
                j += 1
            i = j
        else: i += 1
    return pos


def swing_points(b, k=3):
    hi, lo = [], []
    for p in range(k, len(b) - k):
        if all(b[p][2] > b[j][2] for j in range(p - k, p + k + 1) if j != p): hi.append(p)
        if all(b[p][3] < b[j][3] for j in range(p - k, p + k + 1) if j != p): lo.append(p)
    return hi, lo


def signals(sym, b, ext):
    n = len(b); cl = [x[4] for x in b]; vol = [x[5] for x in b]; a = atr(b); r = rsi(cl)
    s200 = sma(cl, 200); v50 = sma(vol, 50); wr, widx, wvals = weekly_rsi_daily(b)
    out = {}
    # weekly RSI recover / fade (evaluated on week-closing days only)
    ent_l, ent_s = set(), set(); was_low = was_high = False
    for k, i in enumerate(widx):
        v = wvals[k]
        if v is None: continue
        if v < 30: was_low = True
        if was_low and v > 35: ent_l.add(i); was_low = False
        if v > 75: was_high = True
        if was_high and v < 65: ent_s.add(i); was_high = False
    hold_w = 91 if sym.endswith("-USD") else 65
    out["weekly_rsi_recover"] = run_rule(b, ent_l, None, hold_w, 1, a)
    out["weekly_rsi_fade"] = run_rule(b, ent_s, None, hold_w, -1, a)
    # divergence then break of structure (swings confirmed 3 bars later)
    hi, lo = swing_points(b); ent_l, ent_s = set(), set()
    for t in range(1, len(lo)):
        p1, p2 = lo[t - 1], lo[t]
        if r[p1] is None or r[p2] is None: continue
        if b[p2][3] < b[p1][3] and r[p2] > r[p1] and r[p2] < 35:
            prev_hi = [h for h in hi if h < p2]
            if not prev_hi: continue
            level = b[prev_hi[-1]][2]
            for i in range(p2 + 3, min(p2 + 40, n)):
                if cl[i] > level: ent_l.add(i); break
    for t in range(1, len(hi)):
        p1, p2 = hi[t - 1], hi[t]
        if r[p1] is None or r[p2] is None: continue
        if b[p2][2] > b[p1][2] and r[p2] < r[p1] and r[p2] > 65:
            prev_lo = [l for l in lo if l < p2]
            if not prev_lo: continue
            level = b[prev_lo[-1]][3]
            for i in range(p2 + 3, min(p2 + 40, n)):
                if cl[i] < level: ent_s.add(i); break
    out["divergence_bos"] = run_rule(b, ent_l, None, 40, 1, a)
    out["divergence_bos_top"] = run_rule(b, ent_s, None, 40, -1, a)
    # capitulation volume
    ent = set()
    for i in range(51, n - 5):
        if a[i - 1] and v50[i - 1] and vol[i] > 2.5 * v50[i - 1] and b[i - 1][4] - cl[i] > 2.5 * a[i - 1]:
            for j in range(i + 1, i + 6):
                if cl[j] > b[i][2]: ent.add(j); break
    out["capitulation"] = run_rule(b, ent, None, 30, 1, a)
    # 200-day reclaim
    ent = set(); below = 0
    for i in range(200, n):
        if s200[i] is None: continue
        if cl[i] < s200[i]: below += 1
        else:
            if below >= 60: ent.add(i)
            below = 0
    out["reclaim_200d"] = run_rule(b, ent, lambda j: s200[j] is not None and a[j] and cl[j] < s200[j] - a[j], 10 ** 6, 1, a)
    # Mayer multiple
    ent_l, ent_s = set(), set(); inl = ins = False
    for i in range(200, n):
        if not s200[i]: continue
        m = cl[i] / s200[i]
        if m < 0.65 and not inl: ent_l.add(i); inl = True
        if m > 1.0: inl = False
        if m > 2.4 and not ins: ent_s.add(i); ins = True
        if m < 1.5: ins = False
    out["mayer_deep"] = run_rule(b, ent_l, lambda j: s200[j] and cl[j] / s200[j] > 1.0, 10 ** 6, 1, a)
    out["mayer_high"] = run_rule(b, ent_s, lambda j: s200[j] and cl[j] / s200[j] < 1.5, 10 ** 6, -1, a)
    mv = ext.get("mvrv_" + sym)
    if mv:
        ent = set(); inl = False
        for i in range(n):
            v = mv.get(b[i][0] - dt.timedelta(days=1))  # yesterday's value: known at today's close
            if v is None: continue
            if v < 1.0 and not inl: ent.add(i); inl = True
            if v > 1.5: inl = False
        out["mvrv_under_1"] = run_rule(b, ent, lambda j: (mv.get(b[j][0] - dt.timedelta(days=1)) or 0) > 1.5, 10 ** 6, 1, a)
    return out


def evaluate(b, pos, cost, per_year):
    rets, prev = [], 0
    for i in range(len(b) - 1):
        r = pos[i] * (b[i + 1][4] / b[i][4] - 1) - cost * abs(pos[i] - prev); prev = pos[i]; rets.append(r)
    rets = rets[200:]; p = pos[200:len(b) - 1]
    raw = [b[i + 1][4] / b[i][4] - 1 for i in range(200, len(b) - 1)]
    n = len(rets); active = sum(1 for x in p if x); trades = sum(1 for i in range(1, len(p)) if p[i] and not p[i - 1])
    if n < 300 or trades < 5: return {"days": n, "active_days": active, "trades": trades, "passed": False, "note": "too few trades"}
    m = sum(rets) / n; sd = (sum((x - m) ** 2 for x in rets) / (n - 1)) ** 0.5 or 1e-12
    h = n // 2; h1, h2 = sum(rets[:h]), sum(rets[h:]); eq = peak = 1.0; dd = 0.0
    for x in rets: eq *= 1 + x; peak = max(peak, eq); dd = min(dd, eq / peak - 1)
    # edge: in-market daily return (signed by side) minus the coin's average daily return times side
    act = [(rets[i], p[i] * raw[i]) for i in range(n) if p[i]]
    mu_all = sum(raw) / len(raw)
    ex = [rets[i] - p[i] * mu_all for i in range(n) if p[i]]
    me = sum(ex) / len(ex); sde = (sum((x - me) ** 2 for x in ex) / (len(ex) - 1)) ** 0.5 if len(ex) > 1 else 1e-12
    out = {"days": n, "active_days": active, "trades": trades, "ann_return_pct": round(m * per_year * 100, 1),
           "sharpe": round(m / sd * math.sqrt(per_year), 2), "t_stat": round(m / sd * math.sqrt(n), 2), "max_drawdown_pct": round(dd * 100, 1),
           "first_half_pct": round(h1 * 100, 1), "second_half_pct": round(h2 * 100, 1), "total_return_pct": round((eq - 1) * 100, 1),
           "edge_vs_hold_bps_per_day": round(me * 1e4, 1), "edge_t": round(me / (sde or 1e-12) * math.sqrt(len(ex)), 2)}
    out["passed"] = bool(out["t_stat"] >= 2.5 and out["sharpe"] >= 0.5 and h1 > 0 and h2 > 0 and out["edge_t"] >= 2)
    return out


def main():
    res = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "errors": [], "tests": [], "now": {}}
    ext = {}
    for sym, asset in (("BTC-USD", "btc"), ("ETH-USD", "eth")):
        try: ext["mvrv_" + sym] = mvrv(asset)
        except Exception as e: res["errors"].append(f"MVRV {asset}: {type(e).__name__}: {str(e)[:80]}")
    for sym in NAMES:
        try: b = yahoo(sym)
        except Exception as e: res["errors"].append(f"{sym}: {type(e).__name__}"); continue
        py = 365 if sym.endswith("-USD") else 252
        for rule, pos in signals(sym, b, ext).items():
            res["tests"].append({"rule": rule, "asset": NAMES[sym], "symbol": sym, "from": str(b[200][0]), "to": str(b[-1][0]),
                                 **evaluate(b, pos, COST[sym], py), "in_market_now": bool(pos[-2])})
        if "mvrv_" + sym in ext and ext["mvrv_" + sym]:
            k = max(ext["mvrv_" + sym]); res["now"][f"{NAMES[sym]} MVRV"] = [str(k), round(ext["mvrv_" + sym][k], 2)]
    res["passed"] = [f"{t['rule']} {t['asset']} (t {t['t_stat']}, edge t {t['edge_t']})" for t in res["tests"] if t.get("passed")]
    json.dump(res, open(OUT, "w"), indent=1, default=str)
    print("errors:", res["errors"]); print("passed:", res["passed"]); print("now:", res["now"])
    for t in res["tests"]: print(t["asset"], t["rule"], t.get("t_stat"), t.get("sharpe"), t.get("edge_t"), t.get("trades"), t.get("first_half_pct"), t.get("second_half_pct"), "IN" if t["in_market_now"] else "")


if __name__ == "__main__":
    main()
