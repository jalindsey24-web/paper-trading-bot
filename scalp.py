#!/usr/bin/env python3
"""Scalping with leverage, holds of 3 to 90 minutes (Mel, Dec 7 2026: "Targets tiny price moves ... 1-minute charts ... strict
stop-losses ... with leverage"; "anywhere from 3-90 [minutes] it's all good").

No historical order-book or spread data is available for Kalshi perps, so this uses Coinbase 1-minute candles (about 120 days)
and charges spread + fees as one cost. The bot's loop is minutes, not seconds, so every entry is filled at the close of the
1-minute bar AFTER the signal (one minute of delay), which flatters nothing.
Rules (longs; shorts mirror), on 1-minute and 3-minute bars:
  fade        RSI(2) < 5 and close below Bollinger(20, 2.5): target the 20-bar average, stop 1.5 ATR(14)
  burst       a bar moving more than 2.5 ATR with volume over 3x its 20-bar average: follow it, stop at the bar's far end, target 2R
  ema_pull    EMA 9 > 21 > 50, price tags the 21 EMA and closes back up above the prior bar's high: stop at the swing low, target 1.5R
  vwap_fade   close more than 2 standard deviations from the day's VWAP: fade back to the VWAP, stop 1.5 ATR
  Hold limit: 15, 45 or 90 minutes (the earliest exits come after 3 minutes or less, by stop or target).
Costs: 0.1% per side (the bot's crypto cost) plus funding on longs; an info column shows the same trades at 0.02% per side
(maker-level) to show whether any edge exists before costs. Leverage, sizing and the pass test are as in futures_yt.py:
walk-forward pick per coin and rule on the first half, second half t >= 2.5 with 30+ trades, profitable with leverage, no
liquidation, 10%+ a year. Writes scalp.json. PAPER RESEARCH ONLY. Not financial advice.
"""
import json, os, datetime as dt
import futures_yt as F

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "scalp.json")
DAYS = int(os.environ.get("SCALP_DAYS", "120"))
RULES, TFS, HOLDS = ["fade", "burst", "ema_pull", "vwap_fade"], {"1m": 1, "3m": 3}, [15, 45, 90]


def signals(bars, rule, max_bars):
    cl = [b[4] for b in bars]; n = len(bars); a = F.atr(bars, 14); sig = [None] * n; ex = [set() for _ in range(n)]
    if rule == "fade":
        m, sd, r2 = F.sma(cl, 20), F.stdev(cl, 20), F.rsi(cl, 2)
        for i in range(60, n):
            if None in (m[i], r2[i], a[i]): continue
            c = cl[i]
            if r2[i] < 5 and c < m[i] - 2.5 * sd[i]: sig[i] = (1, c - 1.5 * a[i], m[i], max_bars)
            elif r2[i] > 95 and c > m[i] + 2.5 * sd[i]: sig[i] = (-1, c + 1.5 * a[i], m[i], max_bars)
    elif rule == "burst":
        va = F.sma([b[5] for b in bars], 20)
        for i in range(60, n):
            if a[i - 1] is None or not va[i - 1]: continue
            o, h, l, c, v = bars[i][1:6]
            if v < 3 * va[i - 1] or abs(c - o) < 2.5 * a[i - 1]: continue
            if c > o: sig[i] = (1, l, c + 2 * (c - l), max_bars)
            else: sig[i] = (-1, h, c - 2 * (h - c), max_bars)
    elif rule == "ema_pull":
        e9, e21, e50 = F.ema(cl, 9), F.ema(cl, 21), F.ema(cl, 50)
        for i in range(60, n):
            if e50[i] is None: continue
            c, l, h = cl[i], bars[i][3], bars[i][2]
            if e9[i] > e21[i] > e50[i] and min(l, bars[i - 1][3]) <= e21[i] and c > bars[i - 1][2]:
                st = F.ll(bars, i, 5); sig[i] = (1, st, c + 1.5 * (c - st), max_bars)
            elif e9[i] < e21[i] < e50[i] and max(h, bars[i - 1][2]) >= e21[i] and c < bars[i - 1][3]:
                st = F.hh(bars, i, 5); sig[i] = (-1, st, c - 1.5 * (st - c), max_bars)
    else:  # vwap_fade
        key = None; pv = vv = pv2 = 0.0
        for i, (ts, o, h, l, c, v) in enumerate(bars):
            k = ts.date()
            if k != key: key = k; pv = vv = pv2 = 0.0
            tp = (h + l + c) / 3; pv += tp * v; vv += v; pv2 += tp * tp * v
            if i < 60 or not vv or a[i] is None: continue
            vw = pv / vv; sd = max(pv2 / vv - vw * vw, 0) ** 0.5
            if sd <= 0: continue
            if c < vw - 2 * sd: sig[i] = (1, c - 1.5 * a[i], vw, max_bars)
            elif c > vw + 2 * sd: sig[i] = (-1, c + 1.5 * a[i], vw, max_bars)
    return sig, ex


def delayed(bars, sig):
    """Fill one 1-minute bar later: the signal moves to the next bar and is re-based on that bar's close."""
    out = [None] * len(sig)
    for i in range(len(sig) - 1):
        if sig[i]:
            s, st, tg, mx = sig[i]; c0, c1 = bars[i][4], bars[i + 1][4]; sh = c1 - c0
            out[i + 1] = (s, st + sh, tg + sh if tg else None, mx)  # same stop/target distances from the later fill
    return out


