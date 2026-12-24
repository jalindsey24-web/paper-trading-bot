#!/usr/bin/env python3
"""Rules of the public freqtrade-strategies repo (github.com/freqtrade/freqtrade-strategies), rewritten from reading the code
(nothing from that repo is run), plus the bot's own earlier reversal / breakout / range / scalp / 3:1 families, for the
perpetuals backtest in perps_freqtrade.py (Mel, Dec 23 2026: "Test them and don't ignore the similar ones either").

Each rule is written once, for longs, as fn(b) -> {"en", "ex"} boolean arrays read at a bar's close (optional "stop", "target"
price arrays, "maxbars", "flat"). The short side is the same rule read on the reciprocal price (1/price turns every dip into
an equal spike), so long and short are exact mirrors. Rules whose repo version already defines its own shorts use those.
"""
import numpy as np, pandas as pd, talib as ta
from numba import njit


# ---------------------------------------------------------------- bars
class Bars:
    """OHLCV on a regular grid. t = bar open in epoch minutes, tf = minutes per bar. ref = {"BTC": Bars, "ETH": Bars} aligned."""
    def __init__(s, t, o, h, l, c, v, tf, ref=None):
        s.t, s.tf, s.ref = t, tf, ref or {}
        s.o, s.h, s.l, s.c, s.v = (np.ascontiguousarray(x, dtype=float) for x in (o, h, l, c, v))

    def flip(s):
        return Bars(s.t, 1 / s.o, 1 / s.l, 1 / s.h, 1 / s.c, s.v, s.tf, {k: r.flip() for k, r in s.ref.items()})

    def cut(s, n): return Bars(s.t[:n], s.o[:n], s.h[:n], s.l[:n], s.c[:n], s.v[:n], s.tf, {k: r.cut(n) for k, r in s.ref.items()})

    def resample(s, tf):
        g = s.t // tf; st = np.flatnonzero(np.r_[True, g[1:] != g[:-1]])
        return Bars(g[st] * tf, s.o[st], np.maximum.reduceat(s.h, st), np.minimum.reduceat(s.l, st), s.c[np.r_[st[1:] - 1, len(s.t) - 1]],
                    np.add.reduceat(s.v, st), tf)

    def htf(s, tf, fn):
        """fn(slower Bars) -> array, read back on this timeframe using only slower bars that have already closed."""
        r = s.resample(tf); x = np.asarray(fn(r), float)
        k = np.searchsorted(r.t + tf, s.t + s.tf, side="right") - 1
        return np.where(k >= 0, x[np.maximum(k, 0)], np.nan)

    @property
    def tp(s): return (s.h + s.l + s.c) / 3


def sh(x, n=1):
    y = np.full(len(x), np.nan); y[n:] = x[:-n] if n else x
    return y


def shb(x, n=1):
    y = np.zeros(len(x), bool); y[n:] = x[:-n]
    return y


def above(a, b):
    b = b if isinstance(b, np.ndarray) else np.full(len(a), float(b))
    return (a > b) & (sh(a) <= sh(b))


def below(a, b): 
    b = b if isinstance(b, np.ndarray) else np.full(len(a), float(b))
    return (a < b) & (sh(a) >= sh(b))


def rmean(x, n): return pd.Series(x).rolling(n).mean().to_numpy()
def rsum(x, n): return pd.Series(x).rolling(n).sum().to_numpy()
def rmax(x, n): return pd.Series(x).rolling(n).max().to_numpy()
def rmin(x, n): return pd.Series(x).rolling(n).min().to_numpy()


def bb(x, n=20, k=2.0):
    r = pd.Series(x).rolling(n); m, d = r.mean().to_numpy(), r.std().to_numpy()
    return m - k * d, m, m + k * d


def nz(f, x, *a, **k):
    """TA-Lib on a series that may start with NaNs."""
    i = int(np.argmax(~np.isnan(x))) if np.isnan(x).any() else 0
    y = np.full(len(x), np.nan); y[i:] = f(x[i:], *a, **k)
    return y


def ema(x, n): return nz(ta.EMA, x, n)
def sma(x, n): return nz(ta.SMA, x, n)
def rsi(b, n=14): return ta.RSI(b.c, n)
def adx(b, n=14): return ta.ADX(b.h, b.l, b.c, n)
def cci(b, n=14): return ta.CCI(b.h, b.l, b.c, n)
def mfi(b, n=14): return ta.MFI(b.h, b.l, b.c, b.v, n)
def atr(b, n=14): return ta.ATR(b.h, b.l, b.c, n)
def stochf(b, n=5): return ta.STOCHF(b.h, b.l, b.c, n, 3, 0)
def macd(b): return ta.MACD(b.c)
def fisher(b): z = np.exp(0.2 * (rsi(b) - 50)); return (z - 1) / (z + 1)


def heik(b):
    hc = (b.o + b.h + b.l + b.c) / 4
    return _ho(b.o, b.c, hc), hc


@njit(cache=True)
def _ho(o, c, hc):
    y = np.empty(len(o)); y[0] = (o[0] + c[0]) / 2
    for i in range(1, len(o)): y[i] = (y[i - 1] + hc[i - 1]) / 2
    return y


def supertrend(b, m, n):
    pc = np.r_[b.c[0], b.c[:-1]]
    tr = np.maximum(b.h - b.l, np.maximum(abs(b.h - pc), abs(b.l - pc)))
    return _st(b.h, b.l, b.c, rmean(tr, n), m)


