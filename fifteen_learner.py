#!/usr/bin/env python3
"""The original 15-minute bot's learner (Mel, Dec 28: "tune it to be machine learning ... make it learn from its mistakes").
PAPER ONLY: it decides the original paper wallet's bets and nothing else.

The original model still finds the bets (first 5c+ edge of a window). The learner estimates how often bets like this one
really win. It starts from Kalshi's own price and keeps a correction for what was going on: the model's claimed edge, price,
spread, recent moves, how quiet the market is, time of day, coin and side. The bet is placed only if that chance beats the
price plus the fee plus 1c, and is sized on that chance.

It learns after every settled window, from the bets it made AND the ones it skipped, so a skipped group that starts winning
gets noticed. The method is Bayesian logistic regression updated one result at a time (the predict-then-learn idea of River,
github.com/online-ml/river; River's own models scored worse here, see fifteen_ml.py).

State: fifteen_learner.json (weights, their uncertainty, signals waiting for a result, a short track record).
  python fifteen_learner.py --seed   # rebuild the state from data/rr3_windows.json.gz (branch data15)"""
import json, math, os, sys, datetime as dt
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "fifteen_learner.json")
SLIP, PRIOR, KEEP = 0.01, 50.0, 200  # PRIOR: how firmly it starts out believing Kalshi's price
NAMES = ["model", "ask", "spread", "r1", "r3", "m15", "m60", "e20", "quiet", "sig", "minute", "yes", "hsin", "hcos", "eth", "sol", "one"]


def phi(x): return 0.5 * (1 + math.erf(x / math.sqrt(2)))
def logit(p): p = min(max(p, 0.01), 0.99); return math.log(p / (1 - p))
def clip(x, c=4.0): return max(-c, min(c, x))


def raw_p(d, sig, left):
    """The original model's chance of UP (random walk), before any learned nudge."""
    return min(max(phi(d / (sig * math.sqrt(max(left, 0.5)))), 0.01), 0.99)


def features(sym, end, left, L, s, p_model):
    """What is known when the bet is placed, oriented to the side being bought (positive = in the bet's favour).
    L: ya/yb = YES ask and bid, sig = typical 1-min move, r1/r3/m15/m60 = log moves, e20 = log(price / 20-min EMA),
    vr = last hour's typical move vs the day's."""
    g = 1 if s == "yes" else -1; sig = L["sig"]; mid = (L["ya"] + L["yb"]) / 2
    if g < 0: mid = 1 - mid
    h = 2 * math.pi * (end.hour + end.minute / 60) / 24
    return {"mkt": logit(mid), "model": clip(logit(p_model) - logit(mid)), "ask": L["ya"] if g > 0 else 1 - L["yb"],
            "spread": clip((L["ya"] - L["yb"]) * 20), "r1": clip(g * L["r1"] / sig / 2), "r3": clip(g * L["r3"] / sig / 3),
            "m15": clip(g * (L.get("m15") or 0) / sig / 5), "m60": clip(g * (L.get("m60") or 0) / sig / 10),
            "e20": clip(g * (L.get("e20") or 0) / sig / 4), "quiet": clip((L.get("vr") or 1) - 1), "sig": clip(math.log(sig / 0.0008)),
            "minute": (min(max(15 - left, 2), 11) - 6) / 4, "yes": g * 0.5, "hsin": math.sin(h), "hcos": math.cos(h),
            "eth": float(sym == "ETH-USD"), "sol": float(sym == "SOL-USD"), "one": 1.0}


class Learner:
    def __init__(self, w=None, P=None, n=0):
        self.w = np.zeros(len(NAMES)) if w is None else np.array(w, float)
        self.P = np.eye(len(NAMES)) / PRIOR if P is None else np.array(P, float)
        self.n = n

    def predict(self, x): return 1 / (1 + math.exp(-(x["mkt"] + float(np.dot(self.w, [x[k] for k in NAMES])))))

    def learn(self, x, won):
        q = self.predict(x); v = max(q * (1 - q), 1e-4); a = np.array([x[k] for k in NAMES]); Pa = self.P @ a
        self.P -= np.outer(Pa, Pa) * v / (1 + v * float(a @ Pa)); self.w = self.w + self.P @ a * (float(won) - q); self.n += 1


