#!/usr/bin/env python3
"""Mean reversion with RSI and Bollinger Bands, with leverage (Mel, Dec 7 2026: "Is mean reversion with RSI and bollinger
bands profitable anywhere? Use leverage for this test also").

Long when price is stretched below the lower band and RSI is oversold; short is the mirror above the upper band.
  entry    bb2_rsi30   close below Bollinger(20, 2) lower band and RSI(14) < 30 (above upper and > 70 for shorts)
           bb25_rsi25  close below Bollinger(20, 2.5) lower band and RSI(14) < 25 (> 75)
           rsi2        Connors-style: RSI(2) < 10 and close below the Bollinger(20, 2) lower band (> 90, upper band)
  filter   none        take both sides
           trend200    longs only above the 200-bar average, shorts only below it (buy dips in uptrends)
           range_adx   only when ADX(14) < 20 (a ranging market, where mean reversion should work best)
  exit     mid         close back at the middle band (20-bar average)
           rsi50       RSI(14) back through 50
           Every trade also has a stop 2.5 ATR(14) away and a time limit of 20 bars.
Timeframes: daily (Yahoo, ~10 years), 4h and 1h (Coinbase 3y for crypto, Yahoo 2y hourly for metals), 15m (Coinbase 1y,
crypto only: Yahoo keeps just 60 days of 15m metals data).
Costs: crypto 0.1%/side, metals 0.04%/side; longs pay 0.01% funding per 8 hours. Leverage: Kalshi max (BTC 6.3x, ETH 4.8x,
SOL 3x, gold 15.2x, silver 3x fallback), sized at 2% risk per trade, plus a whole-account max-leverage mode with liquidation.
Pass: for each asset and timeframe the best version is picked on the first half only; the second half needs t >= 2.5 with
30+ trades, profit with leverage, no liquidation, a profitable full period, and 10%+ a year (Mel's rule).
Also (Mel, Dec 7, tested as strategies, not imposed as rules): a volume-confirmed breakout of support/resistance and range
trading in sideways markets (see breakout() and range_trade()); each family gets its own walk-forward pick.
Writes meanrev.json. PAPER RESEARCH ONLY. Not financial advice.
"""
import json, os, datetime as dt
import futures_yt as F

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "meanrev.json")
ASSETS = ["BTC-USD", "ETH-USD", "SOL-USD", "GC=F", "SI=F"]
NAMES = {**F.NAMES, "GC=F": "Gold", "SI=F": "Silver"}
MAX_LEV = {**F.MAX_LEV, "GC=F": 15.2, "SI=F": 3.0}
FEES = {"BTC-USD": 0.001, "ETH-USD": 0.001, "SOL-USD": 0.001, "GC=F": 0.0004, "SI=F": 0.0004}
HPB = {"1d": 24.0, "4h": 4.0, "1h": 1.0, "15m": 0.25}
ENTRIES, FILTERS, EXITS = ["bb2_rsi30", "bb25_rsi25", "rsi2"], ["none", "trend200", "range_adx"], ["mid", "rsi50"]


def yahoo(sym, interval, period):
    import yfinance as yf
    h = yf.Ticker(sym).history(period=period, interval=interval, auto_adjust=False)
    out = []
    for ts, o, hh, l, c, v in zip(h.index, h["Open"], h["High"], h["Low"], h["Close"], h["Volume"]):
        if c == c and c > 0 and hh >= l > 0:
            t = ts.to_pydatetime()
            t = t.astimezone(dt.timezone.utc) if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)
            out.append((t, float(o), float(hh), float(l), float(c), float(v) if v == v else 0.0))
    return out