@njit(cache=True)
def _st(h, l, c, a, m):
    n = len(c); d = np.zeros(n, np.int8); up = dn = np.nan
    for i in range(1, n):
        if np.isnan(a[i]): continue
        mid = (h[i] + l[i]) / 2; bu, bl = mid + m * a[i], mid - m * a[i]
        if np.isnan(up): up, dn, d[i] = bu, bl, (1 if c[i] > mid else -1); continue
        up = bu if bu < up or c[i - 1] > up else up
        dn = bl if bl > dn or c[i - 1] < dn else dn
        d[i] = 1 if (d[i - 1] == -1 and c[i] > up) else -1 if (d[i - 1] == 1 and c[i] < dn) else d[i - 1]
    return d


def green(b, k):
    g = b.o < b.c; out = g.copy()
    for i in range(1, k): out &= shb(g, i)
    return out


def cmf(b, n):
    rg = b.h - b.l; x = np.where(rg > 0, ((b.c - b.l) - (b.h - b.c)) / np.where(rg > 0, rg, 1), 0) * b.v
    v = rsum(b.v, n); return np.where(v > 1e-12, rsum(x, n) / np.where(v > 1e-12, v, 1), np.nan)


NO = lambda b: np.zeros(len(b.c), bool)
R, META = {}, {}   # name -> long-side rule; name -> author settings


def rule(name, tf, stop, roi, fam, trail=None, own_short=None, mirror=True, **kw):
    """stop: fraction; roi: {minutes: fraction}; trail: (positive, offset, only_after_offset)."""
    def d(fn): R[name] = fn; META[name] = dict(tf=tf, stop=stop, roi=roi, fam=fam, trail=trail, own_short=own_short, mirror=mirror, **kw); return fn
    return d


R4 = {0: .05, 20: .04, 30: .03, 60: .01}
# ================================================================ reversal / dip-buying
@rule("BbandRsi", 60, .25, {0: .1}, "reversal")
def _(b): lo = bb(b.tp)[0]; r = rsi(b); return dict(en=(r < 30) & (b.c < lo), ex=r > 70)

@rule("BinHV27", 5, .5, {0: 1}, "reversal")
def _(b):
    n0 = np.nan_to_num
    r = n0(rsi(b, 5)); er = n0(ta.EMA(r, 5)); ax = n0(adx(b)); md = n0(ta.MINUS_DI(b.h, b.l, b.c, 14)); mde = n0(ta.EMA(md, 25)); pd_ = n0(ta.PLUS_DI(b.h, b.l, b.c, 14))
    lows, highs, f, s = n0(ta.EMA(b.c, 60)), n0(ta.EMA(b.c, 120)), n0(ta.SMA(b.c, 120)), n0(ta.SMA(b.c, 240))
    bu = (f > s) & ((f - s) > b.c / 300); bd = ~bu; tr = f - s
    pt = tr > sh(tr); ptc = pt & (sh(tr) > sh(tr, 2)); cu = (s > sh(s)) & (sh(s) > sh(s, 2)); de = f - sh(f); sl = de < sh(de)
    en = (s > 0) & (b.c < highs) & (b.c < lows) & (md > mde) & (r >= sh(r)) & (
        (~pt & ~cu & (ax > 25) & bd & (er <= 20)) | (~pt & cu & (ax > 30) & bd & (er <= 20)) | (~cu & (ax > 35) & bu & (er <= 20)) | (cu & (ax > 30) & bu & (er <= 25)))
    c, hs = b.c, highs > 0
    ex = ((~ptc & ~cu & ((c > lows) | (c > highs)) & hs & bd) | (~ptc & ~cu & (c > highs) & hs & ((er >= 75) | (c > s)) & bd)
          | (~ptc & (c > highs) & hs & (ax > 30) & (er >= 80) & bu) | (ptc & ~cu & sl & (er >= 75) & (s > 0)) | (ptc & (md < pd_) & (c > lows) & (s > 0)))
    return dict(en=en, ex=ex)

def _binh(b, bd, cd, tail):
    lo, m, _u = bb(b.c, 40); w = abs(m - lo)
    return (sh(lo) > 0) & (w > b.c * bd) & (abs(b.c - sh(b.c)) > b.c * cd) & (abs(b.c - b.l) < w * tail) & (b.c < sh(lo)) & (b.c <= sh(b.c))

@rule("BinHV45", 1, .05, {0: .0125}, "scalp")
def _(b): return dict(en=_binh(b, .007, .017, .025), ex=NO(b))

@rule("CCIStrategy", 1, .02, {0: .1}, "scalp")
def _(b):
    f = lambda n: b.htf(b.tf * 5, lambda r: sma(r.c, n)); s, m, q, lg = f(100), f(50), f(25), f(200)
    c1, c2, cm = cci(b, 170), cci(b, 34), cmf(b, 20)
    return dict(en=(c1 < -100) & (c2 < -100) & (cm < -.1) & (mfi(b) < 25) & (m > q) & (lg < b.c), ex=(c1 > 100) & (c2 > 100) & (cm > .3) & (s < m) & (m < q))

@rule("CMCWinner", 15, .05, {0: .05, 20: .03, 30: .02, 40: 0}, "reversal")
def _(b):
    a, m, q = sh(cci(b)), sh(mfi(b)), sh(ta.CMO(b.c, 14))
    return dict(en=(a < -100) & (m < 20) & (q < -50), ex=(a > 100) & (m > 80) & (q > 50))

def _cluc(b):
    lo, m, _u = bb(b.tp); return (b.c < ema(b.c, 50)) & (b.c < .985 * lo) & (b.v < sh(rmean(b.v, 30)) * 20), b.c > m

@rule("ClucMay72018", 5, .05, {0: .01}, "reversal")
def _(b): en, ex = _cluc(b); return dict(en=en, ex=ex)

@rule("CombinedBinHAndCluc", 5, .05, {0: .05}, "reversal")
def _(b): en, ex = _cluc(b); return dict(en=en | _binh(b, .008, .0175, .25), ex=ex)

