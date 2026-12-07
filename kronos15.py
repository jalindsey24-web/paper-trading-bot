#!/usr/bin/env python3
"""Kronos (github.com/shiyu-coder/Kronos, MIT; a candle-forecasting model trained on market K-lines) as an input to the
15-minute bets (Mel, Dec 7): test Kronos alone, the bot's own model alone, the "patient" entry rules, and combinations, on
Kalshi's real 15-minute quotes with fees. Kronos samples several future 1-minute paths from the last LOOKBACK Coinbase candles;
its chance of finishing above the target = share of paths that end above it. PAPER research. Needs torch + the Kronos repo
(KRONOS_DIR) on the path: the research workflow installs both."""
import json, math, os, sys, time, datetime as dt, urllib.request
import fifteen as F

DAYS = int(os.environ.get("KRONOS_DAYS", "8"))
LOOKBACK = int(os.environ.get("KRONOS_LOOKBACK", "360"))
SAMPLES = int(os.environ.get("KRONOS_SAMPLES", "12"))
MODEL = os.environ.get("KRONOS_MODEL", "NeoQuasar/Kronos-small")
TOKENIZER = os.environ.get("KRONOS_TOKENIZER", "NeoQuasar/Kronos-Tokenizer-base")
EVAL_MIN = [3, 5, 7, 9, 11]
BUDGET_S = int(os.environ.get("KRONOS_BUDGET_S", str(4 * 3600)))
T0 = time.time()


def ohlcv_hist(sym, days):
    end = dt.datetime.now(dt.timezone.utc).replace(second=0, microsecond=0)
    out, t = {}, end
    while t > end - dt.timedelta(days=days):
        s = t - dt.timedelta(minutes=300)
        req = urllib.request.Request(f"https://api.exchange.coinbase.com/products/{sym}/candles?granularity=60&start={s.isoformat()}&end={t.isoformat()}",
                                     headers={"Accept": "application/json", "User-Agent": "paper-trading-bot"})
        rows = []
        for k in range(4):
            try:
                with urllib.request.urlopen(req, timeout=15) as r: rows = json.load(r); break
            except Exception: time.sleep(1 + k)
        for ts, lo, hi, op, cl, vol, *_ in rows: out[int(ts)] = (float(op), float(hi), float(lo), float(cl), float(vol))
        t = s; time.sleep(0.12)
    return [(dt.datetime.fromtimestamp(k, dt.timezone.utc), *out[k]) for k in sorted(out)]


def load_kronos():
    sys.path.insert(0, os.environ.get("KRONOS_DIR", "/tmp/kronos"))
    import torch
    torch.set_num_threads(os.cpu_count() or 2)
    from model import Kronos, KronosTokenizer, KronosPredictor
    tok = KronosTokenizer.from_pretrained(TOKENIZER); mod = Kronos.from_pretrained(MODEL)
    return KronosPredictor(mod, tok, device="cpu", max_context=512)


def kronos_probs(pred, jobs, pred_len):
    """jobs: list of (bars_slice, target). Returns P(close at window end > target) for each, from SAMPLES paths."""
    import pandas as pd
    dfs, xs, ys, idx = [], [], [], []
    for n, (bars, target) in enumerate(jobs):
        df = pd.DataFrame([b[1:] for b in bars], columns=["open", "high", "low", "close", "volume"])
        df["amount"] = df["volume"] * df["close"]
        xt = pd.Series(pd.to_datetime([b[0] for b in bars]).tz_localize(None))
        yt = pd.Series(pd.date_range(xt.iloc[-1] + pd.Timedelta(minutes=1), periods=pred_len, freq="1min"))
        for _ in range(SAMPLES): dfs.append(df); xs.append(xt); ys.append(yt); idx.append(n)
    outs = pred.predict_batch(dfs, xs, ys, pred_len=pred_len, T=1.0, top_p=0.9, sample_count=1, verbose=False)
    up = [0] * len(jobs)
    for n, o in zip(idx, outs): up[n] += o["close"].iloc[-1] > jobs[n][1]
    return [min(max(u / SAMPLES, 0.02), 0.98) for u in up]


def stats(xs):
    n = len(xs); mu = sum(xs) / n if n else 0
    sd = (sum((x - mu) ** 2 for x in xs) / (n - 1)) ** 0.5 if n > 1 else 0
    return {"n": n, "avg": round(mu * 100, 2), "t": round(mu / sd * math.sqrt(n), 2) if sd else None, "total_c": round(sum(xs) * 100, 1)}


