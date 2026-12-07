#!/usr/bin/env python3
"""Top-down leveraged day trades with positive risk:reward only (Mel, Dec 7 2026: "test day trades in a different way ...
leverage on and looking at daily to 5 minute time frames with positive risk rewards only").

How this differs from the intraday tests that failed before:
  - ORB / break-of-structure / ICT (bos_rr.py) entered on breakouts of 15m/1h structure. Here the entry is a PULLBACK into a
    higher-timeframe level, with the trade only taken once the 5-minute chart turns back in the trend's direction.
  - Supertrend 1h/4h (active.py) was always-in. Here every trade has a stop at the 5m structure low/high and a fixed target,
    and the target must be at least 2R away or the trade is skipped.
  - 5m/15m entry timing (mtf.py) only timed the daily swing trade. Here 5m is the trigger of a separate day trade, flat
    within 24 hours.
  - The whole stack must agree: daily (bias), then optionally 4h and 1h trend, before a 5m entry.

Rules (long side; shorts mirror):
  bias     daily: yesterday's close > 50-day EMA and 20-day EMA > 50-day EMA.  4h / 1h: last completed bar's close > 21 EMA
           > 50 EMA. Stacks tested: D, D+4h, D+4h+1h.
  level    price (5m low) tags a level: the 1h 21 EMA, the 4h 21 EMA, or yesterday's high retested from above.
  trigger  within 12 five-minute bars of the tag, a 5m close above the highs of the previous 3 bars, back above the level.
  stop     the lowest low since 3 bars before the tag, minus 0.05%. Skip if the stop is under 0.4% or over 3% away (tiny stops
           are eaten by fees).
  target   2R, 3R, or the nearer of yesterday's high and the 20-bar 4h high, only if that is at least 2R away.
  time     flat after 24 hours (288 five-minute bars).
Costs, funding, leverage modes and the pass test are the same as futures_yt.py (0.1%/side, longs pay 0.01%/8h, 2% risk per
trade capped at Kalshi max leverage, walk-forward pick on the first half, second half t >= 2.5 with 30+ trades, 10%+ a year).
Data: Coinbase 5-minute candles, 2 years; Coinbase daily candles for the bias. Writes topdown.json.
PAPER RESEARCH ONLY. Not financial advice.
"""
import json, os, datetime as dt
import futures_yt as F

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "topdown.json")
DAYS_5M = int(os.environ.get("TD_DAYS_5M", "730"))
STACKS = ["D", "D+4h", "D+4h+1h"]
LEVELS = ["1h_ema21", "4h_ema21", "prev_day"]
TARGETS = ["2R", "3R", "htf_level"]
MIN_STOP, MAX_STOP = 0.004, 0.03


def trend_arr(bars):
    cl = [b[4] for b in bars]; e21, e50 = F.ema(cl, 21), F.ema(cl, 50)
    return [(1 if cl[i] > e21[i] > e50[i] else -1 if cl[i] < e21[i] < e50[i] else 0) if e50[i] else 0 for i in range(len(bars))], e21


def completed_index(b5, htf, minutes):
    """For each 5m bar, index of the latest higher-timeframe bar fully closed by that 5m bar's close (or -1)."""
    out, j = [], -1; step = dt.timedelta(minutes=minutes); five = dt.timedelta(minutes=5)
    for b in b5:
        end = b[0] + five
        while j + 1 < len(htf) and htf[j + 1][0] + step <= end: j += 1
        out.append(j)
    return out