def _scalp_ex(b, fk, fd): return (b.o >= ema(b.h, 5)) | above(fk, 70) | above(fd, 70)

@rule("CofiBitStrategy", 5, .25, {0: .1, 20: .07, 30: .06, 40: .05}, "reversal")
def _(b):
    fk, fd = stochf(b); return dict(en=(b.o < ema(b.l, 5)) & above(fk, fd) & (fk < 25) & (fd < 25) & (adx(b) > 25), ex=(b.o >= ema(b.h, 5)) | above(fk, 75) | above(fd, 75))

@rule("EMASkipPump", 5, .05, {0: .1}, "reversal")
def _(b):
    lo, _m, up = bb(b.tp); e5, e12 = ema(b.c, 5), ema(b.c, 12)
    return dict(en=(b.v < sh(rmean(b.v, 30)) * 20) & (b.c < e5) & (b.c < e12) & (b.c == ta.MIN(b.c, 12)) & (b.c <= lo),
                ex=(b.c > e5) & (b.c > e12) & (b.c >= ta.MAX(b.c, 12)) & (b.c >= up))

@rule("Low_BB", 1, .015, {0: .9, 1: .05, 10: .04, 15: .5}, "scalp")
def _(b): return dict(en=b.c <= .98 * bb(b.c)[0], ex=NO(b))

@rule("MACDStrategy", 5, .3, R4, "reversal")
def _(b): m, s, _h = macd(b); q = cci(b); return dict(en=(m > s) & (q <= -48), ex=(m < s) & (q >= 687))

@rule("MACDStrategy_crossed", 5, .3, R4, "reversal")
def _(b): m, s, _h = macd(b); q = cci(b); return dict(en=above(m, s) & (q <= -50), ex=below(m, s) & (q >= 100))

@rule("MultiRSI", 5, .05, {0: .01}, "reversal")
def _(b):
    r = rsi(b); r2, r8 = (b.htf(b.tf * k, lambda x: rsi(x)) for k in (2, 8))
    return dict(en=(sma(b.c, 5) >= sma(b.c, 200)) & (r < r8 - 20), ex=(r > r2) & (r > r8))

@rule("Quickie", 5, .25, {10: .15, 15: .06, 30: .03, 100: .01}, "reversal")
def _(b):
    x, t, m = adx(b), ta.TEMA(b.c, 9), bb(b.c)[1]
    return dict(en=(x > 30) & (t < m) & (t > sh(t)) & (sma(b.c, 200) > b.c), ex=(x > 70) & (t > m) & (t < sh(t)))

def _dip5(b):
    a = (b.c + b.o + b.h + b.l) / 4
    return (sh(a, 5) > sh(a, 4)) & (sh(a, 4) > sh(a, 3)) & (sh(a, 3) > sh(a, 2)) & (sh(a, 2) > sh(a, 1)) & (sh(a, 1) < a)

@rule("ReinforcedQuickie", 5, .05, {0: .01}, "reversal")
def _(b):
    lo, m, up = bb(b.c); e5, e12, q, r, f = ema(b.c, 5), ema(b.c, 12), cci(b), rsi(b, 7), mfi(b); s = b.htf(b.tf * 12, lambda x: sma(x.c, 25))
    en = (((b.c < e5) & (b.c < e12) & (b.c == ta.MIN(b.c, 12)) & (b.c <= lo)) | (_dip5(b) & (sh(b.l) < m) & (sh(q) < -100) & (sh(r) < 30) & (sh(f) < 30)))
    return dict(en=en & (b.v < sh(rmean(b.v, 30)) * 20) & (s < b.c) & (sh(s) < s),
                ex=((b.c > e5) & (b.c > e12) & (b.c >= ta.MAX(b.c, 12)) & (b.c >= up) & (f > 80)) | (green(b, 8) & (r > 70)))

@rule("ReinforcedSmoothScalp", 1, .1, {0: .02}, "scalp")
def _(b):
    fk, fd = stochf(b); s = b.htf(b.tf * 5, lambda x: sma(x.c, 50))
    return dict(en=(mfi(b) < 22) & (fd < 30) & (adx(b) > 32) & above(fk, fd) & (s < b.c), ex=(b.o > ema(b.h, 5)) & (fd > 79) & (fk > 70) & (cci(b, 20) > 183))

@rule("Scalp", 1, .04, {0: .01}, "scalp")
def _(b): fk, fd = stochf(b); return dict(en=(b.o < ema(b.l, 5)) & (adx(b) > 30) & (fk < 30) & (fd < 30) & above(fk, fd), ex=_scalp_ex(b, fk, fd))

@rule("SmoothScalp", 1, .5, {0: .01}, "scalp")
def _(b):
    fk, fd = stochf(b); q = cci(b)
    return dict(en=(b.o < ema(b.l, 5)) & (adx(b) > 30) & (mfi(b) < 30) & (fk < 30) & (fd < 30) & above(fk, fd) & (q < -150), ex=_scalp_ex(b, fk, fd) & (q > 150))

@rule("SmoothOperator", 5, .05, {0: .1}, "reversal")
def _(b):
    q, r, f, m = cci(b, 20), rsi(b), mfi(b), bb(b.c)[1]
    z = nz(ta.TEMA, (ema(r, 11) * 1.125 + ema(f, 11) * 1.125 + ema(q, 11)) / 3, 21)
    en = ((_dip5(b) & (sh(b.l) < m) & (sh(q) < -100) & (sh(r) < 30)) | ((b.l < m) & (q < -200) & (r < 30) & (f < 30)) | ((f < 10) & (q < -150) & (r < f))) & (b.c > sh(b.c))
    return dict(en=en, ex=((z > 100) & (sh(z) > z) & (sh(z, 2) < sh(z)) & (sh(z, 3) < sh(z, 2))) | green(b, 9) | ((q > 200) & (r > 70)))

