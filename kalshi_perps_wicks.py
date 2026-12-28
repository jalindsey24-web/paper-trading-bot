"""Spike catching on Kalshi perpetuals (research only, nothing trades).

Lead from kalshi_perps_edges.py: on gold, an order resting 0.6% away from fair price and sold back at fair made money in both
halves. Here each minute a buy rests `off` under, and a sell `off` over, the PREVIOUS minute's middle price on Kalshi itself
(no outside feed). A fill needs a trade strictly through the order. Exit: an order resting at the pre-spike middle price, or
cross the spread after `mins`. Fees 0.02% resting, 0.12% crossing. Gold and silver are where the idea came from; every other
market is a fresh test of it.
"""
import datetime as dt, glob, json, os, sys, time
import numpy as np, pandas as pd
from kalshi_perps_data import COLS, candles
from kalshi_perps_edges import D, MAKER, TAKER

MORE = """US500 USTECH100 US2000 PLATINUM PALLADIUM COPPER ALUMINUM WTIFU BRENTFU HHGASFU EURUSD USDJPY SPY QQQ NVDA MU INTC AVGO AMD META
SNDK TSLA PLTR ORCL AAPL NFLX GOOGL AMZN MSFT SPCX ANT LTC SUI AAVE UNI WLD VVV BCH KSHIB""".split()
META = json.load(open(f"{D}/meta.json"))


def fetch():
    first = {os.path.basename(f)[2:-4]: int(np.load(f)["a"][0, 0]) for f in glob.glob(f"{D}/h_*.npz")}
    for n in MORE:
        t = f"KX{n}PERP"
        if t not in first or os.path.exists(f"{D}/m_{t}.npz"): continue
        try: np.savez_compressed(f"{D}/m_{t}.npz", a=candles(t, 1, first[t], META["end"])); print("fetched", n, flush=True)
        except Exception as e: print(n, str(e)[:200])


def load(name):
    x = pd.DataFrame(np.load(f"{D}/m_KX{name}PERP.npz")["a"], columns=COLS).set_index("t")
    x = x.reindex(np.arange(x.index[0], x.index[-1] + 60, 60))
    for c in ("bid_c", "ask_c"): x[c] = x[c].ffill(limit=5)
    return x


def run(x, off, mins, stop=None):
    """One position at a time per market. Returns a list of trades."""
    bid, ask, lo, hi = (x[c].to_numpy() for c in ("bid_c", "ask_c", "px_l", "px_h")); mid = (bid + ask) / 2; t = x.index.to_numpy(); vol = x.volume_usd.to_numpy(); out = []
    fair = np.r_[np.nan, mid[:-1]]; prev_ask, prev_bid = np.r_[np.nan, ask[:-1]], np.r_[np.nan, bid[:-1]]
    buy, sell = fair * (1 - off), fair * (1 + off)
    b, s = (lo < buy) & (buy < prev_ask), (hi > sell) & (sell > prev_bid); nxt = 0
    for i in np.nonzero(b | s)[0]:
        if i < nxt or i + mins + 1 >= len(t): continue
        if b[i] and s[i]: out.append((t[i], 0, 0.0, 0, vol[i], fair[i])); nxt = i + 1; continue  # both sides hit in one minute: count nothing
        d = 1 if b[i] else -1; pe = buy[i] if d > 0 else sell[i]; tgt = fair[i]; z = None
        for j in range(i + 1, i + mins + 1):
            if stop and np.isfinite(mid[j]) and d * (mid[j] / pe - 1) < -stop: z, p, fee = j, (bid[j] if d > 0 else ask[j]), MAKER + TAKER; break
            if (hi[j] > tgt) if d > 0 else (lo[j] < tgt): z, p, fee = j, tgt, 2 * MAKER; break
        if z is None: z = i + mins; p, fee = (bid[z] if d > 0 else ask[z]), MAKER + TAKER
        if not np.isfinite(p): continue
        out.append((t[i], d, d * (p / pe - 1) - fee, z - i, vol[i], pe)); nxt = z + 1
    return out


