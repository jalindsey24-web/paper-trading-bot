#!/usr/bin/env python3
"""Machine learning for the original 15-minute bot (Mel, Dec 28: "tune it to be machine learning ... make it learn from its
mistakes"). PAPER research, real Kalshi prices (data/rr3_windows.json.gz).

The original model finds a bet as before (first 5c+ edge). A learner then estimates how often bets like this one really win,
starting from Kalshi's own price, and decides whether to take it. It learns from every settled signal, INCLUDING the ones it
skipped (so it can notice when a skipped group starts winning again).

Walk-forward only: a bet in window W is judged by a learner that has seen windows that ended at least 15 minutes before W
began. Fee plus 1c slippage on every bet. Nothing is bet during the first WARM_DAYS.
Learners: River (github.com/online-ml/river, updated after every result) logistic regression and adaptive random forest;
daily-retrained logistic regression and LightGBM. "signals" = filter the original's bets; "any look" = free to bet either
side at any minute 2-11.
Bar (as fifteen_pipeline.py): first two thirds n >= 150, net > 0, t >= T_BAR (rises with every version ever tried);
last third n >= 50, net > 0, t >= 1.65. t is clustered by window end, since the three coins move together.
Needs: pip install numpy river scikit-learn lightgbm"""
import json, math, os, sys, datetime as dt
import numpy as np
import fifteen as F
import fifteen_rr3 as M
import fifteen_learner as FL

HERE = os.path.dirname(os.path.abspath(__file__))
WARM_DAYS, MAX_MIN = 10, 11
MARGINS = (0.0, 0.03, 0.06)
EARLIER_VERSIONS = 25  # tried while building this (same learners with two more volume/VWAP inputs); counted in the bar


def p_side(L, mm, s):
    pu = FL.raw_p(L["d"], L["sig"], 15 - mm)
    return pu if s == "yes" else 1 - pu


def signals(wins):
    """The original's first 5c+ edge in each window (its model, fee and price limits), minute snapshots."""
    out = []
    for w in wins:
        end = dt.datetime.fromisoformat(w["end"])
        for mm in range(2, MAX_MIN + 1):
            L = w["looks"].get(mm)
            if not L: continue
            A = M.asks(L); s = max(("yes", "no"), key=lambda s: p_side(L, mm, s) - A[s] - F.fee(A[s])); a = A[s]
            if not 0.02 <= a <= 0.98 or p_side(L, mm, s) - a - F.fee(a) < F.EDGE_MIN: continue
            out.append(row(w, end, mm, L, s)); break
    return out


def row(w, end, mm, L, s):
    a = M.asks(L)[s]; won = w["res"] == s
    return {"end": w["end"], "ts": end.timestamp(), "sym": w["sym"], "mm": mm, "s": s, "x": FL.features(w["sym"], end, 15 - mm, L, s, p_side(L, mm, s)), "p": p_side(L, mm, s),
            "ask": a, "cost": a + M.cost(a), "won": won, "pnl": won - a - M.cost(a)}


def any_looks(wins):
    return [row(w, dt.datetime.fromisoformat(w["end"]), mm, w["looks"][mm], s) for w in wins for mm in range(2, MAX_MIN + 1)
            if mm in w["looks"] for s in ("yes", "no") if 0.02 <= M.asks(w["looks"][mm])[s] <= 0.98]


def river_logit(lr=0.01):
    from river import linear_model, optim
    m = linear_model.LogisticRegression(optimizer=optim.SGD(lr), intercept_lr=0.0)
    m._weights["mkt"] = 1.0  # start from "Kalshi's price is right" and learn away from it
    return m


def river_forest():
    from river import forest, drift
    return forest.ARFClassifier(n_models=15, seed=7, leaf_prediction="nb", drift_detector=drift.ADWIN(0.001))


