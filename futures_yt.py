#!/usr/bin/env python3
"""YouTube futures traders' Bitcoin day-trading rules, backtested with leverage (Mel, Dec 7 2026: "research YouTube for real
profitable futures traders who trade Bitcoin and test their strategies ... use leverage in testing").

Each rule set below is the trader's published, mechanical version as far as it can be pinned down. Rules that earlier
research already rejected (opening range breakout, break of structure / ICT, Supertrend, 5m entry timing) are not repeated.

  mayne_monday    Trader Mayne: Monday range (New York time). Tue-Fri, after price sweeps Monday's high or low, a 1h close back
                  inside = trade back into the range; stop beyond the swept extreme; target the other side (or the midpoint).
  rush_macd       Trading Rush: MACD(12,26,9) cross below zero with price above the 200 EMA = long (mirror for shorts); stop at
                  the pullback extreme (10 bars); target 1.5R or 2R.
  xo_ema          Trader XO: 12/21 EMA cross, always with the trend of the cross; stop at the 10-bar swing; optional daily 12/21
                  EMA bias.
  josh_ichimoku   Josh Olszewicz: Kumo breakout. Close above the cloud, Tenkan > Kijun, lagging span above price = long
                  (mirror short); stop at the Kijun; exit on a Tenkan/Kijun cross back or a close back into the cloud.
                  Settings 9/26/52 and the crypto-adjusted 20/60/120.
  vays_td9        Tone Vays: TD Sequential setup 9 as exhaustion; fade it; stop beyond the setup's extreme; target 1.5R or 12
                  bars. Plain or "perfected" 9s only.
  krown_div       Krown: RSI(14) regular divergence at swing lows/highs (RSI < 40 / > 60); optional Stoch RSI cross confirm;
                  stop at the swing; target 2R.
  carter_squeeze  John Carter: TTM Squeeze. Bollinger(20,2) inside Keltner(20,1.5) for 6+ bars, then fires; trade the momentum
                  side; exit when momentum fades two bars; optional 8/21 EMA stack filter.
  shannon_vwap    Brian Shannon: anchored VWAP (day or week). Close crossing above it = long, below = short; exit on the
                  cross back; optional daily 50-day trend filter.

Engine: signal on a bar's close, filled at that close; stops and targets checked on later bars' highs/lows (stop first when a
bar hits both; a gap through the stop fills at the open). Costs 0.1% per side of notional; funding 0.01% per 8 hours charged
to longs, nothing credited to shorts. Leverage: Kalshi max per coin (BTC 6.3x, ETH 4.8x, SOL 3x).
  sized   2% of equity at risk per trade, notional = 2% / stop distance, capped at the Kalshi max leverage.
  maxlev  whole account at the Kalshi max leverage on every trade (how many YouTube futures traders trade); liquidation when
          the move against the trade reaches 1/leverage - 0.5%.
Data: Coinbase public candles: 3 years hourly (1h and 4h) and 1 year of 15-minute bars.

Passing, with the number of versions tried in mind: for each trader and coin, the best version is picked on the FIRST half
of the data only, then judged on the SECOND half it never saw: needs t >= 2.5 on per-trade returns after costs, 30+ trades,
profitable with leverage, no liquidation in sized mode, a profitable full period, and at least 10% a year (Mel's
rule, Dec 7). (24 trader-coin picks, so t >= 2.5
keeps the chance of any lucky pass low.) Full-sample results are also checked against a Bonferroni bar over all versions.
Writes futures_yt.json. PAPER RESEARCH ONLY. Not financial advice.
"""
import json, math, os, time, datetime as dt, urllib.request
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "futures_yt.json")
COINS = ["BTC-USD", "ETH-USD", "SOL-USD"]
NAMES = {"BTC-USD": "Bitcoin", "ETH-USD": "Ether", "SOL-USD": "Solana"}
MAX_LEV = {"BTC-USD": 6.3, "ETH-USD": 4.8, "SOL-USD": 3.0}
FEE = 0.001            # per side, of notional
FUND_8H = 0.0001       # longs pay per 8 hours
RISK = 0.02
NY = ZoneInfo("America/New_York")
DAYS_1H = int(os.environ.get("FYT_DAYS_1H", "1095"))
DAYS_15M = int(os.environ.get("FYT_DAYS_15M", "365"))
T_PASS = 2.5
MIN_CAGR = 10.0     # Mel, Dec 7: under 10% a year in backtesting = not used


