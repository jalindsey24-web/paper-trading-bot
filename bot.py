#!/usr/bin/env python3
"""Paper trading analysis bot: crypto, metals, energy. PAPER ONLY.

Never places real orders, never needs an account or API key.

Each run:
  1. loads daily prices (Yahoo Finance via yfinance with --live, else data/*.csv)
  2. marks open paper positions to market and closes any that hit stop or target
  3. scores every asset on RSI, support/resistance, trend and cycle context
  4. opens paper trades (long or short) with a 1-100 strength rating and written analysis
  5. saves wallet.json and report.json (read by build_page.py)

Usage:
  python bot.py            # use CSVs in data/
  python bot.py --live     # pull fresh prices from Yahoo Finance (pip install yfinance)
  python bot.py --reset    # start a fresh $10,000 wallet

Not financial advice. A model with simple rules, for learning and paper trading.
"""
import csv, json, math, os, sys, datetime as dt

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
WALLET = os.path.join(HERE, "wallet.json")
REPORT = os.path.join(HERE, "report.json")
START_CASH = 10_000.0
MIN_STRENGTH = 30          # below this, no trade
MAX_ALLOC = 0.25           # most of equity one position may use (at strength 100)

UNIVERSE = [
    # symbol, name, class, max staleness in days before we refuse to trade it
    ("BTC-USD", "Bitcoin", "Crypto", 2),
    ("ETH-USD", "Ether", "Crypto", 2),
    ("SOL-USD", "Solana", "Crypto", 2),
    ("GC=F", "Gold", "Metals", 4),
    ("SI=F", "Silver", "Metals", 4),
    ("HG=F", "Copper", "Metals", 4),
    ("CL=F", "WTI crude oil", "Energy", 4),
]

# ---------------------------------------------------------------- data

def load_csv(sym):
    p = os.path.join(DATA, f"{sym}.csv")
    if not os.path.exists(p):
        return None
    rows = []
    with open(p) as f:
        for r in csv.DictReader(f):
            rows.append((dt.date.fromisoformat(r["date"]), float(r["high"]), float(r["low"]), float(r["close"])))
    rows.sort()
    return rows


def load_live(sym):
    import yfinance as yf  # only needed with --live
    df = yf.download(sym, period="1y", interval="1d", progress=False, auto_adjust=False)
    if df is None or df.empty:
        return None
    if hasattr(df.columns, "levels"):
        df.columns = df.columns.get_level_values(0)
    rows = [(i.date(), float(r["High"]), float(r["Low"]), float(r["Close"])) for i, r in df.iterrows()]
    with open(os.path.join(DATA, f"{sym}.csv"), "w") as f:  # cache for offline runs
        f.write("date,high,low,close\n")
        for d, h, l, c in sorted(rows, reverse=True):
            f.write(f"{d},{h},{l},{c}\n")
    return rows

# ---------------------------------------------------------------- indicators

def rsi(closes, n=14):
    if len(closes) <= n:
        return None
    gains = [max(closes[i] - closes[i - 1], 0) for i in range(1, len(closes))]
    losses = [max(closes[i - 1] - closes[i], 0) for i in range(1, len(closes))]
    ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n
    for g, l in zip(gains[n:], losses[n:]):  # Wilder smoothing
        ag, al = (ag * (n - 1) + g) / n, (al * (n - 1) + l) / n
    return 100.0 if al == 0 else 100 - 100 / (1 + ag / al)


def weekly_closes(rows):
    out, last = [], None
    for d, _, _, c in rows:
        k = d.isocalendar()[:2]
        if k != last:
            out.append(c); last = k
        else:
            out[-1] = c
    return out


def sma(xs, n):
    return sum(xs[-n:]) / n if len(xs) >= n else None


def atr(rows, n=14):
    trs = []
    for i in range(1, len(rows)):
        _, h, l, _ = rows[i]; pc = rows[i - 1][3]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return sum(trs[-n:]) / min(n, len(trs))


