#!/usr/bin/env python3
"""Day-trading rules from published research, tested on hourly bars, with a paper wallet that only trades the rules that pass.

Rules (session = 00:00-24:00 UTC for crypto; 14:00-21:00 UTC for gold, silver, copper and oil, roughly the US day session):
  orb   Opening-range breakout (Zarattini & Aziz, "Can Day Trading Really Be Profitable?", 2023): the first hour's candle sets
        the direction; enter at its close, stop at the other end of that candle, target 10x the risk, else exit at the session close.
  imom  Intraday momentum (Gao, Han, Li & Zhou 2018 for US stocks; Shen, Urquhart & Wang 2022 for Bitcoin): the first hour's
        return sets the direction of a trade held through the session's last hour.
Costs: 0.10% round trip for crypto, 0.04% for futures, charged on every trade. A rule passes for an asset only if it made money
after costs in both halves of the test and its t-statistic is 3 or more (the bar Harvey, Liu & Zhu
2016 suggest when many rules are tried; with 14 rule-asset pairs, one would clear 2 by luck). PAPER ONLY. Not financial advice.

  python daytrade.py --backtest   # about 2 years of hourly bars from Yahoo, writes daytrade_backtest.json
  python daytrade.py              # live paper run: manage and open trades for rules that passed
"""
import json, math, os, sys, datetime as dt

HERE = os.path.dirname(os.path.abspath(__file__))
BT = os.path.join(HERE, "daytrade_backtest.json")
WALLET = os.path.join(HERE, "wallets", "daytrade.json")
OUT = os.path.join(HERE, "daytrade.json")
CRYPTO = ["BTC-USD", "ETH-USD", "SOL-USD"]
FUTURES = ["GC=F", "SI=F", "HG=F", "CL=F", "ES=F", "NQ=F", "RTY=F"]  # indices: the three Kalshi lists (S&P 500, Nasdaq 100, Russell 2000)
NAMES = {"BTC-USD": "Bitcoin", "ETH-USD": "Ether", "SOL-USD": "Solana", "GC=F": "Gold", "SI=F": "Silver", "HG=F": "Copper", "CL=F": "WTI crude oil", "ES=F": "S&P 500 futures", "NQ=F": "Nasdaq 100 futures", "RTY=F": "Russell 2000 futures"}
COST = {s: 0.0010 for s in CRYPTO} | {s: 0.0004 for s in FUTURES}
RISK, MAX_NOTIONAL, START = 0.005, 0.5, 10_000.0


def session(sym):  # (open hour, close hour) in UTC; the close hour is the start of the last bar's end
    return (0, 24) if sym in CRYPTO else (14, 21)


def hourly(sym, period="730d"):
    import yfinance as yf
    h = yf.Ticker(sym).history(period=period, interval="1h")
    return [(ts.to_pydatetime().astimezone(dt.timezone.utc), float(o), float(hi), float(lo), float(c))
            for ts, o, hi, lo, c in zip(h.index, h["Open"], h["High"], h["Low"], h["Close"]) if c == c]


def days(bars, sym):
    """Group bars by session day: {date: [bars in session order]}."""
    o, cl = session(sym)
    out = {}
    for b in bars:
        t = b[0]
        if o <= t.hour < cl: out.setdefault(t.date(), []).append(b)
    return out


def trade_orb(day, cost):
    if len(day) < 3: return None
    first = day[0]
    if first[4] == first[1]: return None
    side = 1 if first[4] > first[1] else -1
    entry, stop = first[4], (first[3] if side > 0 else first[2])
    risk = abs(entry - stop)
    if risk <= 0: return None
    target = entry + side * 10 * risk
    for b in day[1:]:
        if (side > 0 and b[3] <= stop) or (side < 0 and b[2] >= stop):
            exit_ = stop; break
        if (side > 0 and b[2] >= target) or (side < 0 and b[3] <= target):
            exit_ = target; break
    else:
        exit_ = day[-1][4]
    return side * (exit_ / entry - 1) - cost


def trade_imom(day, cost):
    if len(day) < 3: return None
    first, last = day[0], day[-1]
    side = 1 if first[4] > first[1] else -1 if first[4] < first[1] else 0
    if not side: return None
    return side * (last[4] / last[1] - 1) - cost


