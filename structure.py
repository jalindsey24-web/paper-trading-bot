#!/usr/bin/env python3
"""Market-structure research (the owner, Dec 6 2026: "learn where major liquidity is and learn to read charts such as higher
highs and higher lows, fair value gaps, lower lows and lower highs, and inverse fair value gaps").

Every idea is a mechanical rule with no lookahead: a swing high/low only counts once K bars to its right have closed, a gap
only once its third candle has closed, and each position is decided at a bar's close and earns the NEXT bar's return, after
costs. Tested on daily bars (longest free history) and hourly bars (about two years) for crypto and metals.

Rules
  structure      HH+HL = long, LH+LL = short, mixed = flat (last two confirmed swing highs and lows)
  bos            break of structure: long after a close above the last swing high, short after a close below the last
                 swing low, held until the opposite break
  fvg_retest     with the trend of `bos`, price dips back into an unfilled fair value gap in that direction and closes
                 out of it the right way: trade for H bars
  ifvg           inverse FVG: a gap that price closes straight through flips: trade the new direction for H bars
  sweep          liquidity sweep: a wick through a swing high (low) that closes back inside = stop run, fade it for H bars
  pool_sweep     same, but only for "equal highs/lows" pools (two swing points within 0.1 ATR), the obvious liquidity
  confluence_*   the bot's own trend rule (price vs 200-bar average and 3-month momentum agree) traded only when the
                 structure filter agrees, compared with trading it alone

A rule PASSES with t-stat >= 2.5, Sharpe >= 0.5 and profit in both halves after costs (about 100 tests, so a high bar).
Passing rules become candidates for the confluence score; nothing here trades by itself. Writes structure.json.
PAPER RESEARCH ONLY. Not financial advice.
"""
import json, math, os, datetime as dt

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "structure.json")
NAMES = {"BTC-USD": "Bitcoin", "ETH-USD": "Ether", "SOL-USD": "Solana", "GC=F": "Gold", "SI=F": "Silver", "HG=F": "Copper"}
COST = {"BTC-USD": 0.001, "ETH-USD": 0.001, "SOL-USD": 0.001, "GC=F": 0.0004, "SI=F": 0.0004, "HG=F": 0.0004}
K = 3          # bars each side for a swing point
HOLD = {"1d": 5, "1h": 12}


def load(sym, interval):
    import yfinance as yf
    h = yf.Ticker(sym).history(period="max" if interval == "1d" else "729d", interval=interval, auto_adjust=False)
    bars = [(ts, float(o), float(hh), float(l), float(c)) for ts, o, hh, l, c in zip(h.index, h["Open"], h["High"], h["Low"], h["Close"])
            if c == c and c > 0 and l > 0 and hh >= l]
    return bars


def atr(bars, n=14):
    out, tr = [None] * len(bars), []
    for i in range(len(bars)):
        h, l, pc = bars[i][2], bars[i][3], bars[i - 1][4] if i else bars[i][4]
        tr.append(max(h - l, abs(h - pc), abs(l - pc)))
        if i >= n: out[i] = sum(tr[i - n + 1:i + 1]) / n
    return out


def swings(bars):
    """Confirmed swing points: (confirm_index, pivot_index, price). Known only at confirm_index = pivot + K."""
    hi, lo = [], []
    for p in range(K, len(bars) - K):
        h = bars[p][2]; l = bars[p][3]
        if all(h > bars[j][2] for j in range(p - K, p + K + 1) if j != p): hi.append((p + K, p, h))
        if all(l < bars[j][3] for j in range(p - K, p + K + 1) if j != p): lo.append((p + K, p, l))
    return hi, lo


def known(points, i):
    """Swing points confirmed by the close of bar i."""
    return [x for x in points if x[0] <= i]


