"""Three strategies, each with signal(ctx) -> dict|None and exit(position, ctx) -> reason|None. PAPER ONLY."""
import core
from core import fmt


def clamp(x, a=-1.0, b=1.0):
    return max(a, min(b, x))


def word(v):
    return "oversold" if v < 30 else "weak" if v < 45 else "neutral" if v <= 55 else "strong" if v <= 70 else "overbought"


def common_text(c):
    p = c["price"]
    t = f"{c['name']} is at {fmt(p)} ({c['as_of']:%b %d}). Daily RSI(14) {c['rsi']:.0f} ({word(c['rsi'])})"
    t += f", weekly RSI {c['rsi_w']:.0f}." if c["rsi_w"] is not None else "."
    if c["sma50"]:
        t += f" Price is {'above' if p > c['sma50'] else 'below'} its 50-day average ({fmt(c['sma50'], p)})"
        t += f" and {'above' if p > c['sma200'] else 'below'} its 200-day ({fmt(c['sma200'], p)})." if c["sma200"] else "."
    if c["support"] and c["resistance"]:
        t += f" Nearest support {fmt(c['support'][0], p)}, resistance {fmt(c['resistance'][0], p)}."
    if c.get("structure_txt"): t += " " + c["structure_txt"]
    return t


# ---------------------------------------------------------------- confluence
# Seven independent families of evidence. Each one votes for long, short, or neither. A trade whose direction is backed by
# more families rates higher, and each family that points the other way costs strength (the owner's rule: confluence = strength).
TREND_SAFE = False
ENTRY_ON_OWN = True   # confluence changes size and leverage; the strategy's own rating decides whether to trade
CONF_N = 7
CONF_WEIGHT = 0.2   # final strength = 60% the strategy's own rating + 40% the confluence score


def confluence(c, side):
    sgn = 1 if side == "long" else -1
    p, a = c["price"], c["atr"]
    v = {}
    # 1. time-series momentum over 1, 3 and 12 months (Moskowitz, Ooi & Pedersen 2012; Hurst, Ooi & Pedersen 2017)
    m = [x for x in (c.get("ret21") or c.get("ret20"), c.get("ret63"), c.get("ret252")) if x is not None]
    if m: v["1/3/12-month momentum"] = 1 if sum(x > 0 for x in m) * 2 > len(m) else -1
    # 2. moving-average trend (price and 50-day vs 200-day)
    if c.get("sma200") and c.get("sma50"):
        t = (p > c["sma200"]) + (c["sma50"] > c["sma200"])
        v["200-day trend"] = 1 if t == 2 else -1 if t == 0 else 0
    # 3. 55-day channel breakout (the Turtle rule)
    v["55-day breakout"] = 1 if p > c["hi55"] else -1 if p < c["lo55"] else 0
    # 4. short-term pullback timing (Connors 2-day RSI)
    if c.get("rsi2") is not None: v["2-day RSI pullback"] = 1 if c["rsi2"] < 15 else -1 if c["rsi2"] > 85 else 0
    # 5. support and resistance: room to run before the next level, or bouncing off one
    if c.get("support") and c.get("resistance"):
        ds, dr = (p - c["support"][0]) / a, (c["resistance"][0] - p) / a
        v["support/resistance"] = 1 if (ds < 1 or dr > 3 * max(ds, 0.5)) else -1 if (dr < 1 or ds > 3 * max(dr, 0.5)) else 0
        if TREND_SAFE:  # only blocks: a level right in the way of the trade
            v["support/resistance"] = (-1 if (sgn > 0 and dr < 1) or (sgn < 0 and ds < 1) else 1 if (sgn > 0 and dr > 3) or (sgn < 0 and ds > 3) else 0) * sgn
    # 6. weekly RSI not stretched against the trade
    if c.get("rsi_w") is not None: v["weekly RSI"] = (0 if 25 <= c["rsi_w"] <= 75 else -1 if c["rsi_w"] > 75 else 1) if not TREND_SAFE else \
        (-1 if (sgn > 0 and c["rsi_w"] > 80) or (sgn < 0 and c["rsi_w"] < 20) else 0) * sgn
    # 8. chart pattern, only if its own walk-forward record beats chance (shrunk toward chance by n / (n + 30))
    pt = c.get("pattern")
    if pt and pt.get("hit_rate") is not None and pt["n"] >= 15:
        import patterns as _pat
        edge = (pt["hit_rate"] - _pat.BASE) * pt["n"] / (pt["n"] + 30)
        if edge >= 0.05: v[f"chart pattern ({pt['label']}, {pt['hit_rate']:.0%} of {pt['n']})"] = 1 if pt["side"] == "long" else -1
    # 7. cycle and seasonality
    if c.get("cycle") is not None: v["cycle"] = 1 if c["cycle"] > 0.15 else -1 if c["cycle"] < -0.15 else 0
    agree = [k for k, x in v.items() if x * sgn > 0]
    against = [k for k, x in v.items() if x * sgn < 0]
    n = max(len(v), 1)
    global CONF_N
    CONF_N = len(v)
    score = max(0.0, min(100.0, 100 * len(agree) / n - 50 * len(against) / n + (10 if len(agree) >= 5 else 0)))
    return agree, against, score