def run():
    now = dt.datetime.now(dt.timezone.utc)
    pred = load_kronos()
    print("kronos loaded", round(time.time() - T0), "s", flush=True)
    windows = []  # each: {"result", "looks": {mm: {...}}}
    for sym, series in F.SERIES.items():
        bars = ohlcv_hist(sym, DAYS + 1)
        at = {b[0].replace(second=0, microsecond=0): i for i, b in enumerate(bars)}
        closes = [b[4] for b in bars]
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
            by = {x.get("end_period_ts"): x for x in cs}
            i0 = at.get(start - dt.timedelta(minutes=1))
            target = F.f(m.get("floor_strike")) or (closes[i0] if i0 is not None else None)
            if not target: continue
            win = {"sym": sym, "end": end.isoformat(), "result": m["result"], "target": target, "looks": {}}
            for mm in EVAL_MIN:
                t = start + dt.timedelta(minutes=mm); j = at.get(t - dt.timedelta(minutes=1)); c = by.get(int(t.timestamp()))
                if j is None or j < LOOKBACK or not c: continue
                ya = F.f((c.get("yes_ask") or {}).get("close_dollars")); yb = F.f((c.get("yes_bid") or {}).get("close_dollars"))
                if ya is None or yb is None: continue
                p, _ = F.model(closes[:j + 1], target, 15 - mm)
                win["looks"][mm] = {"p": p, "ask": {"yes": ya, "no": 1 - yb}, "bars": bars[j + 1 - LOOKBACK:j + 1]}
            if win["looks"]: windows.append(win)
    windows.sort(key=lambda w: w["end"], reverse=True)  # newest first: if time runs out, the latest days are done
    print("windows", len(windows), flush=True)
    done = 0
    for mm in EVAL_MIN:
        todo = [(w, w["looks"][mm]) for w in windows if mm in w["looks"]]
        for k in range(0, len(todo), 8):
            if time.time() - T0 > BUDGET_S: break
            chunk = todo[k:k + 8]
            try: ps = kronos_probs(pred, [(L["bars"], w["target"]) for w, L in chunk], 15 - mm)
            except Exception as e: print("kronos error", type(e).__name__, e, flush=True); continue
            for (w, L), pk in zip(chunk, ps): L["pk"] = pk
            done += len(chunk)
            if done % 200 < 8: print(f"minute {mm}: {done} forecasts, {round(time.time() - T0)} s", flush=True)
    # keep only looks that got a Kronos forecast, so every rule sees the same looks
    for w in windows:
        w["looks"] = {mm: L for mm, L in w["looks"].items() if "pk" in L}
        for L in w["looks"].values(): L.pop("bars", None)
    windows = [w for w in windows if w["looks"]]

    def pnl(w, side, ask): return (1.0 if w["result"] == side else 0.0) - ask - F.fee(ask)

    def best(L, p):
        opts = [(s, p if s == "yes" else 1 - p, L["ask"][s]) for s in ("yes", "no")]
        sd, pr, ak = max(opts, key=lambda o: o[1] - o[2] - F.fee(o[2]))
        return sd, pr, ak, pr - ak - F.fee(ak)

    probs = {"bot model": lambda L: L["p"], "Kronos": lambda L: L["pk"], "blend (average)": lambda L: (L["p"] + L["pk"]) / 2}
    res, brier = {}, {k: [] for k in probs}
    for w in windows:
        y = 1.0 if w["result"] == "yes" else 0.0
        for k, fn in probs.items():
            for L in w["looks"].values(): brier[k].append((fn(L) - y) ** 2)
        for pname, fn in probs.items():
            for rname, min_mm, need in (("first 5c edge", 0, 0.05), ("first 10c edge", 0, 0.10), ("patient: wait to minute 7, then 5c edge", 7, 0.05)):
                for agree in (False, True):
                    if agree and pname != "bot model": continue
                    for mm in sorted(w["looks"]):
                        if mm < min_mm: continue
                        L = w["looks"][mm]; sd, pr, ak, e = best(L, fn(L))
                        if agree and ((L["pk"] > 0.5) != (sd == "yes")): continue
                        if e >= need and 0.02 <= ak <= 0.98:
                            key = f"{pname}{' + Kronos agrees' if agree else ''}: {rname}"
                            res.setdefault(key, []).append(pnl(w, sd, ak)); break

    out = {"generated": now.strftime("%Y-%m-%d %H:%M UTC"), "days": DAYS, "model": MODEL, "lookback": LOOKBACK, "samples": SAMPLES,
           "windows": len(windows), "seconds": round(time.time() - T0),
           "accuracy_brier_lower_is_better": {k: round(sum(v) / len(v), 4) if v else None for k, v in brier.items()},
           "rules": dict(sorted(((k, stats(v)) for k, v in res.items()), key=lambda kv: -kv[1]["avg"]))}
    print(json.dumps(out, indent=1))
    json.dump(out, open(os.path.join(F.HERE, "kronos15.json"), "w"), indent=1)


if __name__ == "__main__":
    run()
