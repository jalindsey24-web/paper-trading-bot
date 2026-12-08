#!/usr/bin/env python3
"""Learn from losing swing trades (Mel, Dec 8 12:04: "the same kind of learning ... on the swing bot"). Real and paper swing
trades are too few, so the sample is every trade each strategy took in the 4+ year backtest (backtest_trades.json, written by
backtest.py without any learned rule) plus the paper wallets' closed trades. Trades are grouped by what was true at entry:
asset, side, strength band and leverage band. A group becomes a "skip" rule only when:
  * it lost money in the OLDER half of the trades (10+ trades) AND in the NEWER half (10+ trades),
  * its return per trade (P&L / margin) has t <= -2 over all of them, and
  * skipping it would have helped the newer half.
Rules are re-checked after every backtest and dropped once they stop holding. core.step skips new entries that match a rule
(paper and, through the paper positions, real money); the backtest itself never uses them (NO_LEARNING). Writes
learned_swing.json, appends to learned_swing_log.json and writes dashboard/swing_reviews.json. Not financial advice."""
import json, math, os, glob, datetime as dt

HERE = os.path.dirname(os.path.abspath(__file__))
RULES = os.path.join(HERE, "learned_swing.json"); LOG = os.path.join(HERE, "learned_swing_log.json")  # own file: the 15-min bot pushes learned_log.json


def features(t):
    s = t.get("strength") or 0; lev = t.get("leverage") or 1.0
    return {"asset": t.get("name") or t.get("symbol"), "side": t.get("side"),
            "strength": "under 50" if s < 50 else "50-69" if s < 70 else "70-89" if s < 90 else "90+",
            "leverage": "1x" if lev <= 1.05 else "1-3x" if lev <= 3 else "3x+"}


def stats(xs):
    n = len(xs); mu = sum(xs) / n if n else 0
    sd = (sum((x - mu) ** 2 for x in xs) / (n - 1)) ** 0.5 if n > 1 else 0
    return n, mu, (mu / sd * math.sqrt(n) if sd else 0)


def review(trades):
    trades = [t for t in trades if t.get("margin") and t.get("pnl") is not None and t.get("opened_at")]
    if len(trades) < 40: return [], {"trades": len(trades), "note": "too few trades"}
    trades.sort(key=lambda t: str(t["opened_at"])); mid = str(trades[len(trades) // 2]["opened_at"])
    rows = [(features(t), t["pnl"] / t["margin"], str(t["opened_at"]) >= mid) for t in trades]
    groups, rules, worst = {}, [], []
    for f, r, new in rows:
        for k, v in f.items(): groups.setdefault((k, v), []).append((r, new))
    for (k, v), g in groups.items():
        old = [r for r, nw in g if not nw]; nw_ = [r for r, nw in g if nw]
        n, mu, t = stats([r for r, _ in g])
        worst.append({"what": f"{k}: {v}", "trades": n, "return_per_trade": round(mu, 3), "t": round(t, 2)})
        if len(old) < 10 or len(nw_) < 10 or sum(old) >= 0 or sum(nw_) >= 0 or t > -2: continue
        rest = [r for f, r, nw in rows if nw and f.get(k) != v]; alln = [r for f, r, nw in rows if nw]
        if not rest or stats(rest)[1] <= stats(alln)[1]: continue
        rules.append({"feature": k, "value": v, "trades": n, "return_per_trade": round(mu, 3), "t": round(t, 2)})
    return rules, {"trades": len(rows), "return_per_trade": round(sum(r for _, r, _ in rows) / len(rows), 3),
                   "worst_groups": sorted(worst, key=lambda x: x["t"])[:5]}


def blocked(key, sym, name, g):
    """For core.step: the learned rule a new entry would break, or None (never in the backtest)."""
    if os.environ.get("NO_LEARNING"): return None
    try: rules = json.load(open(RULES)).get("rules", {}).get(key, [])
    except Exception: return None
    f = features({"symbol": sym, "name": name, "side": g.get("side"), "strength": g.get("entry_strength", g.get("strength")), "leverage": g.get("leverage", 1.0)})
    for r in rules:
        if f.get(r["feature"]) == r["value"]: return f"{r['feature']}: {r['value']}"
    return None


def main():
    now = dt.datetime.now(dt.timezone.utc)
    try: bt = json.load(open(os.path.join(HERE, "backtest_trades.json")))
    except Exception: print("swing_review: no backtest_trades.json yet"); return
    old = json.load(open(RULES)) if os.path.exists(RULES) else {"rules": {}}
    new_rules, summ, changes = {}, {}, []
    for key, trades in bt.items():
        wp = os.path.join(HERE, "wallets", f"{key}.json")
        paper = json.load(open(wp)).get("closed", []) if os.path.exists(wp) else []
        rules, s = review(trades + [t for t in paper if t.get("margin")])
        prev = {(r["feature"], r["value"]) for r in old.get("rules", {}).get(key, [])}
        cur = {(r["feature"], r["value"]) for r in rules}
        for r in rules:
            if (r["feature"], r["value"]) not in prev:
                changes.append(f"{key}: now skips new trades where {r['feature']} is {r['value']} (lost {r['return_per_trade']:+.0%} of margin per trade over {r['trades']} trades, in both halves)")
        for k, v in prev - cur: changes.append(f"{key}: dropped the rule skipping {k} = {v} (no longer holds)")
        new_rules[key] = rules; summ[key] = s
    json.dump({"updated": now.strftime("%Y-%m-%d %H:%M UTC"), "rules": new_rules, "review": summ}, open(RULES, "w"), indent=1)
    log = json.load(open(LOG)) if os.path.exists(LOG) else []
    log.append({"at": now.strftime("%Y-%m-%d %H:%M UTC"), "bot": "swing", "changes": changes or ["swing: no change (no loss pattern held up in both halves)"]})
    json.dump(log[-120:], open(LOG, "w"), indent=1)
    rows = [{"rid": f"{e['at']}-{j}", "at": e["at"], "change": c} for e in reversed(log) if e.get("bot") == "swing" for j, c in enumerate(e["changes"])]
    json.dump({"rows": rows[:200], "rules": [{"rid": f"{k}-{r['feature']}-{r['value']}", "strategy": k, "rule": f"skip {r['feature']} = {r['value']}",
                                              "trades": r["trades"], "return_per_trade": r["return_per_trade"], "t": r["t"]} for k, rs in new_rules.items() for r in rs],
               "worst_groups": [{"wid": f"{k}-{g['what']}", "strategy": k, **g} for k, s in summ.items() for g in s.get("worst_groups", [])[:3]]},
              open(os.path.join(HERE, "dashboard", "swing_reviews.json"), "w"), indent=1)
    print("swing_review:", changes or "no change")


if __name__ == "__main__":
    main()