def daily_trend(d):
    """{date: +1/-1/0}: was the previous session's close above or below its 50-session average (known before the day starts)."""
    keys = sorted(d); closes = [d[k][-1][4] for k in keys]; out = {}
    for i, k in enumerate(keys):
        if i < 51: out[k] = 0; continue
        sma = sum(closes[i - 50:i]) / 50
        out[k] = 1 if closes[i - 1] > sma else -1 if closes[i - 1] < sma else 0
    return out


def rsi_series(closes, n=2):
    out, up, dn = [None] * len(closes), 0.0, 0.0
    for i in range(1, len(closes)):
        ch = closes[i] - closes[i - 1]
        u, v = max(ch, 0), max(-ch, 0)
        if i <= n: up += u / n; dn += v / n
        else: up = (up * (n - 1) + u) / n; dn = (dn * (n - 1) + v) / n
        if i >= n: out[i] = 100.0 if dn == 0 else 100 - 100 / (1 + up / dn)
    return out


def per_day(fn):
    def run(sym, d, cost):
        return [r for k in sorted(d) for r in [fn(d[k], cost)] if r is not None]
    return run


def with_trend(fn):
    """Only take the day's trade when the first hour agrees with the daily trend (swing and day signals in confluence)."""
    def run(sym, d, cost):
        tr = daily_trend(d); out = []
        for k in sorted(d):
            day = d[k]
            if len(day) < 3 or not tr[k]: continue
            first = day[0]
            if (1 if first[4] > first[1] else -1) != tr[k]: continue
            r = fn(day, cost)
            if r is not None: out.append(r)
        return out
    return run


def intraday_reversion(sym, d, cost, mode):
    """rsi2h: Connors-style 2-period RSI pullback on hourly bars, with the daily trend (long dips in uptrends, short pops in
    downtrends), out when RSI(2) crosses 50, after 6 hours, or at the session close.
    zfade: fade a close 2.5 standard deviations from the 20-hour average (short-term reversal), out at the average, after
    8 hours, or at the session close. One trade at a time; entries at a bar's close, exits at a later bar's close."""
    tr = daily_trend(d); out = []; keys = sorted(d)
    for n, k in enumerate(keys):
        if n == 0 or (mode == "rsi2h" and not tr[k]): continue
        prev = [b for kk in keys[max(0, n - 3):n] for b in d[kk]][-24:]  # earlier bars only warm up the indicators
        day = prev + d[k]; s0 = len(prev); closes = [b[4] for b in day]
        rsi = rsi_series(closes) if mode == "rsi2h" else None
        i = max(s0, 19)
        while i < len(day) - 1:
            side = 0
            if mode == "rsi2h" and rsi[i] is not None:
                if tr[k] > 0 and rsi[i] < 10: side = 1
                elif tr[k] < 0 and rsi[i] > 90: side = -1
            elif mode == "zfade":
                w = closes[i - 19:i + 1]; m = sum(w) / 20; sd = (sum((x - m) ** 2 for x in w) / 19) ** 0.5
                if sd > 0 and abs(closes[i] - m) / sd >= 2.5: side = -1 if closes[i] > m else 1
            if not side: i += 1; continue
            entry, j = closes[i], i + 1
            limit = 6 if mode == "rsi2h" else 8
            while j < len(day) - 1 and j - i < limit:
                if mode == "rsi2h" and rsi[j] is not None and ((side > 0 and rsi[j] > 50) or (side < 0 and rsi[j] < 50)): break
                if mode == "zfade":
                    m = sum(closes[j - 19:j + 1]) / 20
                    if (side > 0 and closes[j] >= m) or (side < 0 and closes[j] <= m): break
                j += 1
            out.append(side * (closes[j] / entry - 1) - cost)
            i = j + 1
    return out


def gap_fade(sym, d, cost):
    """Futures only: fade an overnight gap of 0.3% or more from the session open toward the prior close (gap fill),
    stop one gap-size beyond the open, else out at the session close."""
    if sym in CRYPTO: return []
    keys = sorted(d); out = []
    for a, b in zip(keys, keys[1:]):
        prev, day = d[a][-1][4], d[b]
        if len(day) < 3: continue
        o = day[0][1]; gap = o / prev - 1
        if abs(gap) < 0.003: continue
        side = -1 if gap > 0 else 1
        target, stop = prev, o - side * abs(o - prev)
        exit_ = day[-1][4]
        for bar in day:
            if (side > 0 and bar[3] <= stop) or (side < 0 and bar[2] >= stop): exit_ = stop; break
            if (side > 0 and bar[2] >= target) or (side < 0 and bar[3] <= target): exit_ = target; break
        out.append(side * (exit_ / o - 1) - cost)
    return out