def live_look(closes, yes_ask, no_ask, target, vr):
    """The same measures as the test, from the live 1-minute closes (last = current price)."""
    p = closes[-1]; back = lambda k: math.log(p / closes[-1 - k]) if len(closes) > k else 0.0
    moves = sorted(abs(math.log(b / a)) for a, b in zip(closes[-121:-1], closes[-120:]))
    e = closes[0]
    for c in closes[1:]: e += 2 / 21 * (c - e)
    return {"ya": yes_ask, "yb": 1 - no_ask, "sig": max(moves[len(moves) // 2] * 1.4826, 1e-5), "d": math.log(p / target),
            "r1": back(1), "r3": back(3), "m15": back(15), "m60": back(60), "e20": math.log(p / e), "vr": vr}


class Live:
    """The learner inside the running bot. Judges the first 5c+ signal per coin and window, once, as in the test."""
    def __init__(self, path=STATE):
        self.path = path; self.s = json.load(open(path)); self.m = Learner(self.s["w"], self.s["P"], self.s["n"])

    def judged(self, ticker): return next((r for r in self.s["pending"] if r["ticker"] == ticker), None)

    def judge(self, sym, ticker, end, left, L, pick, p_model, cost):
        x = features(sym, end, left, L, pick, p_model); q = self.m.predict(x)
        r = {"ticker": ticker, "end": end.isoformat(), "pick": pick, "cost": round(cost, 4), "q": round(q, 4), "took": q > cost, "x": {k: round(v, 5) for k, v in x.items()}}
        self.s["pending"].append(r); return r

    def settle(self, get, now):
        """Learn from every judged signal whose window has settled. get = fifteen.get (Kalshi public market data)."""
        for r in list(self.s["pending"]):
            age = (now - dt.datetime.fromisoformat(r["end"])).total_seconds()
            if age < 360: continue
            try: result = (get(f"/markets/{r['ticker']}").get("market") or {}).get("result")
            except Exception: result = None
            if result not in ("yes", "no"):
                if age > 86400: self.s["pending"].remove(r)
                continue
            won = result == r["pick"]; self.m.learn(r["x"], won); self.s["pending"].remove(r)
            self.s["recent"] = (self.s["recent"] + [{"end": r["end"], "took": r["took"], "won": won, "cost": r["cost"], "q": r["q"]}])[-KEEP:]

    def summary(self):
        def g(rs): return {"signals": len(rs), "won": sum(r["won"] for r in rs), "avg_cents": round(sum(r["won"] - r["cost"] for r in rs) / len(rs) * 100, 1) if rs else None}
        return {"learned_from": self.m.n, "taken": g([r for r in self.s["recent"] if r["took"]]), "skipped": g([r for r in self.s["recent"] if not r["took"]])}

    def save(self):
        self.s.update({"w": self.m.w.tolist(), "P": self.m.P.tolist(), "n": self.m.n, "summary": self.summary()})
        tmp = self.path + ".tmp"; json.dump(self.s, open(tmp, "w")); os.replace(tmp, self.path)


def seed():
    import fifteen_ml, fifteen_rr3
    m = Learner(); rows = fifteen_ml.signals(fifteen_rr3.cached())
    for r in rows: m.learn(r["x"], r["won"])
    json.dump({"seeded": f"{len(rows)} past signals, {rows[0]['end']} to {rows[-1]['end']}", "names": NAMES, "w": m.w.tolist(), "P": m.P.tolist(),
               "n": m.n, "pending": [], "recent": []}, open(STATE, "w"))
    print("seeded from", len(rows), "signals:", {k: round(float(v), 3) for k, v in zip(NAMES, m.w)})


if __name__ == "__main__":
    if "--seed" in sys.argv: seed()
