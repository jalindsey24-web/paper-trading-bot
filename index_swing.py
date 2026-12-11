#!/usr/bin/env python3
"""Swing strategies on Kalshi's index perpetuals (Mel, Dec 11 2026: "test on the indices available on Kalshi").

Each live swing strategy (trend_lev, quick, tsmom, fast9; each with its current manage rules) is run on its own on each
index Kalshi lists as a perp, with the same wallet engine as backtest.py (daily bars, stops on later bars, auto leverage by
strength). Costs: 0.1% per side (same as crypto) PLUS funding of 5% a year on the full position value for every day it is
held, long or short (Kalshi publishes no funding history for these yet; this is a deliberately conservative guess).
Max leverage: Kalshi's listed figure where known (US 500 14.2x, US Tech 100 11.4x); the bot's 3x fallback elsewhere.

Windows: "recent" trades from 2022-07-09 (the same window as the crypto/metals wallets) and "long" from about 2015.
Pass (Mel's rules): recent window at least 10% a year with profit factor above 1, both halves of the recent window
profitable, and the long window profitable too (so one lucky stretch can't carry it). PAPER research.
"""
import json, os, csv, copy, datetime as dt
import core, backtest, risk, strategies as S

HERE = core.HERE
DDIR = os.path.join(HERE, "data", "index")
OUT = os.path.join(HERE, "index_swing.json")
# yahoo symbol, name, Kalshi ticker, Kalshi max leverage (None = not published -> bot fallback 3x)
INDICES = [
    ("^GSPC", "US 500", "KXUS500PERP", 14.2),
    ("^NDX", "US Tech 100", "KXUSTECH100PERP", 11.4),
    ("^RUT", "US 2000", "KXUS2000PERP", None),
    ("SPY", "SPY", "KXSPYPERP", None),
    ("QQQ", "QQQ", "KXQQQPERP", None),
    ("^GDAXI", "Germany 30", "KXGERMANYPERP", None),
    ("^HSI", "China 30 (Hang Seng as stand-in)", "KXCHINAPERP", None),
]
FEE = 0.001
FUND = 0.05
RECENT_FROM = dt.date(2021, 9, 1)   # 210-bar warmup -> trading starts mid-2022, like the crypto wallets
LONG_FROM = dt.date(2014, 1, 1)
MIN_CAGR = 0.10


def fetch(sym):
    import yfinance as yf
    df = yf.download(sym, start="2013-01-01", interval="1d", progress=False, auto_adjust=False)
    if hasattr(df.columns, "levels"): df.columns = df.columns.get_level_values(0)
    df = df.dropna(subset=["High", "Low", "Close"])
    rows = sorted((i.date(), float(r["High"]), float(r["Low"]), float(r["Close"])) for i, r in df.iterrows())
    os.makedirs(DDIR, exist_ok=True)
    with open(os.path.join(DDIR, sym.replace("^", "_") + ".csv"), "w") as f:
        f.write("date,high,low,close\n")
        for d, h, l, c in rows: f.write(f"{d},{h},{l},{c}\n")
    return rows


def load(sym):
    p = os.path.join(DDIR, sym.replace("^", "_") + ".csv")
    with open(p) as f:
        return sorted((dt.date.fromisoformat(r["date"]), float(r["high"]), float(r["low"]), float(r["close"])) for r in csv.DictReader(f))


_orig_step = core.step


def step_with_funding(w, strategy, ctxs, bars_since, now, record=True):
    last = w.get("_fund_day")
    if last and FUND:
        days = (now - last).days
        for p in w["positions"]:
            c = ctxs.get(p["symbol"])
            px = c["price"] if c else p["entry"]
            w["cash"] -= FUND * days / 365 * abs(p["qty"]) * px
    w["_fund_day"] = now
    return _orig_step(w, strategy, ctxs, bars_since, now, record)


def halves(eq):
    e = [x for _, x in eq]; m = len(e) // 2
    return (e[m] / e[0] - 1, e[-1] / e[m] - 1) if len(e) > 4 else (None, None)