@rule("TDSequential", 60, .05, {0: 5}, "reversal")
def _(b): lo, hi, sb, ss = _td(b.h, b.l, b.c); return dict(en=lo & (sb > 8), ex=hi | (ss > 8))

@njit(cache=True)
def _td(h, l, c):
    n = len(c); lo, hi = np.zeros(n, np.bool_), np.zeros(n, np.bool_); sb, ss = np.zeros(n, np.int64), np.zeros(n, np.int64)
    for i in range(4, n):
        sb[i] = sb[i - 1] + 1 if c[i] < c[i - 4] else 0; ss[i] = ss[i - 1] + 1 if c[i] > c[i - 4] else 0
        q = sb[i]
        if q == 8: lo[i] = l[i] < l[i - 2] or l[i] < l[i - 1]
        elif q > 8:
            lo[i] = l[i] < l[max(i - 3 - (q - 9), 0)] or l[i] < l[max(i - 2 - (q - 9), 0)]
            if q == 9: lo[i] = lo[i] or lo[i - 1]
        q = ss[i]
        if q == 8: hi[i] = h[i] > h[i - 2] or h[i] > h[i - 1]
        elif q > 8:
            hi[i] = h[i] > h[max(i - 3 - (q - 9), 0)] or h[i] > h[max(i - 2 - (q - 9), 0)]
            if q == 9: hi[i] = hi[i] or hi[i - 1]
    return lo, hi, sb, ss

@rule("TechnicalExample", 5, .05, {0: .01}, "reversal")
def _(b): m = cmf(b, 21); return dict(en=m < 0, ex=m > 0)

@rule("Strategy002", 5, .1, R4, "reversal")
def _(b):
    k, _d = ta.STOCH(b.h, b.l, b.c)
    return dict(en=(rsi(b) < 30) & (k < 20) & (bb(b.tp)[0] > b.c) & (ta.CDLHAMMER(b.o, b.h, b.l, b.c) == 100), ex=(ta.SAR(b.h, b.l) > b.c) & (fisher(b) > .3))

@rule("Strategy003", 5, .1, R4, "reversal")
def _(b):
    r, fi = rsi(b), fisher(b); fk, fd = stochf(b)
    return dict(en=(r < 28) & (r > 0) & (b.c < sma(b.c, 40)) & (fi < -.94) & (mfi(b) < 16) & ((ema(b.c, 50) > ema(b.c, 100)) | above(ema(b.c, 5), ema(b.c, 10))) & (fd > fk) & (fd > 0),
                ex=(ta.SAR(b.h, b.l) > b.c) & (fi > .3))

@rule("Strategy004", 5, .1, R4, "reversal")
def _(b):
    fk, fd = stochf(b, 5); sk, sd = stochf(b, 50); x = adx(b, 35)
    return dict(en=((adx(b) > 50) | (x > 26)) & (cci(b) < -100) & (sh(fk) < 20) & (sh(fd) < 20) & (sh(sk) < 30) & (sh(sd) < 30) & (sh(fk) < sh(fd)) & (fk > fd),
                ex=(x < 25) & ((fk > 70) | (fd > 70)) & (sh(fk) < sh(fd)) & (b.c > ema(b.c, 5)))

@rule("Strategy005", 5, .1, {0: .05, 20: .04, 40: .03, 80: .02, 1440: .01}, "reversal")
def _(b):
    r = rsi(b); fk, fd = stochf(b)
    return dict(en=(b.v > rmean(b.v, 150) * 4) & (b.c < sma(b.c, 40)) & (fd > fk) & (r > 26) & (fd > 1) & (50 * (fisher(b) + 1) < 5),
                ex=above(r, 74) & (macd(b)[0] < 0) & (ta.MINUS_DI(b.h, b.l, b.c, 14) > 4))

@rule("multi_tf", 5, .1, {0: .2}, "reversal", max_tf=240)
def _(b):
    B, E = b.ref["BTC"], b.ref["ETH"]; k = b.tf / 5; H, M = int(60 * k), int(30 * k); r = rsi(b)
    f = lambda q, n: q.htf(H, lambda x: rsi(x, n)); r1 = f(b, 14)
    eb = Bars(b.t, E.o / B.o, E.h / B.h, E.l / B.l, E.c / B.c, E.v, b.tf)
    return dict(en=(f(B, 14) < 35) & (f(eb, 14) < 50) & (f(B, 4) < 40) & (f(B, 2) < 30) & (b.htf(M, lambda x: rsi(x)) < 40) & (r1 < 40) & (r < 30) & (r < r1), ex=(r > 70) & ~(r < r1))

@rule("UniversalMACD", 5, .318, {0: .213, 27: .099, 60: .03, 164: 0}, "reversal")
def _(b): u = ema(b.c, 12) / ema(b.c, 26) - 1; return dict(en=(u >= -.01416) & (u <= -.01176), ex=(u >= -.02323) & (u <= -.00707))

@rule("SwingHighToSky", 15, .34338, {0: .27058, 33: .0853, 64: .04093, 244: 0}, "reversal")
def _(b): return dict(en=(cci(b, 72) < -175) & (rsi(b, 36) < 90), ex=(cci(b, 66) > -106) & (rsi(b, 45) > 88))

@rule("Bandtastic", 15, .345, {0: .162, 69: .097, 229: .061, 566: 0}, "reversal", trail=(.01, .058, False))
def _(b): return dict(en=b.c < bb(b.tp, 20, 1)[0], ex=(mfi(b) > 46) & (b.c > bb(b.tp)[2]))

