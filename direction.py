#!/usr/bin/env python3
"""Direction model for the 15-minute BTC/ETH/SOL windows (Mel, Dec 28 2026: predict each window's direction, learn from
every window close, keep improving). PAPER ONLY: this file has no order code and never touches the real-money bot.

What it predicts: the chance that a window closes UP (average price of its last minute at or above the average price of
the minute before it opened, which is how Kalshi settles these to within ~2.5% of windows). It predicts at the open and
again 3, 5, 7, 10 and 13 minutes in (MINUTES).

What it looks at (features()): distance from the starting price against normal movement, returns over 1 min to 1 day,
volatility, EMAs, RSI, place in the recent range, the last windows' results and streak, the other two coins, time of day,
weekend, Fear & Greed. Positioning data (funding, open interest, long/short) was tested and added nothing.

How it learns:
  learn()  every ~6 h: downloads minute prices since 2024 (Alpaca's public crypto data), uses Kalshi's published result as
           the answer wherever it is known, trains several candidate models without the last HOLD_DAYS days, scores each on
           those unseen days, then retrains the best one on everything. So each new close is used, and a candidate only
           takes over when it predicts unseen windows better.
  stack    a second small model that combines that prediction with Kalshi's own price. It places $10 paper bets when it
           sees more than EDGE cents after the fee and 1c slippage. This is the test of whether the skill can make money.
  loop()   predicts live, settles against Kalshi's results, keeps the score in summary.json.

  python direction.py learn | loop [minutes] | study
State lives in STATE (branch direction15 in GitHub Actions): models.json, log/YYYY-MM.jsonl, results.json, summary.json."""
import gzip, json, math, os, sys, time, datetime as dt, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import fifteen as F

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.environ.get("DIRECTION_STATE", os.path.join(HERE, "data", "direction"))
KALSHI_CACHE = os.path.join(HERE, "data", "rr3_windows.json.gz")  # built by research15.yml, kept on branch data15
COINS = ("BTC", "ETH", "SOL")
MINUTES = (0, 3, 5, 7, 10, 13)
TRAIN_FROM = dt.datetime(2024, 1, 1, tzinfo=dt.timezone.utc)
HOLD_DAYS, EDGE, PAPER_STAKE, SLIP, WARMUP = 21, 0.02, 10.0, 0.01, 1500
UTC = dt.timezone.utc


# ---------- prices ----------
def _json(url, tries=6):
    for k in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "paper-trading-bot"}), timeout=45) as r:
                return json.load(r)
        except Exception:
            if k == tries - 1: raise
            time.sleep(1.5 * (k + 1))