def build(bars):
    n = len(bars); a = atr(bars); hi, lo = swings(bars)
    closes = [b[4] for b in bars]
    pos = {k: [0] * n for k in ("structure", "bos", "fvg_retest", "ifvg", "sweep", "pool_sweep")}
    hi_i = lo_i = 0; khi, klo = [], []
    bos_dir = 0; gaps = []  # (dir, bottom, top, born) unfilled
    hold = {"fvg_retest": [0, 0], "ifvg": [0, 0], "sweep": [0, 0], "pool_sweep": [0, 0]}  # [dir, bars left]
    swept_hi, swept_lo = set(), set()
    H = HOLD["_"]
    for i in range(n):
        while hi_i < len(hi) and hi[hi_i][0] <= i: khi.append(hi[hi_i]); hi_i += 1
        while lo_i < len(lo) and lo[lo_i][0] <= i: klo.append(lo[lo_i]); lo_i += 1
        o, h, l, c = bars[i][1:]
        # structure
        if len(khi) >= 2 and len(klo) >= 2:
            hh, hl = khi[-1][2] > khi[-2][2], klo[-1][2] > klo[-2][2]
            lh, ll = khi[-1][2] < khi[-2][2], klo[-1][2] < klo[-2][2]
            pos["structure"][i] = 1 if hh and hl else -1 if lh and ll else 0
        # break of structure
        if khi and c > khi[-1][2]: bos_dir = 1
        elif klo and c < klo[-1][2]: bos_dir = -1
        pos["bos"][i] = bos_dir
        # fair value gaps (3-candle imbalance), born at the close of bar i
        new = []
        if i >= 2 and a[i]:
            if l > bars[i - 2][2] and (l - bars[i - 2][2]) > 0.1 * a[i]: new.append([1, bars[i - 2][2], l, i])
            if h < bars[i - 2][3] and (bars[i - 2][3] - h) > 0.1 * a[i]: new.append([-1, h, bars[i - 2][3], i])
        keep = []
        for g in gaps:
            d, bot, top, born = g
            if d == 1:
                if c < bot: hold["ifvg"] = [-1, H]; continue                       # closed through: inverse FVG, now resistance
                if l <= top and c > bot and bos_dir == 1: hold["fvg_retest"] = [1, H]; continue  # tapped and held
            else:
                if c > top: hold["ifvg"] = [1, H]; continue
                if h >= bot and c < top and bos_dir == -1: hold["fvg_retest"] = [-1, H]; continue
            if i - born < 60: keep.append(g)
        gaps = keep + new
        # liquidity sweeps of the latest swing points (each level only once)
        if a[i]:
            for x in khi[-3:]:
                if x[1] not in swept_hi and h > x[2] and c < x[2]:
                    swept_hi.add(x[1]); hold["sweep"] = [-1, H]
                    if any(abs(y[2] - x[2]) < 0.1 * a[i] and y[1] != x[1] for y in khi[-6:]): hold["pool_sweep"] = [-1, H]
            for x in klo[-3:]:
                if x[1] not in swept_lo and l < x[2] and c > x[2]:
                    swept_lo.add(x[1]); hold["sweep"] = [1, H]
                    if any(abs(y[2] - x[2]) < 0.1 * a[i] and y[1] != x[1] for y in klo[-6:]): hold["pool_sweep"] = [1, H]
        for k, v in hold.items():
            if v[1] > 0: pos[k][i] = v[0]; v[1] -= 1
    # the bot's trend rule and structure filters
    sma = [None] * n; s = 0.0
    for i, c in enumerate(closes):
        s += c
        if i >= 200: s -= closes[i - 200]
        if i >= 199: sma[i] = s / 200
    look = HOLD["_look"]
    trend = [0] * n
    for i in range(n):
        if sma[i] and i >= look:
            up, mo = closes[i] > sma[i], closes[i] > closes[i - look]
            trend[i] = 1 if up and mo else -1 if (not up and not mo) else 0
    pos["trend_alone"] = trend
    pos["confluence_structure"] = [t if t and t == pos["structure"][i] else 0 for i, t in enumerate(trend)]
    pos["confluence_bos"] = [t if t and t == pos["bos"][i] else 0 for i, t in enumerate(trend)]
    pos["trend_against_structure"] = [t if t and pos["structure"][i] == -t else 0 for i, t in enumerate(trend)]
    return pos