def online(rows, make):
    """Probability each bet wins, learner updated one settled result at a time."""
    m = make(); p = []; j = 0
    for r in rows:
        while j < len(rows) and rows[j]["ts"] <= r["ts"] - 1800: m.learn_one(rows[j]["x"], rows[j]["won"]); j += 1
        q = m.predict_proba_one(r["x"]); p.append(q.get(True, 0.5))
    return p


def every_result(rows):
    """The learner the paper bot runs (fifteen_learner.py)."""
    m = FL.Learner(); p = []; j = 0
    for r in rows:
        while j < len(rows) and rows[j]["ts"] <= r["ts"] - 1800: m.learn(rows[j]["x"], rows[j]["won"]); j += 1
        p.append(m.predict(r["x"]))
    return p


def wallet(rows, p, start, cash=1000.0):
    """The paper wallet's own sizing (quarter Kelly, at most 2%) on the test bets, 1c slippage included. p=None: no learner."""
    by = {}; n = 0
    for i, r in enumerate(rows):
        if r["ts"] >= start: by.setdefault(r["end"], []).append((r, p[i] if p else r["p"]))
    for v in by.values():
        c0 = cash
        for r, q in v:
            if p and q <= r["cost"]: continue
            per = r["ask"] + F.fee(r["ask"]); k = math.floor(c0 * min(F.MAX_STAKE, max(q - per, 0) / (1 - r["ask"]) * F.KELLY_FRAC) / per)
            if k >= 1: n += 1; cash += k * r["pnl"]
    return {"start": 1000, "end": round(cash, 2), "bets": n}


def daily(rows, kind):
    """Retrained once a day on everything settled so far. Both start from Kalshi's price."""
    names = list(rows[0]["x"]); X = np.array([[r["x"][k] for k in names] for r in rows]); y = np.array([r["won"] for r in rows], float)
    ts = np.array([r["ts"] for r in rows]); mkt = X[:, names.index("mkt")]; keep = [i for i, k in enumerate(names) if k not in ("mkt", "one")]
    p = np.full(len(rows), 0.5); t = ts[0] + WARM_DAYS * 86400
    while t <= ts[-1]:
        tr = ts <= t - 1800; te = (ts > t) & (ts <= t + 86400)
        if te.any():
            if kind == "lgbm":
                import lightgbm as lgb
                b = lgb.train({"objective": "binary", "learning_rate": 0.03, "num_leaves": 8, "min_data_in_leaf": max(50, int(tr.sum() / 60)), "lambda_l2": 20,
                               "feature_fraction": 0.7, "bagging_fraction": 0.7, "bagging_freq": 1, "seed": 7, "verbose": -1, "num_threads": 4},
                              lgb.Dataset(X[tr], y[tr], init_score=mkt[tr]), 80)
                z = b.predict(X[te], raw_score=True) + mkt[te]
            else:  # ridge-penalised logistic correction on top of the market price, Newton steps
                Z = np.c_[X[:, keep], np.ones(len(X))]; w = np.zeros(Z.shape[1]); A = Z[tr]
                for _ in range(6):
                    q = 1 / (1 + np.exp(-(mkt[tr] + A @ w)))
                    w -= np.linalg.solve((A * (q * (1 - q))[:, None]).T @ A + 50 * np.eye(len(w)), A.T @ (q - y[tr]) + 50 * w)
                z = mkt[te] + Z[te] @ w
            p[te] = 1 / (1 + np.exp(-z))
        t += 86400
    return p.tolist()


def stats(rs):
    n = len(rs)
    if n < 2: return {"n": n}
    x = [r["pnl"] for r in rs]; mu = sum(x) / n; by = {}
    for r in rs: by[r["end"]] = by.get(r["end"], 0) + r["pnl"] - mu
    se = math.sqrt(sum(v * v for v in by.values())) / n
    return {"n": n, "win": round(sum(r["won"] for r in rs) / n, 3), "avg_c": round(mu * 100, 2),
            "per_dollar": round(sum(x) / sum(r["cost"] for r in rs), 3), "t": round(mu / se, 2) if se else None}


