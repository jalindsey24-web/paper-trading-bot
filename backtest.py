#!/usr/bin/env python3
"""Backtest every strategy on the price history in data/*.csv (fetch 5 years first with `python bot.py --live`).

Signals use only data up to each day's close; trades enter at that close; stops and targets are checked on later
bars. No fees, slippage or funding, so live results will be worse. PAPER ONLY. Not financial advice.
"""
import bisect, json, math, os, sys, datetime as dt
import core
import os as _os
_os.environ["NO_LEARNING"] = "1"  # no peeking: learned nudges come from live results after the backtest period
from strategies import ALL

OUT = os.path.join(core.HERE, "backtest.json")
# Trading costs per side (fees plus slippage), charged on every open and close since Dec 6 2026 so churn shows up.
core.FEES = {"BTC-USD": 0.001, "ETH-USD": 0.001, "SOL-USD": 0.001, "GC=F": 0.0004, "SI=F": 0.0004, "HG=F": 0.0004, "CL=F": 0.0004}
WARMUP = 210


def metrics(curve, closed, years):
    eq = [e for _, e in curve]
    rets = [eq[i] / eq[i - 1] - 1 for i in range(1, len(eq)) if eq[i - 1] > 0]
    peak, mdd = eq[0], 0.0
    for e in eq:
        peak = max(peak, e); mdd = min(mdd, e / peak - 1)
    mu = sum(rets) / len(rets) if rets else 0
    sd = math.sqrt(sum((r - mu) ** 2 for r in rets) / len(rets)) if rets else 0
    wins = [t["pnl"] for t in closed if t["pnl"] > 0]
    losses = [t["pnl"] for t in closed if t["pnl"] <= 0]
    total = eq[-1] / eq[0] - 1
    return {"total_return": total, "cagr": (eq[-1] / eq[0]) ** (1 / years) - 1 if years > 0 and eq[-1] > 0 else None,
            "max_drawdown": mdd, "sharpe": (mu / sd * math.sqrt(365)) if sd else None, "trades": len(closed),
            "win_rate": len(wins) / len(closed) if closed else None,
            "profit_factor": (sum(wins) / -sum(losses)) if losses and sum(losses) < 0 else None,
            "avg_win": sum(wins) / len(wins) if wins else None, "avg_loss": sum(losses) / len(losses) if losses else None,
            "end_equity": eq[-1]}


def main():
    rows_by = {}
    for sym, *_ in core.UNIVERSE:
        if sym in core.DROPPED: continue
        r = core.load_csv(sym)
        if r and len(r) > WARMUP + 60: rows_by[sym] = r
    import patterns
    patterns.prepare(rows_by)  # walk-forward: each day only sees pattern outcomes already decided
    dates_by = {s: [x[0] for x in r] for s, r in rows_by.items()}
    all_dates = sorted({d for s in rows_by for d in dates_by[s][WARMUP:]})
    wallets = {s.key: core.new_wallet() for s in ALL}
    curves = {s.key: [] for s in ALL}
    bench_units, bench_curve = None, []
    cur_end = {}

    def bars_since(sym, date_str):
        rows = rows_by[sym]
        i = bisect.bisect_right(dates_by[sym], dt.date.fromisoformat(date_str[:10]))
        return rows[i:cur_end[sym]]

    ctxs = {}
    for d in all_dates:
        for s, rows in rows_by.items():
            j = bisect.bisect_right(dates_by[s], d)
            if j < WARMUP: continue
            cur_end[s] = j
            if dates_by[s][j - 1] == d or s not in ctxs:
                c = core.context(s, rows[:j], d)
                ctxs[s] = c
            ctxs[s]["tradeable"] = dates_by[s][j - 1] == d
        if not ctxs: continue
        for st in ALL:
            core.step(wallets[st.key], st, ctxs, bars_since, d, record=False)
            curves[st.key].append([str(d), core.equity(wallets[st.key], {k: c["price"] for k, c in ctxs.items()})])
        prices = {k: c["price"] for k, c in ctxs.items()}
        if bench_units is None and len(prices) == len(rows_by):
            bench_units = {k: (10_000 / len(prices)) / v for k, v in prices.items()}
        if bench_units:
            bench_curve.append([str(d), sum(u * prices[k] for k, u in bench_units.items())])

    start = dt.date.fromisoformat(curves[ALL[0].key][0][0])
    years = (all_dates[-1] - start).days / 365.25
    weekly = lambda c: [x for i, x in enumerate(c) if i % 7 == 0 or i == len(c) - 1]
    res = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "start": str(start),
           "end": str(all_dates[-1]), "years": years, "assets": list(rows_by),
           "strategies": [], "benchmark": None}
    for st in ALL:
        w = wallets[st.key]
        by_asset = {}
        for t in w["closed"]:
            a = by_asset.setdefault(t["name"], {"asset": t["name"], "trades": 0, "pnl": 0.0, "wins": 0})
            a["trades"] += 1; a["pnl"] += t["pnl"]; a["wins"] += t["pnl"] > 0
        m = metrics(curves[st.key], w["closed"], years)
        levs = [t.get("leverage", 1.0) for t in w["closed"]]
        m["avg_leverage"] = sum(levs) / len(levs) if levs else 1.0
        m["liquidations"] = sum("liquidated" in str(t.get("exit_reason")) for t in w["closed"])
        res["strategies"].append({"key": st.key, "name": st.name, "about": st.about,
                                  "metrics": m,
                                  "by_asset": sorted(by_asset.values(), key=lambda a: -a["pnl"]),
                                  "equity": [[d, round(e, 2)] for d, e in weekly(curves[st.key])]})
    if bench_curve:
        bc = bench_curve
        res["benchmark"] = {"name": "Buy and hold, equal weight", "metrics": metrics(bc, [], (dt.date.fromisoformat(bc[-1][0]) - dt.date.fromisoformat(bc[0][0])).days / 365.25),
                            "equity": [[d, round(e, 2)] for d, e in weekly(bc)]}
    json.dump(res, open(OUT, "w"), indent=1)
    # every closed backtest trade, for the swing loss review (swing_review.py, Mel Dec 8 12:04)
    json.dump({st.key: [{k: t.get(k) for k in ("symbol", "name", "side", "strength", "leverage", "opened_at", "closed_at", "pnl", "margin", "exit_reason")}
                        for t in wallets[st.key]["closed"]] for st in ALL}, open(os.path.join(os.path.dirname(OUT), "backtest_trades.json"), "w"))
    for s in res["strategies"] + ([res["benchmark"]] if res["benchmark"] else []):
        m = s["metrics"]
        print(f"{s['name']:<32} return {m['total_return']:+.1%}  maxDD {m['max_drawdown']:.1%}  sharpe {m['sharpe'] or 0:.2f}  trades {m['trades']}")


if __name__ == "__main__":
    main()