import json as _json, os as _os
_LP = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "learned.json")
LEARNED = _json.load(open(_LP)) if _os.path.exists(_LP) and not _os.environ.get("NO_LEARNING") else {}


def add_confluence(g, c):
    if not g or g.get("side") is None: return g
    agree, against, score = confluence(c, g["side"])
    own = g["strength"]
    nudge = (LEARNED.get("asset_nudge") or {}).get(c.get("symbol"), 0.0)  # learned from this asset's closed trades
    if ENTRY_ON_OWN: g["entry_strength"] = own
    ev_pen, ev_txt = 0, ""
    if not _os.environ.get("NO_LEARNING"):  # live only: the backtest has no event history
        import news, datetime as _dt
        soon = news.high_impact_within(_dt.datetime.now(_dt.timezone.utc), 24)
        if soon: ev_pen, ev_txt = -10, f" {soon[0]['name']} within 24 hours: strength -10."
    g["strength"] = round(clamp((1 - CONF_WEIGHT) * own + CONF_WEIGHT * score + nudge + ev_pen, 1, 100))
    g["confluence"] = {"agree": agree, "against": against, "score": round(score)}
    g["verdict"] = g["verdict"].replace(f"{g['side'].upper()} {own}/100.", f"{g['side'].upper()} {g['strength']}/100.", 1)
    g["verdict"] += (f" Confluence {len(agree)} of {CONF_N} ({', '.join(agree) or 'none'})"
                     + (f"; against: {', '.join(against)}." if against else ".")
                     + (f" Track record nudge {nudge:+.0f}." if nudge else "") + ev_txt)
    return g


class Blend:
    key, name = "blend", "RSI + levels + cycle blend"
    about = ("The original model: oversold RSI and nearby support point long, overbought RSI and nearby resistance point short, "
             "weighed against trend, momentum and cycle context. Exits at stop or target.")
    W = {"rsi_d": 0.20, "rsi_w": 0.15, "trend": 0.25, "levels": 0.20, "cycle": 0.15, "momentum": 0.05}
    LBL = {"rsi_d": "daily RSI", "rsi_w": "weekly RSI", "trend": "trend", "levels": "support/resistance", "cycle": "cycle", "momentum": "momentum"}

    def signal(self, c):
        return add_confluence(self._signal(c), c)

    def _signal(self, c):
        if c["rsi"] is None or not c["sma50"]: return None
        p, a = c["price"], c["atr"]
        k = {"rsi_d": clamp((50 - c["rsi"]) / 20), "rsi_w": clamp((50 - c["rsi_w"]) / 20) if c["rsi_w"] is not None else 0}
        tr = 0.5 if p > c["sma50"] else -0.5
        if c["sma50_prev"]: tr += 0.5 if c["sma50"] > c["sma50_prev"] else -0.5
        k["trend"] = tr
        ds = (p - c["support"][0]) / a if c["support"] else 9
        dr = (c["resistance"][0] - p) / a if c["resistance"] else 9
        k["levels"] = clamp((dr - ds) / max(dr + ds, 1e-9))
        k["cycle"] = c["cycle"]
        k["momentum"] = clamp(c["ret20"] / 0.15)
        score = sum(self.W[x] * k[x] for x in self.W)
        sgn = 1 if score > 0 else -1
        side = "long" if sgn > 0 else "short"
        agree = sum(1 for x in self.W if k[x] * sgn > 0.1)
        strength = round(clamp(abs(score) * 140 + (agree - 3) * 4, 1, 100))
        s1, r1 = c["support"], c["resistance"]
        if side == "long":
            stop = s1[0] - 0.5 * a if s1 and p - s1[0] < 3 * a else p - 2 * a
            target = r1[0] if r1 else p + 3 * a
        else:
            stop = r1[0] + 0.5 * a if r1 and r1[0] - p < 3 * a else p + 2 * a
            target = s1[0] if s1 else p - 3 * a
        rr = abs(target - p) / abs(p - stop)
        if rr < 1.2: strength = max(1, strength - 12)
        pro = [self.LBL[x] for x in self.W if k[x] * sgn > 0.1]
        con = [self.LBL[x] for x in self.W if k[x] * sgn < -0.1]
        verdict = (f"{side.upper()} {strength}/100. For: {', '.join(pro) or 'none'}. Against: {', '.join(con) or 'none'}. "
                   f"Stop {fmt(stop, p)}, target {fmt(target, p)}, reward to risk {rr:.1f}.")
        return {"side": side, "strength": strength, "stop": stop, "target": target, "rr": rr,
                "analysis": common_text(c) + (" " + c["cycle_txt"] if c["cycle_txt"] else ""), "verdict": verdict}

    def exit(self, p, c):
        g = self.signal(c)
        if g and g["side"] != p["side"] and g["strength"] >= 50:
            return f"signal flipped to {g['side']} ({g['strength']})"


