#!/usr/bin/env python3
"""Scale-out vs trailing study (Mel, Dec 7 2026: "Is trimming as the trade wins effective like a crypto meme coin trader,
tighter trails, taking half off, or leaving it as is most profitable in last 3 years"). Each variant is layered on the
live wallets' current rules and run through the full backtest with fees; ranked on the last 3 years. PAPER research only.
"""
import json, os, math, datetime as dt
import core, backtest, strategies

VARIANTS = {
    "leave as is (3 ATR trail from entry)": {},
    "trim a third at +1R, +2R, +3R": {"trim_r": ((1, 2, 3), 1 / 3)},
    "trim a quarter at +1R, +2R, +3R, let a quarter run": {"trim_r": ((1, 2, 3), 0.25)},
    "trim a third at +2R, +4R, +6R": {"trim_r": ((2, 4, 6), 1 / 3)},
    "half off at +1R": {"partial_r": 1.0},
    "half off at +2R": {"partial_r": 2.0},
    "tighter trail 2 ATR": {"trail": 2.0},
    "tighter trail 1.5 ATR": {"trail": 1.5},
    "trail 2 ATR once +2R in profit": {"tight_r": (2.0, 2.0)},
    "trail 1.5 ATR once +2R in profit": {"tight_r": (2.0, 1.5)},
    "trail 2 ATR once +3R in profit": {"tight_r": (3.0, 2.0)},
    "lock +1R once +2R in profit": {"lock_r": (2.0, 1.0)},
}
KEYS = ["trend_lev", "quick"]  # the wallets real money mirrors


def window(eq, years):
    end = dt.date.fromisoformat(str(eq[-1][0])[:10]); start = end - dt.timedelta(days=round(365.25 * years))
    pts = [(dt.date.fromisoformat(str(d)[:10]), e) for d, e in eq if dt.date.fromisoformat(str(d)[:10]) >= start]
    vals = [e for _, e in pts]
    rets = [vals[i] / vals[i - 1] - 1 for i in range(1, len(vals))]
    peak, dd = vals[0], 0.0
    for v in vals: peak = max(peak, v); dd = min(dd, v / peak - 1)
    sd = (sum((r - sum(rets) / len(rets)) ** 2 for r in rets) / (len(rets) - 1)) ** 0.5 if len(rets) > 2 else 0
    sh = (sum(rets) / len(rets)) / sd * math.sqrt(365) if sd else 0
    tot = vals[-1] / vals[0] - 1
    return {"return": tot, "cagr": (1 + tot) ** (1 / years) - 1 if tot > -1 else -1, "max_dd": dd, "sharpe": sh}


def main():
    out = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "rows": []}
    core.USE_STRATEGY_MANAGE = True
    for name, cfg in VARIANTS.items():
        saved = {st.key: dict(getattr(st, "manage", {}) or {}) for st in strategies.ALL}
        for st in strategies.ALL: st.manage = {**saved[st.key], **cfg}
        backtest.OUT = "/tmp/_trim_bt.json"; backtest.main()
        for st in strategies.ALL: st.manage = saved[st.key]
        r = json.load(open(backtest.OUT))
        for s in r["strategies"]:
            if s["key"] not in KEYS: continue
            w3 = window(s["equity"], 3)
            row = {"wallet": s["key"], "variant": name, **{f"y3_{k}": v for k, v in w3.items()},
                   "full_return": s["metrics"]["total_return"], "full_sharpe": s["metrics"]["sharpe"], "full_dd": s["metrics"]["max_drawdown"],
                   "trades": s["metrics"]["trades"]}
            out["rows"].append(row)
            print(s["key"], name, f"3y {w3['return']:+.0%} dd {w3['max_dd']:.0%} sh {w3['sharpe']:.2f} | full {row['full_return']:+.0%} sh {row['full_sharpe']:.2f}", flush=True)
    json.dump(out, open(os.path.join(core.HERE, "trim_study.json"), "w"), indent=1)


if __name__ == "__main__":
    main()
