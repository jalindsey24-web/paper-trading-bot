"""Every Kalshi 15-min market vs the live quiet reversal (Mel, Dec 22: "use the same one that actually works but just
find more setups" / "Check all of them including gold and others" / "see if there is a correlation in them swinging").

For each KX*15M series other than BTC/ETH/SOL (already tested) and the multi-coin ones: the last DAYS days of settled
markets, the underlying's 1-minute prices (Coinbase for coins it lists, else Yahoo), and the live rule unchanged:
fade a 15-min move of 1.5+ typical moves when the last hour is quiet (60m/1d typical-move ratio <= 0.90), first such
minute 2-12, buy the other side at its real Kalshi ask if 25-75c, hold to settlement, taker fee + 1c slip.
Reported per market for: quiet only; + low volume (where the underlying has volume); + Asia hours; full live rule.
Correlation: how often each market settles the same way as BTC in the same window, and the correlation of its
15-min moves with BTC's. Research only: no orders. Output fifteen_allmarkets.json."""
import json, math, re, time, urllib.request, datetime as dt, concurrent.futures as cf
import fifteen as F, fifteen_rr3 as M

DAYS = 28
SKIP = {"KXBTC15M", "KXETH15M", "KXSOL15M", "KXCRYPTOCOMP15M", "KXCRYPTOLEAD15M"}
YAHOO = {"KXGOLD15M": "GC=F", "KXSILVER15M": "SI=F", "KXCOPPER15M": "HG=F", "KXPLATINUM15M": "PL=F", "KXPALLADIUM15M": "PA=F",
         "KXWTI15M": "CL=F", "KXBRENT15M": "BZ=F", "KXNATGAS15M": "NG=F", "KXCOFFEE15M": "KC=F", "KXDJIA15M": "^DJI",
         "KXINX15M": "^GSPC", "KXNDQ15M": "^NDX", "KX10YRRATE15M": "^TNX", "KX5YRRATE15M": "^FVX", "KX30YRRATE15M": "^TYX",
         "KX2YRRATE15M": "2YY=F", "KXEURUSD15M": "EURUSD=X", "KXGBPUSD15M": "GBPUSD=X", "KXAUDUSD15M": "AUDUSD=X",
         "KXBNB15M": "BNB-USD", "KXTON15M": "TON11419-USD", "KXHYPE15M": "HYPE32196-USD"}
COINBASE = {"KXADA15M": "ADA-USD", "KXBCH15M": "BCH-USD", "KXDOGE15M": "DOGE-USD", "KXXRP15M": "XRP-USD", "KXNEAR15M": "NEAR-USD",
            "KXZEC15M": "ZEC-USD", "KXBTC15M": "BTC-USD", "KXHYPE15M": "HYPE-USD", "KXBNB15M": "BNB-USD", "KXTON15M": "TON-USD"}


def yahoo_sym(series):
    if series in YAHOO: return YAHOO[series]
    m = re.match(r"KXUSD([A-Z]{3})15M", series)
    return f"{m.group(1)}=X" if m else None


def coinbase_bars(prod, days):
    end = dt.datetime.now(dt.timezone.utc).replace(second=0, microsecond=0); out = {}; t = end
    while t > end - dt.timedelta(days=days):
        s = t - dt.timedelta(minutes=300)
        req = urllib.request.Request(f"https://api.exchange.coinbase.com/products/{prod}/candles?granularity=60&start={s.isoformat()}&end={t.isoformat()}",
                                     headers={"Accept": "application/json", "User-Agent": "paper-trading-bot"})
        rows = None
        for k in range(3):
            try:
                with urllib.request.urlopen(req, timeout=15) as r: rows = json.load(r); break
            except urllib.error.HTTPError as e:
                if e.code in (400, 404): return []
                time.sleep(1 + k)
            except Exception: time.sleep(1 + k)
        for ts, _l, _h, _o, c, v, *_ in rows or []: out[int(ts)] = (float(c), float(v))
        t = s; time.sleep(0.1)
    return [(dt.datetime.fromtimestamp(k, dt.timezone.utc), *out[k]) for k in sorted(out)]


