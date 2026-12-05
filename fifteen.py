#!/usr/bin/env python3
"""Paper trading on Kalshi's 15-minute crypto "up or down" markets (KXBTC15M, KXETH15M, KXSOL15M). PAPER ONLY.

Each market asks: will the price at the end of this 15-minute window be at or above the price at its start (the target)?
A YES or NO contract costs 1-99 cents and pays $1.00 if right, $0.00 if wrong.

How a bet is chosen, for the window open when the run starts (runs can start late, so it trades whatever window is live):
  * Fair odds from a random walk: how far price is from the target, measured in this hour's 1-minute volatility,
    over the minutes left. A price well above the target with 2 minutes left is close to a sure YES.
  * A small tilt from short-term signals: 15- and 60-minute momentum, and 1-minute RSI extremes (fade over 80 / under 20).
  * Bet only when that estimate beats Kalshi's ask by EDGE_MIN after fees. Stake is a quarter of the Kelly bet, at most
    MAX_STAKE of the wallet, and nothing with under MIN_MINUTES_LEFT to go.
Bets settle on Kalshi's published result for the market, or failing that on Yahoo's 1-minute bars.

  python fifteen.py            # one live paper run (needs internet: Yahoo + Kalshi's public market data, no key)
  python fifteen.py --backtest # calibration check on the last 7 days of 1-minute bars
Not financial advice. These markets are close to coin flips; fees take a cut of every bet.
"""
import json, math, os, sys, datetime as dt, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
WALLET = os.path.join(HERE, "wallets", "fifteen.json")
OUT = os.path.join(HERE, "fifteen.json")
API = "https://api.elections.kalshi.com/trade-api/v2"
SERIES = {"BTC-USD": "KXBTC15M", "ETH-USD": "KXETH15M", "SOL-USD": "KXSOL15M"}
EDGE_MIN, MAX_STAKE, KELLY_FRAC, MIN_MINUTES_LEFT, START_CASH = 0.05, 0.02, 0.25, 4, 1_000.0
TILT_MOM, TILT_RSI = 0.0, 0.0  # in z-score units; set from data by --backtest (fifteen_params.json), zero until then
PARAMS = os.path.join(HERE, "fifteen_params.json")
if os.path.exists(PARAMS):
    _p = json.load(open(PARAMS)); TILT_MOM, TILT_RSI = _p.get("tilt_mom", 0.0), _p.get("tilt_rsi", 0.0)


def fee(price):  # Kalshi taker fee per contract, approx 0.07 * P * (1 - P)
    return math.ceil(0.07 * price * (1 - price) * 100) / 100


def phi(x): return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def rsi(closes, n=14):
    if len(closes) <= n: return 50.0
    g = l = 0.0
    for a, b in zip(closes[-n - 1:-1], closes[-n:]):
        d = b - a; g += max(d, 0); l += max(-d, 0)
    return 100.0 if l == 0 else 100 - 100 / (1 + g / l)


