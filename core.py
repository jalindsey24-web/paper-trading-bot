"""Shared pieces: price data, indicators, market context, and the paper wallet. PAPER ONLY."""
import csv, json, os, datetime as dt
import risk as risk_mod

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")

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
NAMES = {s: n for s, n, _, _ in UNIVERSE}
# the owner's focus from Dec 5 2026: crypto and metals only (indices and oil dropped). Dropped markets' prices are still read, but nothing
# new is opened in them, open paper positions are closed, the backtest leaves them out, and the real account never trades them.
DROPPED = {"CL=F"}

# ---------------------------------------------------------------- data

def load_csv(sym):
    p = os.path.join(DATA, f"{sym}.csv")
    if not os.path.exists(p):
        return None
    with open(p) as f:
        rows = [(dt.date.fromisoformat(r["date"]), float(r["high"]), float(r["low"]), float(r["close"])) for r in csv.DictReader(f)]
    return sorted(rows)


def load_live(sym, period="5y"):
    import yfinance as yf  # only needed for live runs
    df = yf.download(sym, period=period, interval="1d", progress=False, auto_adjust=False)
    if df is None or df.empty:
        return None
    if hasattr(df.columns, "levels"):
        df.columns = df.columns.get_level_values(0)
    df = df.dropna(subset=["High", "Low", "Close"])
    rows = sorted((i.date(), float(r["High"]), float(r["Low"]), float(r["Close"])) for i, r in df.iterrows())
    with open(os.path.join(DATA, f"{sym}.csv"), "w") as f:
        f.write("date,high,low,close\n")
        for d, h, l, c in reversed(rows):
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
    trs = [max(rows[i][1] - rows[i][2], abs(rows[i][1] - rows[i - 1][3]), abs(rows[i][2] - rows[i - 1][3])) for i in range(max(1, len(rows) - n), len(rows))]
    return sum(trs) / len(trs)


def ema(vals, n):
    """Exponential moving average of the last value (seeded with the first n-bar simple average)."""
    if len(vals) < n: return None
    k = 2 / (n + 1); e = sum(vals[:n]) / n
    for v in vals[n:]: e = v * k + e * (1 - k)
    return e


def supertrend(rows, n=10, mult=3.0):
    """Supertrend: an ATR band that trails price and flips side when price closes through it (Mel, Dec 7 2026).
    rows: (date, high, low, close). Returns (direction +1/-1, line, bars since the last flip) for the last row."""
    if len(rows) < n + 2: return None, None, None
    trs = [rows[0][1] - rows[0][2]] + [max(rows[i][1] - rows[i][2], abs(rows[i][1] - rows[i - 1][3]), abs(rows[i][2] - rows[i - 1][3])) for i in range(1, len(rows))]
    a = sum(trs[:n]) / n; up = dn = None; d = 1; since = 0
    for i in range(n, len(rows)):
        a = (a * (n - 1) + trs[i]) / n  # Wilder ATR
        mid = (rows[i][1] + rows[i][2]) / 2
        bu, bd = mid + mult * a, mid - mult * a
        pc = rows[i - 1][3]
        up = bu if up is None or bu < up or pc > up else up
        dn = bd if dn is None or bd > dn or pc < dn else dn
        nd = 1 if rows[i][3] > up else (-1 if rows[i][3] < dn else d)
        since = 0 if nd != d else since + 1; d = nd
    return d, (dn if d > 0 else up), since


def levels(rows, a, k=4):
    """Support/resistance from swing highs/lows (k bars each side), clustered within 0.75 ATR (max 1.5 ATR wide)."""
    piv = []
    for i in range(k, len(rows) - k):
        h, l = rows[i][1], rows[i][2]
        win = rows[i - k:i + k + 1]
        if h == max(r[1] for r in win): piv.append(h)
        if l == min(r[2] for r in win): piv.append(l)
    piv += [max(r[1] for r in rows), min(r[2] for r in rows)]
    piv.sort()
    cl = []
    for p in piv:
        if cl and p - cl[-1][-1] <= 0.75 * a and p - cl[-1][0] <= 1.5 * a:
            cl[-1].append(p)
        else:
            cl.append([p])
    return [(sum(c) / len(c), len(c)) for c in cl]