def check():
    """Were the spike prices really on the order book? When a sweep trades down to a price, the best bid must fall there too
    (bid low <= trade low). A print far from the market while the quotes never moved is not a fill a resting order could get."""
    for n in ("GOLD", "SILVER"):
        x = load(n)
        for off in (.0075, .015):
            real, ghost = [], []
            for r in run(x, off, 60):
                if not r[1]: continue
                c = x.loc[r[0]]; d = r[1]; f0 = (x.bid_c.get(r[0] - 60, np.nan) + x.ask_c.get(r[0] - 60, np.nan)) / 2; pe = r[5]
                moved = (c.bid_l <= pe) if d > 0 else (c.ask_h >= pe); (real if moved else ghost).append(r)
                b = lambda v: f"{(v / f0 - 1) * 1e4:+.0f}"
                if off == .015 or n == "GOLD": print(n, off, dt.datetime.fromtimestamp(r[0], dt.timezone.utc).strftime("%a %m-%d %H:%M"), "buy " if d > 0 else "sell", "BOOK MOVED" if moved else "ghost", f"net {r[2] * 1e4:.0f}bp {r[3]}m | bp from fair: trade low {b(c.px_l)} high {b(c.px_h)} close {b(c.px_c)} mean {b(c.px_mean)}; bid low {b(c.bid_l)}; ask high {b(c.ask_h)}; ${c.volume_usd:,.0f}")
            for lab, q in (("book moved", real), ("ghost", ghost)): print("==", n, off, lab, summary(q, (x.index[0], x.index[-1])))


def summary(tr, span):
    tr = [r for r in tr if r[1]]
    if len(tr) < 3: return dict(n=len(tr))
    a = np.array(tr); cut = span[0] + (span[1] - span[0]) * 2 / 3; day = pd.Series(a[:, 2]).groupby((a[:, 0] // 86400).astype(int)).sum()
    h = lambda m: round(float(a[m, 2].mean() * 1e4), 1) if m.any() else None
    return dict(n=len(a), days=len(day), bp=h(a[:, 0] > 0), t=round(float(day.mean() / (day.std() + 1e-12) * len(day) ** .5), 2), win=round(float((a[:, 2] > 0).mean()), 2),
                first=h(a[:, 0] < cut), last=h(a[:, 0] >= cut), worst=round(float(a[:, 2].min() * 1e4)), best_day_share=round(float(day.max() / day.sum()), 2) if day.sum() > 0 else None, sum_pct=round(float(a[:, 2].sum() * 100), 1))


if __name__ == "__main__":
    if "check" in os.environ.get("WICKS", "check"): check(); sys.exit()
    if "--no-fetch" not in sys.argv: fetch()
    names = sorted(os.path.basename(f)[4:-8] for f in glob.glob(f"{D}/m_*.npz")); res = {}; pooled = {}
    for n in names:
        x = load(n); span = (x.index[0], x.index[-1])
        if len(x) < 5000: continue
        for off in (.003, .005, .0075, .01, .015):
            for mins in (15, 60):
                tr = run(x, off, mins); res[f"{n} {off:.2%} {mins}m"] = summary(tr, span)
                g = "origin" if n in ("GOLD", "SILVER") else "fresh"; pooled.setdefault(f"{g} {off:.2%} {mins}m", []).extend(tr)
    print("POOLED"); P = {}
    for k, tr in sorted(pooled.items()): P[k] = summary(tr, (min(r[0] for r in tr), max(r[0] for r in tr))) if tr else {}; print(k, P[k])
    print("\nBY MARKET, 60m")
    for k, v in sorted(res.items()):
        if k.endswith("60m") and v.get("n", 0) >= 8: print(k, v)
    print("\nGOLD AND SILVER TRADES at 0.50% and 0.75%")
    detail = {}
    for n in ("GOLD", "SILVER"):
        x = load(n)
        for off in (.005,):
            for r in run(x, off, 60): print(n, off, dt.datetime.fromtimestamp(r[0], dt.timezone.utc).strftime("%a %m-%d %H:%M"), "buy" if r[1] > 0 else "sell", f"{r[2] * 1e4:.0f}bp after {r[3]}m, ${r[4]:,.0f} traded that minute at {r[5]:.4f}")
    json.dump(dict(pooled=P, markets=res), open("kalshi_perps_wicks.json", "w"), indent=1)