def adx(bars, n=14):
    m = len(bars); out = [None] * m; tr = pdm = ndm = None; a = None
    for i in range(1, m):
        h, l, pc = bars[i][2], bars[i][3], bars[i - 1][4]
        up, dn = h - bars[i - 1][2], bars[i - 1][3] - l
        t = max(h - l, abs(h - pc), abs(l - pc)); p = up if up > dn and up > 0 else 0.0; q = dn if dn > up and dn > 0 else 0.0
        if i <= n:
            tr = (tr or 0) + t; pdm = (pdm or 0) + p; ndm = (ndm or 0) + q
            if i < n: continue
        else:
            tr = tr - tr / n + t; pdm = pdm - pdm / n + p; ndm = ndm - ndm / n + q
        pdi, ndi = 100 * pdm / tr if tr else 0, 100 * ndm / tr if tr else 0
        dx = 100 * abs(pdi - ndi) / (pdi + ndi) if pdi + ndi else 0
        a = dx if a is None else (a * (n - 1) + dx) / n
        if i >= 2 * n: out[i] = a
    return out


def signals(bars, entry, filt, exit_):
    cl = [b[4] for b in bars]; n = len(bars)
    m20, sd = F.sma(cl, 20), F.stdev(cl, 20); r14, r2 = F.rsi(cl, 14), F.rsi(cl, 2); a = F.atr(bars, 14)
    s200 = F.sma(cl, 200); ax = adx(bars) if filt == "range_adx" else None
    k = 2.5 if entry == "bb25_rsi25" else 2.0
    sig = [None] * n; ex = [set() for _ in range(n)]
    for i in range(201, n):
        if None in (m20[i], r14[i], a[i]): continue
        c = cl[i]; lo, up = m20[i] - k * sd[i], m20[i] + k * sd[i]
        if exit_ == "mid":
            if c >= m20[i]: ex[i].add(1)
            if c <= m20[i]: ex[i].add(-1)
        else:
            if r14[i] >= 50: ex[i].add(1)
            if r14[i] <= 50: ex[i].add(-1)
        if entry == "bb2_rsi30": L, S = c < lo and r14[i] < 30, c > up and r14[i] > 70
        elif entry == "bb25_rsi25": L, S = c < lo and r14[i] < 25, c > up and r14[i] > 75
        else: L, S = r2[i] is not None and r2[i] < 10 and c < lo, r2[i] is not None and r2[i] > 90 and c > up
        if filt == "trend200": L, S = L and c > s200[i], S and c < s200[i]
        elif filt == "range_adx": ok = ax[i] is not None and ax[i] < 20; L, S = L and ok, S and ok
        if L: sig[i] = (1, c - 2.5 * a[i], None, 20)
        elif S: sig[i] = (-1, c + 2.5 * a[i], None, 20)
    return sig, ex


def breakout(bars, n, vmult, filt, exit_):
    """Volume-confirmed breakout: close clears the highest high (lowest low) of the previous n bars with volume >= vmult x its
    20-bar average. Stop 2.5 ATR; exit on a close back through the 10-bar low/high (trail) or the 20-bar average (mid);
    60-bar time limit."""
    cl = [b[4] for b in bars]; vol = [b[5] for b in bars]; m = len(bars)
    va, a, s200, m20 = F.sma(vol, 20), F.atr(bars, 14), F.sma(cl, 200), F.sma(cl, 20)
    sig = [None] * m; ex = [set() for _ in range(m)]
    for i in range(max(201, n + 1), m):
        if None in (va[i - 1], a[i], m20[i]) or not va[i - 1]: continue
        c = cl[i]
        if exit_ == "trail":
            if c < F.ll(bars, i - 1, 10): ex[i].add(1)
            if c > F.hh(bars, i - 1, 10): ex[i].add(-1)
        else:
            if c < m20[i]: ex[i].add(1)
            if c > m20[i]: ex[i].add(-1)
        if vol[i] < vmult * va[i - 1]: continue
        L, S = c > F.hh(bars, i - 1, n), c < F.ll(bars, i - 1, n)
        if filt == "trend200": L, S = L and c > s200[i], S and c < s200[i]
        if L: sig[i] = (1, c - 2.5 * a[i], None, 60)
        elif S: sig[i] = (-1, c + 2.5 * a[i], None, 60)
    return sig, ex