def nr7(sym, d, cost):
    """Crabel's NR7 (Day Trading with Short Term Price Patterns, 1990): after the narrowest session range of the last 7, trade
    the first break of that session's high or low, stop at its midpoint, out at the session close."""
    keys = sorted(d); rng = {k: max(b[2] for b in d[k]) - min(b[3] for b in d[k]) for k in keys}; out = []
    for i in range(7, len(keys)):
        y, k = keys[i - 1], keys[i]
        if rng[y] > min(rng[keys[j]] for j in range(i - 7, i)) or len(d[k]) < 3: continue
        hi, lo = max(b[2] for b in d[y]), min(b[3] for b in d[y]); mid = (hi + lo) / 2
        side = entry = None
        for bar in d[k]:
            if side is None:
                if bar[2] > hi and bar[3] < lo: break  # both broken in one bar: ambiguous, skip the day
                if bar[2] > hi: side, entry = 1, max(hi, bar[1])
                elif bar[3] < lo: side, entry = -1, min(lo, bar[1])
                if side is None: continue
                if (side > 0 and bar[3] <= mid) or (side < 0 and bar[2] >= mid): out.append(side * (mid / entry - 1) - cost); side = "done"; break
                continue
            if (side > 0 and bar[3] <= mid) or (side < 0 and bar[2] >= mid): out.append(side * (mid / entry - 1) - cost); side = "done"; break
        if side in (1, -1): out.append(side * (d[k][-1][4] / entry - 1) - cost)
    return out


def pivots(sym, d, cost):
    """Floor-trader pivots: P = (H + L + C) / 3 of the prior session, R1 = 2P - L, S1 = 2P - H, R2 = P + (H - L), S2 = P - (H - L).
    Fade the first touch of R1 or S1 back toward P, stop at R2 or S2, else out at the session close."""
    keys = sorted(d); out = []
    for a, b in zip(keys, keys[1:]):
        y, day = d[a], d[b]
        H, L, C = max(x[2] for x in y), min(x[3] for x in y), y[-1][4]
        P = (H + L + C) / 3; R1, S1, R2, S2 = 2 * P - L, 2 * P - H, P + (H - L), P - (H - L)
        side = None
        for bar in day:
            if side is None:
                if bar[1] >= R1 or bar[1] <= S1: break  # opened beyond a level: no clean touch
                if bar[2] >= R1 and bar[3] <= S1: break
                if bar[2] >= R1: side, entry, stop, tgt = -1, R1, R2, P
                elif bar[3] <= S1: side, entry, stop, tgt = 1, S1, S2, P
                else: continue
            hit_stop = (side < 0 and bar[2] >= stop) or (side > 0 and bar[3] <= stop)
            hit_tgt = (side < 0 and bar[3] <= tgt) or (side > 0 and bar[2] >= tgt)
            if hit_stop: out.append(side * (stop / entry - 1) - cost); side = "done"; break  # stop first when both: conservative
            if hit_tgt: out.append(side * (tgt / entry - 1) - cost); side = "done"; break
        if side in (1, -1): out.append(side * (day[-1][4] / entry - 1) - cost)
    return out


def turtle_soup(sym, d, cost):
    """Raschke & Connors' Turtle Soup (Street Smarts, 1995), on hourly bars: price trades below the prior session's low and an
    hourly bar then closes back above it: buy, stop at the session's low so far; mirror for highs. Out at the session close."""
    keys = sorted(d); out = []
    for a, b in zip(keys, keys[1:]):
        yh, yl, day = max(x[2] for x in d[a]), min(x[3] for x in d[a]), d[b]
        lo, hi, side = float("inf"), -float("inf"), None
        for i, bar in enumerate(day[:-1]):
            if side is None:
                lo, hi = min(lo, bar[3]), max(hi, bar[2])
                if lo < yl and bar[4] > yl and not hi > yh: side, entry, stop = 1, bar[4], lo
                elif hi > yh and bar[4] < yh and not lo < yl: side, entry, stop = -1, bar[4], hi
                continue
            if (side > 0 and bar[3] <= stop) or (side < 0 and bar[2] >= stop):
                out.append(side * (stop / entry - 1) - cost); side = "done"; break
        if side in (1, -1): out.append(side * (day[-1][4] / entry - 1) - cost)
    return out