def yahoo_bars(sym, days):
    import yfinance as yf
    end = dt.datetime.now(dt.timezone.utc); out = {}
    st = end - dt.timedelta(days=min(days, 29))
    while st < end:
        en = min(st + dt.timedelta(days=7), end)
        try:
            h = yf.Ticker(sym).history(start=st, end=en, interval="1m")
            for ts, c, v in zip(h.index, h["Close"], h["Volume"]):
                if c == c: out[ts.to_pydatetime().astimezone(dt.timezone.utc).replace(second=0, microsecond=0)] = (float(c), float(v or 0))
        except Exception as e: print(sym, "yahoo", e)
        st = en
    return [(k, *out[k]) for k in sorted(out)]


def markets(series, since):
    out, cursor = [], ""
    for _ in range(40):
        try: r = F.get(f"/markets?series_ticker={series}&status=settled&limit=1000" + (f"&cursor={cursor}" if cursor else ""))
        except Exception as e: print(series, e); time.sleep(2); continue
        out += r.get("markets", []); cursor = r.get("cursor") or ""
        oldest = min((m.get("close_time") or "9") for m in r.get("markets", [])) if r.get("markets") else ""
        if not cursor or oldest < since.isoformat(): break
    res = {}
    for m in out:
        if m.get("result") not in ("yes", "no") or not m.get("close_time"): continue
        end = dt.datetime.fromisoformat(m["close_time"].replace("Z", "+00:00"))
        if end >= since: res[end] = m
    return res


