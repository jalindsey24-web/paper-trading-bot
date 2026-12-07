#!/usr/bin/env python3
"""Fear & Greed combined with support and resistance (Mel, Dec 7 2026: "a mix of the fear and greed with support and resistance
levels would be more effective?"). Daily bars since Fear & Greed began (Feb 2018), BTC, ETH, SOL, 0.1% per side.

Rules (positions decided at each close, earn the next day's move):
  crowd               baseline: long while F&G > 55, short below 45, flat between (the rule that passed on Solana)
  fear_at_support     long when F&G <= 25 (or 35) and price is within 1 ATR of support; stop 1 ATR under support,
                      target the nearest resistance, 30-day time limit
  greed_at_resistance short when F&G >= 75 (or 65) and price is within 1 ATR of resistance; mirror image
  extremes_at_levels  both of the above
  crowd_breakout      the crowd rule, but enter only on a close through the nearest resistance (long) / support (short);
                      hold until F&G turns neutral or against, 3 ATR stop
  crowd_with_room     the crowd rule, but enter only with at least 2 ATR of room to the next level in the trade's direction
Support/resistance: the bot's own levels (swing highs/lows clustered within 0.75 ATR, last 260 days, no lookahead).
Pass: t >= 2.5, Sharpe >= 0.5, both halves profitable. Writes fng_sr.json. PAPER RESEARCH ONLY. Not financial advice.
"""
import json, os, datetime as dt
import core, research, mtf

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "fng_sr.json")
COST = 0.001


def levels_by_day(bars):
    """For each day index: (atr, nearest support, nearest resistance) from data up to that close."""
    out = {}
    rows = [(b[0].date(), b[2], b[3], b[4]) for b in bars]
    for i in range(260, len(rows)):
        win = rows[i - 259:i + 1]; a = core.atr(win); p = win[-1][3]
        lv = core.levels(win, a)
        sup = [l for l, n in lv if l < p - 0.25 * a]; res = [l for l, n in lv if l > p + 0.25 * a]
        out[i] = (a, max(sup) if sup else None, min(res) if res else None)
    return rows, out


def run_rule(rows, lv, fg, rule, lo=25, hi=75):
    pos, state = {}, None  # state: dict(side, stop, target, until, kind)
    for i in range(260, len(rows)):
        d, h, l, c = rows[i]; v = fg.get(d)
        a, sup, res = lv[i]
        if state:  # exits, checked on this bar
            s = state["side"]
            if (s > 0 and l <= state["stop"]) or (s < 0 and h >= state["stop"]): state = None
            elif state.get("target") and ((s > 0 and h >= state["target"]) or (s < 0 and l <= state["target"])): state = None
            elif state.get("until") and d >= state["until"]: state = None
            elif state["kind"] == "crowd" and v is not None and not ((s > 0 and v > 55) or (s < 0 and v < 45)): state = None
        if not state and v is not None:
            prev_res = lv.get(i - 1, (None, None, None))[2]; prev_sup = lv.get(i - 1, (None, None, None))[1]
            if rule == "crowd" and (v > 55 or v < 45):
                s = 1 if v > 55 else -1; state = {"side": s, "stop": c - s * 3 * a, "kind": "crowd"}
            elif rule in ("fear_at_support", "extremes_at_levels") and v <= lo and sup and c <= sup + a:
                state = {"side": 1, "stop": sup - a, "target": res, "until": d + dt.timedelta(days=30), "kind": "level"}
            elif rule in ("greed_at_resistance", "extremes_at_levels") and v >= hi and res and c >= res - a:
                state = {"side": -1, "stop": res + a, "target": sup, "until": d + dt.timedelta(days=30), "kind": "level"}
            elif rule == "crowd_breakout":
                if v > 55 and prev_res and c > prev_res: state = {"side": 1, "stop": c - 3 * a, "kind": "crowd"}
                elif v < 45 and prev_sup and c < prev_sup: state = {"side": -1, "stop": c + 3 * a, "kind": "crowd"}
            elif rule == "crowd_with_room":
                if v > 55 and (res is None or res - c >= 2 * a): state = {"side": 1, "stop": c - 3 * a, "kind": "crowd"}
                elif v < 45 and (sup is None or c - sup >= 2 * a): state = {"side": -1, "stop": c + 3 * a, "kind": "crowd"}
        pos[d] = state["side"] if state else 0
    return pos


def main():
    res = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "tests": [], "passed": [], "errors": []}
    try: fg = research.fear_greed()
    except Exception as e:
        res["errors"].append(f"fear & greed: {e}"); json.dump(res, open(OUT, "w"), indent=1); return
    for sym in ("BTC-USD", "ETH-USD", "SOL-USD"):
        try: bars = mtf.yahoo(sym, "1d", "max")
        except Exception as e: res["errors"].append(f"{sym}: {e}"); continue
        bars = [b for b in bars if b[0].date() >= dt.date(2017, 6, 1)]
        rows, lv = levels_by_day(bars)
        px = {r[0]: r[3] for r in rows[260:]}
        for rule, lo, hi in (("crowd", 0, 0), ("fear_at_support", 25, 75), ("fear_at_support", 35, 65), ("greed_at_resistance", 25, 75),
                             ("greed_at_resistance", 35, 65), ("extremes_at_levels", 25, 75), ("extremes_at_levels", 35, 65),
                             ("crowd_breakout", 0, 0), ("crowd_with_room", 0, 0)):
            pos = run_rule(rows, lv, fg, rule, lo, hi)
            r = {"asset": core.NAMES[sym], "symbol": sym, "rule": rule, "thresholds": f"{lo}/{hi}" if lo else "", **research.evaluate(px, pos, COST)}
            r["entries"] = sum(1 for a, b in zip(sorted(pos), sorted(pos)[1:]) if pos[b] and pos[b] != pos[a])
            res["tests"].append(r)
            if r.get("passed"): res["passed"].append(r)
            print(sym, rule, lo, hi, r.get("ann_return_pct"), r.get("sharpe"), r.get("t_stat"), r.get("entries"), r.get("passed"), flush=True)
    json.dump(res, open(OUT, "w"), indent=1, default=str)
    print("passed:", [(x["asset"], x["rule"], x["thresholds"]) for x in res["passed"]])


if __name__ == "__main__":
    main()