# ---------------------------------------------------------------- cycle context

BTC_HALVINGS = [dt.date(2012, 11, 28), dt.date(2016, 7, 9), dt.date(2020, 5, 11), dt.date(2024, 4, 20)]
BTC_CYCLES = [  # (peak date, peak, bottom date, bottom), approximate daily closes
    (dt.date(2013, 12, 4), 1150, dt.date(2015, 1, 14), 172),
    (dt.date(2017, 12, 17), 19_500, dt.date(2018, 12, 15), 3_200),
    (dt.date(2021, 11, 10), 67_500, dt.date(2022, 11, 21), 15_600),
    (dt.date(2025, 10, 6), 124_700, None, None),  # assumption: approx Oct 2025 all-time-high close
]


def cycle_context(sym, today, price):
    """(score in [-1, 1], text). Uses only cycles whose peak is before `today`, so backtests don't peek."""
    if sym in ("BTC-USD", "ETH-USD", "SOL-USD"):
        done = [c for c in BTC_CYCLES if c[2] and c[2] < today]
        peaks = [c for c in BTC_CYCLES if c[0] <= today]
        halv = [h for h in BTC_HALVINGS if h <= today]
        if not done or not peaks or not halv:
            return 0.0, ""
        pk_d, pk = peaks[-1][0], peaks[-1][1]
        if peaks[-1][2] and peaks[-1][2] < today:  # last peak already bottomed: early bull phase
            d = (today - halv[-1]).days
            return (0.4 if d < 550 else -0.2), f"Bitcoin is {d} days past its last halving; past cycles peaked 525 to 550 days after a halving."
        past = [((b - p).days, 1 - bl / pv) for p, pv, b, bl in done]
        lo, hi = min(d for d, _ in past), max(d for d, _ in past)
        since = (today - pk_d).days
        txt = (f"Bitcoin is {(today - halv[-1]).days} days past its last halving and {since} days past the cycle peak. "
               f"Past bear markets bottomed {lo} to {hi} days after their peaks, down {min(x for _, x in past):.0%} to {max(x for _, x in past):.0%}.")
        if since > hi: score, txt = 0.35, txt + " We are past that window: the cycle leans toward a bottoming zone, though it can run longer."
        elif since >= lo: score, txt = 0.5, txt + " We are inside that window, which historically favoured accumulation."
        else: score, txt = -0.4, txt + " We are before that window, so the cycle still favours the bear trend."
        if sym != "BTC-USD":
            score *= 0.7; txt += " Altcoins follow Bitcoin's cycle with higher beta."
        return score, txt
    if sym == "GC=F":
        m = today.month
        s = 0.3 if m in (12, 1, 2) else (-0.2 if m in (3, 4, 6) else 0.0)
        return s, "Gold tends to be seasonally strong from December to February." if s > 0 else "No strong seasonal tilt for gold this month."
    if sym == "CL=F":
        return -0.1, "Crude is seasonally soft into winter."
    return 0.0, ""