@rule("FSampleStrategy", 60, .05, {0: 1}, "reversal", own_short="FSample_short")
def _(b): e, x = _fs(b); return dict(en=e, ex=x)
def _fs(b):
    r, t, m = rsi(b), ta.TEMA(b.c, 9), bb(b.tp)[1]
    return above(r, 30) & (t <= m) & (t > sh(t)), above(r, 70) & (t > m) & (t < sh(t))
R["FSample_short"] = lambda b: dict(en=_fs(b)[1], ex=_fs(b)[0])   # as the repo writes it, on normal prices

@rule("TWAP_RSI_45_55", 15, .1, {0: .02}, "reversal")
def _(b): r = rsi(b); return dict(en=r < 45, ex=r > 55)

# ================================================================ trend / breakout
@rule("ADXMomentum", 60, .25, {0: .01}, "trend")
def _(b):
    a, p, m, q = adx(b), ta.PLUS_DI(b.h, b.l, b.c, 25), ta.MINUS_DI(b.h, b.l, b.c, 25), ta.MOM(b.c, 14)
    return dict(en=(a > 25) & (q > 0) & (p > 25) & (p > m), ex=(a > 25) & (q < 0) & (m > 25) & (p < m))

@rule("ASDTSRockwell", 5, .3, R4, "trend")
def _(b): m, s, _h = macd(b); return dict(en=(m > 0) & (m > s), ex=m < s)

@rule("AdxSmas", 60, .25, {0: .1}, "trend")
def _(b): a, s, l = adx(b), sma(b.c, 3), sma(b.c, 6); return dict(en=(a > 25) & above(s, l), ex=(a < 25) & above(l, s))

@rule("AverageStrategy", 240, .2, {0: .5}, "trend")
def _(b): s, l = ema(b.c, 8), ema(b.c, 21); return dict(en=above(s, l), ex=above(l, s))

@rule("AwesomeMacd", 60, .25, {0: .1}, "trend")
def _(b):
    mid = (b.h + b.l) / 2; ao = sma(mid, 5) - sma(mid, 34); m = macd(b)[0]
    return dict(en=(m > 0) & (ao > 0) & (sh(ao) < 0), ex=(m < 0) & (ao < 0) & (sh(ao) > 0))

@rule("Validation_SMA14_28", 60, .9, {0: 2.04}, "trend")
def _(b): f, s = sma(b.c, 14), sma(b.c, 28); return dict(en=f > s, ex=f < s)

@rule("ReinforcedAverage", 240, .2, {0: .5}, "trend")
def _(b): s, l = ema(b.c, 8), ema(b.c, 21); return dict(en=above(s, l) & (b.c > b.htf(b.tf * 12, lambda x: sma(x.c, 50))), ex=above(l, s))

@rule("Simple", 5, .25, {0: .01}, "trend")
def _(b): m, s, _h = macd(b); r, u = rsi(b, 7), bb(b.c, 12)[2]; return dict(en=(m > 0) & (m > s) & (u > sh(u)) & (r > 70), ex=r > 80)

def _s001(b):
    ho, hc = heik(b); e2, e5, e1 = ema(b.c, 20), ema(b.c, 50), ema(b.c, 100)
    return above(e2, e5) & (hc > e2) & (ho < hc), above(e5, e1) & (hc < e2) & (ho > hc)

@rule("Strategy001", 5, .1, R4, "trend")
def _(b): e, x = _s001(b); return dict(en=e, ex=x)

@rule("Strategy001_custom_exit", 5, .1, R4, "trend")
def _(b): e, x = _s001(b); return dict(en=e, ex=x, exp=rsi(b) > 70)

@rule("Supertrend", 60, .265, {0: .087, 372: .058, 861: .029, 2221: 0}, "trend", trail=(.05, .144, False))
def _(b):
    s = lambda m, n: supertrend(b, m, n)
    return dict(en=(s(4, 8) == 1) & (s(7, 9) == 1) & (s(1, 8) == 1), ex=(s(1, 16) == -1) & (s(3, 18) == -1) & (s(6, 18) == -1))

FROI = {0: .1, 30: .75, 60: .05, 120: .025}
@rule("FSupertrend", 60, .265, FROI, "trend", trail=(.05, .1, False), own_short="FSupertrend_short")
def _(b): s = lambda m, n: supertrend(b, m, n); return dict(en=(s(4, 8) == 1) & (s(7, 9) == 1) & (s(1, 8) == 1), ex=s(3, 18) == -1)
def _fss(b): s = lambda m, n: supertrend(b, m, n); return dict(en=(s(1, 16) == -1) & (s(3, 18) == -1) & (s(6, 18) == -1), ex=s(7, 9) == 1)
R["FSupertrend_short"] = _fss

@rule("FAdxSma", 60, .05, {0: .05, 30: .1, 60: .075}, "trend")
def _(b): a = adx(b); return dict(en=(a > 30) & above(sma(b.c, 12), sma(b.c, 48)), ex=a < 30)

@rule("FReinforced", 5, .05, {0: .05, 30: .1, 60: .075}, "trend")
def _(b): return dict(en=(b.c > b.htf(b.tf * 12, lambda x: sma(x.c, 50))) & above(ema(b.c, 8), ema(b.c, 21)), ex=adx(b) < 30)

