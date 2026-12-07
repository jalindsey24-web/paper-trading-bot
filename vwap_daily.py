#!/usr/bin/env python3
"""Daily anchored VWAP for the Fast trend wallet (Mel, Dec 7 15:47: "Use VWAP too"). fast_ema.py: price vs 9/20 EMA plus
price on the same side of the VWAP anchored at the last 9/20 EMA cross: +218% over 4.4 years (30%/yr), Sharpe 1.14, worst
drop -26%, vs +189% / 1.05 without VWAP. Daily CSVs carry no volume, so this fetches Yahoo daily bars (with volume) and
caches the series in data/vwap/<sym>.json, refreshed once a day. get(sym, date) -> {"v20", "av"} or None."""
import json, os, datetime as dt
HERE = os.path.dirname(os.path.abspath(__file__))
DIR = os.path.join(HERE, "data", "vwap")
_MEM = {}


def build(sym):
    import yfinance as yf
    h = yf.Ticker(sym).history(period="max", interval="1d")
    rows = [(ts.date(), float(H), float(L), float(C), float(V)) for ts, H, L, C, V in zip(h.index, h["High"], h["Low"], h["Close"], h["Volume"]) if V == V and V > 0]
    out, e9, e20, anchor, pv, vv = {}, None, None, None, 0.0, 0.0
    for i, (d, H, L, C, V) in enumerate(rows):
        tp = (H + L + C) / 3
        e9 = C if e9 is None else e9 + (C - e9) * 2 / 10; e20 = C if e20 is None else e20 + (C - e20) * 2 / 21
        side = e9 > e20
        if anchor is None or side != anchor: anchor, pv, vv = side, 0.0, 0.0
        pv += tp * V; vv += V
        w = rows[max(0, i - 19):i + 1]
        out[d.isoformat()] = {"v20": round(sum((x[1] + x[2] + x[3]) / 3 * x[4] for x in w) / sum(x[4] for x in w), 6), "av": round(pv / vv, 6)}
    return out


def series(sym):
    if sym in _MEM: return _MEM[sym]
    p = os.path.join(DIR, f"{sym}.json"); today = dt.date.today().isoformat()
    data = json.load(open(p)) if os.path.exists(p) else None
    if not data or data.get("built") != today:
        try:
            data = {"built": today, "days": build(sym)}
            os.makedirs(DIR, exist_ok=True); json.dump(data, open(p, "w"))
        except Exception:
            pass  # no network (or Yahoo down): use the cached series if there is one
    _MEM[sym] = (data or {}).get("days") or {}
    return _MEM[sym]


def get(sym, date):
    d = date if isinstance(date, str) else str(date)[:10]
    return series(sym).get(d[:10])