def build(b5, daily):
    h1, h4 = F.resample(b5 + [b5[-1]], 60), F.resample(b5 + [b5[-1]], 240)
    t1, e1 = trend_arr(h1); t4, e4 = trend_arr(h4)
    i1, i4 = completed_index(b5, h1, 60), completed_index(b5, h4, 240)
    dcl = [b[4] for b in daily]; d20, d50 = F.ema(dcl, 20), F.ema(dcl, 50)
    dbias, pdh, pdl = {}, {}, {}
    for k in range(len(daily) - 1):
        nd = daily[k + 1][0].date()
        dbias[nd] = (1 if dcl[k] > d50[k] and d20[k] > d50[k] else -1 if dcl[k] < d50[k] and d20[k] < d50[k] else 0) if d50[k] else 0
        pdh[nd], pdl[nd] = daily[k][2], daily[k][3]
    h4hi = [F.hh(h4, j, 20) for j in range(len(h4))]; h4lo = [F.ll(h4, j, 20) for j in range(len(h4))]
    return dict(h1=h1, h4=h4, t1=t1, e1=e1, t4=t4, e4=e4, i1=i1, i4=i4, dbias=dbias, pdh=pdh, pdl=pdl, h4hi=h4hi, h4lo=h4lo)


def signals(b5, X, stack, level, target):
    n = len(b5); sig = [None] * n; ex = [set() for _ in range(n)]
    tag = {1: None, -1: None}
    for i in range(4, n):
        d = b5[i][0].date(); db = X["dbias"].get(d, 0); j1, j4 = X["i1"][i], X["i4"][i]
        if db == 0 or j1 < 50 or j4 < 50: continue
        side = db
        if "4h" in stack and X["t4"][j4] != side: continue
        if "1h" in stack and X["t1"][j1] != side: continue
        if level == "1h_ema21": lv = X["e1"][j1]
        elif level == "4h_ema21": lv = X["e4"][j4]
        else: lv = X["pdh"].get(d) if side > 0 else X["pdl"].get(d)
        if lv is None: continue
        o, h, l, c = b5[i][1:5]
        if (side > 0 and l <= lv and b5[i - 1][4] > lv) or (side < 0 and h >= lv and b5[i - 1][4] < lv): tag[side] = i
        t = tag[side]
        if t is None or i - t > 12: continue
        if side > 0 and c > max(b[2] for b in b5[i - 3:i]) and c > lv:
            st = min(b[3] for b in b5[max(0, t - 3):i + 1]) * 0.9995; dist = (c - st) / c
        elif side < 0 and c < min(b[3] for b in b5[i - 3:i]) and c < lv:
            st = max(b[2] for b in b5[max(0, t - 3):i + 1]) * 1.0005; dist = (st - c) / c
        else: continue
        if not (MIN_STOP <= dist <= MAX_STOP): continue
        R = abs(c - st)
        if target == "2R": tg = c + side * 2 * R
        elif target == "3R": tg = c + side * 3 * R
        else:
            if side > 0: cands = [x for x in (X["pdh"].get(d), X["h4hi"][j4]) if x and x > c]; tg = min(cands) if cands else None
            else: cands = [x for x in (X["pdl"].get(d), X["h4lo"][j4]) if x and x < c]; tg = max(cands) if cands else None
            if tg is None or abs(tg - c) < 2 * R: continue  # positive risk:reward only
        sig[i] = (side, st, tg, 288); tag[side] = None
    return sig, ex