ALTS = {"ETH-USD", "SOL-USD"}
CRYPTO = ALTS | {"BTC-USD"}


def btc_lead(g, c):
    """Bitcoin leads the other coins (research.py, Dec 5 2026: trading Ether and Solana in Bitcoin's 50-day trend direction had
    t-stats of 3.3 and 3.7 since 2017 and 2020). An Ether or Solana trade against Bitcoin's trend is skipped; one with it gains 10
    strength. In the strategy backtest this lifted every trend wallet and turned Ether from a loser into a winner."""
    if not g or g.get("side") is None or c.get("symbol") not in ALTS or not c.get("btc_trend"): return g
    want = 1 if g["side"] == "long" else -1
    if c["btc_trend"] != want:
        return {**g, "side": None, "verdict": g["verdict"] + f" Skipped: Bitcoin's 50-day trend points {'up' if c['btc_trend'] > 0 else 'down'}, and coins rarely hold against it."}
    g = dict(g); g["strength"] = min(100, g["strength"] + 10)
    g["verdict"] += " Bitcoin's trend agrees (+10)."
    return g


class Trend:
    key, name = "trend", "Trend following"
    lev_cap = True  # Mel, Dec 7 2026: auto leverage on high-confidence trades in every strategy (1x at <=50, Kalshi max above 90)
    manage = {"trail": 1.5, "asset_filters": {"SOL-USD": ["bos_agree"]}}  # passed manage.py Dec 7 2026 (SOL filter: per-asset test, Solana only): tighter 1.5 ATR trail beat 3 ATR (+108% vs +82%, Sharpe 1.25 vs 0.94)
    about = ("Follows the direction of travel: 3- and 6-month momentum, price against the 200-day average, 50-day against 200-day, "
             "and 55-day breakouts. Uses a 3 ATR trailing stop and no fixed target, so winners can run.")

    def signal(self, c):
        return btc_lead(add_confluence(self._signal(c), c), c)

    def _signal(self, c):
        if c["sma200"] is None or c["ret126"] is None: return None
        p, a = c["price"], c["atr"]
        parts = {
            "3-month momentum": 1 if c["ret63"] > 0 else -1,
            "6-month momentum": 1 if c["ret126"] > 0 else -1,
            "price vs 200-day": 1 if p > c["sma200"] else -1,
            "50-day vs 200-day": 1 if c["sma50"] > c["sma200"] else -1,
            "55-day breakout": 1 if p > c["hi55"] else (-1 if p < c["lo55"] else 0),
        }
        early = core.MANAGE.get("early")
        if early and c.get("sma20") and c.get("sma50"):  # faster readings, to catch turns sooner (Mel, Dec 7 2026)
            fast = {"1-month momentum": 1 if c["ret21"] > 0 else -1,
                    "price vs 50-day": 1 if p > c["sma50"] else -1,
                    "20-day vs 50-day": 1 if c["sma20"] > c["sma50"] else -1,
                    "20-day breakout": 1 if p > c["hi20"] else (-1 if p < c["lo20"] else 0)}
            if early == "fast": parts = {"3-month momentum": parts["3-month momentum"], **fast}
            elif early == "ema":  # EMA votes in place of the simple-average ones (Mel, Dec 7)
                parts = {"3-month momentum": parts["3-month momentum"], "6-month momentum": parts["6-month momentum"],
                         "price vs 200 EMA": 1 if c.get("ema200") and p > c["ema200"] else -1, "20 vs 200 EMA": 1 if c.get("ema200") and c["ema20"] > c["ema200"] else -1,
                         "5 vs 20 EMA": 1 if c["ema5"] > c["ema20"] else -1, "55-day breakout": parts["55-day breakout"]}
            elif early == "ema_add": parts.update({"5 vs 20 EMA": 1 if c["ema5"] > c["ema20"] else -1, "20 vs 200 EMA": 1 if c.get("ema200") and c["ema20"] > c["ema200"] else -1})
            else: parts.update(fast)
        score = sum(parts.values()) / len(parts)
        if abs(score) < 0.2: return {"side": None, "strength": round(abs(score) * 100), "analysis": common_text(c),
                                     "verdict": "No clear trend: momentum and averages disagree.", "stop": None, "target": None, "rr": None}
        side = "long" if score > 0 else "short"
        strength = round(clamp(abs(score) * 85 + (15 if parts.get("55-day breakout", parts.get("20-day breakout", 0)) * score > 0 else 0), 1, 100))
        stop = p - 3 * a if side == "long" else p + 3 * a
        pro = [k for k, v in parts.items() if v * score > 0]
        con = [k for k, v in parts.items() if v * score < 0]
        verdict = (f"{side.upper()} {strength}/100. Trend readings for: {', '.join(pro)}. Against: {', '.join(con) or 'none'}. "
                   f"Momentum is {c['ret63']:+.0%} over 3 months, {c['ret126']:+.0%} over 6. "
                   f"Initial stop {fmt(stop, p)} (3 ATR), trailing; no fixed target.")
        return {"side": side, "strength": strength, "stop": stop, "target": None, "trail_atr": 3.0, "rr": None,
                "analysis": common_text(c), "verdict": verdict}

    def exit(self, p, c):
        if c["sma50"] is None or c["ret63"] is None: return None
        if p["side"] == "long" and c["price"] < c["sma50"] and c["ret63"] < 0: return "trend turned down"
        if p["side"] == "short" and c["price"] > c["sma50"] and c["ret63"] > 0: return "trend turned up"