def evaluate(bars, p, cost, per_year):
    rs, prev = [], 0
    for i in range(len(bars) - 1):
        r = p[i] * (bars[i + 1][4] / bars[i][4] - 1) - cost * abs(p[i] - prev); prev = p[i]; rs.append(r)
    rs = rs[250:]  # warm-up
    n = len(rs); active = sum(1 for i in range(250, len(bars) - 1) if p[i])
    if n < 250 or active < 40: return {"bars": n, "active_bars": active, "passed": False, "note": "too few trades"}
    m = sum(rs) / n; sd = (sum((x - m) ** 2 for x in rs) / (n - 1)) ** 0.5 or 1e-12
    h = n // 2; h1, h2 = sum(rs[:h]), sum(rs[h:])
    eq = peak = 1.0; dd = 0.0
    for r in rs: eq *= 1 + r; peak = max(peak, eq); dd = min(dd, eq / peak - 1)
    trades = sum(1 for i in range(251, len(bars) - 1) if p[i] and p[i] != p[i - 1])
    out = {"bars": n, "active_bars": active, "trades": trades, "ann_return_pct": round(m * per_year * 100, 1),
           "sharpe": round(m / sd * math.sqrt(per_year), 2), "t_stat": round(m / sd * math.sqrt(n), 2),
           "max_drawdown_pct": round(dd * 100, 1), "first_half_pct": round(h1 * 100, 1), "second_half_pct": round(h2 * 100, 1),
           "total_return_pct": round((eq - 1) * 100, 1)}
    out["passed"] = bool(out["t_stat"] >= 2.5 and out["sharpe"] >= 0.5 and h1 > 0 and h2 > 0)
    return out


WHY = {"structure": "Higher highs and higher lows = long, lower highs and lower lows = short.",
       "bos": "Break of structure: long after a close above the last swing high, short below the last swing low.",
       "fvg_retest": "Price returns into an unfilled fair value gap in the trend's direction and holds it.",
       "ifvg": "Inverse fair value gap: price closes through a gap, which flips to the other side.",
       "sweep": "Liquidity sweep: a wick through a swing high or low that closes back inside (stop run), faded.",
       "pool_sweep": "Sweep of equal highs or lows (the obvious stop clusters), faded.",
       "trend_alone": "The bot's trend rule alone (200-bar average and 3-month momentum agree), for comparison.",
       "confluence_structure": "The trend rule only when market structure (HH/HL or LH/LL) agrees.",
       "confluence_bos": "The trend rule only when the last break of structure agrees.",
       "trend_against_structure": "The trend rule only when structure disagrees (should be worse if structure helps)."}


def main():
    res = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "tests": [], "errors": [],
           "rules": WHY, "pass_rule": "t-stat >= 2.5, Sharpe >= 0.5, profitable in both halves after costs"}
    for interval in ("1d", "1h"):
        for sym in NAMES:
            try: bars = load(sym, interval)
            except Exception as e: res["errors"].append(f"{sym} {interval}: {type(e).__name__}"); continue
            if len(bars) < 600: res["errors"].append(f"{sym} {interval}: only {len(bars)} bars"); continue
            HOLD["_"] = HOLD[interval]
            HOLD["_look"] = 63 if interval == "1d" else 63 * (24 if sym.endswith("-USD") else 23)
            crypto = sym.endswith("-USD")
            per_year = (365 if crypto else 252) * (1 if interval == "1d" else (24 if crypto else 23))
            pos = build(bars)
            for rule, p in pos.items():
                r = evaluate(bars, p, COST[sym], per_year)
                res["tests"].append({"rule": rule, "asset": NAMES[sym], "symbol": sym, "timeframe": interval,
                                     "from": str(bars[250][0])[:10], "to": str(bars[-1][0])[:10], **r})
    ok = [t for t in res["tests"] if t.get("passed")]
    res["passed"] = [f"{t['rule']} {t['asset']} {t['timeframe']} (t {t['t_stat']})" for t in ok]
    # does structure improve the trend rule? compare Sharpe per asset/timeframe
    cmp = []
    by = {(t["symbol"], t["timeframe"], t["rule"]): t for t in res["tests"]}
    for sym in NAMES:
        for tf in ("1d", "1h"):
            a = by.get((sym, tf, "trend_alone")); b = by.get((sym, tf, "confluence_structure")); c = by.get((sym, tf, "trend_against_structure"))
            if a and b and "sharpe" in a and "sharpe" in b:
                cmp.append({"asset": NAMES[sym], "timeframe": tf, "trend_sharpe": a["sharpe"], "with_structure_sharpe": b["sharpe"],
                            "against_structure_sharpe": c.get("sharpe") if c else None})
    res["structure_vs_trend"] = cmp
    json.dump(res, open(OUT, "w"), indent=1, default=str)
    print(f"{len(res['tests'])} tests, {len(ok)} passed: {res['passed']}")
    for x in cmp: print(x)


if __name__ == "__main__":
    main()