def main():
    res = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "settings": {
        "fee_per_side_pct": F.FEE * 100, "funding_longs_pct_per_8h": F.FUND_8H * 100, "risk_per_trade_pct": F.RISK * 100,
        "max_leverage": F.MAX_LEV, "min_stop_pct": MIN_STOP * 100, "max_stop_pct": MAX_STOP * 100,
        "pass": "best version per coin picked on first half; second half t>=2.5, 30+ trades, profitable leveraged, no liquidation, full period profitable, 10%+ a year"},
        "tests": [], "picks": [], "passed": [], "errors": []}
    for sym in F.COINS:
        try: b5 = F.coinbase(sym, 300, DAYS_5M); daily = F.coinbase(sym, 86400, DAYS_5M + 120)
        except Exception as e: res["errors"].append(f"{sym}: {e}"); continue
        if len(b5) < 50000: res["errors"].append(f"{sym}: only {len(b5)} 5m bars"); continue
        print(sym, len(b5), "5m bars", len(daily), "days", flush=True)
        X = build(b5, daily); yrs = (b5[-1][0] - b5[0][0]).days / 365.25; mid = b5[0][0] + (b5[-1][0] - b5[0][0]) / 2; rows = []
        for stack in STACKS:
            for level in LEVELS:
                for target in TARGETS:
                    sig, ex = signals(b5, X, stack, level, target); trades = F.simulate(b5, sig, ex, 5 / 60)
                    a, b = [t for t in trades if t["t"] < mid], [t for t in trades if t["t"] >= mid]
                    cheap = [dict(t, net=t["net"] + F.FEE) for t in trades]  # info only: 0.05%/side (limit-order) fees
                    r = {"coin": F.NAMES[sym], "symbol": sym, "stack": stack, "level": level, "target": target,
                         "from": str(b5[0][0])[:10], "to": str(b5[-1][0])[:10], "full": F.stats(trades), "first_half": F.stats(a), "second_half": F.stats(b),
                         "lev_full": F.levered(trades, F.MAX_LEV[sym], yrs), "lev_second_half": F.levered(b, F.MAX_LEV[sym], yrs / 2),
                         "info_half_fees": {**F.stats(cheap), **F.levered(cheap, F.MAX_LEV[sym], yrs)},
                         "by_exit": {w: sum(1 for t in trades if t["why"] == w) for w in ("stop", "target", "time")},
                         "avg_stop_pct": round(100 * sum(t["stop_dist"] for t in trades) / len(trades), 2) if trades else None}
                    rows.append(r); res["tests"].append(r)
                    f = r["full"]; print(sym, stack, level, target, f.get("trades"), f.get("win_rate_pct"), f.get("avg_trade_pct"), f.get("t_stat"), r["lev_full"]["sized_cagr_pct"], flush=True)
        cands = [r for r in rows if r["first_half"].get("trades", 0) >= 30 and r["first_half"].get("t_stat") is not None]
        if not cands: continue
        best = max(cands, key=lambda r: r["first_half"]["t_stat"]); s2 = best["second_half"]
        ok = bool(best["first_half"]["t_stat"] > 0 and s2.get("trades", 0) >= 30 and (s2.get("t_stat") or 0) >= F.T_PASS
                  and best["lev_second_half"]["sized_total_pct"] > 0 and best["lev_full"]["sized_liquidations"] == 0
                  and best["lev_full"]["sized_total_pct"] > 0 and best["lev_full"]["sized_cagr_pct"] >= F.MIN_CAGR)
        pick = {"coin": F.NAMES[sym], "stack": best["stack"], "level": best["level"], "target": best["target"],
                "first_half_t": best["first_half"]["t_stat"], "second_half_t": s2.get("t_stat"), "second_half_trades": s2.get("trades"),
                "full_t": best["full"].get("t_stat"), "win_rate_pct": best["full"].get("win_rate_pct"),
                "sized_cagr_pct": best["lev_full"]["sized_cagr_pct"], "sized_max_dd_pct": best["lev_full"]["sized_max_dd_pct"],
                "maxlev_total_pct": best["lev_full"]["maxlev_total_pct"], "passed": ok}
        res["picks"].append(pick)
        if ok: res["passed"].append(pick)
    N = max(1, len(res["tests"])); z = F.bonferroni_z(0.05 / N)
    res["bonferroni"] = {"versions_tried": N, "t_needed": round(z, 2),
                         "clearing_it": [f'{r["coin"]} {r["stack"]} {r["level"]} {r["target"]} t={r["full"]["t_stat"]}' for r in res["tests"] if (r["full"].get("t_stat") or 0) >= z]}
    json.dump(res, open(OUT, "w"), indent=1, default=str)
    for p in res["picks"]: print("PICK", p)
    print("passed:", res["passed"])


if __name__ == "__main__":
    main()
