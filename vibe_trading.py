#!/usr/bin/env python3
"""Swing tests of ideas from github.com/HKUDS/Vibe-Trading (Mel, Dec 24 2026: "just pull ideas") on Kalshi's crypto perpetuals.
Nothing from that project is connected to the bot. Its formulas are only evaluated here, offline: VT_DIR=<unpacked repo>/agent.

  rank     its 450+ ready-made signals (Alpha101, GTJA191, Qlib158, academic), used the way they are meant to be: rank the 19 coins
           Kalshi lists, long the top third, short the bottom third (or long only); each signal both ways round
  funding  funding and open-interest rules from its crypto-derivatives notes; also ranking coins by funding
  pairs    ETH/BTC, SOL/BTC, SOL/ETH ratio z-score (enter at 2, leave at 0.5)
  charts   its signal engines: indicator vote, Ichimoku, candlesticks, harmonic, Elliott wave, volatility percentile, calendar
  stable   growth of stablecoin supply
  ml       walk-forward random forest / gradient boosting / logistic regression on its feature list

Positions are set from a bar's close and held from that close's next bar; costs 0.14% of every dollar traded (Kalshi taker 0.12% +
slippage) and real funding. Total position = 1x of the money given to the rule (a long-short pair is 0.5x + 0.5x).
Pass (same bar as the Dec 23 test, set before seeing results): t on the first two thirds >= the Bonferroni bar for all versions here;
last third, never used to choose: t >= 1.65; 30+ position changes; 10%+ a year; and alpha t >= 1.65 beyond holding the coins.
A coin joins the ranking after 180 days of history. The coin list is today's Kalshi list, so it leaves out coins that died: that
flatters long-only rankings. Data: data/vibe (vibe_data.py). Writes vibe_trading.json. RESEARCH ONLY. Not financial advice."""
import datetime as dt, glob, multiprocessing as mp, importlib.util, json, math, os, sys, time, warnings
from statistics import NormalDist
import numpy as np, pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__)); D = os.path.join(HERE, "data", "vibe"); VT = os.environ.get("VT_DIR", "")
COST = .0014; MAIN = ["BTC", "ETH", "SOL"]
warnings.filterwarnings("ignore")


# ---------------------------------------------------------------- data
def load(tf):
    """Wide frames (time x coin) of closed tf-hour bars; fund = funding paid by a long during each bar."""
    P = {k: {} for k in ("open", "high", "low", "close", "amount", "buy", "fund")}
    for f in sorted(glob.glob(D + "/h1_*.npz")):
        k = os.path.basename(f)[3:-4]; z = np.load(f); i = pd.to_datetime(z["t"].astype("int64") * 3600, unit="s"); p = z["p"].astype(float)
        x = pd.DataFrame(dict(open=p[:, 0], high=p[:, 1], low=p[:, 2], close=p[:, 3], amount=z["v"].astype(float), buy=z["v"].astype(float) * np.nan_to_num(z["b"], nan=.5)), index=i)
        x["fund"] = pd.Series(z["fr"].astype(float), index=pd.to_datetime(z["ft"].astype("int64") * 3600, unit="s")).groupby(level=0).sum().reindex(i).fillna(0)
        g = x.resample(f"{tf}h").agg(dict(open="first", high="max", low="min", close="last", amount="sum", buy="sum", fund="sum"))
        for q in P: P[q][k] = g[q]
    P = {q: pd.DataFrame(v) for q, v in P.items()}
    if tf == 24: P = {q: v.iloc[:-1] if v.index[-1].date() >= dt.datetime.now(dt.timezone.utc).date() else v for q, v in P.items()}
    P["volume"] = P["amount"] / P["close"]; P["vwap"] = (P["high"] + P["low"] + P["close"] + P["open"]) / 4
    return P


# ---------------------------------------------------------------- scoring
def tstat(x): return float(x.mean() / x.std() * math.sqrt(len(x))) if len(x) > 20 and x.std() > 0 else 0.


