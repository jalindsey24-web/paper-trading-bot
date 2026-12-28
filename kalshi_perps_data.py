"""Collect Kalshi perpetual-futures history (public endpoints, no key) plus a Binance reference price.

Research only. Writes data/kperps/*.npz and a summary, data/kperps/meta.json:
  h_<TICKER>.npz   hourly candles for every listed perp
  m_<TICKER>.npz   1-minute candles for the perps in MINUTE
  ref_<TICKER>.npz Binance USDT-perp 1-minute close, high and low for the same period
  funding.json     every funding print
"""
import csv, datetime as dt, io, json, os, sys, time, urllib.error, urllib.parse, urllib.request, zipfile
from concurrent.futures import ThreadPoolExecutor
import numpy as np

HOST = "https://external-api.kalshi.com/trade-api/v2"
OUT = "data/kperps"
START = int(dt.datetime(2026, 6, 3, tzinfo=dt.timezone.utc).timestamp())
MINUTE = ["BTC", "ETH", "SOL", "XRP", "DOGE", "HYPE", "ZEC", "NEAR", "ADA", "LINK", "BNB", "GOLD", "SILVER"]
BINANCE = {"GOLD": "XAUUSDT", "SILVER": "XAGUSDT"}
COLS = ["t", "bid_o", "bid_h", "bid_l", "bid_c", "ask_o", "ask_h", "ask_l", "ask_c", "px_o", "px_h", "px_l", "px_c", "px_mean", "volume", "oi", "volume_usd"]


def get(url, tries=6):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "research"}), timeout=40) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (400, 401, 403, 404):
                raise RuntimeError(f"{e.code} {url} {e.read()[:300]}")
            time.sleep(1.5 * (i + 1))
        except Exception:
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"failed {url}")


def num(x):
    try: return float(x)
    except (TypeError, ValueError): return np.nan


def candles(ticker, minutes, start, end):
    """All candles between two times, fetched in chunks. Returns an array with columns COLS."""
    step = minutes * 60 * (1000 if minutes == 1 else 2000)
    spans = [(a, min(a + step - 60, end)) for a in range(start, end, step)]

    def one(s):
        q = urllib.parse.urlencode({"start_ts": s[0], "end_ts": s[1], "period_interval": minutes})
        rows = []
        for c in json.loads(get(f"{HOST}/margin/markets/{ticker}/candlesticks?{q}")).get("candlesticks") or []:
            b, a, p = c.get("bid") or {}, c.get("ask") or {}, c.get("price") or {}
            rows.append([c["end_period_ts"]] + [num(d.get(k)) for d in (b, a, p) for k in ("open", "high", "low", "close")]
                        + [num(p.get("mean")), num(c.get("volume")), num(c.get("open_interest")), num(c.get("volume_notional_value_dollars"))])
        return rows

    with ThreadPoolExecutor(4) as ex: got = [r for rows in ex.map(one, spans) for r in rows]
    if not got: return np.empty((0, len(COLS)))
    arr = np.array(got, float)
    return arr[np.unique(arr[:, 0], return_index=True)[1]]


def binance(symbol, start, end):
    """1-minute futures bars from Binance's public archive; the time is moved to the bar's END, as Kalshi labels its candles."""
    days = [dt.datetime.fromtimestamp(x, dt.timezone.utc).date() for x in range(start, end, 86400)]

    def one(d):
        try: raw = get(f"https://data.binance.vision/data/futures/um/daily/klines/{symbol}/1m/{symbol}-1m-{d}.zip", 3)
        except RuntimeError: return []
        with zipfile.ZipFile(io.BytesIO(raw)) as z: text = z.read(z.namelist()[0]).decode()
        return [[int(r[0]) // 1000 + 60, float(r[4]), float(r[2]), float(r[3]), float(r[7])] for r in csv.reader(io.StringIO(text)) if r and r[0].isdigit()]

    with ThreadPoolExecutor(16) as ex: got = [r for rows in ex.map(one, days) for r in rows]
    return np.array(got, float) if got else np.empty((0, 5))


def main():
    os.makedirs(OUT, exist_ok=True)
    end = int(time.time()) // 3600 * 3600
    meta = {"end": end, "cols": COLS, "errors": []}
    markets = json.loads(get(f"{HOST}/margin/markets?limit=500")).get("markets") or []
    print("markets", len(markets), json.dumps(markets[0])[:1500])
    meta["markets"] = markets
    try:
        fr = json.loads(get(f"{HOST}/margin/funding_rates/historical")).get("funding_rates") or []
        json.dump([[x["market_ticker"], x["funding_time"], x["funding_rate"], x.get("mark_price")] for x in fr], open(f"{OUT}/funding.json", "w"))
        print("funding prints", len(fr), fr[:2])
    except Exception as e: meta["errors"].append(str(e)[:300]); print(e)
    for m in markets:
        t = m["ticker"]
        try:
            a = candles(t, 60, START, end)
            if len(a): np.savez_compressed(f"{OUT}/h_{t}.npz", a=a)
        except Exception as e: meta["errors"].append(str(e)[:300]); print(e)
    listed = {m["ticker"] for m in markets}
    for name in MINUTE:
        t = f"KX{name}PERP"
        if t not in listed: print("not listed", t); continue
        try:
            a = candles(t, 1, START, end)
            np.savez_compressed(f"{OUT}/m_{t}.npz", a=a.astype(np.float64))
            r = binance(BINANCE.get(name, name + "USDT"), START, end)
            np.savez_compressed(f"{OUT}/ref_{t}.npz", a=r)
            print(t, len(a), "minutes;", len(r), "reference bars", flush=True)
        except Exception as e: meta["errors"].append(str(e)[:300]); print(e)
    json.dump(meta, open(f"{OUT}/meta.json", "w"))
    print("errors", len(meta["errors"]), meta["errors"][:5])


if __name__ == "__main__":
    main()
