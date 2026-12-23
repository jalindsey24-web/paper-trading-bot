"""Pipeline wave 22 (Claude, Dec 23; Mel shared github.com/freqtrade/freqtrade-strategies for daytime ideas).
Entry rules read from that repo's 1-minute crypto strategies (berlinguyinca set), rebuilt here on 1-min bars from
Alpaca (data/alpaca1m.json.gz, Oct 15+). Their long signal -> buy YES, the mirror-image short signal -> buy NO.
Daytime windows (ending 08-24 UTC), signal on the bar that closes at the look, first signal at minutes 2-12,
contract 25-75c, hold to settlement, taker fee + slip.
- Low_BB / ClucMay72018 style: close below the lower Bollinger band (20, 2) and below the 100-EMA (mirror: above
  upper band and above the EMA);
- BinHV45 style (thresholds scaled to the coin's typical 1-min move, since its fixed % never fire on BTC 1-min):
  close breaks the previous bar's lower band (40, 2), a 2+ typical-move drop, close within a quarter band of the low;
- Scalp style: open below the 5-EMA of lows, ADX > 30, fast stochastic K and D under 30 with K crossing above D."""
import datetime as dt, gzip, json, os
import numpy as np, pandas as pd
import fifteen_rr3 as M

SRC = os.path.join(os.path.dirname(__file__), "..", "data", "alpaca1m.json.gz")


def _ind(rows):
    df = pd.DataFrame(rows, columns=["t", "o", "h", "l", "c"]); df["t"] = pd.to_datetime(df["t"], utc=True)
    df = df.set_index("t").asfreq("1min").ffill()
    c, h, l, o = df["c"], df["h"], df["l"], df["o"]
    m20, s20 = c.rolling(20).mean(), c.rolling(20).std()
    df["bbl"], df["bbu"] = m20 - 2 * s20, m20 + 2 * s20
    m40, s40 = c.rolling(40).mean(), c.rolling(40).std()
    df["l40"], df["u40"], df["d40"] = m40 - 2 * s40, m40 + 2 * s40, 2 * s40
    df["ema100"] = c.ewm(span=100, adjust=False).mean()
    df["sig"] = np.log(c).diff().abs().rolling(120).median() * 1.4826
    df["emal"], df["emah"] = l.ewm(span=5, adjust=False).mean(), h.ewm(span=5, adjust=False).mean()
    lo5, hi5 = l.rolling(5).min(), h.rolling(5).max()
    k = 100 * (c - lo5) / (hi5 - lo5).replace(0, np.nan); d = k.rolling(3).mean()
    df["k"], df["d"], df["kp"], df["dp"] = k, d, k.shift(), d.shift()
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    up, dn = h.diff(), -l.diff()
    pdm = np.where((up > dn) & (up > 0), up, 0.0); ndm = np.where((dn > up) & (dn > 0), dn, 0.0)
    atr = tr.ewm(alpha=1 / 14, adjust=False).mean()
    pdi = 100 * pd.Series(pdm, index=df.index).ewm(alpha=1 / 14, adjust=False).mean() / atr
    ndi = 100 * pd.Series(ndm, index=df.index).ewm(alpha=1 / 14, adjust=False).mean() / atr
    df["adx"] = (100 * (pdi - ndi).abs() / (pdi + ndi)).ewm(alpha=1 / 14, adjust=False).mean()
    df["cp"] = c.shift(); df["l40p"], df["u40p"] = df["l40"].shift(), df["u40"].shift()
    return df


def versions(wins):
    if not os.path.exists(SRC): return
    data = {s: _ind(r) for s, r in json.load(gzip.open(SRC, "rt")).items()}

    def bb(x):
        if x.c < x.bbl and x.c < x.ema100: return "yes"
        if x.c > x.bbu and x.c > x.ema100: return "no"

    def binh(x):
        if not x.sig > 0: return None
        big = abs(x.c - x.cp) > 2 * x.sig * x.c
        if big and x.c < x.l40p and x.c <= x.cp and abs(x.c - x.l) < 0.25 * x.d40 / 2: return "yes"
        if big and x.c > x.u40p and x.c >= x.cp and abs(x.h - x.c) < 0.25 * x.d40 / 2: return "no"

    def scalp(x):
        if not x.adx > 30: return None
        if x.o < x.emal and x.k < 30 and x.d < 30 and x.kp <= x.dp and x.k > x.d: return "yes"
        if x.o > x.emah and x.k > 70 and x.d > 70 and x.kp >= x.dp and x.k < x.d: return "no"

    def run(rule):
        rows = []
        for w in wins:
            e = dt.datetime.fromisoformat(w["end"])
            if e.hour < 8 or w["sym"] not in data: continue
            df = data[w["sym"]]; start = pd.Timestamp(e - dt.timedelta(minutes=15))
            for mm in range(2, 13):
                L = w["looks"].get(mm)
                if not L or not L.get("ya"): continue
                at = start + pd.Timedelta(minutes=mm - 1)
                if at not in df.index: continue
                s = rule(df.loc[at])
                if s is None: continue
                a = M.asks(L)[s]
                if 0.25 <= a <= 0.75: p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
                break
        return rows

    yield "freqtrade Low_BB/Cluc style: 1-min close beyond Bollinger(20,2) and the 100-EMA, bet reversal (daytime)", run(bb)
    yield "freqtrade BinHV45 style: sharp 1-min break of Bollinger(40,2) closing near the extreme, bet reversal (daytime)", run(binh)
    yield "freqtrade Scalp style: ADX>30, stochastic turn from <30 (>70), open beyond 5-EMA of lows (highs) (daytime)", run(scalp)
