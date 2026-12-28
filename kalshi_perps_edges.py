"""Edges that come from how Kalshi's own perpetuals are priced (research only, nothing trades).

Input: data/kperps (kalshi_perps_data.py). Every fill crosses Kalshi's real bid/ask one minute after the signal and pays
the entry-tier fee (0.12% taker, 0.02% maker). First two thirds of the history = discovery, last third = holdout.
  A  gap      Kalshi's price drifts away from Binance's: trade it back
  B  maker    rest orders around Binance's price, count a fill only when Kalshi trades THROUGH the order
  C  funding  collect funding: hold the side being paid
  D  closed   moves made while the home market is shut (stocks, indexes, metals): fade or follow them at the reopen
  E  rank     strongest against weakest perps, market neutral
"""
import datetime as dt, glob, json, os, sys
import numpy as np, pandas as pd
from zoneinfo import ZoneInfo

D, TAKER, MAKER = "data/kperps", 0.0012, 0.0002
NY = ZoneInfo("America/New_York")
rows = []


def add(family, name, t, r, span):
    """t = entry times, r = net return per trade on the money traded."""
    t, r = np.asarray(t, float), np.asarray(r, float)
    ok = np.isfinite(r); t, r = t[ok], r[ok]
    if len(r) < 5: return
    cut = span[0] + (span[1] - span[0]) * 2 / 3
    def stat(m):
        x = r[m]
        if len(x) < 3: return dict(n=len(x), bp=None, t=None)
        day = pd.Series(x).groupby((t[m] // 86400).astype(int)).sum()  # trades on one day move together
        mean = day.mean()
        return dict(n=int(len(x)), bp=round(float(x.mean() * 1e4), 1), t=round(float(mean / (day.std() + 1e-12) * len(day) ** .5), 2) if len(day) > 2 else None)
    rows.append(dict(family=family, name=name, disc=stat(t < cut), hold=stat(t >= cut), win=round(float((r > 0).mean()), 3)))


def cols(f, c): return pd.DataFrame(np.load(f)["a"], columns=c)


def minute():
    spreads = {}
    for f in sorted(glob.glob(f"{D}/m_*.npz")):
        tk = os.path.basename(f)[2:-4]; name = tk[2:-4]
        k = cols(f, META["cols"]); ref = cols(f.replace("m_", "ref_"), ["t", "rc", "rh", "rl", "rv"])
        x = k.merge(ref, on="t", how="inner")
        if len(x) < 20000: print(name, "too little overlap", len(k), len(ref)); continue
        idx = np.arange(x.t.iloc[0], x.t.iloc[-1] + 60, 60); x = x.set_index("t").reindex(idx)
        for c in ("bid_c", "ask_c", "rc"): x[c] = x[c].ffill(limit=5)
        bid, ask, rc = x.bid_c.to_numpy(), x.ask_c.to_numpy(), x.rc.to_numpy(); mid = (bid + ask) / 2
        lo, hi = x.px_l.to_numpy(), x.px_h.to_numpy(); t = idx; span = (t[0], t[-1])
        sp = (ask - bid) / mid; ratio = pd.Series(np.log(mid / rc)); base = ratio.rolling(1440, min_periods=300).median().shift(1).to_numpy()
        gap = ratio.to_numpy() - base; scale = np.exp(base)
        q = lambda p: round(float(np.nanpercentile(np.abs(gap), p) * 1e4), 1)
        spreads[name] = dict(spread_bp=round(float(np.nanmedian(sp) * 1e4), 1), spread_p90=round(float(np.nanpercentile(sp, 90) * 1e4), 1), gap50=q(50), gap99=q(99), gap999=q(99.9), usd_per_min=round(float(np.nanmedian(x.volume_usd))), minutes=len(x))
        for th in (10, 20, 30, 50, 80):
            for hold in (30, 240):
                for delay in (0, 1):
                    ts, rs, i = [], [], 0; sig = np.nonzero(np.abs(gap) > th / 1e4)[0]; nxt = 0
                    for s in sig:
                        if s < nxt or s + hold + 2 >= len(gap): continue
                        d = -np.sign(gap[s]); e = s + delay
                        done = np.nonzero(d * gap[s + 1:s + hold + 1] > -th / 4e4)[0]
                        z = s + 1 + (done[0] if len(done) else hold - 1) + delay
                        pe, px = (ask[e], bid[z]) if d > 0 else (bid[e], ask[z])
                        ts.append(t[s]); rs.append(d * (px / pe - 1) - 2 * TAKER); nxt = z + 1
                    add("A gap", f"{name} {th}bp hold{hold} delay{delay}m", ts, rs, span)
        for off in (5, 10, 20, 35, 60):
            for out in ("fair", "taker30"):
                ts, rs = [], []
                for d in (1, -1):
                    px = np.full(len(rc), np.nan); px[1:] = (rc * scale * (1 - d * off / 1e4))[:-1]  # order set on last minute's prices
                    prev = np.r_[np.nan, mid[:-1]]; rests = d * (prev - px) > 0                      # must rest, not cross
                    fill = rests & ((lo < px) if d > 0 else (hi > px)); nxt = 0
                    for s in np.nonzero(fill)[0]:
                        if s < nxt or s + 31 >= len(rc): continue
                        z = s + 30; got = None
                        if out == "fair":
                            for j in range(s + 1, s + 30):
                                tgt = rc[j - 1] * scale[j - 1]
                                if (hi[j] > tgt) if d > 0 else (lo[j] < tgt): got = (j, max(tgt, 0)); break
                        if got: z, p, fee = got[0], got[1], 2 * MAKER
                        else: p, fee = (bid[z] if d > 0 else ask[z]), MAKER + TAKER
                        ts.append(t[s]); rs.append(d * (p / px[s] - 1) - fee); nxt = z + 1
                add("B maker", f"{name} {off}bp out={out}", ts, rs, span)
    return spreads


def hourly():
    H = {os.path.basename(f)[2:-4]: cols(f, META["cols"]).set_index("t") for f in glob.glob(f"{D}/h_*.npz")}
    wide = lambda c: pd.DataFrame({k: v[c] for k, v in H.items()}).sort_index()
    bid, ask = wide("bid_c").ffill(limit=2), wide("ask_c").ffill(limit=2); mid = (bid + ask) / 2; sp = (ask - bid) / mid
    crypto = {f"KX{c}PERP" for c in "AAVE ADA BCH BNB BTC DOGE ETH HYPE LINK LTC NEAR SOL SUI UNI VVV WLD XRP ZEC KSHIB".split()}
    usd = wide("volume_usd"); span = (mid.index[0], mid.index[-1])
    info = {k[2:-4]: dict(first=str(dt.datetime.fromtimestamp(mid[k].first_valid_index(), dt.timezone.utc))[:10], spread_bp=round(float(sp[k].median() * 1e4), 1), usd_day=round(float(usd[k].tail(24 * 14).sum() / 14))) for k in H if mid[k].notna().any()}

    def trade(k, d, a, b, fees=2 * TAKER):
        try: pe, px = (ask.at[a, k], bid.at[b, k]) if d > 0 else (bid.at[a, k], ask.at[b, k])
        except KeyError: return np.nan
        return d * (px / pe - 1) - fees
    # C funding
    fr = pd.DataFrame(json.load(open(f"{D}/funding.json")), columns=["k", "time", "r", "mark"]); fr["t"] = pd.to_datetime(fr.time, utc=True, format="ISO8601").map(lambda z: int(z.timestamp()) // 3600 * 3600); fr["r"] = fr.r.astype(float)
    fsum = {k[2:-4]: dict(prints=len(g), yearly_pct=round(float(g.r.sum() / max((g.t.max() - g.t.min()) / 86400, 1) * 365 * 100), 1), big=int((g.r.abs() > .001).sum())) for k, g in fr.groupby("k")}
    for th in (.0002, .0005, .001, .002):
        for hold in (8, 24, 72):
            for lab, sgn in (("paid side", -1), ("paying side", 1)):
                ts, rs = [], []
                for k, g in fr.groupby("k"):
                    if k not in mid: continue
                    for r, a in zip(g.r, g.t):
                        if abs(r) < th: continue
                        d = sgn * np.sign(r); f = g[(g.t > a) & (g.t <= a + hold * 3600)].r.sum()  # positive = longs pay
                        ts.append(a); rs.append(trade(k, d, a, a + hold * 3600) - d * f)
                add("C funding", f"after a print over {th:.2%}, {lab}, hold {hold}h", ts, rs, span)
    # D moves while the home market is shut; times in New York
    local = {t: dt.datetime.fromtimestamp(t, NY) for t in mid.index}
    at = {(v.date(), v.hour): t for t, v in local.items()}
    groups = {"stocks": [k for k in H if k not in crypto and k[2:-4] not in "GOLD SILVER COPPER PLATINUM PALLADIUM ALUMINUM US500 US2000 USTECH100 GERMANY CHINA ANT SPCX".split() and "FU" not in k[2:-4][-2:] and not k.startswith(("KXUSD", "KXEUR", "KXGBP", "KXAUD"))], "metals": ["KXGOLDPERP", "KXSILVERPERP"], "indexes": ["KXUS500PERP", "KXUSTECH100PERP", "KXUS2000PERP", "KXSPYPERP", "KXQQQPERP"], "crypto": sorted(crypto & set(H))}
    days = sorted({v.date() for v in local.values()})
    for g, ks in groups.items():
        ks = [k for k in ks if k in mid]
        for lab, (h0, h1, hx) in {"overnight 16-09, out 16": (16, 9, 16), "overnight 16-09, out 11": (16, 9, 11), "evening 16-20, out 09": (16, 20, 33), "weekend 16-18/20, out Mon 10": (16, 20, 34)}.items():
            for th in (.005, .01, .02, .04):
                for nm, sgn in (("fade", -1), ("follow", 1)):
                    ts, rs = [], []
                    for i, day in enumerate(days):
                        if day.weekday() > 4: continue
                        if lab.startswith("weekend"):
                            if day.weekday() != 4: continue
                            on, off = day + dt.timedelta(2), day + dt.timedelta(3); a, b, z = at.get((day, 16)), at.get((on, 20)), at.get((off, 10))
                        elif lab.startswith("evening"): a, b, z = at.get((day, 16)), at.get((day, 20)), at.get((day + dt.timedelta(1), 9))
                        else:
                            nd = day + dt.timedelta(3 if day.weekday() == 4 else 1); a, b, z = at.get((day, 16)), at.get((nd, 9)), at.get((nd, hx))
                        if None in (a, b, z): continue
                        mv = mid.loc[b, ks] / mid.loc[a, ks] - 1
                        for k in mv.index[(mv.abs() > th).to_numpy()]: ts.append(b); rs.append(trade(k, sgn * np.sign(mv[k]), b, z))
                    add("D closed", f"{g} {lab} {nm} {th:.1%}", ts, rs, span)
    # E ranking
    for g in ("stocks", "crypto"):
        ks = [k for k in groups[g] if k in mid]; m = mid[ks]
        for look in (4, 24, 72, 168):
            for hold in (24, 72):
                for nm, sgn in (("follow", 1), ("fade", -1)):
                    ts, rs = [], []
                    for a in m.index[::hold]:
                        if a + hold * 3600 not in m.index or a - look * 3600 not in m.index: continue
                        s = (m.loc[a] / m.loc[a - look * 3600] - 1).dropna()
                        if len(s) < 9: continue
                        s = s.sort_values(); q = max(len(s) // 5, 2)
                        r = [trade(k, sgn, a, a + hold * 3600) for k in s.index[-q:]] + [trade(k, -sgn, a, a + hold * 3600) for k in s.index[:q]]
                        ts.append(a); rs.append(np.nanmean(r))
                    add("E rank", f"{g} {nm} past {look}h, hold {hold}h", ts, rs, span)
    return info, fsum


META = json.load(open(f"{D}/meta.json"))
if __name__ == "__main__":
    spreads = minute(); info, fsum = hourly()
    json.dump(dict(rows=rows, spreads=spreads, info=info, funding=fsum), open("kalshi_perps_edges.json", "w"), indent=1)
    print(len(rows), "versions")
    for k, v in spreads.items(): print(k, v)
    print({k: v for k, v in sorted(info.items(), key=lambda z: -z[1]["usd_day"])[:45]})
    print("funding", fsum)
    rank = lambda r: min(r["disc"]["t"] or -9, r["hold"]["t"] or -9)
    for fam in sorted({r["family"] for r in rows}):
        print("\n" + fam)
        for r in sorted((r for r in rows if r["family"] == fam), key=rank, reverse=True)[:12]: print(f"{r['name']:58s} win {r['win']:.0%} disc {r['disc']} hold {r['hold']}")