VOL_INDEX = {"ES=F": "^VIX", "NQ=F": "^VXN", "RTY=F": "^RVX", "GC=F": "^GVZ", "CL=F": "^OVX"}
_VOLS = {}


def short_straddle(sym, d, cost):
    """0DTE short straddle, the most-traded options day trade, as a proxy: sell a one-day at-the-money straddle at a session close,
    priced from the prior day's implied volatility index (VIX, VXN, GVZ, OVX; straddle = 0.8 x implied one-day move), buy it
    back at the next session close for |move|. Cost: 10% of the premium for spreads and fees. On Kalshi the matching trade is
    selling the wings of a daily range market. Returns are per unit of underlying notional."""
    vi = VOL_INDEX.get(sym)
    if not vi: return []
    if vi not in _VOLS:
        import yfinance as yf
        h = yf.Ticker(vi).history(period="800d", interval="1d")
        _VOLS[vi] = {ts.date(): float(c) for ts, c in zip(h.index, h["Close"]) if c == c}
    iv = _VOLS[vi]; ivd = sorted(iv); out = []
    import bisect as _b
    keys = sorted(d)
    for a, k in zip(keys, keys[1:]):
        day = d[k]
        if len(day) < 3 or (k - a).days > 4: continue
        j = _b.bisect_left(ivd, k) - 1  # last close strictly before this session
        if j < 0: continue
        o, c = d[a][-1][4], day[-1][4]  # sold at the prior session's close, closed at this one's: a full one-day straddle
        prem = 0.8 * iv[ivd[j]] / 100 / math.sqrt(252)
        out.append(prem * 0.9 - abs(c / o - 1))
    return out


RULES = {"orb": ("Opening-range breakout", per_day(trade_orb)),
         "imom": ("First hour predicts last hour", per_day(trade_imom)),
         "orb_trend": ("Opening-range breakout with the daily trend", with_trend(trade_orb)),
         "imom_trend": ("First-hour momentum with the daily trend", with_trend(trade_imom)),
         "rsi2h": ("Hourly RSI(2) pullback with the daily trend", lambda s, d, c: intraday_reversion(s, d, c, "rsi2h")),
         "zfade": ("Fade 2.5-sigma hourly stretch", lambda s, d, c: intraday_reversion(s, d, c, "zfade")),
         "gap": ("Fade the overnight gap (futures)", gap_fade),
         "nr7": ("NR7 range breakout (Crabel)", nr7),
         "pivot": ("Fade floor-trader pivots R1/S1", pivots),
         "soup": ("Turtle Soup failed breakout (Raschke)", turtle_soup),
         "straddle": ("Short 0DTE straddle (options, proxy)", short_straddle)}
LIVE_RULES = {"orb", "imom", "straddle"}  # rules the live paper run knows how to place; others are backtest-only until they pass


def stats(rs):
    n = len(rs)
    if n < 20: return {"trades": n}
    m = sum(rs) / n
    sd = (sum((r - m) ** 2 for r in rs) / (n - 1)) ** 0.5 or 1e-9
    eq, peak, dd = 1.0, 1.0, 0.0
    for r in rs:
        eq *= 1 + r; peak = max(peak, eq); dd = min(dd, eq / peak - 1)
    h = n // 2
    return {"trades": n, "win_rate": round(sum(r > 0 for r in rs) / n, 3), "avg_bps": round(m * 1e4, 1), "t_stat": round(m / sd * math.sqrt(n), 2),
            "total_return_pct": round((eq - 1) * 100, 1), "max_drawdown_pct": round(dd * 100, 1),
            "first_half_bps": round(sum(rs[:h]) / h * 1e4, 1), "second_half_bps": round(sum(rs[h:]) / (n - h) * 1e4, 1)}