@njit(cache=True)
def _ott(c, cmo, pct):
    n = len(c); var, ott = np.zeros(n), np.full(n, np.nan); a = 2 / 3; ls, ss, d = 0.0, 1e18, 1
    for i in range(2, n):
        k = a * cmo[i]; var[i] = k * c[i] + (1 - k) * var[i - 1]; v = var[i]; f = v * pct * .01
        nl, ns = v - f, v + f; pl, ps = ls, ss
        ls = max(nl, pl) if v > pl else nl
        ss = min(ns, ps) if v < ps else ns
        if var[i - 1] < ps and v > ps: d = 1
        elif var[i - 1] > pl and v < pl: d = -1
        mt = ls if d == 1 else ss
        ott[i] = mt * (200 + pct) / 200 if v > mt else mt * (200 - pct) / 200
    return var, ott

@rule("FOtt", 60, .265, FROI, "trend", trail=(.05, .1, False))
def _(b):
    x = b.c - sh(b.c); u, dn = rsum(np.where(x > 0, x, 0), 9), rsum(np.where(x < 0, -x, 0), 9)
    s = u + dn; cmo = np.nan_to_num(np.abs((u - dn) / np.where(s > 0, s, np.nan))); v, o = _ott(b.c, cmo, 1.4)
    return dict(en=above(v, sh(o, 2)), ex=adx(b) > 60)

@rule("FTrendFollowing", 5, .265, {0: .15, 30: .1, 60: .05}, "trend", trail=(.05, .1, False))
def _(b):
    t = pd.Series(b.c).ewm(span=20, adjust=False).mean().to_numpy(); up = np.r_[False, b.v[1:] * np.sign(b.c[1:] - b.c[:-1]) > 0]; dn = np.r_[False, b.v[1:] * np.sign(b.c[1:] - b.c[:-1]) < 0]
    return dict(en=above(b.c, t) & up, ex=below(b.c, t) & up)

@rule("VolatilitySystem", 60, 1, {0: 100}, "breakout")
def _(b):
    T = b.tf * 3; cc = b.htf(T, lambda r: r.c - sh(r.c)); a = sh(b.htf(T, lambda r: atr(r) * 2))
    return dict(en=cc > a, ex=-cc > a)

@rule("hlhb", 240, .3211, {0: .6225, 703: .2187, 2849: .0363, 5520: 0}, "trend", trail=(.0117, .0186, True))
def _(b):
    r = ta.RSI((b.c + b.o) / 2, 10); s, l, a = ema(b.c, 5), ema(b.c, 10), adx(b)
    return dict(en=above(r, 50) & above(s, l) & (a > 25), ex=below(r, 50) & below(s, l) & (a > 25))

@rule("InformativeSample", 5, .1, R4, "trend")
def _(b):
    B = b.ref["BTC"]; T = b.tf * 3; c, s = B.htf(T, lambda x: x.c), B.htf(T, lambda x: sma(x.c, 20)); f, l = ema(b.c, 20), ema(b.c, 50)
    return dict(en=(f > l) & (c > s), ex=(f < l) & (c < s))

@rule("MultiMa", 240, .345, {0: .523, 1553: .123, 2332: .076, 3169: 0}, "trend")
def _(b):
    T = lambda n: ta.TEMA(b.c, n) if len(b.c) > 3 * n else np.full(len(b.c), np.nan)
    e = {n: T(n) for n in (15, 30, 45)}; x = {n: T(n) for n in range(68, 749, 68)}; ex = NO(b)
    for n in range(136, 749, 68): ex |= x[n] > x[n - 68]
    return dict(en=(e[30] < e[15]) & (e[45] < e[30]), ex=ex)

@rule("CustomStoplossPSAR", 60, .2, {}, "trend")
def _(b): s = ta.SAR(b.h, b.l); return dict(en=s < sh(s), ex=NO(b), tstop=s)

@rule("FixedRiskReward_3.5R", 60, .9, {}, "breakout", mirror=False)
def _(b): a = atr(b); return dict(en=~np.isnan(a), ex=NO(b), stop=b.c - 2 * a, target=b.c + 7 * a, be_r=1.0)

@rule("Heracles", 240, .256, {0: .598, 644: .166, 3269: .115, 7289: 0}, "breakout")
def _(b):
    w = (sma((4 * b.h - 2 * b.l + b.c) / 3, 20) - sma((-2 * b.h + 4 * b.l + b.c) / 3, 20)) / sma(b.tp, 20) * 100
    lo, hi = rmin(b.l, 10), rmax(b.h, 10); p = (b.c - lo) / np.where(hi > lo, hi - lo, np.nan); d = sh(p, 15) / sh(w, 9)
    return dict(en=(d >= .16) & (d <= .75), ex=NO(b))

@rule("PatternRecognition_HighWave", 1440, .288, {0: .936, 5271: .332, 18147: .086, 48152: 0}, "breakout", trail=(.032, .084, True))
def _(b): return dict(en=ta.CDLHIGHWAVE(b.o, b.h, b.l, b.c) == -100, ex=NO(b))