class RsiTrend:
    key, name = "rsi_trend", "RSI dips with trend filter"
    about = ("Buys short, sharp pullbacks (2-day RSI under 10) only when price is above its 200-day average, and shorts spikes "
             "(2-day RSI over 90) only below it. Exits when price crosses back over its 5-day average, or at a 2.5 ATR stop.")

    def signal(self, c):
        return add_confluence(self._signal(c), c)

    def _signal(self, c):
        if c["sma200"] is None or c["rsi2"] is None: return None
        p, a, r2 = c["price"], c["atr"], c["rsi2"]
        up = p > c["sma200"]
        base = common_text(c) + f" 2-day RSI is {r2:.0f}."
        if up and r2 < 10:
            side, edge = "long", (10 - r2) / 10
        elif not up and r2 > 90:
            side, edge = "short", (r2 - 90) / 10
        else:
            why = ("Uptrend, waiting for a pullback (2-day RSI under 10)." if up else "Downtrend, waiting for a bounce to short (2-day RSI over 90).")
            return {"side": None, "strength": 0, "stop": None, "target": None, "rr": None, "analysis": base, "verdict": "No setup. " + why}
        dist = abs(p - c["sma200"]) / p
        strength = round(clamp(45 + edge * 35 + min(dist, 0.2) * 100, 1, 100))
        stop = p - 2.5 * a if side == "long" else p + 2.5 * a
        verdict = (f"{side.upper()} {strength}/100. {'Pullback in an uptrend' if side == 'long' else 'Bounce in a downtrend'}: "
                   f"price is {dist:.0%} {'above' if up else 'below'} the 200-day average and 2-day RSI is {r2:.0f}. "
                   f"Exit on a close back {'above' if side == 'long' else 'below'} the 5-day average ({fmt(c['sma5'], p)}); stop {fmt(stop, p)}.")
        return {"side": side, "strength": strength, "stop": stop, "target": None, "rr": None, "analysis": base, "verdict": verdict}

    def exit(self, p, c):
        if p["side"] == "long" and c["price"] > c["sma5"]: return "closed above 5-day average"
        if p["side"] == "short" and c["price"] < c["sma5"]: return "closed below 5-day average"


