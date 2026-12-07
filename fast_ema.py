#!/usr/bin/env python3
"""Fast daily averages (Mel, Dec 7 15:46: "With a lower average say 9 or 20 day would there be a bot that can better capture
quick daily moves"). Daily bars, BTC/ETH/SOL only, long and short, auto leverage by strength (same rule as the other wallets),
0.1% per side costs, full wallet backtest (backtest.py engine). Funding is not charged (the engine has none), so real results
would be a little worse for leveraged holds. Compared with Quick trend restricted to the same coins. PAPER research.
Pass rule: Mel's 10%/yr minimum, profitable in both halves, Sharpe and return judged against Quick."""
import json, os, datetime as dt
import core, backtest, strategies as S
from core import fmt

COINS = {"BTC-USD", "ETH-USD", "SOL-USD"}


class FastBase:
    lev_cap = True
    manage = {}
    about = ""

    def rule(self, c):  # +1 long, -1 short, 0 flat
        raise NotImplementedError

    def signal(self, c):
        if c["symbol"] not in COINS or not c.get("ema20") or not c.get("ema9"): return None
        d = self.rule(c)
        p, a = c["price"], c["atr"]
        if not d:
            return {"side": None, "strength": 0, "stop": None, "target": None, "rr": None, "analysis": S.common_text(c), "verdict": "No setup."}
        sep = abs(c["ema9"] - c["ema20"]) / a if a else 0
        strength = round(S.clamp(50 + 20 * sep, 1, 95))
        side = "long" if d > 0 else "short"
        stop = p - 2.5 * a if d > 0 else p + 2.5 * a
        return {"side": side, "strength": strength, "stop": stop, "target": None, "rr": None, "analysis": S.common_text(c),
                "verdict": f"{side.upper()} {strength}/100 ({self.name}). Stop {fmt(stop, p)}."}

    def exit(self, p, c):
        return None


class Cross920(FastBase):
    key, name = "ema9x20", "9/20 EMA cross"
    def rule(self, c): return 1 if c["ema9"] > c["ema20"] else -1


class Cross920Filter(FastBase):
    key, name = "ema9x20_200", "9/20 EMA cross with the 200 EMA"
    def rule(self, c):
        d = 1 if c["ema9"] > c["ema20"] else -1
        return d if c.get("ema200") and (c["price"] - c["ema200"]) * d > 0 else 0


class PriceEma9(FastBase):
    key, name = "px_ema9", "price vs 9 EMA, 20 EMA agrees"
    def rule(self, c):
        d = 1 if c["price"] > c["ema9"] else -1
        return d if (c["price"] - c["ema20"]) * d > 0 else 0


class PriceSma20(FastBase):
    key, name = "px_sma20", "price vs 20-day average"
    def rule(self, c): return 1 if c["price"] > c["sma20"] else -1


class Cross920Trail(Cross920):
    key, name = "ema9x20_trail", "9/20 EMA cross, 2 ATR trailing stop"
    manage = {"trail": 2.0}


class QuickCoins(S.Quick):
    key, name = "quick_coins", "Quick trend (same coins)"
    def signal(self, c):
        return super().signal(c) if c["symbol"] in COINS else None


def half(eq):
    e = [x for _, x in eq]; m = len(e) // 2
    return e[m] / e[0] - 1, e[-1] / e[m] - 1


def main():
    variants = [Cross920(), Cross920Filter(), PriceEma9(), PriceSma20(), Cross920Trail(), QuickCoins()]
    backtest.ALL[:] = variants
    backtest.OUT = "/tmp/_fast_bt.json"
    backtest.main()
    r = json.load(open(backtest.OUT))
    out = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "start": r["start"], "end": r["end"], "rows": []}
    for s in r["strategies"]:
        m = s["metrics"]; h1, h2 = half(s["equity"])
        row = {"key": s["key"], "name": s["name"], "total_return_pct": round(m["total_return"] * 100, 1), "cagr_pct": round((m["cagr"] or 0) * 100, 1),
               "max_drawdown_pct": round(m["max_drawdown"] * 100, 1), "sharpe": round(m["sharpe"] or 0, 2), "trades": m["trades"],
               "win_rate": round(m["win_rate"] or 0, 2), "avg_leverage": round(m["avg_leverage"], 2), "liquidations": m["liquidations"],
               "half1_pct": round(h1 * 100, 1), "half2_pct": round(h2 * 100, 1),
               "by_asset": {a["asset"]: round(a["pnl"]) for a in s["by_asset"]}}
        row["passed"] = bool(row["cagr_pct"] >= 10 and h1 > 0 and h2 > 0)
        out["rows"].append(row)
    json.dump(out, open(os.path.join(core.HERE, "fast_ema.json"), "w"), indent=1)
    for x in out["rows"]: print(x)


if __name__ == "__main__":
    main()
