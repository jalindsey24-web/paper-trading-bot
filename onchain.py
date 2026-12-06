"""Bottom-zone readings for crypto (the owner asked for them as information on Dec 6 2026; they did NOT pass the backtest as
trading rules, see reversals.py, so nothing here changes a trade).

  MVRV (Coin Metrics community API, free, no key; Bitcoin and Ether): market value / realized value. Under 1.0 means the
  average coin is held at a loss, which has only happened near the 2015, 2018-19 and 2022 lows.
  Mayer multiple (any asset): price / 200-day average. Under 0.65 is a deep discount, seen near past crypto bear lows.
Fetched at most every 12 hours and cached in onchain.json.
"""
import json, os, time, datetime as dt, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "onchain.json")
ASSETS = {"BTC-USD": "btc", "ETH-USD": "eth"}


def _fetch():
    out = {}
    start = (dt.date.today() - dt.timedelta(days=10)).isoformat()
    for sym, a in ASSETS.items():
        url = (f"https://community-api.coinmetrics.io/v4/timeseries/asset-metrics?assets={a}&metrics=CapMVRVCur"
               f"&frequency=1d&start_time={start}&page_size=100")
        req = urllib.request.Request(url, headers={"User-Agent": "trading-bot/1.0"})
        with urllib.request.urlopen(req, timeout=20) as r: d = json.loads(r.read().decode())
        rows = [x for x in d.get("data", []) if x.get("CapMVRVCur")]
        if rows: out[sym] = {"date": rows[-1]["time"][:10], "mvrv": round(float(rows[-1]["CapMVRVCur"]), 3)}
    return out


def mvrv():
    """{sym: {"date", "mvrv"}} from cache, refreshed when older than 12 hours (never raises)."""
    cache = json.load(open(CACHE)) if os.path.exists(CACHE) else {}
    if time.time() - cache.get("fetched_ts", 0) > 12 * 3600:
        try:
            cache = {"fetched_ts": time.time(), "values": _fetch()}
            json.dump(cache, open(CACHE, "w"), indent=1)
        except Exception:
            cache = {**cache, "fetched_ts": time.time()}  # don't retry on every call; try again in 12 hours
            try: json.dump(cache, open(CACHE, "w"), indent=1)
            except Exception: pass
    return cache.get("values", {})


def reading(sym, price, sma200, fmt=None):
    """(dict, text) for the chart read."""
    out, txt = {}, []
    if sma200:
        m = price / sma200; out["mayer"] = round(m, 2)
        if m < 0.65: txt.append(f"Mayer multiple {m:.3f} (price under 0.65x its 200-day average: a deep discount seen near past bear-market lows).")
        elif m > 2.4: txt.append(f"Mayer multiple {m:.2f} (over 2.4x its 200-day: overheated, seen near past tops).")
    v = mvrv().get(sym)
    if v:
        out["mvrv"] = v["mvrv"]
        if v["mvrv"] < 1: txt.append(f"MVRV {v['mvrv']:.2f} on {v['date']} (under 1: the average holder is at a loss, only seen near past bear-market lows).")
        elif v["mvrv"] > 3.5: txt.append(f"MVRV {v['mvrv']:.2f} on {v['date']} (over 3.5: holders deep in profit, seen near past tops).")
        else: txt.append(f"MVRV {v['mvrv']:.2f} on {v['date']}.")
    if txt: txt.insert(0, "Bottom/top zone (information only, not traded):")
    return out, " ".join(txt)