def levels(rows, a, k=4):
    """Support/resistance from swing highs/lows (k bars each side), clustered within 0.75 ATR.
    Returns [(price, touches, last_date)] sorted by price."""
    piv = []
    for i in range(k, len(rows) - k):
        h, l = rows[i][1], rows[i][2]
        if h == max(r[1] for r in rows[i - k:i + k + 1]):
            piv.append((h, rows[i][0]))
        if l == min(r[2] for r in rows[i - k:i + k + 1]):
            piv.append((l, rows[i][0]))
    piv += [(max(r[1] for r in rows), None), (min(r[2] for r in rows), None)]  # range extremes
    piv.sort(key=lambda x: x[0])
    clusters = []
    for p, d in piv:
        if clusters and p - clusters[-1]["hi"] <= 0.75 * a and p - clusters[-1]["ps"][0] <= 1.5 * a:
            c = clusters[-1]; c["ps"].append(p); c["hi"] = p
            if d and (c["last"] is None or d > c["last"]): c["last"] = d
        else:
            clusters.append({"ps": [p], "hi": p, "last": d})
    return [(sum(c["ps"]) / len(c["ps"]), len(c["ps"]), c["last"]) for c in clusters]

# ---------------------------------------------------------------- cycle context

BTC_HALVINGS = [dt.date(2012, 11, 28), dt.date(2016, 7, 9), dt.date(2020, 5, 11), dt.date(2024, 4, 20)]
# (peak date, peak, bottom date, bottom) for past cycles, approximate daily closes
BTC_CYCLES = [
    (dt.date(2013, 12, 4), 1150, dt.date(2015, 1, 14), 172),
    (dt.date(2017, 12, 17), 19_500, dt.date(2018, 12, 15), 3_200),
    (dt.date(2021, 11, 10), 67_500, dt.date(2022, 11, 21), 15_600),
]
BTC_LAST_PEAK = (dt.date(2025, 10, 6), 124_700)  # assumption: approx all-time-high close, Oct 2025


def cycle_context(sym, today, price):
    """Returns (score in [-1, 1], text)."""
    if sym in ("BTC-USD", "ETH-USD", "SOL-USD"):
        pk_d, pk = BTC_LAST_PEAK
        days_since_peak = (today - pk_d).days
        days_since_halving = (today - BTC_HALVINGS[-1]).days
        past = [((b - p).days, 1 - bl / pv) for p, pv, b, bl in BTC_CYCLES]
        lo, hi = min(d for d, _ in past), max(d for d, _ in past)
        win_lo, win_hi = pk_d + dt.timedelta(days=lo), pk_d + dt.timedelta(days=hi)
        dd_now = 1 - price / pk if sym == "BTC-USD" else None
        txt = (f"Bitcoin is {days_since_halving} days past the April 2024 halving and {days_since_peak} days past the "
               f"October 2025 cycle peak. The last three bear markets bottomed {lo} to {hi} days after their peaks "
               f"(drawdowns of {min(x for _, x in past):.0%} to {max(x for _, x in past):.0%}), which put the "
               f"historical bottom window at {win_lo:%b %d} to {win_hi:%b %d, %Y}.")
        if dd_now is not None:
            txt += f" BTC is {dd_now:.0%} below its peak, shallower than past bear markets."
        if today > win_hi:
            txt += " We are past that window, so the cycle leans toward a bottoming zone, but a shallower bear could still extend lower."
            score = 0.35
        elif today >= win_lo:
            txt += " We are inside the window, which historically favours accumulation over fresh shorts."
            score = 0.5
        else:
            txt += " We are before the window, so the cycle still favours the bear trend."
            score = -0.4
        if sym != "BTC-USD":
            txt += " Altcoins follow Bitcoin's cycle with higher beta, so this read applies with less confidence."
            score *= 0.7
        return score, txt
    if sym == "GC=F":
        m = today.month
        seasonal = 0.3 if m in (12, 1, 2) else (-0.2 if m in (3, 4, 6) else 0.0)
        txt = ("Gold has a well-documented seasonal tailwind from December to February (Indian wedding season, "
               "Lunar New Year buying, year-start allocations). Bigger picture, gold is in a sharp correction from its "
               "January 2026 high near $5,590; after the 2011 parabolic top gold fell about 45% over four years, so "
               "post-blow-off corrections can run long.")
        return seasonal, txt
    if sym in ("SI=F", "HG=F"):
        return 0.0, "Industrial metals track global growth and the dollar; no strong seasonal edge in December."
    if sym == "CL=F":
        return -0.1, "Crude is seasonally soft into winter as refinery runs and driving demand fall."
    return 0.0, ""