def run_one(sym, name, rows, start, strat, lev, fee, fund):
    global FUND
    FUND = fund
    core.UNIVERSE = [(sym, name, "Index", 4)]; core.NAMES = {sym: name}; core.DROPPED = set()
    core.load_csv = lambda s, rows=rows, start=start: [r for r in rows if r[0] >= start] if s == sym else None
    core.step = step_with_funding
    risk.KALSHI_MAX_LEVERAGE[sym] = lev
    saved_crypto = set(S.CRYPTO)
    if strat.key == "fast9": S.CRYPTO.add(sym)  # Fast trend is coded crypto-only; open it to the index for this test
    backtest.ALL = [strat]; backtest.OUT = "/tmp/_index_bt.json"
    core.FEES = {sym: fee}  # backtest.py set its own table at import; replace it for this run
    try:
        backtest.main()
    finally:
        S.CRYPTO.clear(); S.CRYPTO.update(saved_crypto); core.step = _orig_step
    r = json.load(open(backtest.OUT))
    s = r["strategies"][0]; m = s["metrics"]; h1, h2 = halves(s["equity"])
    return {"cagr": m["cagr"], "return": m["total_return"], "max_dd": m["max_drawdown"], "sharpe": m["sharpe"], "trades": m["trades"],
            "win_rate": m["win_rate"], "profit_factor": m["profit_factor"], "avg_leverage": m.get("avg_leverage"),
            "liquidations": m.get("liquidations"), "half1": h1, "half2": h2, "start": r["start"], "end": r["end"], "years": r["years"]}


def main():
    res = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "fee_per_side": FEE, "funding_per_year": FUND,
           "rule": __doc__.strip().split("\n\n")[-1], "results": [], "passed": []}
    data = {}
    for sym, name, tk, lev in INDICES:
        try:
            data[sym] = fetch(sym); print(sym, len(data[sym]), "rows", data[sym][0][0], data[sym][-1][0], flush=True)
        except Exception as e:
            print(sym, "fetch failed", e, flush=True)
    for sym, name, tk, lev in INDICES:
        if sym not in data: continue
        for strat in [S.TrendLev(), S.Quick(), S.Tsmom(), S.FastEma()]:
            row = {"index": name, "yahoo": sym, "kalshi": tk, "strategy": strat.key, "strategy_name": strat.name,
                   "max_leverage": lev or risk.FALLBACK_MAX_LEVERAGE, "max_leverage_known": lev is not None}
            try:
                row["recent"] = run_one(sym, name, data[sym], RECENT_FROM, strat, lev, FEE, FUND)
                row["long"] = run_one(sym, name, data[sym], LONG_FROM, strat, lev, FEE, FUND)
                row["recent_low_cost"] = run_one(sym, name, data[sym], RECENT_FROM, strat, lev, FEE / 2, 0.0)  # sensitivity only
                if lev is None:
                    row["recent_10x"] = run_one(sym, name, data[sym], RECENT_FROM, strat, 10.0, FEE, FUND)  # sensitivity only
            except Exception as e:
                row["error"] = repr(e); print(sym, strat.key, "error", e, flush=True); res["results"].append(row); continue
            rc, lg = row["recent"], row["long"]
            ok = ((rc["cagr"] or -1) >= MIN_CAGR and (rc["profit_factor"] or 0) > 1 and (rc["half1"] or -1) > 0 and (rc["half2"] or -1) > 0
                  and (lg["cagr"] or -1) > 0)
            row["passed"] = ok
            if ok: res["passed"].append({"index": name, "yahoo": sym, "kalshi": tk, "strategy": strat.key})
            res["results"].append(row)
            print(f"{name:<12} {strat.key:<9} recent {rc['cagr'] or -1:+.1%}/yr dd {rc['max_dd']:.0%} pf {rc['profit_factor'] or 0:.2f} "
                  f"halves {rc['half1'] or 0:+.0%}/{rc['half2'] or 0:+.0%} trades {rc['trades']} | long {lg['cagr'] or -1:+.1%}/yr dd {lg['max_dd']:.0%} "
                  f"| low-cost {row['recent_low_cost']['cagr'] or -1:+.1%} -> {'PASS' if ok else 'fail'}", flush=True)
    json.dump(res, open(OUT, "w"), indent=1)
    print("passed:", res["passed"])


if __name__ == "__main__":
    main()
