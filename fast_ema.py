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


# ---- VWAP versions (Mel, Dec 7 15:47: "Use VWAP too on that so it can trade off of that as well"). Daily VWAP needs volume,
# which data/*.csv lacks: fetched once from Yahoo (daily high/low/close/volume). VW[sym][date] = {"v20": rolling 20-day VWAP,
# "av": VWAP anchored at the last 9/20 EMA cross}. Typical price (H+L+C)/3.
VW = {}


def load_vwap():
    import yfinance as yf
    for sym in COINS:
        h = yf.Ticker(sym).history(period="max", interval="1d")
        rows = [(ts.date(), float(H), float(L), float(C), float(V)) for ts, H, L, C, V in zip(h.index, h["High"], h["Low"], h["Close"], h["Volume"]) if V == V and V > 0]
        out, e9, e20, anchor, pv, vv = {}, None, None, None, 0.0, 0.0
        for i, (d, H, L, C, V) in enumerate(rows):
            tp = (H + L + C) / 3
            e9 = C if e9 is None else e9 + (C - e9) * 2 / 10; e20 = C if e20 is None else e20 + (C - e20) * 2 / 21
            side = e9 > e20
            if anchor is None or side != anchor: anchor, pv, vv = side, 0.0, 0.0
            pv += tp * V; vv += V
            w = rows[max(0, i - 19):i + 1]
            v20 = sum((x[1] + x[2] + x[3]) / 3 * x[4] for x in w) / sum(x[4] for x in w)
            out[d] = {"v20": v20, "av": pv / vv}
        VW[sym] = out


def vw(c):
    d = c["as_of"]; d = d if isinstance(d, dt.date) else dt.date.fromisoformat(str(d)[:10])
    return VW.get(c["symbol"], {}).get(d)


class PxEma9Vwap(PriceEma9):
    key, name = "px_ema9_vwap20", "price vs 9/20 EMA + same side of 20-day VWAP"
    def rule(self, c):
        d = super().rule(c); v = vw(c)
        return d if d and v and (c["price"] - v["v20"]) * d > 0 else 0


class PxEma9Avwap(PriceEma9):
    key, name = "px_ema9_avwap", "price vs 9/20 EMA + same side of anchored VWAP"
    def rule(self, c):
        d = super().rule(c); v = vw(c)
        return d if d and v and (c["price"] - v["av"]) * d > 0 else 0


class Vwap20(FastBase):
    key, name = "vwap20", "price vs 20-day VWAP (9 EMA agrees)"
    def rule(self, c):
        v = vw(c)
        if not v: return 0
        d = 1 if c["price"] > v["v20"] else -1
        return d if (c["price"] - c["ema9"]) * d > 0 else 0


class VwapOr(PriceEma9):
    key, name = "px_ema9_or_vwap", "9/20 EMA signal, or price vs 20-day VWAP when EMAs are mixed"
    def rule(self, c):
        d = super().rule(c)
        if d: return d
        v = vw(c)
        return (1 if c["price"] > v["v20"] else -1) if v else 0


class QuickCoins(S.Quick):
    key, name = "quick_coins", "Quick trend (same coins)"
    def signal(self, c):
        return super().signal(c) if c["symbol"] in COINS else None


def half(eq):
    e = [x for _, x in eq]; m = len(e) // 2
    return e[m] / e[0] - 1, e[-1] / e[m] - 1


def main():
    variants = [Cross920(), Cross920Filter(), PriceEma9(), PriceSma20(), Cross920Trail(), QuickCoins()]
    try:
        load_vwap(); variants += [PxEma9Vwap(), PxEma9Avwap(), Vwap20(), VwapOr()]
    except Exception as e:
        print("VWAP data unavailable:", type(e).__name__, e)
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
