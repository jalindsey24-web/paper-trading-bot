#!/usr/bin/env python3
"""15-minute markets: hold vs sell early vs flip (Mel, Dec 7: "if the signal flips strongly enough and there is an edge and
the trade is in profit, could it sell and flip?"). Kalshi's own settled markets of the last DAYS days and the bid/ask it quoted
each minute; the same model and 5-cent entry rule as fifteen.py, entering at the first minute (2-12) with an edge, as the
constant watcher does. Every buy and sell pays Kalshi's taker fee and crosses the spread. Per contract, in cents. PAPER research."""
import json, math, os, time, datetime as dt
import fifteen as F

DAYS = int(os.environ.get("STUDY_DAYS", "30"))  # Coinbase 1-minute history goes back further than Yahoo
VARIANTS = ["hold to the end", "take profit at +15c", "take profit at +25c", "sell when the edge turns against (-5c)",
            "flip when in profit and the other side has a 5c edge", "flip whenever the other side has a 5c edge",
            "close on a strong reversal (-15c)", "close on a very strong reversal (-25c)",
            "close on a strong reversal (-15c), re-enter on a fresh 5c edge", "close on a very strong reversal (-25c), re-enter on a fresh 5c edge",
            "trim half at 2x the entry price", "trim half at 3x the entry price", "trim a third at 2x and a third at 3x"]