# ------------------------------------------------------------------ data
def http_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "futures-research/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r: return json.loads(r.read().decode())


def coinbase(sym, gran, days):
    """[(utc ts, o, h, l, c, v)] oldest first, unfinished last bar dropped."""
    end = dt.datetime.now(dt.timezone.utc).replace(second=0, microsecond=0)
    end -= dt.timedelta(minutes=end.minute % (gran // 60)) if gran < 3600 else dt.timedelta(minutes=end.minute)
    t = end - dt.timedelta(days=days); out = {}
    while t < end:
        t2 = min(t + dt.timedelta(seconds=gran * 300), end)
        url = f"https://api.exchange.coinbase.com/products/{sym}/candles?granularity={gran}&start={t.isoformat()}&end={t2.isoformat()}"
        rows = None
        for k in range(5):
            try: rows = http_json(url); break
            except Exception: time.sleep(1 + 2 * k)
        for r in rows or []:
            ts = dt.datetime.fromtimestamp(r[0], dt.timezone.utc)
            out[ts] = (ts, float(r[3]), float(r[2]), float(r[1]), float(r[4]), float(r[5]))
        t = t2; time.sleep(0.12)
    return [out[k] for k in sorted(out)][:-1]


def resample(bars, minutes):
    out, cur, key = [], None, None
    for ts, o, h, l, c, v in bars:
        k = int(ts.timestamp()) // (minutes * 60)
        if k != key:
            if cur: out.append(tuple(cur))
            key = k; cur = [dt.datetime.fromtimestamp(k * minutes * 60, dt.timezone.utc), o, h, l, c, v]
        else: cur[2] = max(cur[2], h); cur[3] = min(cur[3], l); cur[4] = c; cur[5] += v
    if cur: out.append(tuple(cur))
    return out[:-1]


# ------------------------------------------------------------------ indicators
def ema(xs, n):
    out, k, e = [None] * len(xs), 2 / (n + 1), None
    for i, x in enumerate(xs):
        e = x if e is None else e + k * (x - e); out[i] = e if i >= n - 1 else None
    return out


def sma(xs, n):
    out, s = [None] * len(xs), 0.0
    for i, x in enumerate(xs):
        s += x
        if i >= n: s -= xs[i - n]
        if i >= n - 1: out[i] = s / n
    return out


def stdev(xs, n):
    out = [None] * len(xs)
    for i in range(n - 1, len(xs)):
        w = xs[i - n + 1:i + 1]; m = sum(w) / n; out[i] = (sum((x - m) ** 2 for x in w) / n) ** 0.5
    return out


def atr(bars, n=14):
    tr = [bars[0][2] - bars[0][3]] + [max(bars[i][2] - bars[i][3], abs(bars[i][2] - bars[i - 1][4]), abs(bars[i][3] - bars[i - 1][4])) for i in range(1, len(bars))]
    out, a = [None] * len(bars), None
    for i in range(len(bars)):
        if i == n - 1: a = sum(tr[:n]) / n
        elif i >= n: a = (a * (n - 1) + tr[i]) / n
        out[i] = a
    return out


def rsi(cl, n=14):
    out, g, l = [None] * len(cl), 0.0, 0.0
    for i in range(1, len(cl)):
        d = cl[i] - cl[i - 1]; up, dn = max(d, 0), max(-d, 0)
        if i <= n: g += up / n; l += dn / n
        else: g = (g * (n - 1) + up) / n; l = (l * (n - 1) + dn) / n
        if i >= n: out[i] = 100 - 100 / (1 + g / l) if l else 100
    return out


def hh(bars, i, n): return max(b[2] for b in bars[max(0, i - n + 1):i + 1])
def ll(bars, i, n): return min(b[3] for b in bars[max(0, i - n + 1):i + 1])


def daily_maps(bars):
    """From any intraday bars: {date: +1/-1/0} for daily 12/21 EMA and close vs 50-day SMA, applied from the next day."""
    days = {}
    for b in bars: days[b[0].date()] = b[4]
    ds = sorted(days); cl = [days[d] for d in ds]
    e12, e21, s50 = ema(cl, 12), ema(cl, 21), sma(cl, 50)
    xo, tr = {}, {}
    for i in range(len(ds) - 1):
        nd = ds[i + 1]
        xo[nd] = (1 if e12[i] > e21[i] else -1) if e21[i] else 0
        tr[nd] = (1 if cl[i] > s50[i] else -1) if s50[i] else 0
    return xo, tr


# ------------------------------------------------------------------ engine
def simulate(bars, sig, ex, hours_per_bar):
    """sig[i] = (side, stop, target|None, max_bars|None) taken at bar i close when flat (or reverses an opposite position).
    ex[i] = set of sides to close at bar i close. Returns trades."""
    trades, pos = [], None
    for i in range(len(bars)):
        ts, o, h, l, c, v = bars[i]
        if pos and i > pos["i"]:
            s = pos["side"]; done = None
            # adverse excursion before any exit on this bar (worst case: low first for longs)
            adverse = (pos["entry"] - l) / pos["entry"] if s > 0 else (h - pos["entry"]) / pos["entry"]
            pos["mae"] = max(pos["mae"], adverse)
            if s > 0 and l <= pos["stop"]: done = (min(o, pos["stop"]), "stop")
            elif s < 0 and h >= pos["stop"]: done = (max(o, pos["stop"]), "stop")
            elif pos["target"] and s > 0 and h >= pos["target"]: done = (max(o, pos["target"]), "target")
            elif pos["target"] and s < 0 and l <= pos["target"]: done = (min(o, pos["target"]), "target")
            elif s in ex[i]: done = (c, "exit rule")
            elif pos["max"] and i - pos["i"] >= pos["max"]: done = (c, "time")
            elif sig[i] and sig[i][0] == -s: done = (c, "reverse")
            if done:
                trades.append(close_trade(pos, done[0], done[1], ts, i, hours_per_bar)); pos = None
        if not pos and sig[i]:
            side, stop, target, mx = sig[i]
            if stop and ((side > 0 and stop < c) or (side < 0 and stop > c)) and abs(c - stop) / c > 0.0005:
                pos = {"i": i, "ts": ts, "side": side, "entry": c, "stop": stop, "target": target, "max": mx, "mae": 0.0}
    return trades


def close_trade(pos, px, why, ts, i, hpb):
    s = pos["side"]; gross = s * (px / pos["entry"] - 1)
    held_h = (i - pos["i"]) * hpb
    fund = FUND_8H * held_h / 8 if s > 0 else 0.0
    return {"t": pos["ts"], "side": s, "gross": gross, "net": gross - 2 * FEE - fund, "stop_dist": abs(pos["entry"] - pos["stop"]) / pos["entry"],
            "mae": pos["mae"], "why": why, "hours": held_h}


def stats(trades):
    n = len(trades)
    if n < 2: return {"trades": n}
    r = [t["net"] for t in trades]; m = sum(r) / n; sd = (sum((x - m) ** 2 for x in r) / (n - 1)) ** 0.5 or 1e-12
    wins = [x for x in r if x > 0]; losses = [-x for x in r if x <= 0]
    return {"trades": n, "win_rate_pct": round(100 * len(wins) / n, 1), "avg_trade_pct": round(100 * m, 3), "t_stat": round(m / sd * math.sqrt(n), 2),
            "profit_factor": round(sum(wins) / sum(losses), 2) if losses and sum(losses) else None}


def levered(trades, lev_max, years):
    """Sized mode (2% risk, capped at max leverage) and maxlev mode (whole account at max leverage)."""
    eq = peak = 1.0; dd = 0.0; liq_sized = 0
    for t in trades:
        lev = min(RISK / max(t["stop_dist"], 1e-6), lev_max)
        if t["mae"] >= 1 / lev - 0.005: liq_sized += 1; eq *= max(0.0, 1 - 1.0); break
        eq *= max(0.0, 1 + lev * t["net"]); peak = max(peak, eq); dd = min(dd, eq / peak - 1)
    eqm = 1.0; liq_at = None
    for k, t in enumerate(trades):
        if t["mae"] >= 1 / lev_max - 0.005: eqm = 0.0; liq_at = str(t["t"])[:10]; break
        eqm *= max(0.0, 1 + lev_max * t["net"])
    cagr = (eq ** (1 / years) - 1) * 100 if eq > 0 and years > 0 else -100.0
    return {"sized_total_pct": round((eq - 1) * 100, 1), "sized_cagr_pct": round(cagr, 1), "sized_max_dd_pct": round(dd * 100, 1),
            "sized_liquidations": liq_sized, "maxlev_total_pct": round((eqm - 1) * 100, 1), "maxlev_liquidated_on": liq_at}


# ------------------------------------------------------------------ the traders' rules
def mayne_monday(bars, target="opposite", trend=None, **_):
    n = len(bars); sig = [None] * n; ex = [set() for _ in range(n)]
    loc = [b[0].astimezone(NY) for b in bars]
    week = None; mh = ml = None; swept_lo = swept_hi = None; used = set()
    for i in range(n):
        d = loc[i]; wd = d.weekday(); wk = d.isocalendar()[:2]
        if wk != week: week = wk; mh = ml = None; swept_lo = swept_hi = None; used = set()
        if wd == 0:
            mh = bars[i][2] if mh is None else max(mh, bars[i][2]); ml = bars[i][3] if ml is None else min(ml, bars[i][3]); continue
        if mh is None or wd > 4: ex[i] = {1, -1}; continue
        if wd == 4 and d.hour == 23: ex[i] = {1, -1}  # flat by the end of Friday (New York)
        mid = (mh + ml) / 2; c = bars[i][4]
        if bars[i][3] < ml: swept_lo = min(swept_lo or bars[i][3], bars[i][3])
        if bars[i][2] > mh: swept_hi = max(swept_hi or bars[i][2], bars[i][2])
        t = trend.get(bars[i][0].date(), 0) if trend is not None else 0
        if swept_lo and c > ml and 1 not in used and (trend is None or t >= 0):
            sig[i] = (1, swept_lo, mh if target == "opposite" else mid, None); used.add(1); swept_lo = None
        elif swept_hi and c < mh and -1 not in used and (trend is None or t <= 0):
            sig[i] = (-1, swept_hi, ml if target == "opposite" else mid, None); used.add(-1); swept_hi = None
    return sig, ex


def rush_macd(bars, rr=1.5, **_):
    cl = [b[4] for b in bars]; e200 = ema(cl, 200); f, s = ema(cl, 12), ema(cl, 26)
    macd = [a - b if a is not None and b is not None else None for a, b in zip(f, s)]
    sigl = [None] * len(cl); start = next(i for i, x in enumerate(macd) if x is not None)
    for i, x in zip(range(start, len(cl)), ema(macd[start:], 9)): sigl[i] = x
    n = len(bars); sig = [None] * n; ex = [set() for _ in range(n)]
    for i in range(1, n):
        if None in (e200[i], sigl[i], sigl[i - 1]): continue
        c = cl[i]
        if c > e200[i] and macd[i - 1] <= sigl[i - 1] and macd[i] > sigl[i] and macd[i] < 0:
            st = ll(bars, i, 10); sig[i] = (1, st, c + rr * (c - st), None)
        elif c < e200[i] and macd[i - 1] >= sigl[i - 1] and macd[i] < sigl[i] and macd[i] > 0:
            st = hh(bars, i, 10); sig[i] = (-1, st, c - rr * (st - c), None)
    return sig, ex


def xo_ema(bars, bias=None, **_):
    cl = [b[4] for b in bars]; a, b = ema(cl, 12), ema(cl, 21)
    n = len(bars); sig = [None] * n; ex = [set() for _ in range(n)]
    for i in range(1, n):
        if b[i - 1] is None: continue
        up = a[i] > b[i]; was = a[i - 1] > b[i - 1]
        ex[i] = {-1} if up else {1}
        bz = bias.get(bars[i][0].date(), 0) if bias is not None else 0
        if up and not was and (bias is None or bz > 0): sig[i] = (1, ll(bars, i, 10), None, None)
        elif not up and was and (bias is None or bz < 0): sig[i] = (-1, hh(bars, i, 10), None, None)
    return sig, ex


def josh_ichimoku(bars, ts=9, ks=26, ss=52, **_):
    n = len(bars); sig = [None] * n; ex = [set() for _ in range(n)]
    ten = [(hh(bars, i, ts) + ll(bars, i, ts)) / 2 if i >= ts - 1 else None for i in range(n)]
    kij = [(hh(bars, i, ks) + ll(bars, i, ks)) / 2 if i >= ks - 1 else None for i in range(n)]
    spb = [(hh(bars, i, ss) + ll(bars, i, ss)) / 2 if i >= ss - 1 else None for i in range(n)]
    for i in range(ss + ks, n):
        j = i - ks  # cloud plotted ks bars ahead, so the cloud now comes from ks bars ago
        if None in (ten[j], kij[j], spb[j]): continue
        top, bot = max((ten[j] + kij[j]) / 2, spb[j]), min((ten[j] + kij[j]) / 2, spb[j]); c = bars[i][4]
        lag_up, lag_dn = c > bars[i - ks][4], c < bars[i - ks][4]
        tk_up = ten[i] > kij[i]
        ex[i] = set()
        if not tk_up or c < top: ex[i].add(1)
        if tk_up or c > bot: ex[i].add(-1)
        if c > top and tk_up and lag_up: sig[i] = (1, kij[i], None, None)
        elif c < bot and not tk_up and lag_dn: sig[i] = (-1, kij[i], None, None)
    # only fresh breakouts: drop a signal if the previous bar already qualified
    for i in range(n - 1, 0, -1):
        if sig[i] and sig[i - 1] and sig[i - 1][0] == sig[i][0]: sig[i] = None
    return sig, ex


def vays_td9(bars, perfected=False, **_):
    n = len(bars); sig = [None] * n; ex = [set() for _ in range(n)]; buy = sell = 0
    for i in range(4, n):
        c = bars[i][4]
        buy = buy + 1 if c < bars[i - 4][4] else 0
        sell = sell + 1 if c > bars[i - 4][4] else 0
        if buy == 9:
            perf = min(bars[i][3], bars[i - 1][3]) <= min(bars[i - 2][3], bars[i - 3][3])
            if perf or not perfected:
                st = ll(bars, i, 9); sig[i] = (1, st, c + 1.5 * (c - st), 12)
        elif sell == 9:
            perf = max(bars[i][2], bars[i - 1][2]) >= max(bars[i - 2][2], bars[i - 3][2])
            if perf or not perfected:
                st = hh(bars, i, 9); sig[i] = (-1, st, c - 1.5 * (st - c), 12)
    return sig, ex


def krown_div(bars, stoch=False, k=3, **_):
    cl = [b[4] for b in bars]; r = rsi(cl, 14); n = len(bars); sig = [None] * n; ex = [set() for _ in range(n)]
    # Stoch RSI (14, 3, 3)
    sk = [None] * n
    for i in range(28, n):
        w = [x for x in r[i - 13:i + 1] if x is not None]
        if len(w) == 14: sk[i] = 100 * (r[i] - min(w)) / ((max(w) - min(w)) or 1e-9)
    kk = sma([x if x is not None else 50 for x in sk], 3); dd = sma([x if x is not None else 50 for x in kk], 3)
    plo = phi = None
    for i in range(2 * k + 15, n):
        p = i - k
        if all(bars[p][3] < bars[j][3] for j in range(p - k, p + k + 1) if j != p) and r[p] is not None:
            if plo and bars[p][3] < plo[1] and r[p] > plo[2] and r[p] < 40 and p - plo[0] <= 60:
                if not stoch or (kk[i] is not None and dd[i] is not None and kk[i] > dd[i]):
                    c = cl[i]; st = bars[p][3] * 0.999; sig[i] = (1, st, c + 2 * (c - st), None)
            plo = (p, bars[p][3], r[p])
        if all(bars[p][2] > bars[j][2] for j in range(p - k, p + k + 1) if j != p) and r[p] is not None:
            if phi and bars[p][2] > phi[1] and r[p] < phi[2] and r[p] > 60 and p - phi[0] <= 60:
                if not stoch or (kk[i] is not None and dd[i] is not None and kk[i] < dd[i]):
                    c = cl[i]; st = bars[p][2] * 1.001; sig[i] = (-1, st, c - 2 * (st - c), None)
            phi = (p, bars[p][2], r[p])
    return sig, ex


def carter_squeeze(bars, ema_stack=False, **_):
    cl = [b[4] for b in bars]; n = len(bars); m20 = sma(cl, 20); sd = stdev(cl, 20); a = atr(bars, 20)
    e8, e21 = ema(cl, 8), ema(cl, 21)
    on = [m20[i] is not None and a[i] is not None and m20[i] + 2 * sd[i] < m20[i] + 1.5 * a[i] for i in range(n)]
    # momentum: linear-regression value of close minus the Donchian/SMA midline, 20 bars
    base = [cl[i] - ((hh(bars, i, 20) + ll(bars, i, 20)) / 2 + m20[i]) / 2 if m20[i] is not None else None for i in range(n)]
    mom = [None] * n; L = 20; xs = list(range(L)); xm = sum(xs) / L; sxx = sum((x - xm) ** 2 for x in xs)
    for i in range(L + 20, n):
        ys = base[i - L + 1:i + 1]; ym = sum(ys) / L
        slope = sum((x - xm) * (y - ym) for x, y in zip(xs, ys)) / sxx; mom[i] = ym + slope * (L - 1 - xm)
    sig = [None] * n; ex = [set() for _ in range(n)]; run = 0
    for i in range(L + 22, n):
        run = run + 1 if on[i - 1] else 0
        if mom[i] < mom[i - 1] < mom[i - 2]: ex[i].add(1)
        if mom[i] > mom[i - 1] > mom[i - 2]: ex[i].add(-1)
        if on[i - 1] and not on[i] and run >= 6:
            if mom[i] > 0 and mom[i] > mom[i - 1] and (not ema_stack or e8[i] > e21[i]): sig[i] = (1, ll(bars, i, 10), None, None)
            elif mom[i] < 0 and mom[i] < mom[i - 1] and (not ema_stack or e8[i] < e21[i]): sig[i] = (-1, hh(bars, i, 10), None, None)
    return sig, ex


def shannon_vwap(bars, anchor="day", trend=None, **_):
    n = len(bars); sig = [None] * n; ex = [set() for _ in range(n)]; key = None; pv = vv = 0.0; vw = [None] * n
    for i, (ts, o, h, l, c, v) in enumerate(bars):
        k = ts.date() if anchor == "day" else ts.date().isocalendar()[:2]
        if k != key: key = k; pv = vv = 0.0
        pv += (h + l + c) / 3 * v; vv += v; vw[i] = pv / vv if vv else c
    for i in range(1, n):
        c, pc = bars[i][4], bars[i - 1][4]
        if vw[i] is None or vw[i - 1] is None: continue
        if c < vw[i]: ex[i].add(1)
        if c > vw[i]: ex[i].add(-1)
        t = trend.get(bars[i][0].date(), 0) if trend is not None else 0
        if pc <= vw[i - 1] and c > vw[i] and (trend is None or t > 0): sig[i] = (1, ll(bars, i, 10), None, None)
        elif pc >= vw[i - 1] and c < vw[i] and (trend is None or t < 0): sig[i] = (-1, hh(bars, i, 10), None, None)
    return sig, ex


TRADERS = {
    "mayne_monday": ("Trader Mayne", "Monday range sweep and reclaim", mayne_monday,
                     ["1h"], [("target=opposite", {"target": "opposite"}), ("target=mid", {"target": "mid"}),
                              ("target=opposite, daily 50d trend", {"target": "opposite", "trend": "tr"}), ("target=mid, daily 50d trend", {"target": "mid", "trend": "tr"})]),
    "rush_macd": ("Trading Rush", "MACD cross + 200 EMA", rush_macd, ["15m", "1h", "4h"], [("1.5R", {"rr": 1.5}), ("2R", {"rr": 2.0})]),
    "xo_ema": ("Trader XO", "12/21 EMA cross", xo_ema, ["15m", "1h", "4h"], [("plain", {}), ("daily 12/21 bias", {"bias": "xo"})]),
    "josh_ichimoku": ("Josh Olszewicz", "Ichimoku Kumo breakout", josh_ichimoku, ["1h", "4h"], [("9/26/52", {}), ("20/60/120", {"ts": 20, "ks": 60, "ss": 120})]),
    "vays_td9": ("Tone Vays", "TD Sequential 9 fade", vays_td9, ["1h", "4h"], [("any 9", {}), ("perfected 9", {"perfected": True})]),
    "krown_div": ("Krown", "RSI divergence", krown_div, ["1h", "4h"], [("plain", {}), ("Stoch RSI confirm", {"stoch": True})]),
    "carter_squeeze": ("John Carter", "TTM Squeeze", carter_squeeze, ["15m", "1h", "4h"], [("plain", {}), ("8/21 EMA stack", {"ema_stack": True})]),
    "shannon_vwap": ("Brian Shannon", "Anchored VWAP", shannon_vwap, ["1h"], [("daily VWAP", {"anchor": "day"}), ("weekly VWAP", {"anchor": "week"}),
                                                                             ("daily VWAP, 50d trend", {"anchor": "day", "trend": "tr"}), ("weekly VWAP, 50d trend", {"anchor": "week", "trend": "tr"})]),
}
HPB = {"15m": 0.25, "1h": 1.0, "4h": 4.0}


def main():
    res = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "settings": {
        "fee_per_side_pct": FEE * 100, "funding_longs_pct_per_8h": FUND_8H * 100, "risk_per_trade_pct": RISK * 100, "max_leverage": MAX_LEV,
        "pass": "best version per trader+coin picked on first half; second half t>=2.5, 30+ trades, profitable sized-leveraged, no liquidation, full period profitable, 10%+ a year (Mel)"},
        "tests": [], "picks": [], "passed": [], "errors": []}
    data = {}
    for sym in COINS:
        try:
            h1 = coinbase(sym, 3600, DAYS_1H); m15 = coinbase(sym, 900, DAYS_15M)
        except Exception as e: res["errors"].append(f"{sym}: {e}"); continue
        if len(h1) < 5000: res["errors"].append(f"{sym}: only {len(h1)} hourly bars"); continue
        data[sym] = {"1h": h1, "4h": resample(h1 + [h1[-1]], 240), "15m": m15}
        print(sym, len(h1), "1h bars,", len(m15), "15m bars", flush=True)
    for sym, d in data.items():
        xo, tr = daily_maps(d["1h"]); maps = {"xo": xo, "tr": tr}
        for key, (who, what, fn, tfs, versions) in TRADERS.items():
            rows = []
            for tf in tfs:
                bars = d[tf]
                if len(bars) < 500: continue
                yrs = (bars[-1][0] - bars[0][0]).days / 365.25; mid = bars[0][0] + (bars[-1][0] - bars[0][0]) / 2
                for vname, kw in versions:
                    kw2 = {k: (maps[v] if k in ("trend", "bias") else v) for k, v in kw.items()}
                    try:
                        sig, ex = fn(bars, **kw2); trades = simulate(bars, sig, ex, HPB[tf])
                    except Exception as e:
                        res["errors"].append(f"{sym} {key} {tf} {vname}: {e!r}"); continue
                    a, b = [t for t in trades if t["t"] < mid], [t for t in trades if t["t"] >= mid]
                    r = {"trader": who, "rule": what, "key": key, "coin": NAMES[sym], "symbol": sym, "timeframe": tf, "version": vname,
                         "from": str(bars[0][0])[:10], "to": str(bars[-1][0])[:10], "full": stats(trades), "first_half": stats(a), "second_half": stats(b),
                         "lev_full": levered(trades, MAX_LEV[sym], yrs), "lev_second_half": levered(b, MAX_LEV[sym], yrs / 2),
                         "by_exit": {w: sum(1 for t in trades if t["why"] == w) for w in ("stop", "target", "exit rule", "time", "reverse")}}
                    rows.append(r); res["tests"].append(r)
                    f = r["full"]; print(sym, key, tf, vname, f.get("trades"), f.get("avg_trade_pct"), f.get("t_stat"), r["lev_full"]["sized_total_pct"], flush=True)
            # walk-forward pick: best first-half t among versions with 30+ first-half trades
            cands = [r for r in rows if r["first_half"].get("trades", 0) >= 30 and r["first_half"].get("t_stat") is not None]
            if not cands: continue
            best = max(cands, key=lambda r: r["first_half"]["t_stat"]); s2 = best["second_half"]
            ok = bool(best["first_half"]["t_stat"] > 0 and s2.get("trades", 0) >= 30 and (s2.get("t_stat") or 0) >= T_PASS
                      and best["lev_second_half"]["sized_total_pct"] > 0 and best["lev_full"]["sized_liquidations"] == 0
                      and best["lev_full"]["sized_total_pct"] > 0 and best["lev_full"]["sized_cagr_pct"] >= MIN_CAGR)
            pick = {"trader": who, "rule": what, "coin": NAMES[sym], "timeframe": best["timeframe"], "version": best["version"],
                    "first_half_t": best["first_half"]["t_stat"], "second_half_t": s2.get("t_stat"), "second_half_trades": s2.get("trades"),
                    "second_half_avg_trade_pct": s2.get("avg_trade_pct"), "full_t": best["full"].get("t_stat"),
                    "sized_total_pct": best["lev_full"]["sized_total_pct"], "sized_cagr_pct": best["lev_full"]["sized_cagr_pct"], "sized_max_dd_pct": best["lev_full"]["sized_max_dd_pct"],
                    "maxlev_total_pct": best["lev_full"]["maxlev_total_pct"], "maxlev_liquidated_on": best["lev_full"]["maxlev_liquidated_on"], "passed": ok}
            res["picks"].append(pick)
            if ok: res["passed"].append(pick)
    # Bonferroni check over every version tried (one-sided p 0.05)
    N = max(1, len(res["tests"])); z = bonferroni_z(0.05 / N)
    res["bonferroni"] = {"versions_tried": N, "t_needed": round(z, 2),
                         "clearing_it": [f'{r["trader"]} {r["coin"]} {r["timeframe"]} {r["version"]} t={r["full"]["t_stat"]}' for r in res["tests"] if (r["full"].get("t_stat") or 0) >= z]}
    json.dump(res, open(OUT, "w"), indent=1, default=str)
    print("versions:", N, "bonferroni t:", round(z, 2))
    for p in res["picks"]: print("PICK", p)
    print("passed:", [(p["trader"], p["coin"], p["timeframe"], p["version"]) for p in res["passed"]])


def bonferroni_z(p):
    lo, hi = 0.0, 10.0
    for _ in range(60):
        m = (lo + hi) / 2
        if 0.5 * math.erfc(m / math.sqrt(2)) > p: lo = m
        else: hi = m
    return hi


if __name__ == "__main__":
    main()