class TrendLev(Trend):
    key, name = "trend_lev", "Trend + auto leverage"
    # Mel, Dec 7: trade Solana only when its break of structure agrees (backtest: wallet +582% vs +426%, Sharpe 1.19 vs 1.05,
    # Solana P/L $12.8k vs $7.3k, worst drop -38% vs -39%); Mel chose it although the split-halves check was not met
    # plus stop to break-even once +1R in profit (profit-trail study, Dec 7: +433% vs +428%, Sharpe 1.06 vs 1.05)
    manage = {"asset_filters": {"SOL-USD": ["bos_agree"]}, "be_r": 1.0}
    about = ("Same trades as trend following, but each position is levered by its strength: 1x at 50 or below, rising to Kalshi's "
             "max for the market at 90, and the max above 90 (3x where Kalshi lists none). Always cut so liquidation sits at least 1.5x "
             "the stop distance away. More leverage means more risk per trade, not just less margin.")
    lev_cap = True
    CRYPTO_MULT = 1.5  # the owner's crypto focus: 1.5x the risk on coin trades (backtest: Sharpe 0.92 -> 1.00 after 0.1% costs)

    def signal(self, c):
        g = super().signal(c)
        if g and g.get("side") and c.get("symbol") in CRYPTO and type(self).CRYPTO_MULT != 1.0:
            g = dict(g); g["size_mult"] = self.CRYPTO_MULT
        return g


class Quick(TrendLev):
    key, name = "quick", "Quick trend (profit at 2x risk)"
    manage = {"early": "fast", "ema_exit": "5x20", "ema_filter": "200", "asset_filters": {"SOL-USD": ["bos_agree"], "HG=F": ["bos_agree"]}}  # BOS on SOL + copper: bos_assets.py Dec 7  # passed manage.py Dec 7 2026: faster trend readings (+638% vs +366%); then Mel's EMA test: enter only on the right side of the 200 EMA, exit on a 5/20 EMA cross against (+1752% vs +638%, Sharpe 1.55 vs 1.18, worst drop -38% vs -43%)
    about = ("The leveraged trend trades, but each one takes profit once price moves twice the stop distance (6 ATR) in its favour, "
             "instead of trailing. If the trend is still on, it re-enters the next run with a fresh stop and target. Added Dec 5 2026 "
             "at the owner's request for quicker trades alongside the swings; it passed the backtest on its own, including with 0.1% and 0.2% costs.")
    R_TARGET = 2.0
    CRYPTO_MULT = 1.0  # the crypto tilt hurt this one in the backtest

    def signal(self, c):
        g = super().signal(c)
        if not g or g.get("side") is None: return g
        g = dict(g); p = c["price"]; d = abs(p - g["stop"])
        g["target"] = p + self.R_TARGET * d if g["side"] == "long" else p - self.R_TARGET * d
        g["rr"] = self.R_TARGET
        g["verdict"] = g["verdict"].replace("trailing; no fixed target.", f"trailing; takes profit at {fmt(g['target'], p)} (2x risk).")
        return g