def main():
    res = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "settings": {
        "fee_per_side_pct": F.FEE * 100, "fill_delay": "1 minute", "days": DAYS, "max_leverage": F.MAX_LEV, "risk_per_trade_pct": F.RISK * 100,
        "pass": "best version per coin+rule picked on first half; second half t>=2.5, 30+ trades, profitable leveraged, no liquidation, 10%+ a year"},
        "tests": [], "picks": [], "passed": [], "errors": []}
    for sym in F.COINS:
        try: b1 = F.coinbase(sym, 60, DAYS)
        except Exception as e: res["errors"].append(f"{sym}: {e!r}"); continue
        if len(b1) < 50000: res["errors"].append(f"{sym}: only {len(b1)} 1m bars"); continue
        print(sym, len(b1), "1m bars", flush=True)
        frames = {"1m": b1, "3m": F.resample(b1 + [b1[-1]], 3)}
        for rule in RULES:
            rows = []
            for tf, mins in TFS.items():
                bars = frames[tf]; yrs = (bars[-1][0] - bars[0][0]).days / 365.25; mid = bars[0][0] + (bars[-1][0] - bars[0][0]) / 2
                for hold in HOLDS:
                    sig, ex = signals(bars, rule, hold // mins)
                    sig = delayed(bars, sig)  # on 3m bars the delay is one 3m bar: conservative
                    F.FEE = 0.001; trades = F.simulate(bars, sig, ex, mins / 60)
                    F.FEE = 0.0002; cheap = F.simulate(bars, sig, ex, mins / 60); F.FEE = 0.001
                    a, b = [t for t in trades if t["t"] < mid], [t for t in trades if t["t"] >= mid]
                    r = {"coin": F.NAMES[sym], "rule": rule, "timeframe": tf, "max_hold_min": hold, "from": str(bars[0][0])[:10], "to": str(bars[-1][0])[:10],
                         "full": F.stats(trades), "first_half": F.stats(a), "second_half": F.stats(b),
                         "lev_full": F.levered(trades, F.MAX_LEV[sym], yrs), "lev_second_half": F.levered(b, F.MAX_LEV[sym], yrs / 2),
                         "info_fee_0.02pct": F.stats(cheap), "avg_gross_move_pct": round(100 * sum(t["gross"] for t in trades) / len(trades), 3) if trades else None,
                         "avg_hold_min": round(sum(t["hours"] for t in trades) * 60 / len(trades), 1) if trades else None,
                         "avg_stop_pct": round(100 * sum(t["stop_dist"] for t in trades) / len(trades), 3) if trades else None}
                    rows.append(r); res["tests"].append(r)
                    f = r["full"]; print(sym, rule, tf, hold, f.get("trades"), f.get("avg_trade_pct"), f.get("t_stat"), r["avg_gross_move_pct"], r["info_fee_0.02pct"].get("t_stat"), flush=True)
            cands = [r for r in rows if r["first_half"].get("trades", 0) >= 30 and r["first_half"].get("t_stat") is not None]
            if not cands: continue
            best = max(cands, key=lambda r: r["first_half"]["t_stat"]); s2 = best["second_half"]
            ok = bool(best["first_half"]["t_stat"] > 0 and s2.get("trades", 0) >= 30 and (s2.get("t_stat") or 0) >= F.T_PASS
                      and best["lev_second_half"]["sized_total_pct"] > 0 and best["lev_full"]["sized_liquidations"] == 0
                      and best["lev_full"]["sized_total_pct"] > 0 and best["lev_full"]["sized_cagr_pct"] >= F.MIN_CAGR)
            pick = {"coin": F.NAMES[sym], "rule": rule, "timeframe": best["timeframe"], "max_hold_min": best["max_hold_min"],
                    "first_half_t": best["first_half"]["t_stat"], "second_half_t": s2.get("t_stat"), "second_half_trades": s2.get("trades"),
                    "avg_gross_move_pct": best["avg_gross_move_pct"], "avg_hold_min": best["avg_hold_min"], "full_t": best["full"].get("t_stat"),
                    "t_at_0.02pct_fees": best["info_fee_0.02pct"].get("t_stat"), "sized_cagr_pct": best["lev_full"]["sized_cagr_pct"],
                    "maxlev_total_pct": best["lev_full"]["maxlev_total_pct"], "passed": ok}
            res["picks"].append(pick)
            if ok: res["passed"].append(pick)
    N = max(1, len(res["tests"])); z = F.bonferroni_z(0.05 / N)
    res["bonferroni"] = {"versions_tried": N, "t_needed": round(z, 2),
                         "clearing_it": [f'{r["coin"]} {r["rule"]} {r["timeframe"]} {r["max_hold_min"]}m t={r["full"]["t_stat"]}' for r in res["tests"] if (r["full"].get("t_stat") or 0) >= z]}
    json.dump(res, open(OUT, "w"), indent=1, default=str)
    for p in res["picks"]: print("PICK", p)
    print("passed:", res["passed"])


if __name__ == "__main__":
    main()
