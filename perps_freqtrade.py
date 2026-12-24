#!/usr/bin/env python3
"""Backtest of the freqtrade-strategies rules, and of our own similar earlier families, on BTC, ETH and SOL perpetuals
(Mel, Dec 23 2026: "Test them and don't ignore the similar ones either test those also"). Rules are in ft_strats.py.

Data: real perpetual-futures prices and funding, Binance USDT-margined 1-minute bars from 2020 (data.binance.vision, free public
archive; SOL from Sep 2020). SRC=alpaca uses Alpaca's public 1-minute spot bars instead (second price source; assumed funding).
Fills: a signal is read at a bar's close and filled at the next bar's open. Stops fill at the stop, or at the open if price gaps
through; a bar that touches both the stop and the target counts as the stop. Trailing stops only use earlier bars.
Costs (Kalshi's published perps fees, lowest tier, clearing through a broker member: taker 0.12%, maker 0.02%): market orders pay
0.12% + 0.02% slippage; profit targets rest in the book and pay 0.02%, filled only if price trades through. Funding is the real rate.
"low" = the same run at the self-clearing rate (0.04% taker), for information only.

Versions of each freqtrade rule: its own timeframe and also 1h / 4h / 1d when slower; long only and long+short (mirrored);
exits as the author wrote them, and "runner" (no profit target, 3 ATR trailing stop, the rule's own exit). Rules on 15 minutes or
faster also get a "maker" entry: a resting order at the signal's close, good for one bar.
Pass (set before seeing results): on the three coins held in equal parts, or on one coin alone:
  first two thirds of the period: daily t-stat >= the Bonferroni bar for every version tested here (at least 2.5);
  last third (never used to choose): t >= 1.65 and profitable; 30+ trades; 10%+ a year at 1x over the whole period (Mel's rule);
  and it must add return beyond simply holding the coins (alpha t >= 1.65 over the whole period).
Writes perps_freqtrade.json. PAPER RESEARCH ONLY. Not financial advice."""
import datetime as dt, io, json, math, os, sys, time, urllib.request, zipfile
import numpy as np, pandas as pd
from numba import njit
import ft_strats as S

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.environ.get("SRC", "binance")
OUT = os.path.join(HERE, "perps_freqtrade.json" if SRC == "binance" else f"perps_freqtrade_{SRC}.json")
CACHE = os.environ.get("PERPS_CACHE", "/tmp/perps1m")
COINS = ["BTC", "ETH", "SOL"]
TAKER, MAKER, SLIP = .0012, .0002, .0002
MAX_LEV = {"BTC": 5.7, "ETH": 4.3, "SOL": 2.5}


# ---------------------------------------------------------------- data
def _get(url, tries=4):
    for k in range(tries):
        try: return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "research"}), timeout=60).read()
        except urllib.error.HTTPError as e:
            if e.code == 404: return None
        except Exception: pass
        time.sleep(2 * (k + 1))
    raise RuntimeError("download failed: " + url)


def _csv(raw, cols):
    if raw is None: return None
    z = zipfile.ZipFile(io.BytesIO(raw)); d = pd.read_csv(z.open(z.namelist()[0]), header=None, low_memory=False)
    d = d[pd.to_numeric(d[0], errors="coerce").notna()]
    return d.iloc[:, cols].astype(float).to_numpy()


