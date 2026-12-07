#!/usr/bin/env python3
"""Opening-range breakout (ORB) on US stock indices with 1-minute bars (the owner, Dec 6 2026: "Backtest ORB strategy on
indices and if it's profitable trade that also"). The Dec 5 test used hourly bars and failed; this one uses minute data.

Data: Dukascopy's free historical feed (1-minute bid candles, no key) for the S&P 500, Nasdaq 100, Dow and Russell 2000
CFDs, about 5 years. US cash session 9:30-16:00 New York time. Each trade's return is unlevered, after COST per side.

Rules (one trade a day at most, always flat by the close):
  orb5_direction  Zarattini & Aziz (2023): the first 5-minute candle's direction; enter at the next minute's open, stop at the
                  far end of that candle, exit at the close (or a 10R target).
  orbN_breakout   classic breakout of the first N minutes' range (N = 5, 15, 30): buy the first close above the range high
                  (sell below the low), stop at the other side, exit at the close.
  orbN_breakout_trend  the same, only in the direction of the index's 20-day trend.
Pass: t-stat >= 2.5 on daily returns, Sharpe >= 0.5, profitable in both halves after costs (about 30 tests).
Writes orb.json. PAPER RESEARCH ONLY. Not financial advice.
"""
import json, lzma, math, os, struct, time, urllib.request, datetime as dt
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "orb.json")
NY = ZoneInfo("America/New_York")
INSTR = {"USA500IDXUSD": ("S&P 500", "^GSPC"), "USATECHIDXUSD": ("Nasdaq 100", "^NDX"),
         "USSC2000IDXUSD": ("Russell 2000", "^RUT")}  # the three Kalshi lists as perpetuals (US500, US Tech 100, US 2000)
COST = 0.0002   # per side: about 1 bp spread plus fees on an index perpetual or future
YEARS = 3


def fetch_day(instr, day):
    url = f"https://datafeed.dukascopy.com/datafeed/{instr}/{day.year}/{day.month - 1:02d}/{day.day:02d}/BID_candles_min_1.bi5"
    for k in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "orb-research/1.0"})
            with urllib.request.urlopen(req, timeout=15) as r: raw = r.read()
            if not raw: return day, []
            data = lzma.decompress(raw)
            recs = [struct.unpack(">IIIIIf", data[i:i + 24]) for i in range(0, len(data) - 23, 24)]
            return day, recs
        except urllib.error.HTTPError as e:
            if e.code == 404: return day, []
            time.sleep(0.5 + k)
        except Exception:
            time.sleep(0.5 + k)
    return day, None


CACHE = os.path.join(HERE, "data", "minute")
BUDGET_S = float(os.environ.get("ORB_BUDGET_MIN", "300")) * 60  # the free feed throttles hard: fetch what fits, keep it, resume next run
T_START = time.time()


def _cache_path(instr, ym):
    return os.path.join(CACHE, instr, f"{ym}.json.gz")


def _read_cache(instr):
    import gzip, glob
    out = {}
    for f in glob.glob(os.path.join(CACHE, instr, "*.json.gz")):
        for k, v in json.load(gzip.open(f, "rt")).items(): out[dt.date.fromisoformat(k)] = v
    return out


def _write_cache(instr, cache):
    import gzip
    by_month = {}
    for d, v in cache.items(): by_month.setdefault(d.strftime("%Y-%m"), {})[d.isoformat()] = v
    os.makedirs(os.path.join(CACHE, instr), exist_ok=True)
    for ym, m in by_month.items():
        with gzip.open(_cache_path(instr, ym), "wt") as f: json.dump(m, f, separators=(",", ":"))


def load(instr):
    end = dt.date.today() - dt.timedelta(days=1); start = end - dt.timedelta(days=365 * YEARS)
    days = [start + dt.timedelta(days=i) for i in range((end - start).days + 1)]
    days = [d for d in days if d.weekday() < 5]
    cache = _read_cache(instr)
    todo = [d for d in days if d not in cache]
    t0 = time.time(); done = 0
    for i in range(0, len(todo), 40):
        if time.time() - T_START > BUDGET_S: break
        with ThreadPoolExecutor(6) as ex: got = list(ex.map(lambda d: fetch_day(instr, d), todo[i:i + 40]))
        for d, recs in got:
            if recs is not None: cache[d] = [list(r) for r in recs if 13 * 3600 <= r[0] < 21 * 3600 + 1800]; done += 1  # US session only
        if i % 400 == 0: _write_cache(instr, cache)
    _write_cache(instr, cache)
    have = sum(1 for d in days if d in cache)
    print(f"{instr}: fetched {done} new days in {time.time() - t0:.0f}s; cached {have} of {len(days)} weekdays", flush=True)
    coverage = have / len(days)
    rows = []
    for day in days:
        recs = cache.get(day)
        if not recs: continue
        base = dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc)
        for t, a, b, c, d, v in recs:
            if v <= 0: continue
            rows.append((base + dt.timedelta(seconds=t), a, b, c, d))
    if not rows: return [], coverage
    o, cl, lo, hi = 1, 2, 3, 4  # Dukascopy candles: open, close, low, high; check and fall back if not
    if sum(1 for r in rows[:2000] if r[4] >= max(r[1], r[2]) and r[3] <= min(r[1], r[2])) < 1800:
        o, hi, lo, cl = 1, 2, 3, 4
    return [(r[0], r[o], r[hi], r[lo], r[cl]) for r in rows], coverage


def scale(rows, ref_sym):
    import yfinance as yf
    h = yf.Ticker(ref_sym).history(period="1mo", interval="1d")
    ref = float(h["Close"].iloc[-1]) if len(h) else None
    med = sorted(r[4] for r in rows[-5000:])[2500]
    div = 1.0
    if ref:
        for d in (1, 10, 100, 1000, 10000, 100000):
            if 0.5 < (med / d) / ref < 2: div = d; break
    return [(t, o / div, h / div, l / div, c / div) for t, o, h, l, c in rows], div


