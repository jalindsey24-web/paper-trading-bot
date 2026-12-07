#!/usr/bin/env python3
"""15-minute markets (Mel, Dec 7 13:00: "test recalibrated odds model and limit orders"), on Kalshi's real 1-minute quotes.
  1. Recalibrated odds: logistic fit of the result on the bot's distance-to-strike score (2-hour and 30-minute volatility) AND
     Kalshi's own mid price, fitted on the first half of the days and tested on the second half only (no look-ahead).
  2. Limit orders: rest a buy k cents under the ask instead of paying it. Filled only if Kalshi's ask later trades at least
     1c THROUGH our price before minute 14 (conservative); maker fee 0.0175*P*(1-P) rounded up. Unfilled = no bet.
  3. Both together. Every rule enters once per window at the first minute (2-12) with a 5c edge vs the price it would pay.
Per contract, in cents, on the test half. PAPER research."""
import json, math, os, time, datetime as dt
import fifteen as F

DAYS = int(os.environ.get("STUDY_DAYS", "30"))


def maker_fee(p): return math.ceil(0.0175 * p * (1 - p) * 100) / 100


def logit(p): p = min(max(p, 1e-4), 1 - 1e-4); return math.log(p / (1 - p))


def stats(xs):
    n = len(xs); mu = sum(xs) / n if n else 0
    sd = (sum((x - mu) ** 2 for x in xs) / (n - 1)) ** 0.5 if n > 1 else 0
    return {"n": n, "avg": round(mu * 100, 2), "t": round(mu / sd * math.sqrt(n), 2) if sd else None, "total_c": round(sum(xs) * 100, 1)}


def fit_logistic(X, y, iters=50, l2=1e-3):
    import numpy as np
    X = np.array(X, float); y = np.array(y, float); X = np.hstack([X, np.ones((len(X), 1))]); w = np.zeros(X.shape[1])
    for _ in range(iters):
        p = 1 / (1 + np.exp(-X @ w)); g = X.T @ (p - y) + l2 * w
        H = X.T @ (X * (p * (1 - p))[:, None]) + l2 * np.eye(len(w)); w -= np.linalg.solve(H, g)
    return list(w)