def binance(coin):
    from concurrent.futures import ThreadPoolExecutor
    s, base = coin + "USDT", "https://data.binance.vision/data/futures/um"
    now = dt.datetime.now(dt.timezone.utc); months = pd.period_range("2020-01", now.strftime("%Y-%m"), freq="M").strftime("%Y-%m").tolist()
    k = [f"{base}/monthly/klines/{s}/1m/{s}-1m-{m}.zip" for m in months[:-1]] + [f"{base}/daily/klines/{s}/1m/{s}-1m-{now:%Y-%m}-{d:02d}.zip" for d in range(1, now.day)]
    f = [f"{base}/monthly/fundingRate/{s}/{s}-fundingRate-{m}.zip" for m in months[:-1]]
    with ThreadPoolExecutor(12) as ex:
        K = [x for x in ex.map(lambda u: _csv(_get(u), [0, 1, 2, 3, 4, 5]), k) if x is not None]
        Fu = [x for x in ex.map(lambda u: _csv(_get(u), [0, 2]), f) if x is not None]
    a = np.vstack(K); fu = np.vstack(Fu); fu[:, 0] = np.round(fu[:, 0] / 60000)
    return np.c_[a[:, 0] // 60000, a[:, 1:]], fu


def alpaca(coin):
    d = pd.concat([pd.read_pickle(f"/tmp/w/{coin}_{y}.pkl") for y in range(2021, 2027)])
    t = d.t.dt.tz_localize(None).to_numpy().astype("datetime64[m]").astype(float)
    x = d[["open", "high", "low", "close", "volume"]].to_numpy(copy=True); m = pd.Series(x[:, 3]).rolling(31, center=True, min_periods=1).median().to_numpy()[:, None]
    x[:, :4] = np.clip(x[:, :4], m * .97, m * 1.03)  # drop bad prints
    ft = np.arange(t[0] // 480 + 1, t[-1] // 480) * 480
    return np.c_[t, x], np.c_[ft, np.full(len(ft), np.nan)]  # nan = assumed


def load(coin):
    """1-minute Bars on a gapless grid (missing minutes repeat the last close with no volume) and per-minute funding."""
    os.makedirs(CACHE, exist_ok=True); p = f"{CACHE}/{SRC}_{coin}.npz"
    if not os.path.exists(p): a, fu = (binance if SRC == "binance" else alpaca)(coin); np.savez(p, a=a, fu=fu)
    z = np.load(p); a, fu = z["a"], z["fu"]
    a = a[np.unique(a[:, 0], return_index=True)[1]]; t0 = int(a[0, 0] // 1440 + 1) * 1440; t1 = int(a[-1, 0] // 1440) * 1440
    a = a[(a[:, 0] >= t0) & (a[:, 0] < t1)]; n = t1 - t0; t = np.arange(t0, t1); i = (a[:, 0] - t0).astype(int)
    c = np.full(n, np.nan); c[i] = a[:, 4]; c = pd.Series(c).ffill().bfill().to_numpy(); prev = np.r_[c[0], c[:-1]]
    o, h, l, v = prev.copy(), prev.copy(), prev.copy(), np.zeros(n); o[i], h[i], l[i], v[i] = a[:, 1], a[:, 2], a[:, 3], a[:, 5]
    fl, fs = np.zeros(n), np.zeros(n); j = fu[:, 0].astype(int) - t0; ok = (j >= 0) & (j < n); r = fu[ok, 1]
    fl[j[ok]] = np.where(np.isnan(r), .0001, r); fs[j[ok]] = np.where(np.isnan(r), 0, r)  # no real rate: longs pay 0.01%, shorts get nothing
    return S.Bars(t, o, np.maximum(h, np.maximum(o, c)), np.minimum(l, np.minimum(o, c)), c, v, 1), fl, fs


# ---------------------------------------------------------------- trade simulator
@njit(cache=True)
def sim(t, tf, o, h, l, c, fl, fs, enL, exL, enS, exS, stL, stS, tgL, tgS, tsL, tsS, xpL, xpS, flat, stop, roiT, roiV, trail, off, only, cutH, cutP,
        maxbars, be_r, atrk, atr, maker, taker, mk, slip, d0, nd):
    """One position at a time, fixed size. Returns daily profit (fraction of position size) and the trade list."""
    n = len(c); day = np.zeros(nd); hold = np.zeros(nd); T = []
    side = 0; e = st = tg = best = mark = cin = risk = 0.0; k0 = 0; out_next = False
    tk = taker + slip
    for i in range(1, n):
        D = t[i] // 1440 - d0; px = np.nan; why = 0; cost = tk
        if side != 0:
            day[D] -= side * (fl[i] if side > 0 else fs[i]) * mark / e; hold[D] += tf * side
            if out_next: px, why = o[i], 1
        if why:
            day[D] += side * (px - mark) / e - cost * px / e; T.append((k0, i, side, side * (px / e - 1) - cin - cost * px / e, side * (px / e - 1), why)); side = 0; why = 0
        out_next = False
        if side == 0 and not flat[i - 1]:
            L = enL[i - 1] and not exL[i - 1]; X = enS[i - 1] and not exS[i - 1]
            if L != X:
                s = 1 if L else -1; ok = True; p = o[i]; cin = tk
                if maker:
                    p = c[i - 1]; cin = mk; ok = l[i] < p * .9999 if s > 0 else h[i] > p * 1.0001
                S0, G0 = (stL[i - 1], tgL[i - 1]) if s > 0 else (stS[i - 1], tgS[i - 1]); x = p - c[i - 1]
                if not np.isnan(S0) and s * (c[i - 1] - S0) <= 0: ok = False
                if not np.isnan(G0) and s * (G0 - c[i - 1]) <= 0: ok = False
                if ok:
                    side = s; e = p; k0 = i; best = p; mark = p; day[D] -= cin; st = e * (1 - s * stop)
                    if not np.isnan(S0): st = max(st, S0 + x) if s > 0 else min(st, S0 + x)
                    if atrk > 0 and not np.isnan(atr[i - 1]): v = e - s * atrk * atr[i - 1]; st = max(st, v) if s > 0 else min(st, v)
                    risk = abs(e - st); tg = G0 + x if not np.isnan(G0) else np.nan
        if side == 0: continue
        lo, hi = (l[i], h[i]) if side > 0 else (h[i], l[i])
        if side * (o[i] - st) <= 0 and i > k0: px, why = o[i], 2
        elif side * (lo - st) <= 0: px, why = st, 2
        else:
            g = tg; m = (i - k0) * tf
            for q in range(len(roiT)):
                if m >= roiT[q]:
                    w = e * (1 + side * (roiV[q] + cin + mk)); g = w if np.isnan(tg) or side * (w - tg) < 0 else tg
            if not np.isnan(g):
                if side * (o[i] - g) >= 0 and i > k0: px, why = o[i], 3      # a time step lowered the target under the market
                elif side * (hi - g * (1 + side * .0001)) >= 0: px, why, cost = g, 4, mk
        if why:
            day[D] += side * (px - mark) / e - cost * px / e; T.append((k0, i, side, side * (px / e - 1) - cin - cost * px / e, side * (px / e - 1), why)); side = 0
            continue
        day[D] += side * (c[i] - mark) / e; mark = c[i]
        if side * (hi - best) > 0: best = hi
        gain = side * (best / e - 1)
        if trail > 0:
            if gain >= off: v = best * (1 - side * trail)
            elif not only: v = best * (1 - side * stop)
            else: v = st
            st = max(st, v) if side > 0 else min(st, v)
        if atrk > 0 and not np.isnan(atr[i]): v = best - side * atrk * atr[i]; st = max(st, v) if side > 0 else min(st, v)
        if be_r > 0 and side * (best - e) >= be_r * risk: v = e * (1 + side * (cin + tk)); st = max(st, v) if side > 0 else min(st, v)
        v = tsL[i] if side > 0 else tsS[i]
        if not np.isnan(v): st = max(st, v) if side > 0 else min(st, v)
        now = side * (c[i] / e - 1) - cin - tk
        if (exL[i] if side > 0 else exS[i]) or flat[i] or (side > 0 and enS[i] and not exS[i] and not enL[i]) or (side < 0 and enL[i] and not exL[i] and not enS[i]): out_next = True
        elif now > 0 and (xpL[i] if side > 0 else xpS[i]): out_next = True
        elif maxbars > 0 and i - k0 + 1 >= maxbars: out_next = True
        else:
            for q in range(len(cutH)):
                if (i - k0 + 1) * tf >= cutH[q] * 60 and now < cutP[q]: out_next = True
    return day, hold, T


class Coin:
    def __init__(s, name, all1, fl, fs):
        s.name, s.b1, s.fl, s.fs = name, all1[name], fl, fs; s.c = {}
        s.ref1 = all1

    def bars(s, tf):
        if tf not in s.c:
            b = s.b1.resample(tf) if tf > 1 else S.Bars(s.b1.t, s.b1.o, s.b1.h, s.b1.l, s.b1.c, s.b1.v, 1)
            for k in ("BTC", "ETH"):
                r = s.ref1[k]; i, j = s.b1.t[0] - r.t[0], s.b1.t[-1] - r.t[0] + 1
                # a coin that starts earlier than the reference would need padding; BTC and ETH both start first
                q = S.Bars(r.t[max(i, 0):j], *(x[max(i, 0):j] for x in (r.o, r.h, r.l, r.c, r.v)), 1); q = q.resample(tf) if tf > 1 else q
                if len(q.t) < len(b.t):
                    p = len(b.t) - len(q.t); f = lambda x: np.r_[np.full(p, x[0]), x]; q = S.Bars(b.t, f(q.o), f(q.h), f(q.l), f(q.c), f(q.v), tf)
                b.ref[k] = q
            g = np.add.reduceat; st = np.arange(0, len(s.b1.t), tf) if tf > 1 else None
            s.c[tf] = (b, b.flip(), g(s.fl, st) if tf > 1 else s.fl, g(s.fs, st) if tf > 1 else s.fs, S.atr(b))
        return s.c[tf]


def side_arrays(fn, b, real):
    """Signals for one side. real=False: fn ran on 1/price, so turn price levels back."""
    r = fn(b); n = len(b.c); nan = np.full(n, np.nan); F = lambda k: np.asarray(r[k], bool) if k in r else np.zeros(n, bool)
    P = lambda k: nan if k not in r else np.asarray(r[k], float) if real else 1 / np.asarray(r[k], float)
    return dict(en=F("en"), ex=F("ex"), xp=F("exp"), flat=F("flat"), stop=P("stop"), target=P("target"), ts=P("tstop"), maxbars=int(r.get("maxbars", 0)), be_r=float(r.get("be_r", 0)))


def none_side(n): z = np.zeros(n, bool); q = np.full(n, np.nan); return dict(en=z, ex=z, xp=z, flat=z, stop=q, target=q, ts=q, maxbars=0, be_r=0.)


def run(coin, tf, L, X, m, scale, runner, maker, fee, D0, ND):
    b, _, fl, fs, a = coin.bars(tf); roi = {} if runner else m["roi"]; tr = None if runner else m.get("trail"); cuts = () if runner else m.get("cuts") or ()
    ts = sorted(roi); nan = np.full(len(b.c), np.nan)
    return sim(b.t, tf, b.o, b.h, b.l, b.c, fl, fs, L["en"], L["ex"], X["en"], X["ex"], nan if runner else L["stop"], nan if runner else X["stop"], nan if runner else L["target"],
               nan if runner else X["target"], L["ts"], X["ts"], L["xp"], X["xp"], L["flat"] | X["flat"], m["stop"], np.array([x * scale for x in ts], float), np.array([roi[x] for x in ts], float),
               tr[0] if tr else 0., tr[1] if tr else 0., tr[2] if tr else False, np.array([x[0] * scale for x in cuts], float), np.array([x[1] for x in cuts], float),
               0 if runner else L["maxbars"], 0. if runner else L["be_r"], 3. if runner else 0., a, maker, fee, MAKER, SLIP, D0, ND)


# ---------------------------------------------------------------- scoring
def tstat(x): return float(x.mean() / x.std() * math.sqrt(len(x))) if len(x) > 20 and x.std() > 0 else 0.


def score(day, trades, bench, split, lo=None):
    """day: daily profit as a share of the money given to it; bench: daily move of simply holding the same coins."""
    n = len(day); eq = np.cumprod(1 + np.maximum(day, -1)); yrs = n / 365.25; net = np.array([x[3] for x in trades]) if trades else np.zeros(0)
    d = dict(trades=len(trades), t=round(tstat(day), 2), t_first=round(tstat(day[:split]), 2), t_last=round(tstat(day[split:]), 2), last_pct_yr=round(float(day[split:].mean() * 36525), 1),
             cagr=round(float((eq[-1] ** (1 / yrs) - 1) * 100), 1) if eq[-1] > 0 else -100., dd=round(float((eq / np.maximum.accumulate(np.r_[1, eq])[1:] - 1).min() * 100), 1),
             sharpe=round(tstat(day) / math.sqrt(n) * math.sqrt(365.25), 2))
    if len(net):
        g = np.array([x[4] for x in trades]); w = net > 0
        d.update(win=round(w.mean() * 100, 1), avg_net=round(net.mean() * 100, 3), avg_gross=round(g.mean() * 100, 3), rr=round(float(net[w].mean() / -net[~w].mean()), 2) if w.any() and (~w).any() else None)
        v = bench.var(); beta = float(np.cov(day, bench)[0, 1] / v) if v > 0 else 0.; r = day - beta * bench; d.update(beta=round(beta, 2), alpha_t=round(tstat(r), 2))
    if lo is not None: d["low_fee_cagr"] = lo
    return d


def job(a):
    kind, name, tf = a; m = S.META[name] if kind == "ft" else dict(stop=1., roi={}, own_short=None, mirror=True); fn = S.R[name] if kind == "ft" else SIM[name]
    own = m.get("tf", tf); sc = tf / own; out = []; sig = {}
    for k in COINS:
        b, r, *_ = DATA[k].bars(tf); L = side_arrays(fn, b, True); X = none_side(len(b.c))
        if m["own_short"]: X = side_arrays(S.R[m["own_short"]], b, True)
        elif m["mirror"]: X = side_arrays(fn, r, False)
        sig[k] = (L, X)
    sides = ("long", "both") if m["mirror"] or m["own_short"] else ("long",)
    exits = ("as written", "runner") if kind == "ft" else ("as written",)
    for sd in sides:
        for xk in exits:
            for mk in ((False, True) if tf <= 15 else (False,)):
                days, tr, low, holds = {}, {}, {}, {}
                for k in COINS:
                    L, X = sig[k]; X = X if sd == "both" else none_side(len(L["en"]))
                    days[k], holds[k], tr[k] = run(DATA[k], tf, L, X, m, sc, xk == "runner", mk, TAKER, D0, ND); low[k] = run(DATA[k], tf, L, X, m, sc, xk == "runner", mk, .0004, D0, ND)[0]
                v = dict(kind=kind, name=name, family=m.get("fam") or FAM[name], tf=tf, own_tf=tf == own, side=sd, exits=xk, entry="maker" if mk else "market")
                cg = lambda x: round(float((np.prod(1 + np.maximum(x, -1)) ** (365.25 / len(x)) - 1) * 100), 1)
                pool = sum(days.values()) / 3; pl = sum(low.values()) / 3
                v["all"] = score(pool, [x for k in COINS for x in tr[k]], sum(BENCH.values()) / 3, SPLIT, cg(pl))
                for k in COINS: i = START[k]; v[k] = score(days[k][i:], tr[k], BENCH[k][i:], max(SPLIT - i, 0), cg(low[k][i:]))
                if os.environ.get("KEEP_DAYS"): v["_days"] = days
                out.append(v)
    return out


def bonf(n):
    from statistics import NormalDist
    return NormalDist().inv_cdf(1 - .05 / max(n, 1))


def prepare():
    global DATA, D0, ND, SPLIT, BENCH, START, SIM, FAM
    raw = {k: load(k) for k in COINS}; b1 = {k: raw[k][0] for k in COINS}
    DATA = {k: Coin(k, b1, raw[k][1], raw[k][2]) for k in COINS}
    D0 = int(min(b.t[0] for b in b1.values()) // 1440); D1 = int(max(b.t[-1] for b in b1.values()) // 1440); ND = D1 - D0 + 1; SPLIT = ND * 2 // 3
    START = {k: int(b1[k].t[0] // 1440 - D0) for k in COINS}; BENCH = {}
    for k in COINS:
        x = np.zeros(ND); c = b1[k].resample(1440); r = c.c / np.r_[c.o[0], c.c[:-1]] - 1; x[START[k]:START[k] + len(r)] = r; BENCH[k] = x
    sm = S.similar(); SIM = {n: f for n, f, _, _ in sm}; FAM = {n: q for n, _, _, q in sm}
    return sm


def main():
    import multiprocessing as mp
    t0 = time.time(); sm = prepare(); date = lambda i: str(dt.date.fromordinal(dt.date(1970, 1, 1).toordinal() + D0 + i))
    print({k: (len(DATA[k].b1.t), date(START[k])) for k in COINS}, "to", date(ND - 1), "holdout from", date(SPLIT), f"{time.time() - t0:.0f}s", flush=True)
    only = [a for a in sys.argv[1:] if not a.startswith("-")]; jobs = []
    for n, m in S.META.items():
        for tf in sorted({m["tf"], *(x for x in (60, 240, 1440) if x > m["tf"] and x <= m.get("max_tf", 1440))}): jobs.append(("ft", n, tf))
    for n, _f, tfs, _q in sm: jobs += [("ours", n, tf) for tf in tfs]
    if only: jobs = [j for j in jobs if any(o in j[1] for o in only)]
    for tf in sorted({j[2] for j in jobs}):
        for k in COINS: DATA[k].bars(tf)   # shared with the workers
    jobs.sort(key=lambda j: j[2]); res = []
    with mp.get_context("fork").Pool(int(os.environ.get("PROCS", "4"))) as p:
        for i, r in enumerate(p.imap_unordered(job, jobs)):
            res += r
            if i % 40 == 0: print(f"{i}/{len(jobs)} {time.time() - t0:.0f}s", flush=True)
    N = len(res); z1, z2 = max(2.5, bonf(N)), max(2.5, bonf(4 * N)); passed = []
    for v in res:
        for k in ["all"] + COINS:
            s = v[k]; bar = z1 if k == "all" else z2
            s["pass"] = bool(s["trades"] >= 30 and s["t_first"] >= bar and s["t_last"] >= 1.65 and s["last_pct_yr"] > 0 and s["cagr"] >= 10 and s.get("alpha_t", 0) >= 1.65)
            if s["pass"]: passed.append(dict(market=k, **{q: v[q] for q in ("name", "family", "tf", "side", "exits", "entry")}, **s))
    hold = score(sum(BENCH.values()) / 3, [], np.zeros(ND), SPLIT)
    out = dict(generated=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), source=SRC, period=[date(0), date(ND - 1)], holdout_from=date(SPLIT), versions=N, t_bar_pooled=round(z1, 2),
               t_bar_single_coin=round(z2, 2), costs=dict(taker=TAKER, maker=MAKER, slip=SLIP), hold=hold, skipped=S.SKIPPED, passed=passed, tests=res)
    json.dump(out, open(OUT, "w"), separators=(",", ":"), default=float)
    print(f"{N} versions, bars {z1:.2f}/{z2:.2f}, {time.time() - t0:.0f}s; holding: {hold}\nPASSED {len(passed)}")
    for p in passed: print(p)
    for v in sorted(res, key=lambda v: -min(v["all"]["t_first"], v["all"]["t_last"]))[:25]: print(v["name"], v["tf"], v["side"], v["exits"], v["entry"], v["all"])


if __name__ == "__main__": main()