def context(sym, rows, today):
    """Everything a strategy might read about one asset as of the last row."""
    wk = {}
    for r in rows[-420:]: wk[(r[0].isocalendar()[0], r[0].isocalendar()[1]) if hasattr(r[0], "isocalendar") else str(r[0])[:7]] = r[3]
    wcl = [wk[k] for k in sorted(wk)][:-1]  # completed weeks only
    weekly = None
    if len(wcl) >= 40:
        s10, s40 = sum(wcl[-10:]) / 10, sum(wcl[-40:]) / 40
        weekly = 1 if wcl[-1] > s40 and wcl[-1] > s10 else -1 if wcl[-1] < s40 and wcl[-1] < s10 else 0
    rows = rows[-260:]
    closes = [r[3] for r in rows]
    price = closes[-1]
    a = atr(rows)
    c = {"symbol": sym, "name": NAMES.get(sym, sym), "price": price, "as_of": rows[-1][0], "atr": a,
         "rsi": rsi(closes[-120:]), "rsi2": rsi(closes[-30:], 2), "rsi_w": rsi(weekly_closes(rows)),
         "sma5": sma(closes, 5), "sma20": sma(closes, 20), "sma50": sma(closes, 50), "sma200": sma(closes, 200),
         "sma50_prev": sum(closes[-60:-10]) / 50 if len(closes) >= 60 else None,
         "close3": closes[-4] if len(closes) > 4 else None, "weekly_trend": weekly,
         "ema5": ema(closes, 5), "ema9": ema(closes, 9), "ema20": ema(closes, 20), "ema200": ema(closes, 200),
         **dict(zip(("st_dir", "st_line", "st_age"), supertrend(rows))),
         "ret20": price / closes[-21] - 1 if len(closes) > 21 else 0,
         "ret21": price / closes[-22] - 1 if len(closes) > 22 else 0,
         "ret63": price / closes[-64] - 1 if len(closes) > 64 else None,
         "ret126": price / closes[-127] - 1 if len(closes) > 127 else None,
         "ret252": price / closes[-253] - 1 if len(closes) > 252 else None,
         "vol60": (sum((closes[i] / closes[i - 1] - 1) ** 2 for i in range(len(closes) - 60, len(closes))) / 60) ** 0.5 if len(closes) > 61 else None,
         "hi20": max(r[1] for r in rows[-21:-1]), "lo20": min(r[2] for r in rows[-21:-1]),
         "hi55": max(r[1] for r in rows[-56:-1]), "lo55": min(r[2] for r in rows[-56:-1])}
    lv = levels(rows[-180:], a)
    sup = [l for l in lv if l[0] < price - 0.25 * a]
    res = [l for l in lv if l[0] > price + 0.25 * a]
    c["support"] = max(sup) if sup else None
    c["resistance"] = min(res) if res else None
    c["cycle"], c["cycle_txt"] = cycle_context(sym, today, price)
    if sym.endswith("-USD"):  # crypto Fear & Greed (Solana sentiment strategy, Dec 7)
        try:
            import fear_greed
            c["fng"] = fear_greed.on(rows[-1][0])
        except Exception:
            c["fng"] = None
    try:
        import market_structure
        c["structure"], c["structure_txt"] = market_structure.read(rows, a, fmt)
        if sym.endswith("-USD"):  # crypto bottom/top-zone readings, information only (the owner, Dec 6)
            import onchain
            z, zt = onchain.reading(sym, price, c["sma200"])
            c["structure"].update(z)
            if zt: c["structure_txt"] = (c["structure_txt"] + " " + zt).strip()
        if c.get("st_dir"):  # Supertrend (10, 3) on the daily chart (Mel, Dec 7)
            c["structure"]["supertrend_1d"] = "up" if c["st_dir"] > 0 else "down"
            c["structure_txt"] += (f" Daily Supertrend: {'up' if c['st_dir'] > 0 else 'down'} for {c['st_age'] + 1} days, line at {fmt(c['st_line'], price)}.")
        if os.environ.get("NO_LEARNING") != "1" and os.path.exists(os.path.join(HERE, "intraday.json")):  # live runs only
            it = json.load(open(os.path.join(HERE, "intraday.json"))).get(sym)
            if it:
                c["structure"].update({"supertrend_4h": it["st_4h"], "supertrend_1h": it["st_1h"], "move_24h": it["move_24h"]})
                c["structure_txt"] += (f" Lower timeframes ({it['as_of']}): 4h Supertrend {it['st_4h']}, 1h {it['st_1h']}, "
                                       f"{it['move_24h']:+.1%} in 24h" + (f", last 4h break of structure {it['bos_4h']}" if it.get("bos_4h") not in (None, "none") else "") + "."
                                       + (" " + it["liq_txt"] if it.get("liq_txt") else ""))
                c["structure"]["zones"] = it.get("zones")
    except Exception as e:  # description only; never block a run
        c["structure"], c["structure_txt"] = {}, ""
    import patterns
    c["pattern"] = patterns.BOOK.lookup(sym, rows[-1][0]) if patterns.BOOK else None
    return c