# ---------------------------------------------------------------- analysis

def clamp(x, a=-1, b=1):
    return max(a, min(b, x))


def analyse(sym, name, klass, rows, today, max_stale):
    closes = [r[3] for r in rows]
    last_d, price = rows[-1][0], closes[-1]
    stale = (today - last_d).days
    a = atr(rows)
    r_d = rsi(closes)
    r_w = rsi(weekly_closes(rows))
    s20, s50, s100 = sma(closes, 20), sma(closes, 50), sma(closes, 100)
    s50_prev = sum(closes[-60:-10]) / 50 if len(closes) >= 60 else None
    lv = levels(rows, a)
    sup = [l for l in lv if l[0] < price - 0.25 * a]
    res = [l for l in lv if l[0] > price + 0.25 * a]
    s1 = max(sup, key=lambda l: l[0]) if sup else None
    r1 = min(res, key=lambda l: l[0]) if res else None
    hi, lo = max(r[1] for r in rows), min(r[2] for r in rows)
    ret20 = price / closes[-21] - 1 if len(closes) > 21 else 0

    # components in [-1, 1]; positive = long
    c = {}
    c["rsi_d"] = clamp((50 - r_d) / 20) if r_d is not None else 0
    c["rsi_w"] = clamp((50 - r_w) / 20) if r_w is not None else 0
    trend = 0.0
    if s50:
        trend += 0.5 if price > s50 else -0.5
        if s50_prev: trend += 0.5 if s50 > s50_prev else -0.5
    c["trend"] = trend
    d_sup = (price - s1[0]) / a if s1 else 9
    d_res = (r1[0] - price) / a if r1 else 9
    c["levels"] = clamp((d_res - d_sup) / max(d_res + d_sup, 1e-9) * 1.0)  # near support -> +, near resistance -> -
    cyc, cyc_txt = cycle_context(sym, today, price)
    c["cycle"] = cyc
    c["momentum"] = clamp(ret20 / 0.15)
    W = {"rsi_d": 0.20, "rsi_w": 0.15, "trend": 0.25, "levels": 0.20, "cycle": 0.15, "momentum": 0.05}
    score = sum(W[k] * c[k] for k in W)
    side = "long" if score > 0 else "short"
    sgn = 1 if score > 0 else -1
    agree = sum(1 for k in W if c[k] * sgn > 0.1)
    strength = round(clamp(abs(score) * 140 + (agree - 3) * 4, 1, 100))

    # stop and target from levels, ATR fallbacks
    if side == "long":
        stop = (s1[0] - 0.5 * a) if s1 and price - s1[0] < 3 * a else price - 2 * a
        target = r1[0] if r1 else price + 3 * a
    else:
        stop = (r1[0] + 0.5 * a) if r1 and r1[0] - price < 3 * a else price + 2 * a
        target = s1[0] if s1 else price - 3 * a
    risk, reward = abs(price - stop), abs(target - price)
    rr = reward / risk if risk else 0
    notes = []
    if rr < 1.2:
        strength = max(1, strength - 12); notes.append(f"reward to risk is only {rr:.1f}, so strength is cut by 12")
    if stale > max_stale:
        notes.append(f"latest price is {stale} days old, so no trade is opened")

    fmt = (lambda x: f"${x:,.0f}") if price > 500 else (lambda x: f"${x:,.2f}")
    lvl_txt = lambda l: f"{fmt(l[0])} ({l[1]} touch{'es' if l[1] != 1 else ''})"
    rsi_word = lambda v: "oversold" if v < 30 else "weak" if v < 45 else "neutral" if v <= 55 else "strong" if v <= 70 else "overbought"
    parts = [
        f"{name} last traded at {fmt(price)} on {last_d:%b %d}. Daily RSI(14) is {r_d:.0f} ({rsi_word(r_d)}) and weekly RSI is {r_w:.0f} ({rsi_word(r_w)})."
        if r_w is not None else f"{name} last traded at {fmt(price)} on {last_d:%b %d}. Daily RSI(14) is {r_d:.0f} ({rsi_word(r_d)}).",
        f"Price is {'above' if price > s50 else 'below'} its 50-day average ({fmt(s50)}), which is {'rising' if s50_prev and s50 > s50_prev else 'falling'}; "
        f"the 20-day move is {ret20:+.1%}." if s50 else "",
        f"Nearest support is {lvl_txt(s1)}, {d_sup:.1f} ATR below; nearest resistance is {lvl_txt(r1)}, {d_res:.1f} ATR above. "
        f"The range in this data is {fmt(lo)} to {fmt(hi)}." if s1 and r1 else f"Range in this data: {fmt(lo)} to {fmt(hi)}.",
        cyc_txt,
    ]
    pro = [k for k in W if c[k] * sgn > 0.1]
    con = [k for k in W if c[k] * sgn < -0.1]
    label = {"rsi_d": "daily RSI", "rsi_w": "weekly RSI", "trend": "trend", "levels": "support/resistance",
             "cycle": "cycle", "momentum": "momentum"}
    verdict = (f"Net read: {side.upper()} at strength {strength}/100. Supporting: {', '.join(label[k] for k in pro) or 'none'}. "
               f"Against: {', '.join(label[k] for k in con) or 'none'}. Stop {fmt(stop)}, target {fmt(target)}, reward to risk {rr:.1f}.")
    if notes:
        verdict += " Note: " + "; ".join(notes) + "."
    return {
        "symbol": sym, "name": name, "class": klass, "price": price, "as_of": str(last_d), "stale_days": stale,
        "rsi_d": r_d, "rsi_w": r_w, "sma20": s20, "sma50": s50, "sma100": s100, "atr": a,
        "support": s1[0] if s1 else None, "resistance": r1[0] if r1 else None,
        "levels": [[round(l[0], 4), l[1]] for l in lv], "range": [lo, hi], "ret20": ret20,
        "components": c, "score": score, "side": side, "strength": strength, "stop": stop, "target": target,
        "rr": rr, "tradeable": stale <= max_stale, "analysis": " ".join(p for p in parts if p), "verdict": verdict,
        "series": [[str(r[0]), r[3]] for r in rows[-120:]],
    }