@rule("HourBased", 60, .1, {0: .528, 169: .113, 528: .089, 1837: 0}, "other", mirror=False, max_tf=60)
def _(b): hr = (b.t // 60) % 24; return dict(en=hr >= 4, ex=NO(b))

@rule("mabStra", 240, .128, {0: .598, 644: .166, 3269: .115, 7289: 0}, "other", mirror=False)
def _(b): return dict(en=~np.isnan(sma(b.c, 28)), ex=NO(b))  # the ratio band is so wide that it is always true: buy whenever flat

@rule("TrendRider", 60, .06, {0: .229, 124: .136, 290: .044, 764: 0}, "trend", trail=(.03, .05, True), cuts=((2, -.015), (4, 0), (8, .005), (16, .01), (24, 9)), max_tf=240)
def _(b):
    c, r, a = b.c, rsi(b, 16), adx(b); e50, e200, ef, es = ema(c, 50), ema(c, 200), ema(c, 9), ema(c, 16)
    pdi, mdi, (m, _s, mh) = ta.PLUS_DI(b.h, b.l, c, 14), ta.MINUS_DI(b.h, b.l, c, 14), macd(b); lo, mid, up = ta.BBANDS(c, 20)[::-1]
    vr = b.v / (ema(b.v, 20) + 1e-10); obv = ta.OBV(c, b.v); oe = ema(obv, 20); br = rsi(b.ref["BTC"]); T4, TD = b.tf * 4, b.tf * 24
    e4, bull4, a4 = b.htf(TD, lambda x: ema(x.c, 200)), b.htf(T4, lambda x: (x.c > ema(x.c, 200)) & (ema(x.c, 50) > ema(x.c, 200))), b.htf(T4, lambda x: adx(x))
    bull, bear, g = (c > e200) & (e50 > e200), (c < e200) & (e50 < e200), c > b.o; q = (br > 35) & (b.v > 0)
    en = (bull & (b.l <= es * 1.02) & (c > es) & g & (r > 30) & (r < 65) & (a > 18) & (vr > .7) & (pdi > mdi) & (obv > oe) & (c > e4)
          | bull & (b.l <= e50 * 1.01) & (c > e50) & g & (r > 30) & (r < 50) & (a > 20) & (vr > 1) & (mh > sh(mh))
          | (c > e200) & (sh(r) < 35) & (r > 35) & (c > lo) & g & (vr > .8) & (obv > oe)
          | above(ef, es) & (r > 40) & (r < 75) & (c > e200) & (vr > .5)
          | (c <= lo * 1.005) & g & (r < 45) & (vr > .7) & (a > 18)
          | (mh > 0) & (sh(mh) <= 0) & (c > e50) & (c > e200) & (r > 40) & (r < 60) & (a > 15) & (vr > .8)) & q
    I = lambda x: x.astype(float); ph = sh(mh)
    sc = (1.5 * I((r > 35) & (r < 60)) + np.where(a > 30, 2.5, np.where(a > 18, 1.5, 0)) + np.where(vr > 1.5, 2.5, np.where(vr > 1, 1.5, 0)) + 1.5 * I(mh > 0) + .5 * I((mh > 0) & (mh > ph))
          + 1.5 * I(obv > oe) + 1.5 * I((br > 40) & (br < 70)) + 1.5 * I((bull4 == 1) & (a4 > 20)) + I((c - lo) / np.where(up > lo, up - lo, 1) < .35) + I(pdi - mdi > 10) + 2)
    conf = np.clip(np.round(sc * 10 / 17.5), 1, 10); en &= conf >= np.where((a >= 20) & ~(bull & (c > e200)), 6, 5)
    ex = (r > 78) | (below(ef, es) & (mh < 0) & (r > 50)) | ((c < e200 * .99) & (sh(c) >= sh(e200))) | ((c < e200 * .995) & (r > 72) & (mh < ph))
    return dict(en=en, ex=ex)


# Repo files left out: they never trade on these coins, or the repo itself files them under look-ahead bias (they peek at future prices).
SKIPPED = {"PowerTower": "needs price above price to the 3.8th power, impossible above $1", "GodStra": "needs an average price under $0.063",
           "Diamond": "compares the price with the volume, meaningless on these coins", "BreakEven": "exit example, has no entries",
           "DoesNothingStrategy": "has no entries", "AlmgrenChrissStrategy": "order-splitting demo, same RSI rule as TWAPStrategy (tested)",
           "GodStraNew": "repo folder lookahead_bias", "DevilStra": "repo folder lookahead_bias", "Zeus": "repo folder lookahead_bias", "wtc": "repo folder lookahead_bias"}


# ================================================================ our own earlier families (meanrev.py, scalp.py, perps_rr3.py)
def similar():
    """name, fn, tfs, family. Same rules as the Dec 7-16 studies, for a re-test on real perp prices, real funding and Kalshi's published fees."""
    out = []
    for e in ("bb2_rsi30", "bb25_rsi25", "rsi2"):
        for f in ("none", "trend200", "range_adx"):
            for x in ("mid", "rsi50"):
                def fn(b, e=e, f=f, x=x):
                    lo, m, _u = bb(b.c, 20, 2.5 if e == "bb25_rsi25" else 2); r = rsi(b); en = b.c < lo
                    en &= (r < 30) if e == "bb2_rsi30" else (r < 25) if e == "bb25_rsi25" else (rsi(b, 2) < 10)
                    if f == "trend200": en &= b.c > sma(b.c, 200)
                    if f == "range_adx": en &= adx(b) < 20
                    return dict(en=en, ex=(b.c >= m) if x == "mid" else (r >= 50), stop=b.c - 2.5 * atr(b), maxbars=20)
                out.append((f"RSI+BB {e} | {f} | exit {x}", fn, (15, 60, 240, 1440), "our RSI+Bollinger"))
    for n in (20, 50):
        for vm in (1.5, 2.0):
            for f in ("none", "trend200"):
                for x in ("trail", "mid"):
                    def fn(b, n=n, vm=vm, f=f, x=x):
                        en = (b.c > sh(rmax(b.h, n))) & (b.v >= vm * sh(rmean(b.v, 20)))
                        if f == "trend200": en &= b.c > sma(b.c, 200)
                        return dict(en=en, ex=(b.c < sh(rmin(b.l, 10))) if x == "trail" else (b.c < sma(b.c, 20)), stop=b.c - 2.5 * atr(b), maxbars=60)
                    out.append((f"Volume breakout {n}-bar | {vm}x | {f} | exit {x}", fn, (15, 60, 240, 1440), "our breakout"))
    for n in (30, 50):
        for rg in ("adx", "adx_flat"):
            for tg in ("opposite", "mid"):
                def fn(b, n=n, rg=rg, tg=tg):
                    a, s = atr(b), sma(b.c, 50); hi, lo = sh(rmax(b.h, n)), sh(rmin(b.l, n)); w = hi - lo
                    en = (adx(b) < 20) & (w > 3 * a) & (b.c >= lo) & (b.c <= lo + .15 * w) & (b.c > b.o)
                    if rg == "adx_flat": en &= abs(s - sh(s, 10)) <= a
                    return dict(en=en, ex=NO(b), stop=lo - a, target=hi if tg == "opposite" else (hi + lo) / 2, maxbars=40)
                out.append((f"Range {n}-bar | {rg} | target {tg}", fn, (15, 60, 240, 1440), "our range trading"))
    for hold in (15, 45, 90):
        def fade(b, hold=hold):
            lo, m, _u = bb(b.c, 20, 2.5); return dict(en=(rsi(b, 2) < 5) & (b.c < lo), ex=NO(b), stop=b.c - 1.5 * atr(b), target=m, maxbars=hold // b.tf)
        def burst(b, hold=hold):
            return dict(en=(b.v >= 3 * sh(rmean(b.v, 20))) & (b.c - b.o >= 2.5 * sh(atr(b))), ex=NO(b), stop=b.l, target=b.c + 2 * (b.c - b.l), maxbars=hold // b.tf)
        def pull(b, hold=hold):
            e9, e21, e50 = ema(b.c, 9), ema(b.c, 21), ema(b.c, 50); st = rmin(b.l, 5)
            return dict(en=(e9 > e21) & (e21 > e50) & (np.fmin(b.l, sh(b.l)) <= e21) & (b.c > sh(b.h)), ex=NO(b), stop=st, target=b.c + 1.5 * (b.c - st), maxbars=hold // b.tf)
        def vwf(b, hold=hold):
            d = pd.Series(b.t // 1440); g = lambda x: pd.Series(x).groupby(d).cumsum().to_numpy(); v = g(b.v); v = np.where(v > 0, v, np.nan)
            vw = g(b.tp * b.v) / v; sd = np.sqrt(np.maximum(g(b.tp ** 2 * b.v) / v - vw ** 2, 0))
            return dict(en=(b.c < vw - 2 * sd) & (sd > 0), ex=NO(b), stop=b.c - 1.5 * atr(b), target=vw, maxbars=hold // b.tf)
        for nm, fn in (("fade", fade), ("burst", burst), ("EMA pullback", pull), ("VWAP fade", vwf)):
            out.append((f"Scalp {nm} | hold {hold}m", fn, (1, 3), "our scalps"))
    for end in (7, 13):
        for C in (.35, .5, 9.):
            for st in ("mid", "far"):
                for tr in (False, True):
                    def fn(b, end=end, C=C, st=st, tr=tr):
                        hi, lo, first = _dayrange(b.t, b.h, b.l, b.c, end * 60, 20 * 60, b.tf); T = 1440
                        a = b.htf(T, lambda x: atr(x)); en = first & (hi - lo <= C * a)
                        if tr: en &= b.htf(T, lambda x: x.c) > b.htf(T, lambda x: ema(x.c, 20))
                        s = (hi + lo) / 2 if st == "mid" else lo; r = b.c - s
                        return dict(en=en, ex=NO(b), stop=s, target=b.c + 3 * r + .0048 * b.c, flat=(b.t + b.tf) % 1440 == 0)
                    out.append((f"3:1 range breakout | to {end}:00 UTC | width<{C if C < 9 else 'any'} ATR | stop {st}{' | trend' if tr else ''}", fn, (5,), "our 3:1 intraday"))
    for lvl in ("pd", "on"):
        for dep in (.1, .5):
            for win in (60, 120):
                def fn(b, lvl=lvl, dep=dep, win=win):
                    a = atr(b)
                    L = b.htf(1440, lambda x: x.l) if lvl == "pd" else _dayrange(b.t, b.h, b.l, b.c, 810, 1440, b.tf)[1]
                    m = b.t % 1440; tw = (m >= 810) & (m < 810 + win + 15); sw = rmin(b.l, 3)
                    en = tw & (sw < L - dep * a) & (b.c > L) & (sh(b.c) <= L); en = _first(b.t, en); s = sw - .1 * a
                    return dict(en=en, ex=NO(b), stop=s, target=b.c + 3 * (b.c - s) + .0048 * b.c, flat=m >= 1255)
                out.append((f"3:1 sweep reversal | {'prior day' if lvl == 'pd' else 'overnight'} | depth {dep} ATR | {win}m", fn, (5,), "our 3:1 intraday"))
    return out


@njit(cache=True)
def _dayrange(t, h, l, c, end, last, tf):
    """Range from 00:00 to `end` UTC minutes (known only once it is over) and the day's first close above it before `last`."""
    n = len(t); hi, lo = np.full(n, np.nan), np.full(n, np.nan); f = np.zeros(n, np.bool_); day = -1; H = -1e18; L = 1e18; done = False
    for i in range(n):
        d, m = t[i] // 1440, t[i] % 1440
        if d != day: day, H, L, done = d, -1e18, 1e18, False
        if m < end: H = max(H, h[i]); L = min(L, l[i]); continue
        if L > 1e17: continue
        hi[i], lo[i] = H, L
        if m < last and not done and (c[i] > H or c[i] < L): f[i] = c[i] > H; done = True
    return hi, lo, f


@njit(cache=True)
def _first(t, en):
    out = np.zeros(len(t), np.bool_); day = -1
    for i in range(len(t)):
        if en[i] and t[i] // 1440 != day: out[i] = True; day = t[i] // 1440
    return out