def fmt(x, ref=None):
    ref = ref if ref is not None else x
    return "—" if x is None else (f"${x:,.0f}" if abs(ref) >= 500 else f"${x:,.2f}")

# ---------------------------------------------------------------- wallet

RISK_PER_TRADE = 0.01   # lose 1% of equity at the stop, scaled by strength (0.5x to 1.5x)
MAX_NOTIONAL = 0.30     # one position uses at most 30% of equity
MIN_STRENGTH = 30
INVALIDATE = True      # close a trade early when its re-scored setup disappears, flips, or strength drops below INVALID_BELOW
INVALID_BELOW = 15
# EXIT_MODE "wobble": close on any of: strategy exit rule, no signal now, flip, strength < INVALID_BELOW (the Dec 5 rule).
# EXIT_MODE "invalid": the owner's Dec 6 rule, "only get rid of the trade if the setup is no longer valid": close only when
#   the strategy's own trend votes turn against the position (core signal flipped), plus the protective stop (and the
#   quick wallet's profit target). Neutral days, small strength dips and Bitcoin-filter skips no longer close a trade.
# EXIT_MODE "invalid_plus": "invalid" plus the strategy's exit rule (for trend: price under the 50-day AND 3-month momentum down).
EXIT_MODE = "invalid"  # the owner chose this on Dec 6; it beat "wobble" after fees (trend_lev +434% vs +313%)
# Active-management switches (Mel, Dec 7 2026: "can these be managed more actively"). All off = the Dec 6 rules.
# manage.py backtests each one; only switches that pass get turned on here.
MANAGE = {"daily_reopen": False,  # close every trade each day and re-open it fresh if the setup still holds
          "resize": False,        # each day resize open trades to today's strength (fees only on the change)
          "trail": None,          # tighter trailing stop, in ATRs (replaces a wider strategy trail)
          "partial_r": None,      # take half off at this many R and move the stop to break-even
          "fast_ma": None,        # exit when price closes back through this moving average (e.g. "sma20"), and wait to re-enter until it is back on the right side
          "shock_atr": None,      # exit when the last 3 days moved this many ATRs against the trade
          "early": None,          # earlier trend detection in the trend votes: "fast" (faster set) or "mix" (both sets)
          "st_exit": False,       # exit when the daily Supertrend flips against the trade
          "st_filter": False,     # only enter when the daily Supertrend agrees
          "asset_filters": {},
          "ema_filter": None,     # entry only when EMAs agree: "200" price vs 200 EMA, "20", "5x20" 5 EMA vs 20 EMA, "stack" 5>20>200 (Mel, Dec 7)
          "ema_exit": None,       # exit on "5x20" cross against or a close through the "20" EMA
          "be_r": None,           # move the stop to break-even once the trade has been this many R in profit (Mel, Dec 7)
          "lock_r": None,         # (at_R, lock_R): once at_R in profit, stop locks lock_R of profit
          "tight_r": None,        # (at_R, atr): once at_R in profit, trail tighter at this many ATRs
          "trim_r": None}         # ((R1, R2, ...), frac): take frac of the original size off at each R level (scale out)        # (at_R, atr): once at_R in profit, trail tighter at this many ATRs       # exit on "5x20" cross against or a close through the "20" EMA    # per-asset entry filters {symbol: [weekly | structure_agree | bos_agree | structure_against]} (Mel, Dec 7: use a pass only on the asset it helped)
FEES = {}  # per-side cost as a fraction of notional, by symbol; the backtest sets it so churn is charged


def new_wallet(cash=10_000.0):
    return {"start_cash": cash, "cash": cash, "positions": [], "closed": [], "equity_history": [], "next_id": 1}


def pnl(p, price):
    return (price - p["entry"]) * p["qty"] if p["side"] == "long" else (p["entry"] - price) * p["qty"]