def run():
    now = dt.datetime.now(dt.timezone.utc)
    res = {v: [] for v in VARIANTS}
    for sym, series in F.SERIES.items():
        try: bars = F.coinbase_hist(sym, DAYS + 1)
        except Exception as e: print(sym, "prices", e); continue
        at = {t.replace(second=0, microsecond=0): i for i, (t, _) in enumerate(bars)}
        closes = [c for _, c in bars]
        markets, cursor = [], ""
        while True:
            r = F.get(f"/markets?series_ticker={series}&status=settled&limit=1000" + (f"&cursor={cursor}" if cursor else ""))
            markets += r.get("markets", []); cursor = r.get("cursor") or ""
            oldest = min((m.get("close_time") or "9") for m in r.get("markets", [])) if r.get("markets") else ""
            if not cursor or oldest < (now - dt.timedelta(days=DAYS)).isoformat(): break
        for m in markets:
            try: end = dt.datetime.fromisoformat(m["close_time"].replace("Z", "+00:00"))
            except Exception: continue
            start = end - dt.timedelta(minutes=15)
            if start < now - dt.timedelta(days=DAYS) or m.get("result") not in ("yes", "no"): continue
            try:
                cs = F.get(f"/series/{series}/markets/{m['ticker']}/candlesticks?start_ts={int(start.timestamp())}&end_ts={int(end.timestamp())}&period_interval=1").get("candlesticks", [])
                time.sleep(0.08)
            except Exception:
                continue
            by = {x.get("end_period_ts"): x for x in cs}
            i0 = at.get(start - dt.timedelta(minutes=1))
            target = F.f(m.get("floor_strike")) or (closes[i0] if i0 is not None else None)
            if not target: continue
            def look(mm):
                t = start + dt.timedelta(minutes=mm); j = at.get(t - dt.timedelta(minutes=1)); c = by.get(int(t.timestamp()))
                if j is None or j < 121 or not c: return None
                ya = F.f((c.get("yes_ask") or {}).get("close_dollars")); yb = F.f((c.get("yes_bid") or {}).get("close_dollars"))
                if ya is None or yb is None: return None
                p, _ = F.model(closes[:j + 1], target, 15 - mm)
                return {"p_yes": p, "ask": {"yes": ya, "no": 1 - yb}, "bid": {"yes": yb, "no": 1 - ya}}
            looks = {mm: look(mm) for mm in range(2, 14)}
            entry = None
            for mm in range(2, 13):
                L = looks[mm]
                if not L: continue
                opts = [(s, L["p_yes"] if s == "yes" else 1 - L["p_yes"], L["ask"][s]) for s in ("yes", "no")]
                side, prob, ask = max(opts, key=lambda o: o[1] - o[2] - F.fee(o[2]))
                if prob - ask - F.fee(ask) >= F.EDGE_MIN and 0.02 <= ask <= 0.98: entry = (mm, side, ask); break
            if not entry: continue
            mm0, side, ask0 = entry
            settle = lambda s: 1.0 if m["result"] == s else 0.0
            cost0 = ask0 + F.fee(ask0)
            for v in VARIANTS:
                pnl = settle(side) - cost0
                if v.startswith("trim"):  # Mel, Dec 7: sell part once the contract is worth 2x or 3x what it cost
                    steps = [(2, 0.5)] if "half at 2x" in v else [(3, 0.5)] if "half at 3x" in v else [(2, 1 / 3), (3, 1 / 3)]
                    left, got, k = 1.0, 0.0, 0
                    for mm in range(mm0 + 1, 14):
                        L = looks.get(mm)
                        while L and k < len(steps) and L["bid"][side] >= steps[k][0] * ask0:
                            b = L["bid"][side]; got += steps[k][1] * (b - F.fee(b)); left -= steps[k][1]; k += 1
                    res[v].append(got + left * settle(side) - cost0); continue
                for mm in range(mm0 + 1, 14):
                    L = looks.get(mm)
                    if not L: continue
                    bid = L["bid"][side]; other = "no" if side == "yes" else "yes"
                    p_mine = L["p_yes"] if side == "yes" else 1 - L["p_yes"]
                    p_oth, a_oth = 1 - p_mine, L["ask"][other]
                    oth_edge = p_oth - a_oth - F.fee(a_oth) if 0.02 <= a_oth <= 0.98 else -1
                    sell = bid - F.fee(bid) if bid > 0.01 else None
                    if sell is None: continue
                    if v.startswith("take profit") and bid - ask0 >= (0.15 if "15c" in v else 0.25):
                        pnl = sell - cost0; break
                    if v.startswith("sell when") and p_mine - bid < -0.05:
                        pnl = sell - cost0; break
                    if v.startswith("flip") and oth_edge >= F.EDGE_MIN and (bid > ask0 or "whenever" in v):
                        pnl = sell - cost0 + settle(other) - a_oth - F.fee(a_oth); break
                    if v.startswith("close on") and p_mine - bid < -(0.25 if "-25c" in v else 0.15):
                        pnl = sell - cost0
                        if "re-enter" in v:  # Mel: after closing, it may trade again in the same window on a fresh edge
                            for mm2 in range(mm + 1, 13):
                                L2 = looks.get(mm2)
                                if not L2: continue
                                o2 = [(s, L2["p_yes"] if s == "yes" else 1 - L2["p_yes"], L2["ask"][s]) for s in ("yes", "no")]
                                s2, p2, a2 = max(o2, key=lambda o: o[1] - o[2] - F.fee(o[2]))
                                if p2 - a2 - F.fee(a2) >= F.EDGE_MIN and 0.02 <= a2 <= 0.98:
                                    pnl += settle(s2) - a2 - F.fee(a2); break
                        break
                res[v].append(pnl)
    out = {"generated": now.strftime("%Y-%m-%d %H:%M UTC"), "days": DAYS, "variants": {}}
    for v, xs in res.items():
        n = len(xs); mu = sum(xs) / n if n else 0
        sd = (sum((x - mu) ** 2 for x in xs) / (n - 1)) ** 0.5 if n > 1 else 0
        out["variants"][v] = {"bets": n, "cents_per_contract": round(mu * 100, 2), "t_stat": round(mu / sd * math.sqrt(n), 2) if sd else None,
                              "win_rate": round(sum(1 for x in xs if x > 0) / n, 3) if n else None}
        print(v, out["variants"][v])
    json.dump(out, open(os.path.join(F.HERE, "fifteen_flip.json"), "w"), indent=1)


if __name__ == "__main__":
    run()