def alpaca_bars(coin, start, end):
    """[(minute, open, high, low, close)] from Alpaca's public crypto data."""
    q = {"symbols": f"{coin}/USD", "timeframe": "1Min", "start": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "end": end.strftime("%Y-%m-%dT%H:%M:%SZ"), "limit": 10000}
    rows = []
    while True:
        r = _json("https://data.alpaca.markets/v1beta3/crypto/us/bars?" + urllib.parse.urlencode(q))
        rows += [(int(dt.datetime.fromisoformat(b["t"].replace("Z", "+00:00")).timestamp()) // 60, b["o"], b["h"], b["l"], b["c"]) for b in (r.get("bars") or {}).get(f"{coin}/USD", [])]
        if not r.get("next_page_token"): return rows
        q["page_token"] = r["next_page_token"]


def ffill(x, limit=10):
    idx = np.where(~np.isnan(x), np.arange(len(x)), 0); np.maximum.accumulate(idx, out=idx)
    y = x[idx]; y[np.arange(len(x)) - idx > limit] = np.nan
    return y


def grid(rows, t0, n):
    """Rows onto an unbroken minute grid: (log close, log average price of the minute)."""
    a = np.array(rows, float); k = a[:, 0].astype(int) - t0; ok = (k >= 0) & (k < n); a, k = a[ok], k[ok]
    cl, av = np.full(n, np.nan), np.full(n, np.nan)
    cl[k] = np.log(a[:, 4]); av[k] = np.log(a[:, 1:5].mean(1))
    return ffill(cl), ffill(av)


# ---------- features ----------
def _ema(x, n):
    from scipy.signal import lfilter
    first = x[~np.isnan(x)][0] if (~np.isnan(x)).any() else 0.0
    a = 2 / (n + 1)
    return lfilter([a], [1, -(1 - a)], np.where(np.isnan(x), first, x) - first) + first


def _coin(l, av, W, m, outcomes):
    """Features for one coin at minute m of the windows starting at grid positions W (last closed bar is W+m-1)."""
    i = W + m - 1
    r = np.nan_to_num(np.diff(l, prepend=l[0])); cs = np.cumsum(r * r); up, dn = np.cumsum(np.maximum(r, 0)), np.cumsum(np.maximum(-r, 0))
    vol = lambda k: np.sqrt((cs[i] - cs[i - k]) / k)
    v = np.maximum(vol(120), 1e-5); f = {}
    d = l[i] - av[W - 1]; z = d / (v * math.sqrt(15 - m))
    f["dist"] = np.clip(z, -6, 6)
    p = np.clip(0.5 * (1 + _erf(z / math.sqrt(2))), 0.005, 0.995); f["dist_odds"] = np.log(p / (1 - p))
    f["last_vs_avg"] = (l[i] - av[i]) / v
    for k in (1, 3, 5, 15, 30, 60, 240, 1440): f[f"ret{k}"] = (l[i] - l[i - k]) / (v * math.sqrt(k))
    for k in (15, 30): f[f"ret15_ago{k}"] = (l[i - k] - l[i - k - 15]) / (v * math.sqrt(15))
    f["vol15"] = np.log(np.maximum(vol(15), 1e-6) / v); f["vol120"] = np.log(v / np.maximum(vol(1440), 1e-6)); f["vol_level"] = np.log(v)
    for k in (20, 50, 200): f[f"ema{k}"] = (l[i] - _ema(l, k)[i]) / (v * math.sqrt(k))
    for k in (14, 60):
        u, w = up[i] - up[i - k], dn[i] - dn[i - k]; f[f"rsi{k}"] = np.where(u + w > 0, u / (u + w + 1e-12), 0.5) - 0.5
    sw = np.lib.stride_tricks.sliding_window_view(l, 240)[i - 239]
    for k in (60, 240):
        lo, hi = sw[:, -k:].min(1), sw[:, -k:].max(1); f[f"range{k}"] = (l[i] - lo) / np.maximum(hi - lo, 1e-9) - 0.5
    prev = [outcomes(W - 15 * k) for k in range(1, 7)]
    f["prev1"], f["prev2"] = prev[0], prev[1]
    s = prev[0].copy(); same = np.ones(len(W), bool)
    for q in prev[1:]: same &= q == prev[0]; s += np.where(same, prev[0], 0)
    f["streak"] = s
    return f


def _erf(x):
    from scipy.special import erf
    return erf(x)


def features(G, t0, W, m, fng):
    """{coin: feature matrix}, names. G = {coin: (log close, log average)} on a minute grid starting at minute t0."""
    mins = W + t0; h = (mins % 1440) / 1440 * 2 * np.pi; wd = ((mins // 1440) + 4) % 7
    day = {q: fng.get(dt.date.fromordinal(719163 + int(q)), 50) for q in np.unique(mins // 1440)}
    shared = {"hour_sin": np.sin(h), "hour_cos": np.cos(h), "hour_sin2": np.sin(2 * h), "hour_cos2": np.cos(2 * h),
              "weekend": ((wd == 0) | (wd == 6)).astype(float), "quarter": (mins % 60) // 15 - 1.5,
              "fear_greed": (np.array([day[q] for q in mins // 1440], float) - 50) / 25}
    per = {}
    for c in COINS:
        l, av = G[c]
        per[c] = _coin(l, av, W, m, lambda S, av=av: np.sign(np.nan_to_num(av[S + 14] - av[S - 1])))
    out, names = {}, None
    for c in COINS:
        f = {**per[c], **shared}
        others = [o for o in COINS if o != c]
        for j, o in enumerate(others):
            for k in ("dist", "ret1", "ret5", "ret15"): f[f"other{j + 1}_{k}"] = per[o][k]
        for o in COINS[:2]: f[f"is_{o}"] = np.full(len(W), float(c == o))
        names = list(f); out[c] = np.column_stack([f[k] for k in names])
    return out, names


# ---------- models ----------
def _lg(p): p = np.clip(p, 0.005, 0.995); return np.log(p / (1 - p))
def _sig(x): return 1 / (1 + np.exp(-x))
def logloss(y, p): p = np.clip(p, 0.005, 0.995); return float(-np.mean(np.where(y == 1, np.log(p), np.log(1 - p))))


def fit_logit(Z, y, w, ridge):
    """Weighted ridge logistic regression by Newton's method; returns [intercept, weights...]."""
    A = np.column_stack([np.ones(len(Z)), Z]); b = np.zeros(A.shape[1]); R = np.full(A.shape[1], ridge); R[0] = 0
    for _ in range(25):
        p = _sig(A @ b); g = A.T @ (w * (p - y)) + R * b; H = (A * (w * p * (1 - p))[:, None]).T @ A + np.diag(R + 1e-9)
        s = np.linalg.solve(H, g); b -= s
        if np.abs(s).max() < 1e-6: break
    return b


def train(kind, half_life, X, y, age_days):
    w = 0.5 ** (age_days / half_life) if half_life else np.ones(len(y))
    mu, sd = np.nanmean(X, 0), np.nanstd(X, 0) + 1e-9
    M = {"kind": kind, "half_life": half_life, "mu": mu.tolist(), "sd": sd.tolist()}
    if kind in ("linear", "blend"):
        M["b"] = fit_logit(np.clip(np.nan_to_num((X - mu) / sd), -5, 5), y, w, 100.0).tolist()
    if kind in ("trees", "blend"):
        import lightgbm as lgb
        M["trees"] = lgb.train(dict(objective="binary", learning_rate=0.04, num_leaves=15, min_data_in_leaf=1500, feature_fraction=0.5, bagging_fraction=0.5,
                                    bagging_freq=1, lambda_l2=50, verbose=-1, num_threads=os.cpu_count() or 2, seed=1), lgb.Dataset(X, y, weight=w), 120).model_to_string()
    return M


_BOOST = {}


def predict(M, X):
    ps = []
    if M.get("b"):
        b = np.array(M["b"]); ps.append(_sig(b[0] + np.clip(np.nan_to_num((X - np.array(M["mu"])) / np.array(M["sd"])), -5, 5) @ b[1:]))
    if M.get("trees"):
        import lightgbm as lgb
        k = hash(M["trees"])
        if k not in _BOOST: _BOOST[k] = lgb.Booster(model_str=M["trees"])
        ps.append(_BOOST[k].predict(X))
    return np.mean(ps, 0)


# ---------- known Kalshi results and prices ----------
def _load(name, default):
    p = os.path.join(STATE, name)
    return json.load(open(p)) if os.path.exists(p) else default


def _save(name, obj):
    p = os.path.join(STATE, name); os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".tmp", "w") as fh: json.dump(obj, fh)
    os.replace(p + ".tmp", p)


def live_log():
    d = os.path.join(STATE, "log"); out = []
    for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        for line in open(os.path.join(d, f)):
            try: out.append(json.loads(line))
            except ValueError: pass
    return out


def kalshi_history():
    """({(coin, end minute): 1/0}, {(coin, end minute, minute): (yes ask, yes bid)}): research cache plus this bot's own record."""
    res, quotes = {}, {}
    if os.path.exists(KALSHI_CACHE):
        for w in json.load(gzip.open(KALSHI_CACHE, "rt"))["wins"]:
            k = (w["sym"][:3], int(dt.datetime.fromisoformat(w["end"]).timestamp()) // 60); res[k] = float(w["res"] == "yes")
            for mm, L in w["looks"].items(): quotes[(*k, int(mm))] = (L["ya"], L["yb"])
    d = os.path.join(HERE, "data", "fifteen_l2")  # first quote of each window (~30 s after the open) from the trading bot's own record
    for f in sorted(x for x in os.listdir(d) if x.endswith(".jsonl")) if os.path.isdir(d) else []:
        for line in open(os.path.join(d, f)):
            try: r = json.loads(line); ml = r.get("minutes_left") or 0
            except ValueError: continue
            if ml >= 14 and r.get("yes_ask") and r.get("no_ask"):
                e = round((dt.datetime.fromisoformat(r["t"]).timestamp() / 60 + ml) / 15) * 15
                quotes.setdefault((r["symbol"][:3], e, 0), (r["yes_ask"], round(1 - r["no_ask"], 4)))
    for k, v in _load("results.json", {}).items():
        c, e = k.split("|"); res[(c, int(e))] = float(v)
    for r in live_log():
        if r.get("ya") is not None: quotes[(r["c"], r["end"], r["m"])] = (r["ya"], r["yb"])
    return res, quotes


# ---------- learning ----------
CANDIDATES = [(k, h) for k in ("linear", "trees", "blend") for h in (None, 365, 90)]


def history(now, start=TRAIN_FROM):
    edges = []; t = start
    while t < now: e = min(t + dt.timedelta(days=45), now); edges.append((t, e)); t = e
    t0 = int(start.timestamp()) // 60; n = int(now.timestamp()) // 60 - t0
    with ThreadPoolExecutor(6) as ex:
        parts = {c: [ex.submit(alpaca_bars, c, a, b) for a, b in edges] for c in COINS}
        return {c: grid([r for p in ps for r in p.result()], t0, n) for c, ps in parts.items()}, t0, n


def dataset(G, t0, n, m, res, fng):
    W = np.arange(WARMUP - WARMUP % 15, n - 15, 15); X, names = features(G, t0, W, m, fng)
    xs, ys, es, cs, real = [], [], [], [], []
    for c in COINS:
        av = G[c][1]; move = av[W + 14] - av[W - 1]; y = np.where(np.isnan(move), np.nan, (move >= 0).astype(float)); e = W + t0 + 15
        k = np.array([res.get((c, int(q)), np.nan) for q in e]); known = ~np.isnan(k)
        y = np.where(known, k, y)
        ok = ~np.isnan(y) & ~np.isnan(X[c][:, 0]) & ~np.isnan(X[c][:, names.index("ret1440")])  # no guess on missing prices
        xs.append(X[c][ok]); ys.append(y[ok]); es.append(e[ok]); cs += [c] * int(ok.sum()); real.append(known[ok])
    return np.vstack(xs), np.concatenate(ys), np.concatenate(es), np.array(cs), np.concatenate(real), names


def clustered(ends, x):
    """Mean and t-value, counting the three coins of one window as one observation (they move together)."""
    _, i = np.unique(ends, return_inverse=True); s = np.bincount(i, x)
    return float(np.mean(x)), float(s.sum() / math.sqrt(max((s ** 2).sum(), 1e-12)))


def bet_rows(p, y, ya, yb, ends):
    """Paper bets: (index, side, price, net per contract) where the edge clears EDGE after fee and slippage."""
    out = []
    for j in range(len(p)):
        opts = [("yes", p[j], ya[j], y[j]), ("no", 1 - p[j], 1 - yb[j], 1 - y[j])]
        side, q, a, won = max(opts, key=lambda o: o[1] - o[2] - F.fee(o[2]))
        if 0.02 <= a <= 0.98 and q - a - F.fee(a) - SLIP > EDGE: out.append((j, side, a, won - a - F.fee(a) - SLIP))
    return out


def fit_stack(p, mid, y):
    b = fit_logit(np.column_stack([_lg(mid), _lg(p)]), y, np.ones(len(y)), 5.0)
    return b.tolist()


def stack_p(b, p, mid): return _sig(b[0] + b[1] * _lg(mid) + b[2] * _lg(p))


def fear_greed_history():
    try:
        import fear_greed
        return fear_greed.history()
    except Exception: return {}


def learn(G=None, t0=None, n=None):
    now = dt.datetime.now(UTC).replace(second=0, microsecond=0); T = time.time()
    if G is None: G, t0, n = history(now)
    print(f"prices since {TRAIN_FROM:%Y-%m-%d} ready in {time.time() - T:.0f}s", flush=True)
    res, quotes = kalshi_history(); fng = fear_greed_history(); end_min = t0 + n
    old = _load("models.json", {}); models = {"trained_at": now.isoformat(), "windows": 0, "by_minute": {}}
    for m in MINUTES:
        X, y, e, c, real, names = dataset(G, t0, n, m, res, fng)
        cut = end_min - HOLD_DAYS * 1440; tr, te = e < cut - 60, e >= cut
        if (te & real).sum() > 1000: te &= real      # judge on Kalshi's own results when there are enough
        scores = {}
        fitted = {h: train("blend", h, X[tr], y[tr], (cut - e[tr]) / 1440) for _, h in CANDIDATES[:3]}
        parts = {("linear", h): {**M, "trees": None} for h, M in fitted.items()} | {("trees", h): {**M, "b": None} for h, M in fitted.items()} | {("blend", h): M for h, M in fitted.items()}
        for (k, h), M in parts.items(): scores[f"{k}/{h or 'all'}"] = logloss(y[te], predict(M, X[te]))
        prev = (old.get("by_minute", {}).get(str(m)) or {}).get("choice")
        best = min(scores, key=scores.get)
        if prev in scores and scores[prev] - scores[best] < 0.0002: best = prev  # change only for a real improvement
        kind, h = best.split("/"); h = None if h == "all" else int(h)
        pt = predict(parts[(kind, h)], X[te]); top = np.abs(pt - 0.5) >= np.quantile(np.abs(pt - 0.5), 0.9)
        final = train(kind, h, X, y, (end_min - e) / 1440)
        entry = {"choice": best, "unseen": {"windows": int(te.sum()), "accuracy": round(float(((pt > 0.5) == y[te]).mean()), 4), "accuracy_most_confident_10pct": round(float(((pt > 0.5) == y[te])[top].mean()), 4),
                                            "logloss": round(scores[best], 5), "coin_flip_logloss": 0.69315}, "scores": {k: round(v, 5) for k, v in scores.items()}, "model": final}
        # combine with Kalshi's price: fit on predictions made without seeing those windows (first Kalshi window onward)
        have = np.array([(a, int(b), m) in quotes for a, b in zip(c, e)]) & real
        if have.sum() > 1500:
            ka = int(e[have].min()); b_tr = e < ka - 60; hx = np.where(have)[0]; hx = hx[np.argsort(e[hx], kind="stable")]
            po = predict(train(kind, h, X[b_tr], y[b_tr], (ka - e[b_tr]) / 1440), X[hx]); q = np.array([quotes[(c[j], int(e[j]), m)] for j in hx]); ya, yb = q[:, 0], q[:, 1]
            mid, yy, ee = (ya + yb) / 2, y[hx], e[hx]; kc = np.unique(ee)[2 * len(np.unique(ee)) // 3]; a, b_ = ee < kc, ee >= kc
            sp = stack_p(fit_stack(po[a], mid[a], yy[a]), po, mid); bets = [(j, s, pr, net) for j, s, pr, net in bet_rows(sp, yy, ya, yb, ee) if b_[j]]
            gain = np.where(yy == 1, np.log(np.clip(sp, .005, .995) / np.clip(mid, .005, .995)), np.log((1 - np.clip(sp, .005, .995)) / (1 - np.clip(mid, .005, .995))))[b_]
            entry["against_kalshi"] = {"windows": int(b_.sum()), "our_accuracy": round(float(((po > .5) == yy)[b_].mean()), 4), "kalshi_accuracy": round(float(((mid > .5) == yy)[b_].mean()), 4),
                                       "our_logloss": round(logloss(yy[b_], po[b_]), 4), "kalshi_logloss": round(logloss(yy[b_], mid[b_]), 4), "combined_logloss": round(logloss(yy[b_], sp[b_]), 4),
                                       "combined_better_t": round(clustered(ee[b_], gain)[1], 2), "bets": len(bets),
                                       "avg_c": round(float(np.mean([x[3] for x in bets])) * 100, 2) if bets else None,
                                       "t": round(clustered(np.array([ee[x[0]] for x in bets]), np.array([x[3] for x in bets]))[1], 2) if len(bets) > 1 else None}
            entry["stack"] = fit_stack(po, mid, yy)
        models["by_minute"][str(m)] = entry; models["names"] = names; models["windows"] = int(len(y))
        print(f"minute {m}: {best} {entry['unseen']} vs Kalshi {entry.get('against_kalshi')}", flush=True)
    _save("models.json", models)
    hist = _load("learning_history.json", [])
    hist.append({"at": now.isoformat(), "windows": models["windows"], "minutes": {m: {"choice": v["choice"], **v["unseen"]} for m, v in models["by_minute"].items()}})
    _save("learning_history.json", hist[-400:])
    print(f"learned from {models['windows']} windows in {time.time() - T:.0f}s", flush=True)
    return models


# ---------- live ----------
class Prices:
    """Rolling minute prices for the 1-day features, from the same source the model is trained on. Alpaca has each minute
    within about a second of its close; Coinbase's candles came 1-2 minutes late in the first live test (Dec 28), so they
    are not used."""
    def __init__(self): self.rows = {c: {} for c in COINS}

    def update(self, last_min):
        def one(c):
            have = self.rows[c]
            for k in range(3):
                a = max(have) - 2 if have else last_min - WARMUP - 60
                for r in alpaca_bars(c, dt.datetime.fromtimestamp(a * 60, UTC), dt.datetime.fromtimestamp(last_min * 60 + 59, UTC)): have[r[0]] = r
                if have and max(have) >= last_min: break
                time.sleep(2)
            for k in [k for k in have if k < last_min - WARMUP - 120]: del have[k]
            if not have or last_min - max(have) > 1: raise RuntimeError(f"{c}: prices are not current")
        with ThreadPoolExecutor(3) as ex: list(ex.map(one, COINS))

    def grid(self, start_min, m):
        t0 = start_min - WARMUP; n = WARMUP + max(m, 1)
        return {c: grid(list(self.rows[c].values()), t0, n) for c in COINS}, t0


def live_predict(models, prices, start_min, m, fng):
    G, t0 = prices.grid(start_min, m); W = np.array([WARMUP]); X, names = features(G, t0, W, m, fng)
    if names != models["names"]: raise RuntimeError("model was trained on other inputs")
    e = models["by_minute"][str(m)]
    return {c: float(predict(e["model"], X[c])[0]) for c in COINS if np.isfinite(X[c][0, :3]).all()}, e.get("stack")


def quote(coin, end_min):
    for x in F.get(f"/markets?series_ticker={F.SERIES[coin + '-USD']}&status=open&limit=20").get("markets", []):
        if abs(dt.datetime.fromisoformat(x["close_time"].replace("Z", "+00:00")).timestamp() / 60 - end_min) < 1.5:
            ya, na = F.dollars(x, "yes_ask"), F.dollars(x, "no_ask")
            return x["ticker"], ya, None if na is None else round(1 - na, 4)
    return None, None, None


def settle(results, log):
    """Kalshi's published results for every window we predicted."""
    now = time.time() / 60; need = {}
    for r in log:
        k = f"{r['c']}|{r['end']}"
        if k not in results and r.get("tk") and r["end"] + 1 < now < r["end"] + 3 * 1440: need[k] = r["tk"]
    for k, tk in list(need.items())[-60:]:
        try: v = (F.get(f"/markets/{tk}").get("market") or {}).get("result")
        except Exception: continue
        if v in ("yes", "no"): results[k] = int(v == "yes")
        time.sleep(0.06)


def summary(results, log, models):
    rows = [(r, results[f"{r['c']}|{r['end']}"]) for r in log if f"{r['c']}|{r['end']}" in results]
    out = {"generated": dt.datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"), "paper_only": True, "model_trained_at": models.get("trained_at"), "windows_learned_from": models.get("windows"), "live": {}}
    for m in MINUTES:
        R = [(r, y) for r, y in rows if r["m"] == m]
        if not R: continue
        y = np.array([q for _, q in R], float); p = np.array([r["p"] for r, _ in R]); ok = np.array([r.get("ya") is not None for r, _ in R])
        s = {"windows": len(R), "accuracy": round(float(((p > .5) == y).mean()), 4), "logloss": round(logloss(y, p), 4)}
        if ok.any():
            mid = np.array([(r["ya"] + r["yb"]) / 2 for r, _ in R if r.get("ya") is not None])
            s["same_windows_kalshi_accuracy"] = round(float(((mid > .5) == y[ok]).mean()), 4); s["same_windows_our_accuracy"] = round(float(((p[ok] > .5) == y[ok]).mean()), 4)
            s["kalshi_logloss"] = round(logloss(y[ok], mid), 4)
        out["live"][str(m)] = s
    bets = []
    for r, y in rows:
        if r.get("bet"): b = r["bet"]; bets.append((r["end"], (1.0 if (y == 1) == (b["side"] == "yes") else 0.0) - b["price"] - F.fee(b["price"]) - SLIP, b["price"], b["contracts"]))
    if bets:
        e, x = np.array([b[0] for b in bets]), np.array([b[1] for b in bets]); mu, t = clustered(e, x); h = len(x) // 2
        out["paper_bets"] = {"n": len(x), "won": int((x > 0).sum()), "avg_c": round(mu * 100, 2), "t": round(t, 2), "pnl": round(float(sum(b[1] * b[3] for b in bets)), 2),
                             "passed": bool(len(x) >= 200 and mu > 0 and t >= 2.5 and x[:h].mean() > 0 and x[h:].mean() > 0)}
    out["backtest"] = {m: {"unseen": v["unseen"], "against_kalshi": v.get("against_kalshi"), "choice": v["choice"]} for m, v in models.get("by_minute", {}).items()}
    return out


def loop(minutes=340, on_window=None):
    models = _load("models.json", None) or learn(); stamp = models["trained_at"]
    prices, results, log = Prices(), _load("results.json", {}), live_log(); stop = time.time() + minutes * 60; done = set()
    print("live", dt.datetime.now(UTC).isoformat(timespec="seconds"), flush=True)
    while time.time() < stop:
        t = time.time(); start = int(t // 900) * 15; m = int(t // 60) - start; sec = t % 60
        if m in MINUTES and (start, m) not in done and sec >= 4 and sec < 45:
            done.add((start, m))
            try:
                prices.update(start + m - 1); ps, stack = live_predict(models, prices, start, m, fear_greed_history())
                if m == 0: time.sleep(max(0, 25 - time.time() % 60))  # Kalshi's new market has no quotes in its first seconds
                for c, p in ps.items():
                    row = {"c": c, "end": start + 15, "m": m, "p": round(p, 4), "at": int(time.time())}
                    ya = yb = None
                    while True:  # a new market can take most of its first minute to show quotes
                        try: row["tk"], ya, yb = quote(c, start + 15)
                        except Exception: pass
                        if (ya and yb is not None) or m > 0 or time.time() % 60 > 52 or int(time.time() // 60) != start: break
                        time.sleep(4)
                    if ya and yb is not None and ya > yb:
                        row["ya"], row["yb"] = ya, yb
                        if stack:
                            row["ps"] = round(float(stack_p(np.array(stack), np.array(p), np.array((ya + yb) / 2))), 4)
                            # one paper bet per coin per window
                            if not any(r.get("bet") and r["c"] == c and r["end"] == start + 15 for r in log[-60:]):
                                for _, side, price, _net in bet_rows([row["ps"]], [0], [ya], [yb], [0]): row["bet"] = {"side": side, "price": round(price, 4), "contracts": int(PAPER_STAKE / (price + F.fee(price)))}
                    log.append(row)
                    d = os.path.join(STATE, "log"); os.makedirs(d, exist_ok=True)
                    with open(os.path.join(d, dt.datetime.now(UTC).strftime("%Y-%m") + ".jsonl"), "a") as fh: fh.write(json.dumps(row) + "\n")
                print(f"{dt.datetime.now(UTC):%H:%M:%S} minute {m}: " + ", ".join(f"{c} up {p:.0%}" for c, p in ps.items()), flush=True)
            except Exception as e: print(f"minute {m} failed: {type(e).__name__} {e}", flush=True)
        elif m == 2 and (start, "score") not in done:  # results are out: score, and pick up a newly learned model
            done.add((start, "score")); settle(results, log); _save("results.json", results)
            fresh = _load("models.json", models)
            if fresh["trained_at"] != stamp: models, stamp = fresh, fresh["trained_at"]; print("using newly learned model", stamp, flush=True)
            _save("summary.json", summary(results, log, models))
            if on_window: on_window()
        time.sleep(1)
    settle(results, log); _save("results.json", results); _save("summary.json", summary(results, log, models))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "loop"
    if cmd == "learn": learn()
    elif cmd == "loop":
        save = os.environ.get("DIRECTION_SAVE")  # shell command that stores STATE after each window
        loop(float(sys.argv[2]) if len(sys.argv) > 2 else 340, (lambda: os.system(save)) if save else None)
    else: sys.exit(__doc__)
