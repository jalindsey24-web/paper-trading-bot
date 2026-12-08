#!/usr/bin/env python3
"""New 15-minute direction ideas (Mel, Dec 8 11:32: "think like a trader ... add any indicator ... that can help predict the
correct direction"). Kalshi's settled BTC/ETH/SOL 15-minute markets of the last DAYS days, the ask quoted each minute, taker
fee in; Coinbase 1-minute prices.
  1. Cross-coin lead: ETH and SOL often follow BTC. At minute m, if BTC has moved X typical moves since the window opened and
     the other coin has lagged by L+ typical moves, bet the other coin catches up (YES if BTC is up, NO if down).
  2. Coinbase order-book imbalance (data/fifteen_l2, recorded by the bot each look since Dec 7): bet the side the book leans
     toward when the top-25 imbalance is past a threshold. Small sample: shown, but it needs 100+ bets to count.
Pass bar: n >= 100, avg > 0, t >= 2, both halves positive. Per contract, cents. PAPER research."""
import json, math, os, glob, time, datetime as dt
import fifteen as F

DAYS = int(os.environ.get("STUDY_DAYS", "30"))


def stats(xs):
    n = len(xs); mu = sum(xs) / n if n else 0
    sd = (sum((x - mu) ** 2 for x in xs) / (n - 1)) ** 0.5 if n > 1 else 0
    return {"n": n, "avg": round(mu * 100, 2), "t": round(mu / sd * math.sqrt(n), 2) if sd else None}


def judge(rows, cut):
    s = stats([r for _, r in rows]); s["half1"] = stats([r for e, r in rows if e < cut])["avg"]; s["half2"] = stats([r for e, r in rows if e >= cut])["avg"]
    s["passed"] = bool(s["n"] >= 100 and s["avg"] > 0 and (s["t"] or 0) >= 2 and s["half1"] > 0 and s["half2"] > 0)
    return s


def run():
    now = dt.datetime.now(dt.timezone.utc)
    px, wins = {}, {}
    for sym, series in F.SERIES.items():
        bars = F.coinbase_hist(sym, DAYS + 1)
        px[sym] = ({t.replace(second=0, microsecond=0): c for t, c in bars}, bars, {t.replace(second=0, microsecond=0): k for k, (t, _) in enumerate(bars)})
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
            except Exception: continue
            asks = {}
            for c in cs:
                ya = F.f((c.get("yes_ask") or {}).get("close_dollars")); yb = F.f((c.get("yes_bid") or {}).get("close_dollars"))
                if ya and yb is not None: asks[int(c["end_period_ts"])] = {"yes": ya, "no": 1 - yb}
            wins[(sym, start)] = {"ticker": m["ticker"], "result": m["result"], "asks": asks, "end": end.isoformat()}
    keys = sorted({w["end"] for w in wins.values()}); cut = keys[len(keys) // 2] if keys else ""

    memo = {}

    def move(sym, start, mm):
        if (sym, start, mm) in memo: return memo[(sym, start, mm)]
        mp, bars, ix = px[sym]; a = mp.get(start - dt.timedelta(minutes=1)); b = mp.get(start + dt.timedelta(minutes=mm - 1))
        i = ix.get(start - dt.timedelta(minutes=1))
        if not a or not b or i is None or i < 121: memo[(sym, start, mm)] = None; return None
        i += 1
        cl = [c for _, c in bars[i - 121:i]]
        sig = sorted(abs(math.log(y / x)) for x, y in zip(cl[:-1], cl[1:]))[60] * 1.4826
        memo[(sym, start, mm)] = math.log(b / a) / (max(sig, 1e-6) * math.sqrt(mm)); return memo[(sym, start, mm)]
    res = {}
    for X in (1.0, 1.5, 2.0):
        for Lg in (0.5, 1.0, 1.5):
            for mm in (3, 5, 7):
                rows = []
                for (sym, start), w in wins.items():
                    if sym == "BTC-USD" or (("BTC-USD", start) not in wins): continue
                    bz, oz = move("BTC-USD", start, mm), move(sym, start, mm)
                    if bz is None or oz is None or abs(bz) < X: continue
                    d = 1 if bz > 0 else -1
                    if (bz - oz) * d < Lg: continue
                    side = "yes" if d > 0 else "no"
                    a = (w["asks"].get(int((start + dt.timedelta(minutes=mm)).timestamp())) or {}).get(side)
                    if not a or not 0.05 <= a <= 0.90: continue
                    rows.append((w["end"], (1.0 if w["result"] == side else 0.0) - a - F.fee(a)))
                res[f"lead-lag: BTC moved {X}+ typical moves by minute {mm}, coin lags {Lg}+, bet catch-up"] = judge(rows, cut)
    # order-book imbalance from the bot's own records
    l2 = []
    for p in sorted(glob.glob(os.path.join(F.HERE, "data", "fifteen_l2", "*.jsonl"))):
        for line in open(p):
            try: l2.append(json.loads(line))
            except Exception: pass
    byt = {w["ticker"]: w for w in wins.values()}
    for depth in ("cb_imb_10", "cb_imb_25", "cb_imb_50"):
        for th in (0.2, 0.4):
            rows, seen = [], set()
            for r in l2:
                w = byt.get(r.get("ticker")); v = r.get(depth)
                if not w or v is None or r["ticker"] in seen or abs(v) < th or (r.get("minutes_left") or 0) < 3: continue
                side = "yes" if v > 0 else "no"; a = r.get("yes_ask") if side == "yes" else r.get("no_ask")
                if not a or not 0.05 <= a <= 0.90: continue
                seen.add(r["ticker"]); rows.append((w["end"], (1.0 if w["result"] == side else 0.0) - a - F.fee(a)))
            res[f"order book: {depth[7:]}-level imbalance {th}+, bet that side"] = judge(rows, cut)
    out = {"generated": now.strftime("%Y-%m-%d %H:%M UTC"), "days": DAYS, "windows": len(wins), "passed": [k for k, v in res.items() if v["passed"]],
           "rules": dict(sorted(res.items(), key=lambda kv: -kv[1]["avg"]))}
    print(json.dumps({k: v for k, v in out.items() if k != "rules"}))
    for k, v in out["rules"].items(): print(k, v)
    json.dump(out, open(os.path.join(F.HERE, "fifteen_ideas.json"), "w"), indent=1)


if __name__ == "__main__":
    run()