def model(closes, target, minutes_left):
    """closes: 1-minute closes up to now (last = current). Returns (p_up, notes)."""
    p = closes[-1]
    rets = sorted(abs(math.log(b / a)) for a, b in zip(closes[-121:-1], closes[-120:]) if a > 0)
    sigma = rets[len(rets) // 2] * 1.4826 if rets else 0.001  # robust: median move, so one bad Yahoo tick can't inflate it
    sigma = max(sigma, 1e-5)
    dist = math.log(p / target) / (sigma * math.sqrt(max(minutes_left, 0.5)))
    m15 = math.log(p / closes[-16]) if len(closes) > 16 else 0.0
    m60 = math.log(p / closes[-61]) if len(closes) > 61 else 0.0
    r = rsi(closes)
    tilt = TILT_MOM * ((m15 > 0) - (m15 < 0) + (m60 > 0) - (m60 < 0)) / 2
    tilt += -TILT_RSI if r > 80 else TILT_RSI if r < 20 else 0
    p_up = min(max(phi(dist + tilt), 0.01), 0.99)
    notes = (f"Price {p:,.2f} vs target {target:,.2f} ({(p / target - 1) * 100:+.2f}%), {minutes_left:.0f} min left, "
             f"typical 1-min move {sigma * 100:.3f}%. 15-min momentum {m15 * 100:+.2f}%, 60-min {m60 * 100:+.2f}%, 1-min RSI {r:.0f}.")
    return p_up, notes


def yahoo_1m(sym, period="1d"):
    import yfinance as yf
    h = yf.Ticker(sym).history(period=period, interval="1m")
    return [(ts.to_pydatetime().astimezone(dt.timezone.utc), float(c)) for ts, c in zip(h.index, h["Close"]) if c == c]


def get(path):
    with urllib.request.urlopen(urllib.request.Request(API + path, headers={"Accept": "application/json"}), timeout=15) as r:
        return json.load(r)


def dollars(m, name):  # Kalshi sends either cents (yes_ask) or dollar strings (yes_ask_dollars)
    v = m.get(name + "_dollars")
    if v not in (None, ""): return float(v)
    v = m.get(name)
    return float(v) / 100 if v not in (None, "") else None


def window_bounds(now):
    start = now.replace(minute=now.minute - now.minute % 15, second=0, microsecond=0)
    return start, start + dt.timedelta(minutes=15)


def settle(w, log):
    for b in list(w["open"]):
        end = dt.datetime.fromisoformat(b["closes_at"])
        if dt.datetime.now(dt.timezone.utc) < end + dt.timedelta(minutes=6): continue
        result = None
        try:
            result = (get(f"/markets/{b['ticker']}").get("market") or {}).get("result") if b.get("ticker") else None
        except Exception as e:
            log["errors"].append(f"settle {b['ticker']}: {type(e).__name__}")
        source = "Kalshi"
        if result not in ("yes", "no"):
            try:
                bars = [c for t, c in yahoo_1m(b["symbol"], "5d") if t < end]
                if not bars: continue
                result, source = ("yes" if bars[-1] >= b["target"] else "no"), "Yahoo 1-min close (approximate)"
            except Exception:
                continue
        won = result == b["pick"]
        payout = b["contracts"] if won else 0.0
        b.update({"result": result, "won": won, "payout": payout, "pnl": payout - b["cost"], "settled_by": source})
        w["cash"] += payout
        w["open"].remove(b); w["closed"].append(b)


def run():
    now = dt.datetime.now(dt.timezone.utc)
    os.makedirs(os.path.dirname(WALLET), exist_ok=True)
    w = json.load(open(WALLET)) if os.path.exists(WALLET) else {"start_cash": START_CASH, "cash": START_CASH, "open": [], "closed": [], "next_id": 1}
    log = {"run_at": now.strftime("%Y-%m-%d %H:%M UTC"), "looks": [], "placed": [], "errors": []}
    settle(w, log)
    start, end = window_bounds(now)
    left = (end - now).total_seconds() / 60
    for sym, series in SERIES.items():
        look = {"symbol": sym, "series": series, "window": f"{start:%H:%M}-{end:%H:%M} UTC", "minutes_left": round(left, 1)}
        try:
            bars = yahoo_1m(sym)
        except Exception as e:
            log["errors"].append(f"{sym} prices: {type(e).__name__}"); continue
        if len(bars) < 30 or (now - bars[-1][0]).total_seconds() > 300:
            look["decision"] = "skip: no fresh 1-minute prices"; log["looks"].append(look); continue
        market = None
        try:
            ms = get(f"/markets?series_ticker={series}&status=open&limit=20").get("markets", [])
            ms = [m for m in ms if m.get("close_time") and abs((dt.datetime.fromisoformat(m["close_time"].replace("Z", "+00:00")) - end).total_seconds()) < 90]
            market = ms[0] if ms else None
        except Exception as e:
            log["errors"].append(f"{series} market: {type(e).__name__}")
        opens = [c for t, c in bars if t <= start]
        target = (market or {}).get("floor_strike") or (opens[-1] if opens else None)
        if not target:
            look["decision"] = "skip: no target price"; log["looks"].append(look); continue
        p_up, notes = model([c for _, c in bars], float(target), left)
        yes_ask, no_ask = (dollars(market, "yes_ask"), dollars(market, "no_ask")) if market else (None, None)
        look.update({"ticker": (market or {}).get("ticker"), "target": float(target), "p_up": round(p_up, 3),
                     "yes_ask": yes_ask, "no_ask": no_ask, "analysis": notes})
        if any(b["window_end"] == end.isoformat() and b["symbol"] == sym for b in w["open"]):
            look["decision"] = "already bet this window"
        elif left < MIN_MINUTES_LEFT:
            look["decision"] = f"skip: under {MIN_MINUTES_LEFT} minutes left"
        elif yes_ask is None or no_ask is None:
            look["decision"] = "skip: no Kalshi quote (paper bets need a real price)"
        else:
            options = [("yes", p_up, yes_ask), ("no", 1 - p_up, no_ask)]
            pick, prob, ask = max(options, key=lambda o: o[1] - o[2] - fee(o[2]))
            edge = prob - ask - fee(ask)
            look["edge"] = round(edge, 3)
            if edge < EDGE_MIN or not 0.02 <= ask <= 0.98:
                look["decision"] = f"pass: best edge {edge * 100:+.1f} cents ({pick.upper()} at {ask * 100:.0f}c), need {EDGE_MIN * 100:.0f}"
            else:
                kelly = edge / (1 - ask)
                stake = min(w["cash"] * MAX_STAKE, w["cash"] * kelly * KELLY_FRAC)
                contracts = math.floor(stake / (ask + fee(ask)))
                if contracts < 1:
                    look["decision"] = "pass: stake under one contract"
                else:
                    strength = round(min(100, max(1, 30 + edge * 400)))
                    cost = contracts * (ask + fee(ask))
                    b = {"id": w["next_id"], "symbol": sym, "ticker": look["ticker"], "pick": pick, "price": ask, "contracts": contracts,
                         "cost": round(cost, 2), "target": float(target), "p_model": round(prob, 3), "edge": round(edge, 3),
                         "strength": strength, "opened_at": now.isoformat(), "window_end": end.isoformat(), "closes_at": end.isoformat(),
                         "analysis": notes,
                         "verdict": f"{pick.upper()} {strength}/100: model says {prob:.0%}, Kalshi asks {ask * 100:.0f}c plus "
                                    f"{fee(ask) * 100:.0f}c fee, so about {edge * 100:.0f} cents of edge per contract. "
                                    f"{contracts} contracts for ${cost:.2f}, pays ${contracts:.2f} if right."}
                    w["next_id"] += 1; w["cash"] -= cost; w["open"].append(b); log["placed"].append(b)
                    look["decision"] = b["verdict"]
        log["looks"].append(look)
    eq = w["cash"] + sum(b["cost"] for b in w["open"])
    done = w["closed"]
    log["summary"] = {"equity": round(eq, 2), "start_cash": w["start_cash"], "bets": len(done), "open": len(w["open"]),
                      "win_rate": round(sum(b["won"] for b in done) / len(done), 3) if done else None,
                      "pnl": round(sum(b["pnl"] for b in done), 2)}
    log["recent"] = done[-50:][::-1]
    log["open"] = w["open"]
    json.dump(w, open(WALLET, "w"), indent=1)
    json.dump(log, open(OUT, "w"), indent=1)
    print(f"15m: {len(log['placed'])} bets placed, equity ${eq:,.2f}, {len(log['errors'])} errors")


def backtest():
    """Calibration check on the last 7 days of 1-minute bars: at minutes 2, 7 and 11 of every window, compare the model's
    chance of UP with what happened. If "70%" calls come true about 70% of the time, the model is calibrated, and only then
    can its gaps with Kalshi's prices be edge rather than error. Kalshi's own past quotes aren't used here."""
    global TILT_MOM, TILT_RSI
    TILT_MOM = TILT_RSI = 0.0  # judge the plain model first, then ask whether momentum or RSI explain what it misses
    res, resid = {}, {"mom": [], "rsi": []}
    for sym in SERIES:
        bars = yahoo_1m(sym, "7d")
        at = {t.replace(second=0, microsecond=0): i for i, (t, _) in enumerate(bars)}
        closes = [c for _, c in bars]
        preds = []
        for t, i in at.items():
            if t.minute % 15 or i < 121: continue
            k = at.get(t + dt.timedelta(minutes=14))
            if k is None: continue
            for m in (2, 7, 11):
                j = at.get(t + dt.timedelta(minutes=m))
                if j is None: continue
                p, _ = model(closes[:j + 1], closes[i], 15 - m)
                preds.append((p, closes[k] >= closes[i]))
                cl = closes[:j + 1]; o = (closes[k] >= closes[i]) - p
                ms = ((cl[-1] > cl[-16]) - (cl[-1] < cl[-16]) + (cl[-1] > cl[-61]) - (cl[-1] < cl[-61])) / 2
                if ms: resid["mom"].append(o * ms)
                r = rsi(cl)
                if r > 80 or r < 20: resid["rsi"].append(o * (1 if r < 20 else -1))
        if not preds: res[sym] = {"checks": 0}; continue
        brier = sum((p - o) ** 2 for p, o in preds) / len(preds)
        buckets = []
        for lo in (0.0, 0.1, 0.3, 0.5, 0.7, 0.9):
            hi = {0.0: 0.1, 0.1: 0.3, 0.3: 0.5, 0.5: 0.7, 0.7: 0.9, 0.9: 1.01}[lo]
            g = [(p, o) for p, o in preds if lo <= p < hi]
            if g: buckets.append({"model": f"{lo:.0%}-{min(hi, 1):.0%}", "n": len(g), "avg_model": round(sum(p for p, _ in g) / len(g), 3),
                                  "actual_up": round(sum(o for _, o in g) / len(g), 3)})
        res[sym] = {"checks": len(preds), "brier": round(brier, 4), "coin_flip_brier": 0.25, "buckets": buckets}
    # Momentum/RSI tilts are only switched on if, across all three coins, they explain misses with t >= 3
    params = {"tilt_mom": 0.0, "tilt_rsi": 0.0, "evidence": {}}
    for k, name, size in (("mom", "tilt_mom", 0.15), ("rsi", "tilt_rsi", 0.10)):
        xs = resid[k]
        if len(xs) < 50: continue
        m = sum(xs) / len(xs); sd = (sum((x - m) ** 2 for x in xs) / (len(xs) - 1)) ** 0.5 or 1e-9
        t = m / sd * math.sqrt(len(xs))
        params["evidence"][k] = {"n": len(xs), "avg_miss_explained": round(m, 4), "t_stat": round(t, 2)}
        if abs(t) >= 3: params[name] = size if t > 0 else -size
    json.dump(params, open(PARAMS, "w"), indent=1)
    res["tilts"] = params
    json.dump(res, open(os.path.join(HERE, "fifteen_backtest.json"), "w"), indent=1)
    print(json.dumps(res, indent=1))


def kalshi_backtest(days=6, minute=7):
    """The real test: Kalshi's own past 15-minute markets and the prices it actually quoted.
    For every settled window in the last `days` days, take the YES/NO asks `minute` minutes in (the live runs fire about
    7 minutes into a window), run the same model and the same 5-cent rule, and settle on Kalshi's result. Fees included.
    Writes fifteen_kalshi_backtest.json with a pass/fail gate: at least 100 bets, profit after fees, t-stat 2 or more."""
    import time
    now = dt.datetime.now(dt.timezone.utc)
    out = {"generated": now.strftime("%Y-%m-%d %H:%M UTC"), "minute": minute, "by_asset": {}, "bets": []}
    allp = []
    for sym, series in SERIES.items():
        try:
            bars = yahoo_1m(sym, "7d")
        except Exception as e:
            out["by_asset"][sym] = {"error": f"prices: {type(e).__name__}"}; continue
        at = {t.replace(second=0, microsecond=0): i for i, (t, _) in enumerate(bars)}
        closes = [c for _, c in bars]
        markets, cursor = [], ""
        while True:
            q = f"/markets?series_ticker={series}&status=settled&limit=1000" + (f"&cursor={cursor}" if cursor else "")
            try:
                res = get(q)
            except Exception as e:
                out["by_asset"][sym] = {"error": f"markets: {type(e).__name__}"}; break
            markets += res.get("markets", [])
            cursor = res.get("cursor") or ""
            oldest = min((m.get("close_time") or "9") for m in res.get("markets", [])) if res.get("markets") else ""
            if not cursor or oldest < (now - dt.timedelta(days=days)).isoformat(): break
        pnl = []
        for m in markets:
            try:
                end = dt.datetime.fromisoformat(m["close_time"].replace("Z", "+00:00"))
            except Exception:
                continue
            start = end - dt.timedelta(minutes=15)
            if start < now - dt.timedelta(days=days) or m.get("result") not in ("yes", "no"): continue
            t_bet = start + dt.timedelta(minutes=minute)
            j = at.get(t_bet)
            if j is None or j < 121: continue
            try:
                cs = get(f"/series/{series}/markets/{m['ticker']}/candlesticks?start_ts={int(start.timestamp())}&end_ts={int(end.timestamp())}&period_interval=1").get("candlesticks", [])
                time.sleep(0.08)
            except Exception:
                continue
            c = next((x for x in cs if x.get("end_period_ts") == int(t_bet.timestamp())), None)
            if not c: continue
            ya = f((c.get("yes_ask") or {}).get("close_dollars")); yb = f((c.get("yes_bid") or {}).get("close_dollars"))
            if ya is None or yb is None: continue
            na = 1 - yb  # buying NO costs 1 minus the YES bid
            target = f(m.get("floor_strike")) or closes[at.get(start, j)]
            p_up, _ = model(closes[:j + 1], target, 15 - minute)
            options = [("yes", p_up, ya), ("no", 1 - p_up, na)]
            pick, prob, ask = max(options, key=lambda o: o[1] - o[2] - fee(o[2]))
            if prob - ask - fee(ask) < EDGE_MIN or not 0.02 <= ask <= 0.98: continue
            r = (1.0 if m["result"] == pick else 0.0) - ask - fee(ask)
            pnl.append(r); allp.append(r)
            out["bets"].append({"ticker": m["ticker"], "pick": pick, "ask": ask, "model": round(prob, 3), "result": m["result"], "pnl": round(r, 4)})
        out["by_asset"][sym] = summarize(pnl) | {"windows_seen": len(markets)}
    out["all"] = summarize(allp)
    a = out["all"]
    out["passed"] = bool(a.get("bets", 0) >= 100 and a.get("pnl_per_contract", 0) > 0 and a.get("t_stat", 0) >= 2)
    out["bets"] = out["bets"][-300:]
    json.dump(out, open(os.path.join(HERE, "fifteen_kalshi_backtest.json"), "w"), indent=1)
    print(json.dumps({k: v for k, v in out.items() if k != "bets"}, indent=1))


def f(x):
    try: return float(x)
    except (TypeError, ValueError): return None


def summarize(rs):
    n = len(rs)
    if not n: return {"bets": 0}
    m = sum(rs) / n
    sd = (sum((r - m) ** 2 for r in rs) / (n - 1)) ** 0.5 if n > 1 else 0
    return {"bets": n, "win_rate": round(sum(r > 0 for r in rs) / n, 3), "pnl_per_contract": round(sum(rs), 2),
            "avg_cents": round(m * 100, 2), "t_stat": round(m / sd * math.sqrt(n), 2) if sd else None}


if __name__ == "__main__":
    if "--kalshi-backtest" in sys.argv: kalshi_backtest()
    elif "--backtest" in sys.argv: backtest()
    else: run()