def range_trade(bars, n, regime, target):
    """Range trading in sideways markets: support/resistance = lowest low/highest high of the previous n bars. Sideways =
    ADX(14) < 20 (adx) and also the 50-bar average flat, moved under 1 ATR in 10 bars (adx_flat). Buy a close in the bottom
    15% of the range on an up bar (sell the top 15% on a down bar); stop 1 ATR beyond the range edge; target the other side
    (opposite) or the middle (mid); 40-bar time limit."""
    cl = [b[4] for b in bars]; m = len(bars); a = F.atr(bars, 14); ax = adx(bars); s50 = F.sma(cl, 50)
    sig = [None] * m; ex = [set() for _ in range(m)]
    for i in range(max(201, n + 1), m):
        if None in (a[i], ax[i], s50[i], s50[i - 10]): continue
        if ax[i] >= 20 or (regime == "adx_flat" and abs(s50[i] - s50[i - 10]) > a[i]): continue
        hi, lo = F.hh(bars, i - 1, n), F.ll(bars, i - 1, n); w = hi - lo; c, o = cl[i], bars[i][1]
        if w <= 3 * a[i]: continue  # too narrow to trade after costs
        tg_l, tg_s = (hi, lo) if target == "opposite" else ((hi + lo) / 2,) * 2
        if lo <= c <= lo + 0.15 * w and c > o: sig[i] = (1, lo - a[i], tg_l, 40)
        elif hi - 0.15 * w <= c <= hi and c < o: sig[i] = (-1, hi + a[i], tg_s, 40)
    return sig, ex


def versions():
    for e in ENTRIES:
        for f in FILTERS:
            for x in EXITS: yield "rsi_bb", f"{e} | {f} | exit {x}", (lambda b, e=e, f=f, x=x: signals(b, e, f, x))
    for n in (20, 50):
        for vm in (1.5, 2.0):
            for f in ("none", "trend200"):
                for x in ("trail", "mid"): yield "vol_breakout", f"{n}-bar | vol {vm}x | {f} | exit {x}", (lambda b, n=n, vm=vm, f=f, x=x: breakout(b, n, vm, f, x))
    for n in (30, 50):
        for rg in ("adx", "adx_flat"):
            for tg in ("opposite", "mid"): yield "range", f"{n}-bar range | {rg} | target {tg}", (lambda b, n=n, rg=rg, tg=tg: range_trade(b, n, rg, tg))


def load(sym, res):
    d = {}
    try: d["1d"] = yahoo(sym, "1d", "10y")
    except Exception as e: res["errors"].append(f"{sym} 1d: {e!r}")
    if sym.endswith("-USD"):
        try:
            h1 = F.coinbase(sym, 3600, 1095); d["1h"] = h1; d["4h"] = F.resample(h1 + [h1[-1]], 240); d["15m"] = F.coinbase(sym, 900, 365)
        except Exception as e: res["errors"].append(f"{sym} intraday: {e!r}")
    else:
        try:
            h1 = yahoo(sym, "1h", "730d"); d["1h"] = h1; d["4h"] = F.resample(h1 + [h1[-1]], 240)
        except Exception as e: res["errors"].append(f"{sym} intraday: {e!r}")
    return d