def run():
    now = dt.datetime.now(dt.timezone.utc)
    looks = []  # every (window, minute) with a quote: features + quotes + result
    wins = []
    for sym, series in F.SERIES.items():
        try: bars = F.coinbase_hist(sym, DAYS + 1)
        except Exception as e: print(sym, e); continue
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
            except Exception: continue
            by = {x.get("end_period_ts"): x for x in cs}
            i0 = at.get(start - dt.timedelta(minutes=1))
            target = F.f(m.get("floor_strike")) or (closes[i0] if i0 is not None else None)
            if not target: continue
            w = {"end": end.isoformat(), "y": 1 if m["result"] == "yes" else 0, "mins": {}}
            for mm in range(1, 15):
                t = start + dt.timedelta(minutes=mm); c = by.get(int(t.timestamp())); j = at.get(t - dt.timedelta(minutes=1))
                if not c: continue
                q = {k: F.f((c.get(k) or {}).get(x + "_dollars")) for k in ("yes_ask", "yes_bid") for x in ("close", "low", "high")}
                ya, yb = F.f((c.get("yes_ask") or {}).get("close_dollars")), F.f((c.get("yes_bid") or {}).get("close_dollars"))
                al, bh = F.f((c.get("yes_ask") or {}).get("low_dollars")), F.f((c.get("yes_bid") or {}).get("high_dollars"))
                rec = {"ya": ya, "yb": yb, "al": al, "bh": bh}
                if j is not None and j >= 121 and ya is not None and yb is not None and mm <= 12:
                    cl = closes[:j + 1]; p = cl[-1]; tl = 15 - mm
                    r120 = sorted(abs(math.log(b / a)) for a, b in zip(cl[-121:-1], cl[-120:]))
                    r30 = [math.log(b / a) for a, b in zip(cl[-31:-1], cl[-30:])]
                    s120 = max(r120[len(r120) // 2] * 1.4826, 1e-5); s30 = max((sum(x * x for x in r30) / len(r30)) ** 0.5, 1e-5)
                    d = math.log(p / target)
                    rec.update({"p": F.model(cl, target, tl)[0], "z120": d / (s120 * math.sqrt(tl)), "z30": d / (s30 * math.sqrt(tl)),
                                "lmid": logit((ya + yb) / 2)})
                w["mins"][mm] = rec
            wins.append(w)
    wins.sort(key=lambda w: w["end"])
    cut = wins[len(wins) // 2]["end"] if wins else ""
    train = [w for w in wins if w["end"] < cut]; test = [w for w in wins if w["end"] >= cut]
    X, y = [], []
    for w in train:
        for mm, r in w["mins"].items():
            if "z120" in r: X.append([max(min(r["z120"], 8), -8), max(min(r["z30"], 8), -8), r["lmid"]]); y.append(w["y"])
    coef = fit_logistic(X, y) if X else [0, 0, 1, 0]
    Xm = [[x[2]] for x in X]; coef_mid = fit_logistic(Xm, y) if X else [1, 0]  # market alone, for reference
    def p_cal(r): z = coef[0] * max(min(r["z120"], 8), -8) + coef[1] * max(min(r["z30"], 8), -8) + coef[2] * r["lmid"] + coef[3]; return 1 / (1 + math.exp(-z))
    # calibration check on the test half: Brier score (lower is better)
    br = {"bot model": [], "recalibrated": [], "Kalshi mid": []}
    for w in test:
        for r in w["mins"].values():
            if "p" not in r: continue
            br["bot model"].append((r["p"] - w["y"]) ** 2); br["recalibrated"].append((p_cal(r) - w["y"]) ** 2)
            br["Kalshi mid"].append(((r["ya"] + r["yb"]) / 2 - w["y"]) ** 2)

    def simulate(probfn, k):
        """k = None: take the ask. k = cents under the ask: resting limit, filled only if the ask trades through it later."""
        out = []
        for w in test:
            for mm in range(2, 13):
                r = w["mins"].get(mm)
                if not r or "p" not in r: continue
                pu = probfn(r)
                best = None
                for side, prob, ask in (("yes", pu, r["ya"]), ("no", 1 - pu, 1 - r["yb"])):
                    price = ask if k is None else round(ask - k / 100, 2)
                    if not 0.02 <= price <= 0.98: continue
                    fe = F.fee(price) if k is None else maker_fee(price)
                    e = prob - price - fe
                    if best is None or e > best[3]: best = (side, price, fe, e)
                if not best or best[3] < F.EDGE_MIN: continue
                side, price, fe, _ = best
                filled = k is None
                if not filled:
                    for m2 in range(mm + 1, 15):  # resting until minute 14
                        r2 = w["mins"].get(m2)
                        if not r2: continue
                        if side == "yes" and r2.get("al") is not None and r2["al"] <= price - 0.01: filled = True; break
                        if side == "no" and r2.get("bh") is not None and 1 - r2["bh"] <= price - 0.01: filled = True; break
                if filled: out.append((1.0 if (w["y"] == 1) == (side == "yes") else 0.0) - price - fe)
                break  # one order per window
        return out
    rules = {}
    for pname, fn in (("bot model", lambda r: r["p"]), ("recalibrated model", p_cal)):
        for k in (None, 2, 3, 5):
            rules[f"{pname}, {'take the ask' if k is None else f'limit {k}c under the ask'}"] = stats(simulate(fn, k))
    out = {"generated": now.strftime("%Y-%m-%d %H:%M UTC"), "days": DAYS, "windows": len(wins), "train_windows": len(train), "test_windows": len(test),
           "split_at": cut, "coef_z120_z30_kalshimid_const": [round(c, 3) for c in coef], "coef_mid_only": [round(c, 3) for c in coef_mid],
           "brier_test_lower_is_better": {k: round(sum(v) / len(v), 4) if v else None for k, v in br.items()},
           "rules_test_half": dict(sorted(rules.items(), key=lambda kv: -kv[1]["avg"]))}
    print(json.dumps(out, indent=1))
    json.dump(out, open(os.path.join(F.HERE, "fifteen_calib.json"), "w"), indent=1)


if __name__ == "__main__":
    run()