class Tsmom:
    key, name = "tsmom", "Multi-horizon trend (AQR-style)"
    lev_cap = True  # Mel, Dec 7 2026: auto leverage on high-confidence trades in every strategy (1x at <=50, Kalshi max above 90)
    manage = {"fast_ma": "sma20", "asset_filters": {"BTC-USD": ["bos_agree"], "HG=F": ["bos_agree"]}, "be_r": 1.0, "tight_r": (2.0, 2.0)}  # passed manage.py Dec 7 2026 (small gain; BTC filter from the per-asset test): exit on a close back through the 20-day average; Dec 7 profit-trail study: stop to break-even at +1R, then 2 ATR trail after +2R (+178% vs +141%)
    about = ("Time-series momentum as in Hurst, Ooi & Pedersen's 'A Century of Evidence on Trend-Following' (AQR): equal votes from "
             "the 1-, 3- and 12-month returns. Long when most are up, short when most are down. Size is set by volatility (a 2.5 ATR "
             "stop at about 1% risk), so quiet and wild markets carry similar risk. Exits when the vote flips.")

    def signal(self, c):
        return add_confluence(self._signal(c), c)

    def _signal(self, c):
        if c.get("ret252") is None or c.get("ret63") is None: return None
        p, a = c["price"], c["atr"]
        rets = {"1-month": c["ret21"], "3-month": c["ret63"], "12-month": c["ret252"]}
        score = sum(1 if r > 0 else -1 for r in rets.values()) / 3
        side = "long" if score > 0 else "short"
        strength = round(35 + 35 * abs(score))  # 47 when 2 of 3 agree, 70 when all 3 do
        stop = p - 2.5 * a if side == "long" else p + 2.5 * a
        verdict = (f"{side.upper()} {strength}/100. Returns: " + ", ".join(f"{k} {v:+.0%}" for k, v in rets.items()) +
                   f". {'All three' if abs(score) == 1 else 'Two of three'} point {('up' if side == 'long' else 'down')}. "
                   f"Stop {fmt(stop, p)} (2.5 ATR, trailing); exits when the vote flips.")
        return {"side": side, "strength": strength, "stop": stop, "target": None, "trail_atr": 2.5, "rr": None,
                "analysis": common_text(c), "verdict": verdict}

    def exit(self, p, c):
        g = self._signal(c)
        if g and g["side"] != p["side"]: return "momentum vote flipped"


class GoldSeason:
    """Passed research.py (t 2.68 over 2000-2026, both halves profitable); Mel added it straight to paper and live on Dec 7 2026."""
    key, name = "gold_season", "Gold seasonal (Jan-Feb long)"
    lev_cap = True  # Mel, Dec 7 2026: auto leverage on high-confidence trades in every strategy
    manage = {}
    about = ("Long gold only in January and February, when demand from Indian festivals and weddings and Chinese New Year has "
             "historically lifted prices. Flat the rest of the year. A 3 ATR protective stop; closes at the end of February.")

    def signal(self, c):
        return self._signal(c)

    def _signal(self, c):
        if c["symbol"] != "GC=F": return None
        p, a = c["price"], c["atr"]
        m = int(str(c["as_of"])[5:7])
        if m not in (1, 2):
            return {"side": None, "strength": 0, "stop": None, "target": None, "rr": None, "analysis": common_text(c),
                    "exit_now": "season over (long only in January and February)",
                    "verdict": "Out of season: this strategy holds gold only in January and February."}
        stop = p - 3 * a
        return {"side": "long", "strength": 60, "stop": stop, "target": None, "rr": None, "analysis": common_text(c),
                "verdict": f"LONG 60/100. Gold's January-February seasonal (passed a 26-year backtest). Stop {fmt(stop, p)} (3 ATR); closes when February ends."}

    def exit(self, p, c):
        g = self._signal(c)
        return g.get("exit_now") if g else None


class SolFng:
    """Passed research.py on Solana (t 2.87, both halves profitable); Mel added it straight to paper and live on Dec 7 2026."""
    key, name = "sol_fng", "Solana Fear & Greed (with the crowd)"
    lev_cap = True  # Mel, Dec 7 2026: auto leverage on high-confidence trades in every strategy
    manage = {}
    about = ("Trades Solana with crypto sentiment: long while the Fear & Greed index is above 55, short below 45, flat in between. "
             "A 3 ATR protective stop. Sentiment acting as momentum, not a contrarian signal.")

    def signal(self, c):
        return self._signal(c)

    def _signal(self, c):
        if c["symbol"] != "SOL-USD": return None
        v, p, a = c.get("fng"), c["price"], c["atr"]
        if v is None: return None
        if 45 <= v <= 55:
            return {"side": None, "strength": 0, "stop": None, "target": None, "rr": None, "analysis": common_text(c),
                    "exit_now": f"Fear & Greed neutral ({v})", "verdict": f"Fear & Greed is {v}, neutral (45 to 55): no trade."}
        side = "long" if v > 55 else "short"
        strength = min(90, 50 + abs(v - 50))
        stop = p - 3 * a if side == "long" else p + 3 * a
        return {"side": side, "strength": strength, "stop": stop, "target": None, "rr": None, "analysis": common_text(c),
                "verdict": f"{side.upper()} {strength}/100. Crypto Fear & Greed is {v} ({'greed' if v > 55 else 'fear'}); this rule trades with the crowd. Stop {fmt(stop, p)} (3 ATR)."}

    def exit(self, p, c):
        g = self._signal(c)
        if g and g.get("exit_now"): return g["exit_now"]
        if g and g.get("side") and g["side"] != p["side"]: return "sentiment flipped"