def main():
    res = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "settings": {
        "fees_per_side_pct": {NAMES[k]: v * 100 for k, v in FEES.items()}, "funding_longs_pct_per_8h": F.FUND_8H * 100,
        "risk_per_trade_pct": F.RISK * 100, "max_leverage": {NAMES[k]: v for k, v in MAX_LEV.items()}, "stop": "2.5 ATR(14)", "time_limit_bars": 20,
        "pass": "best version per asset+timeframe picked on first half; second half t>=2.5, 30+ trades, profitable leveraged, no liquidation, full period profitable, 10%+ a year"},
        "tests": [], "picks": [], "passed": [], "errors": []}
    for sym in ASSETS:
        d = load(sym, res); F.FEE = FEES[sym]
        for tf in ("1d", "4h", "1h", "15m"):
            bars = d.get(tf) or []
            if len(bars) < 1000:
                if tf in d: res["errors"].append(f"{sym} {tf}: only {len(bars)} bars")
                continue
            yrs = (bars[-1][0] - bars[0][0]).days / 365.25; mid = bars[0][0] + (bars[-1][0] - bars[0][0]) / 2; rows = []
            print(sym, tf, len(bars), "bars", str(bars[0][0])[:10], flush=True)
            for fam, vname, fn in versions():
                if fam == "vol_breakout" and not any(b[5] for b in bars[-500:]): continue  # no volume data
                sig, ex = fn(bars); trades = F.simulate(bars, sig, ex, HPB[tf])
                a, b = [t for t in trades if t["t"] < mid], [t for t in trades if t["t"] >= mid]
                r = {"asset": NAMES[sym], "symbol": sym, "timeframe": tf, "family": fam, "version": vname,
                     "from": str(bars[0][0])[:10], "to": str(bars[-1][0])[:10], "full": F.stats(trades), "first_half": F.stats(a),
                     "second_half": F.stats(b), "lev_full": F.levered(trades, MAX_LEV[sym], yrs), "lev_second_half": F.levered(b, MAX_LEV[sym], yrs / 2),
                     "longs": sum(1 for t in trades if t["side"] > 0), "shorts": sum(1 for t in trades if t["side"] < 0),
                     "by_exit": {w: sum(1 for t in trades if t["why"] == w) for w in ("stop", "target", "exit rule", "time", "reverse")}}
                rows.append(r); res["tests"].append(r)
                f = r["full"]; print(" ", fam, vname, f.get("trades"), f.get("win_rate_pct"), f.get("avg_trade_pct"), f.get("t_stat"), r["lev_full"]["sized_cagr_pct"], flush=True)
            for fam in ("rsi_bb", "vol_breakout", "range"):
                cands = [r for r in rows if r["family"] == fam and r["first_half"].get("trades", 0) >= 30 and r["first_half"].get("t_stat") is not None]
                if not cands: continue
                best = max(cands, key=lambda r: r["first_half"]["t_stat"]); s2 = best["second_half"]
                ok = bool(best["first_half"]["t_stat"] > 0 and s2.get("trades", 0) >= 30 and (s2.get("t_stat") or 0) >= F.T_PASS
                          and best["lev_second_half"]["sized_total_pct"] > 0 and best["lev_full"]["sized_liquidations"] == 0
                          and best["lev_full"]["sized_total_pct"] > 0 and best["lev_full"]["sized_cagr_pct"] >= F.MIN_CAGR)
                pick = {"asset": NAMES[sym], "timeframe": tf, "family": fam, "version": best["version"],
                        "first_half_t": best["first_half"]["t_stat"], "second_half_t": s2.get("t_stat"), "second_half_trades": s2.get("trades"),
                        "full_t": best["full"].get("t_stat"), "win_rate_pct": best["full"].get("win_rate_pct"),
                        "sized_cagr_pct": best["lev_full"]["sized_cagr_pct"], "sized_max_dd_pct": best["lev_full"]["sized_max_dd_pct"],
                        "maxlev_total_pct": best["lev_full"]["maxlev_total_pct"], "maxlev_liquidated_on": best["lev_full"]["maxlev_liquidated_on"], "passed": ok}
                res["picks"].append(pick)
                if ok: res["passed"].append(pick)
    N = max(1, len(res["tests"])); z = F.bonferroni_z(0.05 / N)
    res["bonferroni"] = {"versions_tried": N, "t_needed": round(z, 2),
                         "clearing_it": [f'{r["asset"]} {r["timeframe"]} {r["family"]} {r["version"]} t={r["full"]["t_stat"]}' for r in res["tests"] if (r["full"].get("t_stat") or 0) >= z]}
    json.dump(res, open(OUT, "w"), indent=1, default=str)
    for p in res["picks"]: print("PICK", p)
    print("passed:", res["passed"])


if __name__ == "__main__":
    main()
