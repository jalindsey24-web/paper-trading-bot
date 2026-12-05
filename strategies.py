"""Three strategies, each with signal(ctx) -> dict|None and exit(position, ctx) -> reason|None. PAPER ONLY."""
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
    return t


class Blend:
    key, name = "blend", "RSI + levels + cycle blend"
    about = ("The original model: oversold RSI and nearby support point long, overbought RSI and nearby resistance point short, "
             "weighed against trend, momentum and cycle context. Exits at stop or target.")
    W = {"rsi_d": 0.20, "rsi_w": 0.15, "trend": 0.25, "levels": 0.20, "cycle": 0.15, "momentum": 0.05}
    LBL = {"rsi_d": "daily RSI", "rsi_w": "weekly RSI", "trend": "trend", "levels": "support/resistance", "cycle": "cycle", "momentum": "momentum"}

    def signal(self, c):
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


class Trend:
    key, name = "trend", "Trend following"
    about = ("Follows the direction of travel: 3- and 6-month momentum, price against the 200-day average, 50-day against 200-day, "
             "and 55-day breakouts. Uses a 3 ATR trailing stop and no fixed target, so winners can run.")

    def signal(self, c):
        if c["sma200"] is None or c["ret126"] is None: return None
        p, a = c["price"], c["atr"]
        parts = {
            "3-month momentum": 1 if c["ret63"] > 0 else -1,
            "6-month momentum": 1 if c["ret126"] > 0 else -1,
            "price vs 200-day": 1 if p > c["sma200"] else -1,
            "50-day vs 200-day": 1 if c["sma50"] > c["sma200"] else -1,
            "55-day breakout": 1 if p > c["hi55"] else (-1 if p < c["lo55"] else 0),
        }
        score = sum(parts.values()) / 5
        if abs(score) < 0.2: return {"side": None, "strength": round(abs(score) * 100), "analysis": common_text(c),
                                     "verdict": "No clear trend: momentum and averages disagree.", "stop": None, "target": None, "rr": None}
        side = "long" if score > 0 else "short"
        strength = round(clamp(abs(score) * 85 + (15 if parts["55-day breakout"] * score > 0 else 0), 1, 100))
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
    about = ("Same trades as trend following, but each position is levered by its strength: 1x at 50 or below, rising to Kalshi's "
             "max for the market at 90, and the max above 90 (3x where Kalshi lists none). Always cut so liquidation sits at least 1.5x "
             "the stop distance away. More leverage means more risk per trade, not just less margin.")
    lev_cap = True


ALL = [Blend(), Trend(), RsiTrend(), TrendLev()]