def sessions(rows):
    days = {}
    for t, o, h, l, c in rows:
        lt = t.astimezone(NY)
        if (lt.hour, lt.minute) < (9, 30) or (lt.hour, lt.minute) >= (16, 0): continue
        days.setdefault(lt.date(), []).append((lt, o, h, l, c))
    return {d: b for d, b in days.items() if len(b) >= 300}


def simulate(days, rule, n_open, trend_filter):
    """Daily returns (0 on no-trade days) for one rule."""
    ds = sorted(days); closes = {d: days[d][-1][4] for d in ds}; out = []
    for k, d in enumerate(ds):
        bars = days[d]; rng = bars[:n_open]
        hi, lo = max(b[2] for b in rng), min(b[3] for b in rng)
        side, entry, stop = 0, None, None
        trend = 0
        if k >= 20:
            avg = sum(closes[x] for x in ds[k - 20:k]) / 20; trend = 1 if closes[ds[k - 1]] > avg else -1
        if rule == "direction":
            o, c = rng[0][1], rng[-1][4]
            if c == o: out.append((d, 0.0)); continue
            side = 1 if c > o else -1
            if trend_filter and side != trend: out.append((d, 0.0)); continue
            entry_i = n_open; entry = bars[entry_i][1]; stop = lo if side == 1 else hi
        else:
            entry_i = None
            for i in range(n_open, len(bars) - 1):
                c = bars[i][4]
                if c > hi: side = 1
                elif c < lo: side = -1
                else: continue
                if trend_filter and side != trend: side = 0; break
                entry_i = i + 1; entry = bars[entry_i][1]; stop = lo if side == 1 else hi; break
            if not side: out.append((d, 0.0)); continue
        risk = abs(entry - stop)
        if risk <= 0: out.append((d, 0.0)); continue
        target = entry + side * 10 * risk
        exit_px = bars[-1][4]
        for b in bars[entry_i:]:
            if (side == 1 and b[3] <= stop) or (side == -1 and b[2] >= stop): exit_px = stop; break
            if (side == 1 and b[2] >= target) or (side == -1 and b[3] <= target): exit_px = target; break
        out.append((d, side * (exit_px / entry - 1) - 2 * COST))
    return out


def stats(rets):
    rs = [r for _, r in rets]; n = len(rs); trades = sum(1 for r in rs if r)
    if n < 200 or trades < 50: return {"days": n, "trades": trades, "passed": False}
    m = sum(rs) / n; sd = (sum((x - m) ** 2 for x in rs) / (n - 1)) ** 0.5 or 1e-12
    h = n // 2; h1, h2 = sum(rs[:h]), sum(rs[h:]); eq = peak = 1.0; dd = 0.0
    for r in rs: eq *= 1 + r; peak = max(peak, eq); dd = min(dd, eq / peak - 1)
    wins = sum(1 for r in rs if r > 0)
    out = {"from": str(rets[0][0]), "to": str(rets[-1][0]), "days": n, "trades": trades, "win_rate": round(wins / trades, 3),
           "avg_trade_bps": round(sum(rs) / trades * 1e4, 2), "ann_return_pct": round(m * 252 * 100, 1),
           "sharpe": round(m / sd * math.sqrt(252), 2), "t_stat": round(m / sd * math.sqrt(n), 2), "max_drawdown_pct": round(dd * 100, 1),
           "first_half_pct": round(h1 * 100, 1), "second_half_pct": round(h2 * 100, 1), "total_return_pct": round((eq - 1) * 100, 1)}
    out["passed"] = bool(out["t_stat"] >= 2.5 and out["sharpe"] >= 0.5 and h1 > 0 and h2 > 0)
    return out


def main():
    res = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "errors": [], "tests": [],
           "cost_per_side": COST, "pass_rule": "t >= 2.5, Sharpe >= 0.5, both halves profitable after costs"}
    for instr, (name, ref) in INSTR.items():
        try:
            rows, coverage = load(instr)
            res.setdefault("coverage", {})[name] = round(coverage, 3)
            if coverage < 0.65: res["errors"].append(f"{name}: only {coverage:.0%} of days downloaded so far; the next run continues"); continue
            rows, div = scale(rows, ref)
            days = sessions(rows)
        except Exception as e:
            res["errors"].append(f"{name}: {type(e).__name__}: {str(e)[:80]}"); continue
        for rule, n_open, tf, label in [("direction", 5, False, "orb5_direction"), ("direction", 5, True, "orb5_direction_trend"),
                                        ("breakout", 5, False, "orb5_breakout"), ("breakout", 15, False, "orb15_breakout"),
                                        ("breakout", 30, False, "orb30_breakout"), ("breakout", 5, True, "orb5_breakout_trend"),
                                        ("breakout", 15, True, "orb15_breakout_trend"), ("breakout", 30, True, "orb30_breakout_trend")]:
            res["tests"].append({"rule": label, "index": name, "source": instr, "scale_divisor": div, **stats(simulate(days, rule, n_open, tf))})
    res["passed"] = [f"{t['rule']} {t['index']} (t {t['t_stat']}, {t['avg_trade_bps']} bps/trade)" for t in res["tests"] if t.get("passed")]
    json.dump(res, open(OUT, "w"), indent=1, default=str)
    print("errors:", res["errors"]); print("passed:", res["passed"])
    for t in res["tests"]: print(t["index"], t["rule"], t.get("t_stat"), t.get("sharpe"), t.get("avg_trade_bps"), t.get("trades"))


if __name__ == "__main__":
    main()