def margin(p):
    return p.get("margin", p["notional"])  # cash tied up; equals notional when unleveraged


def equity(w, prices):
    return w["cash"] + sum(margin(p) + max(pnl(p, prices.get(p["symbol"], p["entry"])), -margin(p)) for p in w["positions"])


def close(w, p, price, reason, when):
    liq = p.get("liquidation")
    if liq and ((p["side"] == "long" and price <= liq) or (p["side"] == "short" and price >= liq)):
        reason = f"liquidated (gapped past {reason})"
    r = max(pnl(p, price), -margin(p))  # an isolated-margin position can't lose more than its margin
    r -= FEES.get(p["symbol"], 0.0) * p["qty"] * price
    w["cash"] += margin(p) + r
    w["positions"] = [x for x in w["positions"] if x is not p]  # by identity: a split-off half can equal its parent
    w["closed"].append({**p, "exit": price, "exit_reason": reason, "closed_at": str(when), "pnl": r})


def ema_ok(c, d, mode):
    e5, e20, e200, p = c.get("ema5"), c.get("ema20"), c.get("ema200"), c["price"]
    if None in (e5, e20, e200): return True
    if mode == "200": return (p - e200) * d > 0
    if mode == "20": return (p - e20) * d > 0
    if mode == "5x20": return (e5 - e20) * d > 0
    if mode == "stack": return (e5 - e20) * d > 0 and (e20 - e200) * d > 0
    return True


def asset_filter_ok(c, side, filters):
    d = 1 if side == "long" else -1
    st = c.get("structure") or {}
    smap = {"bullish": 1, "bearish": -1}
    for f in filters:
        if f == "weekly" and c.get("weekly_trend") != d: return False
        if f == "structure_agree" and smap.get(st.get("structure")) != d: return False
        if f == "bos_agree" and {"up": 1, "down": -1}.get(st.get("last_bos")) != d: return False
        if f == "structure_against" and smap.get(st.get("structure")) != -d: return False
    return True


USE_STRATEGY_MANAGE = True  # research turns this off to test one switch on every strategy


def step(w, strategy, ctxs, bars_since, now, record=True):
    """Runs _step with the strategy's own adopted management switches (strategy.manage) layered over MANAGE."""
    saved = dict(MANAGE)
    if USE_STRATEGY_MANAGE: MANAGE.update(getattr(strategy, "manage", {}) or {})
    try:
        return _step(w, strategy, ctxs, bars_since, now, record)
    finally:
        MANAGE.clear(); MANAGE.update(saved)


