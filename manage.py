#!/usr/bin/env python3
"""Backtest active trade management and earlier trend detection (Mel, Dec 7 2026: "can these be managed more actively",
"make the trends be spotted earlier"). Each variant flips one core.MANAGE switch (or the exit mode) and reruns the full
backtest with fees. A variant is adopted for a strategy only if it beats the current rules on return AND Sharpe, with a
drawdown no more than 5 points worse, and the gain holds in both halves of the test. PAPER research only.
"""
import json, os, copy, datetime as dt
import core, backtest

BASE = copy.deepcopy(core.MANAGE)
VARIANTS = {
    "current rules (hold until invalid)": {},
    "old daily exits (wobble)": {"_mode": "wobble"},
    "close and re-open daily": {"daily_reopen": True},
    "resize daily to strength": {"resize": True},
    "trail 2 ATR": {"trail": 2.0},
    "trail 1.5 ATR": {"trail": 1.5},
    "half off at 1R, stop to break-even": {"partial_r": 1.0},
    "half off at 2R, stop to break-even": {"partial_r": 2.0},
    "fast exit through 20-day avg": {"fast_ma": "sma20"},
    "fast exit through 5-day avg": {"fast_ma": "sma5"},
    "exit on 2 ATR move against in 3 days": {"shock_atr": 2.0},
    "exit on 3 ATR move against in 3 days": {"shock_atr": 3.0},
    "earlier trend: faster readings": {"early": "fast"},
    "earlier trend: add fast readings": {"early": "mix"},
    "earlier trend (mix) + trail 2 ATR": {"early": "mix", "trail": 2.0},
    "Supertrend exit (daily 10, 3)": {"st_exit": True},
    "Supertrend entry filter (daily)": {"st_filter": True},
    "Supertrend filter + exit (daily)": {"st_filter": True, "st_exit": True},
}
KEYS = ["trend", "trend_lev", "quick", "tsmom"]
OUT = os.path.join(core.HERE, "manage.json")


def half_returns(eq):
    eq = [e for _, e in eq]; m = len(eq) // 2
    return eq[m] / eq[0] - 1, eq[-1] / eq[m] - 1


def run(cfg):
    core.USE_STRATEGY_MANAGE = False
    core.MANAGE.update(BASE); core.EXIT_MODE = "invalid"
    for k, v in cfg.items():
        if k == "_mode": core.EXIT_MODE = v
        else: core.MANAGE[k] = v
    backtest.OUT = "/tmp/_manage_bt.json"
    backtest.main()
    r = json.load(open(backtest.OUT))
    out = {}
    for s in r["strategies"]:
        if s["key"] not in KEYS: continue
        m = s["metrics"]; h1, h2 = half_returns(s["equity"])
        out[s["key"]] = {"return": m["total_return"], "max_dd": m["max_drawdown"], "sharpe": m["sharpe"], "trades": m["trades"],
                         "half1": h1, "half2": h2, "by_asset": {a["asset"]: round(a["pnl"], 0) for a in s["by_asset"]}}
    return out, r["start"], r["end"]


def main():
    res = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "variants": {}, "adopt": {}}
    for name, cfg in VARIANTS.items():
        res["variants"][name], res["start"], res["end"] = run(cfg)
        res["variants"][name]["_cfg"] = cfg
        print(name, {k: f"{v['return']:+.0%} dd {v['max_dd']:.0%} sh {v['sharpe']:.2f}" for k, v in res["variants"][name].items() if k in KEYS}, flush=True)
    base = res["variants"]["current rules (hold until invalid)"]
    for name, v in res["variants"].items():
        for k in KEYS:
            b, x = base[k], v[k]
            if (x["return"] > b["return"] and x["sharpe"] > b["sharpe"] and x["max_dd"] >= b["max_dd"] - 0.05
                    and x["half1"] >= b["half1"] and x["half2"] >= b["half2"] and name != "current rules (hold until invalid)"):
                res["adopt"].setdefault(k, []).append(name)
    core.MANAGE.update(BASE); core.EXIT_MODE = "invalid"
    json.dump(res, open(OUT, "w"), indent=1)
    print("passed:", res["adopt"])


if __name__ == "__main__":
    main()