def feats(bars, at, t):
    """Underlying features at minute t (last closed bar at or up to 2 min before t)."""
    j = None
    for back in range(3):
        j = at.get(t - dt.timedelta(minutes=1 + back))
        if j is not None: break
    if j is None or j < 200: return None
    cl = [b[1] for b in bars[max(0, j - 1440):j + 1]]
    r = [abs(math.log(b / a)) for a, b in zip(cl[:-1], cl[1:]) if a > 0 and b > 0]
    if len(r) < 120: return None
    r120 = sorted(r[-120:]); r60 = sorted(r[-60:]); rd = sorted(r)
    sig = max(r120[60] * 1.4826, 1e-7)
    j15 = at.get(t - dt.timedelta(minutes=16))
    if j15 is None: return None
    m15 = math.log(bars[j][1] / bars[j15][1])
    vr = r60[30] / max(rd[len(rd) // 2], 1e-9) if rd[len(rd) // 2] > 0 else None
    vols = [b[2] for b in bars[max(0, j - 1439):j + 1]]
    sv = None
    if len(vols) >= 1440 and sum(vols) > 0:
        hv = [sum(vols[len(vols) - 60 * (k + 1):len(vols) - 60 * k]) for k in range(24)]
        med = sorted(hv)[12]; sv = hv[0] / med if med > 0 else None
    return {"sig": sig, "m15": m15, "z": m15 / (sig * math.sqrt(15)), "vr": vr, "sv": sv}


def ask_at(series, m, start, mm):
    t = start + dt.timedelta(minutes=mm)
    for k in range(3):
        try:
            cs = F.get(f"/series/{series}/markets/{m['ticker']}/candlesticks?start_ts={int(start.timestamp())}&end_ts={int(t.timestamp())}&period_interval=1").get("candlesticks", [])
            c = {x.get("end_period_ts"): x for x in cs}.get(int(t.timestamp()))
            if not c: return None
            ya = F.f((c.get("yes_ask") or {}).get("close_dollars")); yb = F.f((c.get("yes_bid") or {}).get("close_dollars"))
            return (ya, yb) if ya and yb is not None else None
        except Exception: time.sleep(1 + k)
    return None


def stat(ps):
    n = len(ps)
    if n < 2: return {"n": n, "avg_c": round(100 * sum(ps) / n, 2) if n else None}
    a = sum(ps) / n; sd = (sum((p - a) ** 2 for p in ps) / (n - 1)) ** 0.5
    return {"n": n, "avg_c": round(100 * a, 2), "t": round(a / (sd / n ** 0.5), 2) if sd > 0 else None,
            "won_pct": round(100 * sum(1 for p in ps if p > 0) / n), "half1_c": round(100 * sum(ps[:n // 2]) / max(1, n // 2), 2),
            "half2_c": round(100 * sum(ps[n // 2:]) / max(1, n - n // 2), 2)}


def run_series(series, since, btc):
    if series in COINBASE:
        bars = coinbase_bars(COINBASE[series], DAYS + 2)
        src = "Coinbase " + COINBASE[series]
    else: bars = []
    if not bars and yahoo_sym(series):
        bars = yahoo_bars(yahoo_sym(series), DAYS + 2); src = "Yahoo " + yahoo_sym(series)
    if not bars: return series, {"error": "no underlying prices"}
    at = {b[0]: i for i, b in enumerate(bars)}
    mk = markets(series, since)
    vols = [m.get("volume_fp") or m.get("volume") or 0 for m in mk.values()]
    out = {"source": src, "markets": len(mk), "median_market_volume": sorted(F.f(v) or 0 for v in vols)[len(vols) // 2] if vols else 0}
    groups = {"quiet": [], "quiet + low volume": [], "quiet + Asia hours": [], "live rule (quiet + low volume + Asia)": []}
    same, tot, mv_x, mv_b = 0, 0, [], []
    for end, m in sorted(mk.items()):
        start = end - dt.timedelta(minutes=15)
        b = btc.get(end)
        if b:
            tot += 1; same += (b["res"] == m["result"])
            fx, fb = feats(bars, at, end), b.get("f")
            if fx and fb: mv_x.append(fx["m15"]); mv_b.append(fb)
        for mm in range(2, 13):
            f = feats(bars, at, start + dt.timedelta(minutes=mm))
            if not f or f["vr"] is None or abs(f["z"]) < 1.5 or f["vr"] > 0.90: continue
            q = ask_at(series, m, start, mm)
            if not q: break
            s = "no" if f["z"] > 0 else "yes"; a = q[0] if s == "yes" else round(1 - q[1], 4)
            if not 0.25 <= a <= 0.75: break
            p, _ = M.hold({"res": m["result"]}, s, a)
            low = f["sv"] is not None and f["sv"] < 1.0; asia = end.hour < 8
            groups["quiet"].append(p)
            if low: groups["quiet + low volume"].append(p)
            if asia: groups["quiet + Asia hours"].append(p)
            if low and asia: groups["live rule (quiet + low volume + Asia)"].append(p)
            break
    out["rule"] = {k: stat(v) for k, v in groups.items()}
    out["same_result_as_btc_pct"] = round(100 * same / tot) if tot else None
    if len(mv_x) > 30:
        ax, ab = sum(mv_x) / len(mv_x), sum(mv_b) / len(mv_b)
        cov = sum((x - ax) * (y - ab) for x, y in zip(mv_x, mv_b))
        vx = sum((x - ax) ** 2 for x in mv_x) ** 0.5; vb = sum((y - ab) ** 2 for y in mv_b) ** 0.5
        out["move_corr_with_btc"] = round(cov / (vx * vb), 2) if vx and vb else None
    print(series, out["rule"]["quiet"], out["rule"]["live rule (quiet + low volume + Asia)"], flush=True)
    return series, out


def main():
    now = dt.datetime.now(dt.timezone.utc); since = now - dt.timedelta(days=DAYS)
    allser = sorted(set(re.findall(r"KX[A-Z0-9]*15M", open("kalshi_series.json").read())))
    try:  # refresh the list from Kalshi
        r = F.get("/series?limit=2000"); allser = sorted(set(allser) | {s["ticker"] for s in r.get("series", []) if re.fullmatch(r"KX[A-Z0-9]*15M", s.get("ticker", ""))})
    except Exception as e: print("series list", e)
    bb = coinbase_bars("BTC-USD", DAYS + 2); bat = {b[0]: i for i, b in enumerate(bb)}
    btc = {}
    for end, m in markets("KXBTC15M", since).items():
        f = feats(bb, bat, end); btc[end] = {"res": m["result"], "f": f["m15"] if f else None}
    todo = [s for s in allser if s not in SKIP]
    res = {}
    with cf.ThreadPoolExecutor(4) as ex:
        for s, o in ex.map(lambda s: run_series(s, since, btc), todo): res[s] = o
    allp = {}
    for k in ("quiet", "quiet + low volume", "quiet + Asia hours", "live rule (quiet + low volume + Asia)"):
        pass
    json.dump({"generated": now.strftime("%Y-%m-%d %H:%M UTC"), "days": DAYS, "series": allser, "results": res},
              open("fifteen_allmarkets.json", "w"), indent=1)


if __name__ == "__main__":
    main()
