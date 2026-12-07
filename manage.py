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


# ---- per-asset filters (Mel, Dec 7 2026: "tests that passed for one thing like BTC ... traded for just the 1 it helped")
ASSET_CANDIDATES = [("BTC-USD", "weekly"), ("BTC-USD", "structure_agree"), ("BTC-USD", "bos_agree"),
                    ("SOL-USD", "bos_agree"), ("SOL-USD", "structure_agree"), ("GC=F", "structure_against")]
NAMES_ = {"BTC-USD": "Bitcoin", "SOL-USD": "Solana", "GC=F": "Gold"}


def per_asset():
    import strategies
    keys = ["trend", "trend_lev", "quick", "tsmom"]
    def go(extra):
        core.USE_STRATEGY_MANAGE = True
        saved = {st.key: dict(getattr(st, "manage", {}) or {}) for st in strategies.ALL}
        for st in strategies.ALL:
            if st.key in extra: st.manage = {**saved[st.key], "asset_filters": extra[st.key]}
        backtest.OUT = "/tmp/_manage_bt.json"; backtest.main()
        for st in strategies.ALL: st.manage = saved[st.key]
        r = json.load(open(backtest.OUT))
        return {s["key"]: {"return": s["metrics"]["total_return"], "sharpe": s["metrics"]["sharpe"], "max_dd": s["metrics"]["max_drawdown"],
                           "by_asset": {a["asset"]: a["pnl"] for a in s["by_asset"]}, "half": half_returns(s["equity"])} for s in r["strategies"] if s["key"] in keys}
    base = go({}); out = {"base": base, "tests": [], "adopt": {}}
    for sym, f in ASSET_CANDIDATES:
        res = go({k: {sym: [f]} for k in keys})
        for k in keys:
            b, x = base[k], res[k]; name = NAMES_[sym]
            ok = (x["by_asset"].get(name, 0) > b["by_asset"].get(name, 0) and x["return"] >= b["return"] and (x["sharpe"] or 0) >= (b["sharpe"] or 0)
                  and x["max_dd"] >= b["max_dd"] - 0.05 and x["half"][0] >= b["half"][0] - 0.02 and x["half"][1] >= b["half"][1] - 0.02)
            t = {"wallet": k, "asset": name, "symbol": sym, "filter": f, "return": x["return"], "base_return": b["return"], "sharpe": x["sharpe"],
                 "base_sharpe": b["sharpe"], "asset_pnl": x["by_asset"].get(name), "base_asset_pnl": b["by_asset"].get(name), "max_dd": x["max_dd"], "passed": ok}
            out["tests"].append(t)
            if ok: out["adopt"].setdefault(k, {}).setdefault(sym, []).append(f)
            print(k, name, f, f"{x['return']:+.0%} vs {b['return']:+.0%}", f"sh {x['sharpe']:.2f} vs {b['sharpe']:.2f}", round(x['by_asset'].get(name, 0)), round(b['by_asset'].get(name, 0)), ok, flush=True)
    json.dump(out, open(os.path.join(core.HERE, "manage_assets.json"), "w"), indent=1)
    return out


EMA_VARIANTS = {"EMA filter: price vs 200 EMA": {"ema_filter": "200"}, "EMA filter: price vs 20 EMA": {"ema_filter": "20"},
                "EMA filter: 5 above/below 20 EMA": {"ema_filter": "5x20"}, "EMA filter: 5>20>200 stacked": {"ema_filter": "stack"},
                "EMA exit: 5/20 cross against": {"ema_exit": "5x20"}, "EMA exit: close through 20 EMA": {"ema_exit": "20"},
                "EMA trend votes instead of averages": {"early": "ema"}, "EMA votes added": {"early": "ema_add"}}


PROFIT_VARIANTS = {"break-even at +1R": {"be_r": 1.0}, "break-even at +1.5R": {"be_r": 1.5}, "break-even at +2R": {"be_r": 2.0},
                   "lock +1R at +2R": {"lock_r": (2.0, 1.0)}, "trail 2 ATR after +2R": {"tight_r": (2.0, 2.0)},
                   "trail 1.5 ATR after +2R": {"tight_r": (2.0, 1.5)}, "trail 2 ATR after +3R": {"tight_r": (3.0, 2.0)},
                   "break-even +1R, then trail 2 ATR after +2R": {"be_r": 1.0, "tight_r": (2.0, 2.0)},
                   "break-even +1R, then trail 1.5 ATR after +2R": {"be_r": 1.0, "tight_r": (2.0, 1.5)},
                   "break-even +1.5R, lock +1R at +2.5R": {"be_r": 1.5, "lock_r": (2.5, 1.0)}}


def profit_tests():
    """Trailing stops that start only after a set profit (Mel, Dec 7: "trailing stops after a certain % of profit?"),
    layered on each wallet's current rules, same adoption test as the EMA study."""
    global EMA_VARIANTS
    saved = EMA_VARIANTS; EMA_VARIANTS = PROFIT_VARIANTS
    try:
        out = ema_tests(out_name="profit_trail.json")
    finally:
        EMA_VARIANTS = saved
    return out


def ema_tests(out_name="ema_tests.json"):
    """Each EMA idea layered on each wallet's current rules (Mel, Dec 7). Adopt only if return and Sharpe both improve,
    worst drop no more than 5 points worse, both halves no worse, and the wallet stays above 10% a year."""
    import strategies
    keys = ["trend", "trend_lev", "quick", "tsmom"]
    def go(extra):
        core.USE_STRATEGY_MANAGE = True
        saved = {st.key: dict(getattr(st, "manage", {}) or {}) for st in strategies.ALL}
        for st in strategies.ALL: st.manage = {**saved[st.key], **extra}
        backtest.OUT = "/tmp/_ema_bt.json"; backtest.main()
        for st in strategies.ALL: st.manage = saved[st.key]
        r = json.load(open(backtest.OUT))
        return {s["key"]: {"return": s["metrics"]["total_return"], "sharpe": s["metrics"]["sharpe"], "max_dd": s["metrics"]["max_drawdown"],
                           "cagr": s["metrics"]["cagr"], "half": half_returns(s["equity"])} for s in r["strategies"] if s["key"] in keys}
    base = go({}); out = {"base": base, "tests": [], "adopt": {}}
    for name, cfg in EMA_VARIANTS.items():
        x_all = go(cfg)
        for k in keys:
            b, x = base[k], x_all[k]
            ok = (x["return"] > b["return"] and (x["sharpe"] or 0) > (b["sharpe"] or 0) and x["max_dd"] >= b["max_dd"] - 0.05
                  and x["half"][0] >= b["half"][0] and x["half"][1] >= b["half"][1] and (x["cagr"] or 0) >= 0.10)
            out["tests"].append({"wallet": k, "variant": name, **{f"new_{a}": x[a] for a in ("return", "sharpe", "max_dd", "cagr")},
                                 **{f"base_{a}": b[a] for a in ("return", "sharpe", "max_dd", "cagr")}, "passed": ok})
            if ok: out["adopt"].setdefault(k, []).append(name)
            print(k, name, f"{x['return']:+.0%} vs {b['return']:+.0%}", f"sh {x['sharpe']:.2f} vs {b['sharpe']:.2f}", f"dd {x['max_dd']:.0%} vs {b['max_dd']:.0%}", ok, flush=True)
    json.dump(out, open(os.path.join(core.HERE, out_name), "w"), indent=1)
    return out