def backtest():
    res = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "results": []}
    for sym in CRYPTO + FUTURES:
        try:
            bars = hourly(sym)
        except Exception as e:
            res["results"].append({"symbol": sym, "error": type(e).__name__}); continue
        d = days(bars, sym)
        for key, (label, fn) in RULES.items():
            rs = fn(sym, d, COST[sym])
            if not rs and key in ("gap", "straddle"): continue
            st = stats(rs)
            st["passed"] = bool(st.get("t_stat", 0) >= 3 and st.get("first_half_bps", 0) > 0 and st.get("second_half_bps", 0) > 0)
            res["results"].append({"symbol": sym, "asset": NAMES[sym], "rule": key, "rule_name": label,
                                   "from": str(min(d)) if d else None, "to": str(max(d)) if d else None, **st})
    json.dump(res, open(BT, "w"), indent=1)
    for r in res["results"]:
        print(r.get("asset", r["symbol"]), r.get("rule"), {k: r.get(k) for k in ("trades", "avg_bps", "t_stat", "total_return_pct", "max_drawdown_pct", "passed")})


def run():
    now = dt.datetime.now(dt.timezone.utc)
    passed = []
    if os.path.exists(BT):
        passed = [(r["symbol"], r["rule"]) for r in json.load(open(BT))["results"] if r.get("passed") and r["rule"] in LIVE_RULES]
    w = json.load(open(WALLET)) if os.path.exists(WALLET) else {"start_cash": START, "cash": START, "open": [], "closed": [], "next_id": 1}
    log = {"run_at": now.strftime("%Y-%m-%d %H:%M UTC"), "passed_rules": [f"{NAMES[s]} {RULES[k][0]}" for s, k in passed], "notes": [], "opened": []}
    if not passed and not w["open"]:
        log["notes"].append("No rule passed the backtest, so the day-trade wallet is not trading.")
    syms = sorted({s for s, _ in passed} | {p["symbol"] for p in w["open"]})
    for sym in syms:
        try:
            bars = hourly(sym, "5d")
        except Exception as e:
            log["notes"].append(f"{sym}: no hourly prices ({type(e).__name__})"); continue
        today = days(bars, sym).get(now.date(), [])
        o, cl = session(sym)
        # manage open trades: stop, target, or session over
        for p in [p for p in w["open"] if p["symbol"] == sym and p["rule"] == "straddle"]:
            # settle a paper straddle at the first session close after the one it was sold at
            later = [dd for dd in sorted(days(bars, sym)) if dd.isoformat() > p["day"]]
            done_ = [dd for dd in later if dd < now.date() or now.hour >= cl]
            if done_:
                exit_ = days(bars, sym)[done_[0]][-1][4]
                pnl = p["qty"] * (p["premium"] * 0.9 - abs(exit_ - p["entry"]))
                w["cash"] += pnl
                w["open"].remove(p); w["closed"].append({**p, "exit": exit_, "exit_reason": "next session close", "closed_at": now.isoformat(), "pnl": round(pnl, 2)})
        for p in [p for p in w["open"] if p["symbol"] == sym and p["rule"] != "straddle"]:
            after = [b for b in bars if b[0] > dt.datetime.fromisoformat(p["entry_bar"])]
            exit_, why = None, None
            for b in after:
                if b[0].hour >= cl or b[0].date() != dt.date.fromisoformat(p["day"]): exit_, why = b[1], "session close"; break
                if p.get("stop") and ((p["side"] == "long" and b[3] <= p["stop"]) or (p["side"] == "short" and b[2] >= p["stop"])): exit_, why = p["stop"], "stop"; break
                if p.get("target") and ((p["side"] == "long" and b[2] >= p["target"]) or (p["side"] == "short" and b[3] <= p["target"])): exit_, why = p["target"], "target"; break
            if exit_ is None and (now.hour >= cl or now.date().isoformat() != p["day"]) and after: exit_, why = after[-1][4], "session close"
            if exit_ is not None:
                sgn = 1 if p["side"] == "long" else -1
                pnl = p["qty"] * (exit_ - p["entry"]) * sgn - p["notional"] * COST[sym]
                w["cash"] += p["notional"] + pnl
                w["open"].remove(p); w["closed"].append({**p, "exit": exit_, "exit_reason": why, "closed_at": now.isoformat(), "pnl": round(pnl, 2)})
        # sell a paper one-day straddle after the session closes, if that rule passed for this asset
        if (sym, "straddle") in passed and now.hour >= cl and today and not any(p["symbol"] == sym and p["rule"] == "straddle" for p in w["open"]) \
                and not any(p["symbol"] == sym and p["rule"] == "straddle" and p["day"] == now.date().isoformat() for p in w["closed"]):
            try:
                import yfinance as yf
                h = yf.Ticker(VOL_INDEX[sym]).history(period="5d", interval="1d"); iv = float(h["Close"].dropna().iloc[-1])
                entry = today[-1][4]; prem = 0.8 * iv / 100 / math.sqrt(252) * entry
                eq = w["cash"] + sum(p["notional"] for p in w["open"])
                qty = eq * MAX_NOTIONAL / entry
                p = {"id": w["next_id"], "symbol": sym, "asset": NAMES[sym], "rule": "straddle", "side": "short straddle", "entry": entry, "qty": qty,
                     "notional": 0.0, "underlying_usd": round(qty * entry, 2), "premium": prem, "stop": None, "target": None, "day": now.date().isoformat(),
                     "entry_bar": today[-1][0].isoformat(), "opened_at": now.isoformat(),
                     "verdict": f"SHORT STRADDLE {NAMES[sym]} at {entry:,.2f}: {VOL_INDEX[sym]} is {iv:.1f}, so the one-day straddle is priced at about {prem:,.2f} "
                                f"({prem / entry:.2%}). It makes money if the index ends the next session within that distance. Paper only: on Kalshi the matching trade is selling the far strikes of the daily range market."}
                w["next_id"] += 1; w["open"].append(p); log["opened"].append(p)
            except Exception as e:
                log["notes"].append(f"{sym} straddle: {type(e).__name__}")
        # open new trades for rules that passed, once a day each
        if len(today) < 1 or not o <= now.hour < cl - 1: continue
        first = today[0]
        for s, rule in passed:
            if rule == "straddle": continue
            if s != sym or any(p["symbol"] == sym and p["rule"] == rule and p["day"] == now.date().isoformat() for p in w["open"] + w["closed"]): continue
            if first[4] == first[1]: continue
            side = "long" if first[4] > first[1] else "short"
            price = bars[-1][4]
            eq = w["cash"] + sum(p["notional"] for p in w["open"])
            if rule == "orb":
                stop = first[3] if side == "long" else first[2]
                if (side == "long" and price <= stop) or (side == "short" and price >= stop): continue
                risk = abs(price - stop)
                qty = min(eq * RISK / risk, eq * MAX_NOTIONAL / price, w["cash"] / price)
                target = price + (10 if side == "long" else -10) * risk
            else:
                if now.hour < cl - 1: continue  # momentum trade is held through the last hour only
                stop = target = None
                qty = min(eq * MAX_NOTIONAL / price, w["cash"] / price)
            if qty * price < 50: continue
            move = first[4] / first[1] - 1
            p = {"id": w["next_id"], "symbol": sym, "asset": NAMES[sym], "rule": rule, "side": side, "entry": price, "qty": qty,
                 "notional": qty * price, "stop": stop, "target": target, "day": now.date().isoformat(), "entry_bar": bars[-1][0].isoformat(),
                 "opened_at": now.isoformat(),
                 "verdict": f"{side.upper()} {NAMES[sym]}: {RULES[rule][0]}. The first session hour moved {move:+.2%}, so the rule trades with it" + (f", stop {stop:,.2f} at the other end of that hour, target 10x risk, out by the session close." if stop else ", out at the session close.")}
            w["next_id"] += 1; w["cash"] -= p["notional"]; w["open"].append(p); log["opened"].append(p)
    log["equity"] = round(w["cash"] + sum(p["notional"] for p in w["open"]), 2)
    log["open"], log["recent"] = w["open"], w["closed"][-50:][::-1]
    os.makedirs(os.path.dirname(WALLET), exist_ok=True)
    json.dump(w, open(WALLET, "w"), indent=1); json.dump(log, open(OUT, "w"), indent=1)
    print(f"day: {len(log['opened'])} opened, {len(w['open'])} open, equity {log['equity']}")


if __name__ == "__main__":
    backtest() if "--backtest" in sys.argv else run()