def choose(rows, p, margin, start):
    """First look per coin and window where the learner says the bet beats its full cost by `margin`."""
    done, out = set(), []
    for r, q in sorted(zip(rows, p), key=lambda t: (t[0]["end"], t[0]["mm"], -(t[1] - t[0]["cost"]))):
        k = (r["end"], r["sym"])
        if r["ts"] >= start and k not in done and q - r["cost"] > margin: done.add(k); out.append(r)
    return out


def quality(rows, p, start):
    """Log loss of the learner vs simply believing Kalshi's price (lower is better)."""
    f = lambda q, y: -math.log(min(max(q if y else 1 - q, 1e-6), 1))
    S = [(q, r) for q, r in zip(p, rows) if r["ts"] >= start]
    return {"learner": round(sum(f(q, r["won"]) for q, r in S) / len(S), 5), "kalshi_price": round(sum(f(1 / (1 + math.exp(-r["x"]["mkt"])), r["won"]) for _, r in S) / len(S), 5)}


def main():
    from fifteen_pipeline import zq
    wins = M.cached(); ends = sorted(w["end"] for w in wins); cut = ends[2 * len(ends) // 3]
    start = dt.datetime.fromisoformat(ends[0]).timestamp() + WARM_DAYS * 86400
    sig, al = signals(wins), any_looks(wins)
    sig.sort(key=lambda r: (r["ts"], r["sym"])); al.sort(key=lambda r: (r["ts"], r["sym"], r["mm"]))
    print(len(wins), "windows;", len(sig), "original signals;", len(al), "looks x sides", flush=True)
    runs = {"signals: every-result learner (on paper)": (sig, lambda: every_result(sig)), "signals: River logistic": (sig, lambda: online(sig, river_logit)), "signals: River adaptive forest": (sig, lambda: online(sig, river_forest)),
            "signals: daily logistic": (sig, lambda: daily(sig, "logit")), "signals: daily LightGBM": (sig, lambda: daily(sig, "lgbm")),
            "any look: River logistic": (al, lambda: online(al, lambda: river_logit(0.001))), "any look: daily logistic": (al, lambda: daily(al, "logit")),
            "any look: daily LightGBM": (al, lambda: daily(al, "lgbm"))}
    N = len(json.load(open(os.path.join(HERE, "ideas15", "registry.json")))["versions"]) + len(runs) * len(MARGINS) + EARLIER_VERSIONS
    bar = round(max(2.5, zq(1 - 0.05 / N)), 2)
    both = lambda rs: {"first": stats([r for r in rs if r["end"] < cut]), "last_third": stats([r for r in rs if r["end"] >= cut])}
    base = [r for r in sig if r["ts"] >= start]
    out = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "windows": len(wins), "from": ends[0], "to": ends[-1], "last_third_from": cut,
           "t_bar": bar, "original": both(base), "wallet": {"original": wallet(sig, None, start), "with learner": wallet(sig, every_result(sig), start)}, "versions": {}}
    print("bar", bar, "| original, no learning", out["original"], out["wallet"], flush=True)
    for name, (rows, f) in runs.items():
        p = f(); q = quality(rows, p, start); print(name, q, flush=True)
        for m in MARGINS:
            b = both(choose(rows, p, m, start)); d, h = b["first"], b["last_third"]
            ok = d["n"] >= 150 and d["avg_c"] > 0 and (d["t"] or 0) >= bar and h["n"] >= 50 and h["avg_c"] > 0 and (h["t"] or 0) >= 1.65
            out["versions"][f"{name}, {m * 100:.0f}c+ over cost"] = {**b, "log_loss": q, "passed": bool(ok)}
            print(f"   {m * 100:.0f}c+", b, "PASS" if ok else "", flush=True)
    json.dump(out, open(os.path.join(HERE, "fifteen_ml.json"), "w"), indent=1)


if __name__ == "__main__": main()