def _step(w, strategy, ctxs, bars_since, now, record=True):
    """One run of a strategy on a wallet.
    ctxs: {sym: context}; bars_since(sym, date_str) -> rows after that date (for stop/target checks)."""
    prices = {s: c["price"] for s, c in ctxs.items()}
    b = ctxs.get("BTC-USD")  # Bitcoin's 50-day trend, for rules where Bitcoin leads the other coins
    btc_trend = (1 if b["price"] > b["sma50"] else -1) if b and b.get("sma50") else 0
    for c in ctxs.values(): c["btc_trend"] = btc_trend
    for p in list(w["positions"]):
        c = ctxs.get(p["symbol"])
        if not c: continue
        done = False
        for d, h, l, _ in bars_since(p["symbol"], p["last_checked"]):
            if str(d) == str(p["opened_at"])[:10]: continue  # entry day's bar includes moves from before the entry
            recheck = str(d) == p["last_checked"]  # same bar seen on an earlier run: check stops, don't trail again
            if p["side"] == "long" and l <= p["stop"]: close(w, p, min(p["stop"], h), "stop", d); done = True; break
            if p["side"] == "short" and h >= p["stop"]: close(w, p, max(p["stop"], l), "stop", d); done = True; break
            if p.get("target") and ((p["side"] == "long" and h >= p["target"]) or (p["side"] == "short" and l <= p["target"])):
                close(w, p, p["target"], "target", d); done = True; break
            if MANAGE["partial_r"] and not p.get("partial_done") and not recheck:
                r0 = p.get("risk0") or abs(p["entry"] - p["stop"])
                tp = p["entry"] + MANAGE["partial_r"] * r0 if p["side"] == "long" else p["entry"] - MANAGE["partial_r"] * r0
                if (p["side"] == "long" and h >= tp) or (p["side"] == "short" and l <= tp):
                    half = {**p, "qty": p["qty"] / 2, "notional": p["notional"] / 2, "margin": margin(p) / 2}
                    p["qty"] /= 2; p["notional"] /= 2; p["margin"] = margin(p) / 2
                    w["positions"].append(half); close(w, half, tp, f"partial profit at {MANAGE['partial_r']}R", d)
                    p["partial_done"] = True
                    p["stop"] = max(p["stop"], p["entry"]) if p["side"] == "long" else min(p["stop"], p["entry"])
            if MANAGE["trim_r"] and not recheck:
                levels, frac = MANAGE["trim_r"]
                r0 = p.get("risk0") or abs(p["entry"] - p["stop"])
                p.setdefault("qty0", p["qty"])
                while r0 > 0 and p.get("trims", 0) < len(levels):
                    lvl = levels[p.get("trims", 0)]
                    tp = p["entry"] + lvl * r0 if p["side"] == "long" else p["entry"] - lvl * r0
                    if not ((p["side"] == "long" and h >= tp) or (p["side"] == "short" and l <= tp)): break
                    p["trims"] = p.get("trims", 0) + 1
                    cut = p["qty0"] * frac
                    if cut >= p["qty"] * 0.999:
                        close(w, p, tp, f"last trim at {lvl}R", d); done = True; break
                    f_ = cut / p["qty"]
                    part = {**p, "qty": cut, "notional": p["notional"] * f_, "margin": margin(p) * f_}
                    p["qty"] -= cut; p["notional"] *= (1 - f_); p["margin"] = margin(p) * (1 - f_)
                    w["positions"].append(part); close(w, part, tp, f"trim at {lvl}R", d)
                if done: break
            trail = p.get("trail_atr")
            if MANAGE["trail"]: trail = min(trail or 99, MANAGE["trail"])
            if trail and not recheck:  # trailing stop for trend trades
                k = trail * c["atr"]
                p["stop"] = max(p["stop"], h - k) if p["side"] == "long" else min(p["stop"], l + k)
            if (MANAGE["be_r"] or MANAGE["lock_r"] or MANAGE["tight_r"]) and not recheck:  # profit-triggered stops
                r0 = p.get("risk0") or abs(p["entry"] - p.get("stop0", p["stop"])) or 0
                if r0 > 0:
                    sd = 1 if p["side"] == "long" else -1
                    fav = ((h - p["entry"]) if sd > 0 else (p["entry"] - l)) / r0
                    p["best_r"] = max(p.get("best_r", 0), fav)
                    lv = None
                    if MANAGE["be_r"] and p["best_r"] >= MANAGE["be_r"]: lv = p["entry"]
                    if MANAGE["lock_r"] and p["best_r"] >= MANAGE["lock_r"][0]: lv = p["entry"] + sd * MANAGE["lock_r"][1] * r0
                    if lv is not None: p["stop"] = max(p["stop"], lv) if sd > 0 else min(p["stop"], lv)
                    if MANAGE["tight_r"] and p["best_r"] >= MANAGE["tight_r"][0] and c.get("atr"):
                        k2 = MANAGE["tight_r"][1] * c["atr"]
                        p["stop"] = max(p["stop"], h - k2) if sd > 0 else min(p["stop"], l + k2)
        if done: continue
        p["last_checked"] = str(c["as_of"])
        why = strategy.exit(p, c) if EXIT_MODE != "invalid" else None
        if not why and MANAGE["fast_ma"] and c.get(MANAGE["fast_ma"]):
            ma = c[MANAGE["fast_ma"]]
            if (p["side"] == "short" and c["price"] > ma) or (p["side"] == "long" and c["price"] < ma):
                why = f"price closed back through the {MANAGE['fast_ma']} (fast exit)"
        if not why and MANAGE["st_exit"] and c.get("st_dir") and c["st_dir"] != (1 if p["side"] == "long" else -1):
            why = "daily Supertrend flipped against the trade"
        if not why and MANAGE["ema_exit"] and c.get("ema20") and c.get("ema5"):
            d = 1 if p["side"] == "long" else -1
            if MANAGE["ema_exit"] == "5x20" and (c["ema5"] - c["ema20"]) * d < 0: why = "5 EMA crossed the 20 EMA against the trade"
            if MANAGE["ema_exit"] == "20" and (c["price"] - c["ema20"]) * d < 0: why = "closed through the 20 EMA"
        if not why and MANAGE["shock_atr"] and c.get("close3") and c.get("atr"):
            mv = (c["price"] - c["close3"]) / c["atr"]
            if (p["side"] == "short" and mv >= MANAGE["shock_atr"]) or (p["side"] == "long" and -mv >= MANAGE["shock_atr"]):
                why = f"sharp move against the trade ({abs(mv):.1f} ATR in 3 days)"
                w.setdefault("cooldown", {})[p["symbol"]] = (p["side"], str(c["as_of"])[:10])
        if not why and MANAGE["daily_reopen"] and str(c["as_of"])[:10] != str(p["opened_at"])[:10] and c.get("tradeable", True):
            why = "daily re-check (closed and re-opened if still valid)"
        if EXIT_MODE != "wobble":
            if not why:
                g = getattr(strategy, "_signal", strategy.signal)(c)
                if g and g.get("side") and g["side"] != p["side"]:
                    why = f"setup no longer valid (trend votes turned {g['side']})"
                elif g and g.get("exit_now"):  # rule-based strategies whose setup simply ends (e.g. a season)
                    why = g["exit_now"]
            if why: close(w, p, c["price"], why, now)
            continue
        if not why and p.get("max_days"):  # time limit for quicker trades
            try:
                held_days = (dt.date.fromisoformat(str(c["as_of"])[:10]) - dt.date.fromisoformat(str(p["opened_at"])[:10])).days
                if held_days >= p["max_days"]: why = f"time limit ({p['max_days']} days)"
            except ValueError:
                pass
        if not why and INVALIDATE:  # the owner's rule: close when the setup no longer holds
            g = strategy.signal(c)
            if g is None or g.get("side") is None:
                why = "setup no longer valid (no signal now)"
            elif g["side"] != p["side"]:
                why = f"setup flipped to {g['side']} ({g['strength']})"
            elif g["strength"] < INVALID_BELOW:
                why = f"strength fell to {g['strength']} (setup invalid)"
        if why: close(w, p, c["price"], why, now)
    eq = equity(w, prices)
    held = {p["symbol"] for p in w["positions"]}
    opened = []
    sigs = {s: strategy.signal(c) for s, c in ctxs.items()}
    if MANAGE["resize"]:
        for p in list(w["positions"]):
            g, c = sigs.get(p["symbol"]), ctxs.get(p["symbol"])
            if not g or g.get("side") != p["side"] or not c or not c.get("tradeable", True): continue
            price = c["price"]; rpu = abs(price - p["stop"])
            if rpu <= 0: continue
            want = min(eq * RISK_PER_TRADE * (0.5 + g["strength"] / 100) * g.get("size_mult", 1.0) / rpu, eq * MAX_NOTIONAL / price) * p.get("leverage", 1.0)
            dq = want - p["qty"]
            if abs(dq) * price < 50 or abs(dq) < 0.2 * p["qty"]: continue
            if dq > 0:
                lev = p.get("leverage", 1.0); dq = min(dq, w["cash"] * lev / price)
                if dq * price < 50: continue
                p["entry"] = (p["entry"] * p["qty"] + price * dq) / (p["qty"] + dq)
                w["cash"] -= dq * price / lev + FEES.get(p["symbol"], 0.0) * dq * price
                p["qty"] += dq; p["notional"] = p["qty"] * p["entry"]; p["margin"] = margin(p) + dq * price / lev
            else:
                part = {**p, "qty": -dq, "notional": -dq * p["entry"], "margin": margin(p) * (-dq / p["qty"])}
                p["margin"] = margin(p) - part["margin"]; p["qty"] += dq; p["notional"] = p["qty"] * p["entry"]
                w["positions"].append(part); close(w, part, price, "trimmed to today's strength", now)
    for s, g in sorted(sigs.items(), key=lambda kv: -(kv[1]["strength"] if kv[1] else 0)):
        if g and g.get("side") and MANAGE["fast_ma"] and ctxs[s].get(MANAGE["fast_ma"]):
            ma = ctxs[s][MANAGE["fast_ma"]]
            if (g["side"] == "short" and ctxs[s]["price"] > ma) or (g["side"] == "long" and ctxs[s]["price"] < ma): continue
        if g and g.get("side") and MANAGE["st_filter"] and ctxs[s].get("st_dir") and ctxs[s]["st_dir"] != (1 if g["side"] == "long" else -1): continue
        if g and g.get("side") and not asset_filter_ok(ctxs[s], g["side"], MANAGE["asset_filters"].get(s, [])): continue
        if g and g.get("side") and MANAGE["ema_filter"] and not ema_ok(ctxs[s], 1 if g["side"] == "long" else -1, MANAGE["ema_filter"]): continue
        if g and g.get("side") and s not in held:  # learned from losing trades (swing_review.py; never in the backtest)
            try:
                import swing_review
                if swing_review.blocked(strategy.key, s, NAMES.get(s, s), g): continue
            except Exception:
                pass
        cd = w.get("cooldown", {}).get(s)
        if g and cd and g.get("side") == cd[0]:
            try:
                if (dt.date.fromisoformat(str(ctxs[s]["as_of"])[:10]) - dt.date.fromisoformat(cd[1])).days < 5: continue
            except ValueError:
                pass
        if s in held or not g or g["side"] is None or g.get("entry_strength", g["strength"]) < MIN_STRENGTH or not ctxs[s].get("tradeable", True):
            continue
        price = ctxs[s]["price"]
        risk_per_unit = abs(price - g["stop"])
        if risk_per_unit <= 0: continue
        risk = eq * RISK_PER_TRADE * (0.5 + g["strength"] / 100) * g.get("size_mult", 1.0)
        lev, lev_why, liq_move = 1.0, None, None
        if getattr(strategy, "lev_cap", None):  # strength-based leverage scales the whole position (and its risk)
            lev, lev_why, liq_move = risk_mod.auto_leverage(g["strength"], price, g["stop"], s)
        qty = min(risk / risk_per_unit, eq * MAX_NOTIONAL / price) * lev
        qty = min(qty, w["cash"] * lev / price)  # margin must fit in free cash
        if qty * price < 50: continue
        p = {"id": w["next_id"], "symbol": s, "name": ctxs[s]["name"], "side": g["side"], "entry": price, "qty": qty,
             "notional": qty * price, "margin": qty * price / lev, "leverage": lev, "stop": g["stop"], "target": g.get("target"),
             "trail_atr": g.get("trail_atr"), "max_days": g.get("max_days"), "size_mult": g.get("size_mult", 1.0), "strength": g["strength"], "opened_at": str(now), "last_checked": str(ctxs[s]["as_of"]), "risk0": risk_per_unit,
             "analysis": g["analysis"], "verdict": g["verdict"] + (f" Leverage {lev:.1f}x ({lev_why})." if lev_why else ""),
             "confluence": g.get("confluence")}
        if liq_move is not None:
            p["liquidation"] = price * (1 - liq_move) if g["side"] == "long" else price * (1 + liq_move)
        w["next_id"] += 1; w["cash"] -= p["margin"] + FEES.get(s, 0.0) * p["notional"]; w["positions"].append(p); opened.append(p["id"])
    if record:
        w["equity_history"].append([str(now), round(equity(w, prices), 2)])
    return sigs, opened
