#!/usr/bin/env python3
"""Break-of-structure entry filter on every asset in every live wallet (Mel, Dec 7: "Is break of structure valid anywhere
else?"). Layered on each wallet's current rules; same pass test as manage.per_asset. PAPER research only."""
import json, os, core, backtest, strategies
from manage import half_returns
SYMS = ["BTC-USD", "ETH-USD", "SOL-USD", "GC=F", "SI=F", "HG=F"]
keys = [s.key for s in strategies.ALL]
def go(sym=None):
    core.USE_STRATEGY_MANAGE = True
    saved = {st.key: dict(getattr(st, "manage", {}) or {}) for st in strategies.ALL}
    if sym:
        for st in strategies.ALL:
            af = {k: list(v) for k, v in (saved[st.key].get("asset_filters") or {}).items()}
            if "bos_agree" not in af.get(sym, []): af[sym] = af.get(sym, []) + ["bos_agree"]
            st.manage = {**saved[st.key], "asset_filters": af}
    backtest.OUT = "/tmp/_bos.json"; backtest.main()
    for st in strategies.ALL: st.manage = saved[st.key]
    r = json.load(open(backtest.OUT))
    return {s["key"]: {"return": s["metrics"]["total_return"], "sharpe": s["metrics"]["sharpe"], "max_dd": s["metrics"]["max_drawdown"],
                       "cagr": s["metrics"]["cagr"], "by_asset": {a["asset"]: a["pnl"] for a in s["by_asset"]}, "half": half_returns(s["equity"])} for s in r["strategies"]}
base = go(); out = {"base": base, "tests": []}
for sym in SYMS:
    name = core.NAMES[sym]; x_all = go(sym)
    for k in keys:
        b, x = base[k], x_all[k]
        already = "bos_agree" in ((next(s for s in strategies.ALL if s.key == k).manage or {}).get("asset_filters") or {}).get(sym, [])
        ok = (x["by_asset"].get(name, 0) > b["by_asset"].get(name, 0) and x["return"] >= b["return"] and (x["sharpe"] or 0) >= (b["sharpe"] or 0)
              and x["max_dd"] >= b["max_dd"] - 0.05 and x["half"][0] >= b["half"][0] - 0.02 and x["half"][1] >= b["half"][1] - 0.02)
        out["tests"].append({"wallet": k, "asset": name, "already": already, "return": x["return"], "base_return": b["return"], "sharpe": x["sharpe"],
                             "base_sharpe": b["sharpe"], "max_dd": x["max_dd"], "base_max_dd": b["max_dd"], "asset_pnl": x["by_asset"].get(name),
                             "base_asset_pnl": b["by_asset"].get(name), "passed": ok and not already})
        print(k, name, "already" if already else "", f"{x['return']:+.0%} vs {b['return']:+.0%} sh {x['sharpe']:.2f}/{b['sharpe']:.2f} dd {x['max_dd']:.0%}/{b['max_dd']:.0%} asset {x['by_asset'].get(name,0):.0f}/{b['by_asset'].get(name,0):.0f}", ok, flush=True)
json.dump(out, open(os.path.join(core.HERE, "bos_assets.json"), "w"), indent=1)