# ---------------------------------------------------------------- wallet

def new_wallet():
    return {"start_cash": START_CASH, "cash": START_CASH, "positions": [], "closed": [], "equity_history": [], "next_id": 1}


def pnl(p, price):
    return (price - p["entry"]) * p["qty"] if p["side"] == "long" else (p["entry"] - price) * p["qty"]


def equity(w, prices):
    return w["cash"] + sum(p["notional"] + pnl(p, prices.get(p["symbol"], p["entry"])) for p in w["positions"])


def close(w, p, price, reason, when):
    w["cash"] += p["notional"] + pnl(p, price)
    w["positions"].remove(p)
    w["closed"].append({**p, "exit": price, "exit_reason": reason, "closed_at": when, "pnl": pnl(p, price)})


def run(live=False, reset=False, today=None):
    today = today or dt.date.today()
    w = new_wallet() if reset or not os.path.exists(WALLET) else json.load(open(WALLET))
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    data, skipped = {}, []
    unavailable = {}
    try: unavailable = json.load(open(os.path.join(DATA, "_unavailable.json")))
    except Exception: pass
    for sym, name, klass, stale_max in UNIVERSE:
        rows = None
        if live:
            try: rows = load_live(sym)
            except Exception as e: print(f"live fetch failed for {sym}: {e}")
        rows = rows or load_csv(sym)
        if not rows or len(rows) < 60:
            skipped.append({"symbol": sym, "name": name, "class": klass, "reason": unavailable.get(sym, "no recent price history available")}); continue
        data[sym] = analyse(sym, name, klass, rows, today, stale_max)
        data[sym]["_rows"] = rows

    prices = {s: a["price"] for s, a in data.items()}
    # 1) exits: stop or target touched since open, or a strong opposite signal
    for p in list(w["positions"]):
        a = data.get(p["symbol"])
        if not a: continue
        since = [r for r in a["_rows"] if str(r[0]) > p["opened_on"]]
        for d, h, l, c in since:
            hit_stop = (l <= p["stop"]) if p["side"] == "long" else (h >= p["stop"])
            hit_tgt = (h >= p["target"]) if p["side"] == "long" else (l <= p["target"])
            if hit_stop: close(w, p, p["stop"], "stop", str(d)); break
            if hit_tgt: close(w, p, p["target"], "target", str(d)); break
        else:
            if a["tradeable"] and a["side"] != p["side"] and a["strength"] >= 50:
                close(w, p, a["price"], f"signal flipped to {a['side']} ({a['strength']})", now)
    # 2) entries
    eq = equity(w, prices)
    opened = []
    held = {p["symbol"] for p in w["positions"]}
    for sym, a in sorted(data.items(), key=lambda kv: -kv[1]["strength"]):
        if sym in held or not a["tradeable"] or a["strength"] < MIN_STRENGTH: continue
        alloc = eq * MAX_ALLOC * a["strength"] / 100
        alloc = min(alloc, w["cash"])
        if alloc < 50: continue
        p = {"id": w["next_id"], "symbol": sym, "name": a["name"], "side": a["side"], "entry": a["price"],
             "qty": alloc / a["price"], "notional": alloc, "stop": a["stop"], "target": a["target"],
             "strength": a["strength"], "opened_at": now, "opened_on": a["as_of"],
             "analysis": a["analysis"], "verdict": a["verdict"]}
        w["next_id"] += 1; w["cash"] -= alloc; w["positions"].append(p); opened.append(p["id"])
    eq = equity(w, prices)
    w["equity_history"].append([now, round(eq, 2)])
    json.dump(w, open(WALLET, "w"), indent=1)

    for a in data.values(): a.pop("_rows", None)
    report = {"generated": now, "today": str(today), "equity": eq, "cash": w["cash"], "start_cash": w["start_cash"],
              "opened_this_run": opened, "positions": [{**p, "mark": prices.get(p["symbol"]), "upnl": pnl(p, prices.get(p["symbol"], p["entry"]))} for p in w["positions"]],
              "closed": w["closed"], "assets": list(data.values()), "skipped": skipped,
              "equity_history": w["equity_history"], "settings": {"min_strength": MIN_STRENGTH, "max_alloc": MAX_ALLOC}}
    json.dump(report, open(REPORT, "w"), indent=1, default=float)
    return report


if __name__ == "__main__":
    r = run(live="--live" in sys.argv, reset="--reset" in sys.argv)
    print(f"Equity ${r['equity']:,.2f}  cash ${r['cash']:,.2f}")
    for a in sorted(r["assets"], key=lambda a: -a["strength"]):
        flag = "" if a["tradeable"] else "  (stale, no trade)"
        print(f"  {a['name']:<14} {a['side']:<5} strength {a['strength']:>3}  RSI {a['rsi_d']:.0f}  price {a['price']:,.2f}{flag}")
    for p in r["positions"]:
        print(f"  OPEN #{p['id']} {p['side']} {p['name']} @ {p['entry']:,.2f} stop {p['stop']:,.2f} target {p['target']:,.2f} strength {p['strength']}")