# Blend and RsiTrend lost money in the backtest and were dropped at the owner's request (Dec 5 2026); the classes stay for reference.
# Mel's rule (Dec 7 2026): under 10% a year in the backtest is not used. Gold seasonal (~6%/yr) and Solana Fear & Greed
# (~9%/yr) fell short and were retired the day they were added; the classes stay for reference and re-testing.
MIN_CAGR = 0.10
class FastEma:
    """Mel, Dec 7 15:46: a faster bot on short daily averages to catch quick moves. fast_ema.py (daily, BTC/ETH/SOL, auto
    leverage, 0.1%/side): price vs 9 EMA with the 20 EMA agreeing won among 5 fast versions: +189% over 4.4 years (27%/yr),
    worst drop -26%, Sharpe 1.05, profitable in both halves (Quick on the same coins: +308%, Sharpe 1.09). Paper first;
    the promoter moves it to real money on its own paper record."""
    key, name = "fast9", "Fast trend (9/20 EMA + anchored VWAP)"
    lev_cap = True
    manage = {}
    about = ("Daily: long when price is above its 9-day and 20-day EMAs and its VWAP anchored at the last 9/20 cross, short when below all three, flat otherwise. "
             "Leverage scales with how far apart the 9 and 20 EMAs are (strength). Crypto only. 2.5 ATR stop; exits when the setup no longer holds.")

    def signal(self, c):
        if c["symbol"] not in CRYPTO or not c.get("ema20") or not c.get("ema9"): return None
        p, a = c["price"], c["atr"]
        d = 1 if p > c["ema9"] else -1
        if (p - c["ema20"]) * d <= 0:
            return {"side": None, "strength": 0, "stop": None, "target": None, "rr": None, "analysis": common_text(c),
                    "verdict": "No setup: price is between its 9-day and 20-day EMAs."}
        try:
            import vwap_daily
            v = vwap_daily.get(c["symbol"], c["as_of"])
        except Exception:
            v = None
        if v and (p - v["av"]) * d <= 0:  # Mel, Dec 7: VWAP too (anchored at the last 9/20 cross; better in the backtest)
            return {"side": None, "strength": 0, "stop": None, "target": None, "rr": None, "analysis": common_text(c),
                    "verdict": f"No setup: price is on the other side of its anchored VWAP ({fmt(v['av'], p)})."}
        strength = round(clamp(50 + 20 * abs(c["ema9"] - c["ema20"]) / a, 1, 95)) if a else 50
        side = "long" if d > 0 else "short"
        stop = p - 2.5 * a if d > 0 else p + 2.5 * a
        return {"side": side, "strength": strength, "stop": stop, "target": None, "rr": None, "analysis": common_text(c),
                "verdict": f"{side.upper()} {strength}/100. Price {fmt(p)} is {'above' if d > 0 else 'below'} the 9 EMA ({fmt(c['ema9'], p)}) "
                           f"and 20 EMA ({fmt(c['ema20'], p)}). Stop {fmt(stop, p)}; exits when price closes back across the 9 or 20 EMA."}

    def exit(self, p, c):
        return None


ALL = [TrendLev(), Quick(), Tsmom(), FastEma()]  # plain (unleveraged-style) trend following retired by Mel, Dec 7: trend runs only with auto leverage
CANDIDATES = [GoldSeason(), SolFng()]  # re-tested by research; added to ALL only if they reach MIN_CAGR