class Book:
    def __init__(s, P, tf):
        s.P, s.tf = P, tf; c = P["close"]
        s.ret = c.ffill().pct_change(fill_method=None).fillna(0); s.fund = P["fund"]   # a few days are missing in 2022: that move lands on the next bar
        s.net = (s.ret - s.fund.fillna(0)).to_numpy()
        d = s.ret.index.normalize(); s.days = d.unique(); s.d = d; s.cut = s.days[len(s.days) * 2 // 3]
        s.bench = s.daily(s.ret[MAIN].mean(axis=1))

    def daily(s, x): return x if s.tf == 24 else x.groupby(s.d).sum()

    def pnl(s, W):
        """W: target weights read at each bar's close, earned on the next bar."""
        w = W.reindex(columns=s.ret.columns).to_numpy(float); w = np.nan_to_num(w); H = np.vstack([np.zeros(w.shape[1]), w[:-1]])
        turn = np.r_[0., np.abs(w - H).sum(1)[:-1]]; x = s.daily(pd.Series((H * s.net).sum(1) - COST * turn, s.ret.index)); return x, int((turn > .02).sum()), float(np.abs(H).sum(1).mean())

    def score(s, W):
        x, n, gross = s.pnl(W); on = np.flatnonzero(x.to_numpy()); x = x.iloc[on[0]:] if len(on) else x
        a, b = x[x.index < s.cut], x[x.index >= s.cut]; bench = s.bench.reindex(x.index)
        eq = (1 + x.clip(lower=-1)).cumprod(); beta = float(np.cov(x, bench)[0, 1] / bench.var()) if len(x) > 20 else 0.
        return dict(n=n, t_first=round(tstat(a), 2), t_last=round(tstat(b), 2), last_pct_yr=round(float(b.mean() * 36525), 1), alpha_t=round(tstat(x - beta * bench), 2), beta=round(beta, 2),
                    cagr=round(float((eq.iloc[-1] ** (365.25 / len(x)) - 1) * 100), 1) if len(x) and eq.iloc[-1] > 0 else -100., dd=round(float((eq / eq.cummax() - 1).min() * 100), 1),
                    sharpe=round(tstat(x) / math.sqrt(max(len(x), 1)) * math.sqrt(365.25), 2), days=len(x), in_market=round(gross, 2))


RES = []; KEEP = {}
def add(book, fam, name, W):
    r = dict(family=fam, name=name, tf=book.tf, **book.score(W)); RES.append(r); KEEP[(fam, name, book.tf)] = W; return r


# ---------------------------------------------------------------- helpers
def old_enough(P, bars): return P["close"].notna().cumsum() >= bars


def hold(sig, every):
    """Keep weights between rebalance bars."""
    m = np.arange(len(sig)) % every == 0; return sig.where(pd.Series(m, sig.index), axis=0).ffill() if every > 1 else sig


def rank_book(F, ok, every, side):
    """Long the top third, short the bottom third (side 'ls'), or long the top third only."""
    F = F.where(ok).replace([np.inf, -np.inf], np.nan); n = F.notna().sum(axis=1); r = F.rank(axis=1, method="first"); k = (n // 3).clip(lower=1)
    top = r.gt(n - k, axis=0) & F.notna(); bot = r.le(k, axis=0) & F.notna(); good = n >= 6
    W = top.astype(float).div(k, axis=0) if side == "long" else (top.astype(float) - bot.astype(float)).div(2 * k, axis=0)
    return hold(W.where(good, 0.), every)


def each(sig, coins=MAIN):
    """Per-coin positions in {-1..1} -> equal-weight book over the coins."""
    return sig.reindex(columns=coins).fillna(0.) / len(coins)


def event(en_l, en_s, bars):
    """Hold `bars` bars after an event; a new event replaces the old one."""
    e = en_l.astype(float) - en_s.astype(float); return e.where(e != 0).ffill(limit=bars - 1).fillna(0.)


# ---------------------------------------------------------------- families
def alphas(P):
    if VT not in sys.path: sys.path.append(VT)
    panel = {k: P[k].astype(float) for k in ("open", "high", "low", "close", "volume", "vwap", "amount")}; out = {}; bad = {}
    for f in sorted(glob.glob(f"{VT}/src/factors/zoo/*/*.py")):
        n = os.path.basename(f)[:-3]; zoo = os.path.basename(os.path.dirname(f))
        if n.startswith("_") or zoo == "fundamental": continue
        try:
            sp = importlib.util.spec_from_file_location("z_" + n, f); m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m)
            x = m.compute({k: v.copy() for k, v in panel.items()})
            if x.shape == panel["close"].shape and float(x.replace([np.inf, -np.inf], np.nan).std(axis=1).fillna(0).gt(0).mean()) > .3: out[(zoo + "_" + n) if not n.startswith(zoo) else n] = x.reindex(columns=panel["close"].columns)
            else: bad[n] = "no spread between coins"
        except Exception as e: bad[n] = type(e).__name__ + ": " + str(e)[:60]
    return out, bad


def _call(n): return _ONE(n)


def fam_rank(b, A):
    ok = old_enough(b.P, 180)
    def one(n):
        return [dict(family="rank", name=f"{n} {'high' if sg > 0 else 'low'} | {sd} | every {ev}d", tf=b.tf, **b.score(rank_book(A[n] * sg, ok, ev, sd))) for sg in (1, -1) for sd in ("ls", "long") for ev in (1, 7)]
    global _ONE; _ONE = one
    with mp.get_context("fork").Pool(4) as p: [RES.extend(r) for r in p.imap(_call, list(A), chunksize=8)]
    # what a disciplined user of the library would do: choose on the first two thirds only, then blend
    fw = b.ret.shift(-1).where(ok); pre = b.ret.index < b.cut; ic = {}
    for n, F in A.items():
        r = F.where(ok).rank(axis=1).corrwith(fw.rank(axis=1), axis=1)[pre].dropna(); ic[n] = (tstat(r), F)
    for k in (10, 30, 100):
        best = sorted(ic.items(), key=lambda x: -abs(x[1][0]))[:k]; Z = sum(np.sign(t) * F.where(ok).rank(axis=1, pct=True).fillna(.5) for _, (t, F) in best)
        for sd in ("ls", "long"):
            for ev in (1, 7): add(b, "rank blend", f"best {k} signals of the first two thirds, blended | {sd} | every {ev}d", rank_book(Z, ok, ev, sd))


def fam_funding(b, P8):
    f = b.P["fund"]; c = b.P["close"]; per = 24 // b.tf if b.tf < 24 else 1; ok = old_enough(b.P, 180 * per)
    x8 = P8["fund"]; last3 = lambda op, v: (op(x8, v).rolling(3).sum() == 3)
    gt, lt = (lambda a, v: a > v), (lambda a, v: a < v)
    toB = lambda s: s.astype(float).resample(f"{b.tf}h").last().reindex(c.index).fillna(0) > 0
    for hi, lo in ((.0005, -.0003), (.0003, -.0002)):
        H, L = toB(last3(gt, hi)), toB(last3(lt, lo))
        for h in (3, 7): add(b, "funding", f"crowding: 3 payments above {hi:.2%} short, below {lo:.2%} long | hold {h}d", each(event(L, H, h * per)))
        add(b, "funding", f"crowding long side only: 3 payments below {lo:.2%} | hold 7d", each(event(L, H & False, 7 * per)))
    a7 = f.rolling(7 * per).sum() / 21; z = (a7 - a7.rolling(180 * per, min_periods=90 * per).mean()) / a7.rolling(180 * per, min_periods=90 * per).std()
    for q in (1.5, 2.0): add(b, "funding", f"7-day funding {q}+ deviations from its half-year norm, fade", each((z < -q).astype(float) - (z > q).astype(float)))
    reg = (a7 > .0001) & (a7 <= .0003); add(b, "funding", "bullish-carry regime long, bearish-carry short", each(reg.astype(float) - ((a7 < -.00005) & (a7 >= -.0002)).astype(float)))
    n = 20 * per; newhi, newlo = c >= c.rolling(n).max(), c <= c.rolling(n).min(); d = a7 - a7.shift(5 * per)
    for h in (3, 7): add(b, "funding", f"divergence: new 20-day high with falling funding short, new low with rising funding long | hold {h}d", each(event(newlo & (d > 0), newhi & (d < 0), h * per)))
    for look in (1, 7, 30):
        for ev in (1, 7):
            for sd in ("ls", "long"): add(b, "funding rank", f"long lowest {look}-day funding, short highest | {sd} | every {ev}d", rank_book(-f.rolling(look * per).sum(), ok, ev * per, sd))


def fam_oi(b):
    c = b.P["close"][MAIN]; f = b.P["fund"][MAIN]; per = 24 // b.tf; O = {}
    for k in MAIN:
        z = np.load(f"{D}/oi_{k}.npz"); x = pd.DataFrame({q: z[q].astype(float) for q in ("oi", "top_acct", "top_pos", "acct", "taker")}, index=pd.to_datetime(z["t"].astype("int64") * 60, unit="s"))
        x = x.where(x > 0); r = x.resample(f"{b.tf}h", closed="right").last(); r["taker"] = np.log(x["taker"]).resample(f"{b.tf}h", closed="right").mean(); O[k] = r.reindex(c.index)
    g = lambda q: pd.DataFrame({k: O[k][q] for k in MAIN}); oi = g("oi"); f3 = f.rolling(per).sum() / 3; dO = oi / oi.shift(per) - 1; dP = c / c.shift(per) - 1; N = pd.DataFrame(False, c.index, MAIN)
    for h in (1, 3, 7):
        B = h * per
        add(b, "open interest", f"OI +5% in a day with funding above 0.03% short, below -0.01% long | hold {h}d", each(event((dO > .05) & (f3 < -.0001), (dO > .05) & (f3 > .0003), B)))
        add(b, "open interest", f"liquidation flush: OI -5% and price down 3%+ long, price up 3%+ short | hold {h}d", each(event((dO < -.05) & (dP < -.03), (dO < -.05) & (dP > .03), B)))
        add(b, "open interest", f"long flush only: OI -5% and price down 3%+ long | hold {h}d", each(event((dO < -.05) & (dP < -.03), N, B)))
        add(b, "open interest", f"new money: OI +5% follow the day's move | hold {h}d", each(event((dO > .05) & (dP > .01), (dO > .05) & (dP < -.01), B)))
        add(b, "open interest", f"unbacked move: OI falling 3%+, fade the day's 2%+ move | hold {h}d", each(event((dO < -.03) & (dP < -.02), (dO < -.03) & (dP > .02), B)))
    zs = lambda x: (x - x.rolling(90 * per, min_periods=45 * per).mean()) / x.rolling(90 * per, min_periods=45 * per).std()
    for q, lab in (("acct", "all accounts long/short"), ("top_pos", "top traders' positions"), ("top_acct", "top traders' accounts"), ("taker", "taker buy/sell")):
        z = zs(np.log(g(q)) if q != "taker" else g(q).rolling(per).mean())
        for v in (1., 2.):
            for sg, w in ((-1, "fade"), (1, "follow")): add(b, "positioning", f"{lab} {v}+ deviations from 90-day norm, {w}", each(sg * ((z > v).astype(float) - (z < -v).astype(float))))


def fam_flow(b):
    """Order-flow imbalance (share of volume from buyers who crossed the spread), as in its microstructure notes."""
    per = 24 // b.tf; ok = old_enough(b.P, 180 * per)
    for look in (1, 5, 20):
        n = look * per; im = b.P["buy"].rolling(n).sum() / b.P["amount"].rolling(n).sum() - .5; z = (im - im.rolling(90 * per, min_periods=45 * per).mean()) / im.rolling(90 * per, min_periods=45 * per).std()
        for sg, w in ((1, "follow"), (-1, "fade")):
            add(b, "order flow", f"{look}-day buying pressure 1+ deviations, {w}", each(sg * ((z > 1).astype(float) - (z < -1).astype(float))))
            for sd in ("ls", "long"): add(b, "order flow", f"rank coins by {look}-day buying pressure, {w} | {sd}", rank_book(sg * im, ok, max(1, look // 5) * per, sd))


def fam_pairs(b):
    c = b.P["close"]
    for x, y in (("ETH", "BTC"), ("SOL", "BTC"), ("SOL", "ETH")):
        r = c[x] / c[y]
        for lb in (20, 60, 120):
            z = ((r - r.rolling(lb).mean()) / r.rolling(lb).std()).to_numpy(); p = np.zeros(len(z)); s = 0
            for i, v in enumerate(z):
                if np.isnan(v): s = 0
                elif v < -2: s = 1
                elif v > 2: s = -1
                elif abs(v) < .5: s = 0
                p[i] = s
            for sg, w in ((1, "fade"), (-1, "follow")): add(b, "pairs", f"{x}/{y} ratio, {lb}-bar, {w}", pd.DataFrame({x: sg * p / 2, y: -sg * p / 2}, index=c.index))


def fam_charts(b):
    if VT not in sys.path: sys.path.append(VT)
    dm = {k: pd.DataFrame({q: b.P[q][k] for q in ("open", "high", "low", "close", "volume")}).dropna() for k in MAIN}
    for n in ("technical-basic", "ichimoku", "candlestick", "harmonic", "elliott-wave", "volatility", "seasonal"):
        sp = importlib.util.spec_from_file_location("e_" + n.replace("-", "_"), f"{VT}/src/skills/{n}/example_signal_engine.py"); m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m)
        S = pd.DataFrame(m.SignalEngine().generate(dm)).reindex(b.P["close"].index).fillna(0.)
        for lab, X in (("as written", S), ("hold until the opposite signal", S.where(S != 0).ffill().fillna(0.))):
            for sd, Y in (("both", X), ("long", X.clip(lower=0))): add(b, "charts", f"{n} | {lab} | {sd}", each(Y))


def fam_stable(b):
    s = json.load(open(D + "/stable.json")); x = pd.Series({pd.Timestamp(int(k) * 86400, unit="s"): v for k, v in s.items()}, dtype=float).sort_index()
    x = x.reindex(b.P["close"].index).ffill(limit=3).shift(1)   # published with a delay: use the day before
    for d, up, dn in ((30, .02, -.02), (30, .05, -.02), (30, 0, 0), (7, .01, -.005), (7, 0, 0), (90, 0, 0)):
        g = x / x.shift(d) - 1
        for sd in ("both", "long"):
            w = (g > up).astype(float) - ((g < dn).astype(float) if sd == "both" else 0.); add(b, "stablecoins", f"supply {d}-day growth above {up:.1%} long, below {dn:.1%} {'short' if sd == 'both' else 'flat'}", each(pd.DataFrame({k: w for k in MAIN})))


def fam_ml(b):
    """Pooled over all coins, retrained every 60 days on the past only; its feature list plus funding and order flow."""
    from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    P = b.P; c, h, l, o, v = (P[k] for k in ("close", "high", "low", "open", "amount")); r = c.pct_change(fill_method=None); vol = r.rolling(20).std(); up = r.clip(lower=0).ewm(alpha=1 / 14).mean(); dn = (-r.clip(upper=0)).ewm(alpha=1 / 14).mean()
    m, s = c.rolling(20).mean(), c.rolling(20).std(); btc = r["BTC"]
    F = dict(r1=r / vol, r5=c.pct_change(5, fill_method=None) / vol, r20=c.pct_change(20, fill_method=None) / vol, r60=c.pct_change(60, fill_method=None) / vol, vol=vol, volr=vol / r.rolling(90).std(), ma=c / m - 1, ma100=c / c.rolling(100).mean() - 1,
             vr=v / v.rolling(20).mean(), rsi=up / (up + dn), bb=(c - m) / (2 * s), hl=(h - l) / c / vol, co=(c - o) / o / vol, skew=r.rolling(20).skew(), fund=P["fund"].rolling(7).sum(), buy=P["buy"].rolling(5).sum() / v.rolling(5).sum(),
             b5=pd.DataFrame({k: btc.rolling(5).sum() for k in c}), b20=pd.DataFrame({k: btc.rolling(20).sum() for k in c}))
    ok = old_enough(P, 180).to_numpy(); X = np.stack([x.replace([np.inf, -np.inf], np.nan).to_numpy(float) for x in F.values()], 2); good = ok & np.isfinite(X).all(2); T = len(c)
    def one(job):
        hz, nm, what = job; fw = (c.shift(-hz) / c - 1).to_numpy(); y = fw > 0 if what == "direction" else fw > np.nanmedian(np.where(ok, fw, np.nan), axis=1)[:, None]; pr = np.full((T, c.shape[1]), np.nan)
        mk = {"random forest": lambda: RandomForestClassifier(150, max_depth=5, min_samples_leaf=50, n_jobs=1, max_samples=.5, random_state=0), "gradient boosting": lambda: HistGradientBoostingClassifier(max_iter=80, max_depth=3, learning_rate=.05, min_samples_leaf=100, random_state=0),
              "logistic": lambda: make_pipeline(StandardScaler(), LogisticRegression(C=.01, max_iter=300))}[nm]
        for t0 in range(500, T, 60):
            a = good[:t0 - hz]; q = mk().fit(X[:t0 - hz][a], y[:t0 - hz][a]); g = good[t0:t0 + 60]
            if g.any(): z = np.full(g.shape, np.nan); z[g] = q.predict_proba(X[t0:t0 + 60][g])[:, 1]; pr[t0:t0 + 60] = z
        return pd.DataFrame(pr, c.index, c.columns)
    global _ONE; _ONE = one; jobs = [(hz, nm, what) for hz in (1, 5) for nm in ("random forest", "gradient boosting", "logistic") for what in ("direction", "rank")]
    with mp.get_context("fork").Pool(4) as p: res = p.map(_call, jobs, chunksize=1)
    for (hz, nm, what), pr in zip(jobs, res):
        if what == "rank":
            for sd in ("ls", "long"): add(b, "machine learning", f"{nm}, coin ranking, {hz}-day | {sd}", rank_book(pr, pr.notna(), hz, sd))
        else:
            for th in (0., .03): add(b, "machine learning", f"{nm}, direction, {hz}-day, edge over {th:.0%}", each(hold((pr > .5 + th).astype(float) - (pr < .5 - th).astype(float), hz)))


def main():
    t0 = time.time(); say = lambda *a: print(f"{time.time() - t0:5.0f}s", *a, flush=True)
    P24, P8, P4, P1 = (load(x) for x in (24, 8, 4, 1)); d1, h4, h1 = Book(P24, 24), Book(P4, 4), Book(P1, 1); say("data", P24["close"].shape, "last third from", d1.cut.date())
    A, bad = alphas(P24); say(len(A), "ready-made signals usable,", len(bad), "not"); fam_rank(d1, A); say("rank")
    fam_funding(d1, P8); fam_oi(h4); fam_flow(d1); fam_flow(h4); say("funding, open interest, flow")
    for b in (d1, h4, h1): fam_pairs(b)
    for b in (d1, h4): fam_charts(b)
    if os.path.exists(D + "/stable.json"): fam_stable(d1)
    say("pairs, charts, stablecoins"); fam_ml(d1); say("machine learning")
    return finish(P24, d1, bad, say)


def finish(P24, d1, bad, say):
    N = len(RES); bar = max(2.5, NormalDist().inv_cdf(1 - .05 / N))
    for r in RES: r["pass"] = bool(r["n"] >= 30 and r["t_first"] >= bar and r["t_last"] >= 1.65 and r["cagr"] >= 10 and r["alpha_t"] >= 1.65)
    fams = {}
    for r in RES: f = fams.setdefault(r["family"], dict(versions=0, made_money=0, passed=0, made_money_both=0)); f["versions"] += 1; f["made_money"] += r["cagr"] > 0; f["passed"] += r["pass"]; f["made_money_both"] += r["t_first"] > 0 and r["t_last"] > 0
    out = dict(generated=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), source="github.com/HKUDS/Vibe-Trading (ideas only)", coins=list(P24["close"].columns), period=[str(d1.days[0].date()), str(d1.days[-1].date())], holdout_from=str(d1.cut.date()),
               versions=N, t_bar=round(bar, 2), hold=d1.score(each(P24["close"][MAIN].notna().astype(float))), families=fams, unusable=bad, passed=[r for r in RES if r["pass"]], tests=RES)
    json.dump(out, open(os.path.join(HERE, "vibe_trading.json"), "w"), separators=(",", ":"), default=float)
    say(N, "versions, bar", round(bar, 2), "passed", len(out["passed"])); print("holding", out["hold"]); print(pd.DataFrame(fams).T.to_string())
    for f in fams:
        print("--", f)
        for r in sorted((r for r in RES if r["family"] == f), key=lambda r: -min(r["t_first"], r["t_last"] * 1.5))[:4]: print("  ", r)


if __name__ == "__main__": main()
