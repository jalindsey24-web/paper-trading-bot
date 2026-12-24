#!/usr/bin/env python3
"""Market data for vibe_trading.py (Dec 24 2026), fetched inside GitHub Actions and saved compactly in data/vibe/.
All public and free: Binance USDT perpetuals from data.binance.vision, stablecoin supply from DefiLlama.
  h1_<COIN>.npz   hourly bars since 2020: t (hours since epoch), o h l c, usd volume, taker-buy share; funding times and rates
  oi_<COIN>.npz   BTC/ETH/SOL, 5-minute positioning: t (minutes), open interest in USD, top-trader / all-account long-short, taker ratio
  m1_<COIN>.npz   BTC/ETH/SOL, last 75 days of 1-minute bars with taker-buy share
  stable.json     total USD stablecoin supply per day
RESEARCH ONLY."""
import datetime as dt, io, json, os, sys, zipfile
from concurrent.futures import ThreadPoolExecutor
import numpy as np, pandas as pd
from perps_freqtrade import _get

HERE = os.path.dirname(os.path.abspath(__file__)); OUT = os.path.join(HERE, "data", "vibe")
B = "https://data.binance.vision/data/futures/um"
# every crypto perpetual Kalshi lists (kalshi_perp_markets.json)
COINS = {k: k + "USDT" for k in "AAVE ADA BCH BNB BTC DOGE ETH HYPE LINK LTC NEAR SOL SUI UNI VVV WLD XRP ZEC".split()} | {"KSHIB": "1000SHIBUSDT"}
NOW = dt.datetime.now(dt.timezone.utc)
MONTHS = pd.period_range("2020-01", NOW.strftime("%Y-%m"), freq="M").strftime("%Y-%m").tolist()
DAYS = [f"{NOW:%Y-%m}-{d:02d}" for d in range(1, NOW.day)]


def table(url):
    raw = _get(url)
    if raw is None: return None
    z = zipfile.ZipFile(io.BytesIO(raw)); return pd.read_csv(z.open(z.namelist()[0]), header=None, low_memory=False)


def klines(ex, s, tf, months, days):
    u = [f"{B}/monthly/klines/{s}/{tf}/{s}-{tf}-{m}.zip" for m in months] + [f"{B}/daily/klines/{s}/{tf}/{s}-{tf}-{d}.zip" for d in days]
    x = pd.concat([t for t in ex.map(table, u) if t is not None]); x = x[pd.to_numeric(x[0], errors="coerce").notna()].astype(float)
    return x.drop_duplicates(0).sort_values(0)


def main():
    os.makedirs(OUT, exist_ok=True)
    with ThreadPoolExecutor(32) as ex:
        for k, s in COINS.items():
            x = klines(ex, s, "1h", MONTHS[:-1], DAYS)
            f = pd.concat([t for t in ex.map(table, [f"{B}/monthly/fundingRate/{s}/{s}-fundingRate-{m}.zip" for m in MONTHS[:-1]]) if t is not None])
            f = f[pd.to_numeric(f[0], errors="coerce").notna()].astype(float).drop_duplicates(0).sort_values(0)
            np.savez_compressed(f"{OUT}/h1_{k}.npz", t=(x[0] // 3600000).astype(np.int32), p=x[[1, 2, 3, 4]].to_numpy(np.float32), v=x[7].to_numpy(np.float32),
                                b=(x[10] / x[7].replace(0, np.nan)).to_numpy(np.float32), ft=(f[0] / 3600000).round().astype(np.int32), fr=f[2].to_numpy(np.float32))
            print(k, len(x), dt.datetime.fromtimestamp(x[0].iloc[0] / 1000, dt.timezone.utc).date(), "funding", len(f), flush=True)
        start = (NOW - dt.timedelta(days=75)).date()
        recent = [str(d.date()) for d in pd.date_range(start, NOW.date() - dt.timedelta(days=1))]
        alld = [str(d.date()) for d in pd.date_range("2020-09-01", NOW.date() - dt.timedelta(days=1))]
        for k in ("BTC", "ETH", "SOL"):
            s = COINS[k]; x = klines(ex, s, "1m", [], recent)
            np.savez_compressed(f"{OUT}/m1_{k}.npz", t=(x[0] // 60000).astype(np.int32), c=x[4].to_numpy(np.float32), v=x[7].to_numpy(np.float32), b=(x[10] / x[7].replace(0, np.nan)).to_numpy(np.float32))
            m = pd.concat([t for t in ex.map(table, [f"{B}/daily/metrics/{s}/{s}-metrics-{d}.zip" for d in alld]) if t is not None])
            m = m[m[0] != "create_time"].drop_duplicates(0).sort_values(0); t = (pd.to_datetime(m[0]).astype("datetime64[ns]").astype("int64") // 60_000_000_000)
            np.savez_compressed(f"{OUT}/oi_{k}.npz", t=t.to_numpy(np.int32), **{n: pd.to_numeric(m[c], errors="coerce").to_numpy(np.float32) for n, c in (("oi", 3), ("top_acct", 4), ("top_pos", 5), ("acct", 6), ("taker", 7))})
            print(k, "1m", len(x), "positioning", len(m), m[0].iloc[0], flush=True)
    try:
        r = json.loads(_get("https://stablecoins.llama.fi/stablecoincharts/all"))
        json.dump({str(int(x["date"]) // 86400): x["totalCirculatingUSD"].get("peggedUSD") for x in r}, open(f"{OUT}/stable.json", "w")); print("stablecoins", len(r))
    except Exception as e: print("stablecoin supply unavailable:", e)


if __name__ == "__main__": main()
