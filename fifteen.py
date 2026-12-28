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
import json, math, os, re, sys, datetime as dt, urllib.request, urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
WALLET = os.path.join(HERE, "wallets", "fifteen.json")
OUT = os.path.join(HERE, "fifteen.json")
API = "https://api.elections.kalshi.com/trade-api/v2"
SERIES = {"BTC-USD": "KXBTC15M", "ETH-USD": "KXETH15M", "SOL-USD": "KXSOL15M"}
EDGE_MIN, MAX_STAKE, KELLY_FRAC, MIN_MINUTES_LEFT, START_CASH = 0.05, 0.02, 0.25, 4, 1_000.0
# Dec 7 12:20 UTC: once the bot looked every 15 s it always bet at the first 5c edge, about minute 2, and lost (18 bets, 28% won).
# Before that, paper entries 5-8 minutes in did best (70 bets, +35c per $1 vs +11c for minutes 0-5). Wait until minute 5.
MIN_MINUTES_IN = 0  # Mel, 12:21 UTC: bet as in the 62% win-rate period (no minute-5 gate)
# Mel, Dec 7 12:21 UTC: "Bet as it was at the 62% win rate but look at the market constantly". Before 10:30 UTC the bot
# decided on a bet once every ~3 minutes (first look in a window with a 5c edge). It still looks every 15 s (quotes, order
# book record), but only those 3-minute looks may place a bet.
BET_EVERY_S = 0  # Mel, 12:23 UTC: bet on any 15-second look again, for now (was 180)
_BET_CLOCK = "/tmp/fifteen_bet_clock"
# Mel, Dec 7 12:20 UTC: scan every 15 s, bet from minute 5, except from minute 3 when strength is over 85 AND a win pays
# 5x the stake or more (contract plus fee at most 1/6 of a dollar, about 16c).
EARLY_MINUTES_IN, EARLY_STRENGTH, EARLY_PAYOFF = 0, 101, 5  # Mel, Dec 7 15:39: no wait at the window start
GAP_BETWEEN_BETS_S = 0  # Mel, Dec 7 15:41: no timing rules
TILT_MOM, TILT_RSI = 0.0, 0.0  # in z-score units; set from data by --backtest (fifteen_params.json), zero until then
PARAMS = os.path.join(HERE, "fifteen_params.json")
if os.path.exists(PARAMS):
    _p = json.load(open(PARAMS)); TILT_MOM, TILT_RSI = _p.get("tilt_mom", 0.0), _p.get("tilt_rsi", 0.0)


_LP = os.path.join(HERE, "learned.json")
_PN = (json.load(open(_LP)).get("prob_nudge") or {}) if os.path.exists(_LP) and not os.environ.get("NO_LEARNING") else {}


def learned_nudge(p):
    """Shift toward how often bets in this probability band actually won (from learn.py; zero until 20+ bets)."""
    k = f"{int(p * 10) * 10}-{int(p * 10) * 10 + 10}%"
    return _PN.get(k, 0.0)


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
    p_up = min(max(p_up + learned_nudge(p_up), 0.01), 0.99)
    notes = (f"Price {p:,.2f} vs target {target:,.2f} ({(p / target - 1) * 100:+.2f}%), {minutes_left:.0f} min left, "
             f"typical 1-min move {sigma * 100:.3f}%. 15-min momentum {m15 * 100:+.2f}%, 60-min {m60 * 100:+.2f}%, 1-min RSI {r:.0f}.")
    return p_up, notes


def yahoo_1m(sym, period="1d"):
    import yfinance as yf
    h = yf.Ticker(sym).history(period=period, interval="1m")
    return [(ts.to_pydatetime().astimezone(dt.timezone.utc), float(c)) for ts, c in zip(h.index, h["Close"]) if c == c]


def coinbase_1m(sym):
    """Last 300 one-minute closes from Coinbase's public API (no key). Lighter than Yahoo, so the bot can look constantly."""
    req = urllib.request.Request(f"https://api.exchange.coinbase.com/products/{sym}/candles?granularity=60",
                                 headers={"Accept": "application/json", "User-Agent": "paper-trading-bot"})
    with urllib.request.urlopen(req, timeout=10) as r:
        rows = json.load(r)
    return sorted((dt.datetime.fromtimestamp(int(t), dt.timezone.utc), float(c)) for t, _l, _h, _o, c, *_ in rows)


def coinbase_hist(sym, days):
    """Coinbase 1-minute closes for the last `days` days (paged, 300 a call), for the longer 15-minute studies."""
    import time as _t
    end = dt.datetime.now(dt.timezone.utc).replace(second=0, microsecond=0)
    out = {}
    t = end
    while t > end - dt.timedelta(days=days):
        s = t - dt.timedelta(minutes=300)
        req = urllib.request.Request(f"https://api.exchange.coinbase.com/products/{sym}/candles?granularity=60&start={s.isoformat()}&end={t.isoformat()}",
                                     headers={"Accept": "application/json", "User-Agent": "paper-trading-bot"})
        rows = []
        for k in range(4):
            try:
                with urllib.request.urlopen(req, timeout=15) as r: rows = json.load(r); break
            except Exception:
                _t.sleep(1 + k)
        for ts, _l, _h, _o, c, *_ in rows: out[int(ts)] = float(c)
        t = s; _t.sleep(0.12)
    return [(dt.datetime.fromtimestamp(k, dt.timezone.utc), out[k]) for k in sorted(out)]


def coinbase_last(sym):
    """Coinbase's last trade price right now (ticker endpoint, public, no key)."""
    req = urllib.request.Request(f"https://api.exchange.coinbase.com/products/{sym}/ticker",
                                 headers={"Accept": "application/json", "User-Agent": "paper-trading-bot"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return float(json.load(r)["price"])


def fresh_bars(bars, last, now):
    """Coinbase's candles endpoint runs 1-2 minutes behind (Dec 28 check: the bot's odds matched the price from 1-3 minutes
    earlier). Bring the series up to now: carry the last close through any missing minutes, then end on the live price, so
    bars[-1] is the price now and bars[-16] is 15 minutes ago, as in the backtests."""
    if not bars or last is None: return bars
    out = list(bars)
    cur = now.replace(second=0, microsecond=0)
    t = out[-1][0]
    while t + dt.timedelta(minutes=1) < cur:
        t += dt.timedelta(minutes=1); out.append((t, out[-1][1]))
    if out[-1][0] >= cur: out[-1] = (out[-1][0], last)
    else: out.append((cur, last))
    return out


def prices_1m(sym):
    try:
        bars = coinbase_1m(sym)
        if len(bars) >= 30:
            try: return fresh_bars(bars, coinbase_last(sym), dt.datetime.now(dt.timezone.utc))
            except Exception: return bars
    except Exception:
        pass
    return yahoo_1m(sym)


def get(path):
    with urllib.request.urlopen(urllib.request.Request(API + path, headers={"Accept": "application/json"}), timeout=15) as r:
        return json.load(r)


def dollars(m, name):  # Kalshi sends either cents (yes_ask) or dollar strings (yes_ask_dollars)
    v = m.get(name + "_dollars")
    if v not in (None, ""): return float(v)
    v = m.get(name)
    return float(v) / 100 if v not in (None, "") else None


# ---------------------------------------------------------------- real money (the owner's one-time exception, Dec 5 2026)
# the owner chose to let this strategy trade a small real budget before it has passed a backtest. Same on/off switch as the
# perpetuals mirror (LIVE_TRADING_ENABLED). Hard limits, enforced here:
LIVE_HOST = "https://api.elections.kalshi.com"   # Kalshi's event-contract exchange
LIVE_BUDGET = 15.0      # most real money ever in open 15-minute bets
LIVE_MAX_BET = 2.00     # Mel, Dec 23 15:31 UTC: "Bet sizing $2 per trade".  Was: Mel, Dec 8 11:58 UTC: max $1.50 per 15-min bet after recent losses
LIVE_ADDON_BET = 0.50  # Mel, Dec 11 12:08 UTC: first real bet in a market $1.50, each later same-side add-on (5c cheaper) $0.50; $5.50 window limit
LIVE_WINDOW_MAX = 6.00  # Mel, Dec 23 15:31 UTC: $6 so three $2 bets fit. Was:  Mel, Dec 9 02:50 UTC: $5.50 per 15-min window, all versions and coins together
LIVE_WINDOW_STRONG_MAX, LIVE_STRONG_EDGE = 5.50, 0.20  # same $5.50 (no bigger window on strong edges)
LIVE_DAY_STOP_OFF_UNTIL = "2026-12-09T05:00:00+00:00"  # Mel, Dec 8 13:39 UTC: daily stop off for the rest of today, until midnight ET, then back on
LIVE_MIN_EDGE = 0.05    # back to any 5c+ edge (Mel, Dec 7 23:23; was 10c)
LIVE_MIN_BET = 2.00     # (flat $2 per Mel Dec 23) Mel, Dec 8 10:15: $1.50 when there's little hope, up to $2.50 when confident (5c edge -> $1.50, 15c+ -> $2.50)


def live_size(edge):
    return round(min(LIVE_MAX_BET, LIVE_MIN_BET + max(0.0, edge - LIVE_MIN_EDGE) / 0.10 * (LIVE_MAX_BET - LIVE_MIN_BET)), 2)
LIVE_STRAT_WINDOW_MAX = 99.0  # off: Mel, Dec 8 11:58 "no certain allocations or requirements" (was $7.50 per version)
LIVE_DAY_STOP_OFF = True  # Mel, Dec 8 16:01 UTC: "Ignore stop loss for now on 15 minute bets" (until Mel says otherwise)
LIVE_DAY_LOSS = 7.50    # stop for the day (UTC) after losing this much
LIVE_STATE = os.path.join(HERE, "wallets", "fifteen_live.json")
LIVE_ALLOWED = {("GET", "/portfolio/balance"), ("POST", "/portfolio/events/orders"), ("GET", "/portfolio/fills")}


def live_call(method, path, body=None, query=""):
    import base64, time, uuid
    if (method, path) not in LIVE_ALLOWED: raise RuntimeError(f"endpoint not allowed: {method} {path}")
    from live_trader import signer
    sign = signer()
    ts = str(int(time.time() * 1000))
    full = "/trade-api/v2" + path
    sig = base64.b64encode(sign((ts + method + full).encode())).decode()
    req = urllib.request.Request(LIVE_HOST + full + (("?" + query) if query else ""), method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"KALSHI-ACCESS-KEY": os.environ["KALSHI_LIVE_API_KEY_ID"], "KALSHI-ACCESS-TIMESTAMP": ts,
                                          "KALSHI-ACCESS-SIGNATURE": sig, "Accept": "application/json", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r: return json.load(r), None
    except urllib.error.HTTPError as e:
        try: detail = json.load(e)
        except Exception: detail = None
        return None, {"path": path, "status": e.code, "detail": detail}
    except Exception as e:
        return None, {"path": path, "error": type(e).__name__}


# the owner paused real 15-minute bets on Dec 5 2026 (the fixed real-price backtest shows no edge), then turned them back on
# on Dec 7 2026 ("Turn on the real trades for 15 min markets ... use whatever is being done in the paper wallet"), after adding
# money to the predictions balance. Real bets mirror the paper bets, within the limits above. Not backtest-approved.
LIVE_PAUSED = False  # Mel, Dec 8 14:07 UTC: "Turn the 15 min on if it's off" (a brief pause was undone at once)
# Mel, Dec 9 19:01 UTC: "Stop trading for today" (15-min only; swing stays active). Real 15-min bets resume by themselves at
# midnight ET. Paper keeps running.
# (lifted 19:28 UTC: Mel replaced the stop with the busy-market rule below)
# Mel, Dec 9 19:28 UTC: "only trade whenever it deems there to be enough volume like this morning or the other day when it was
# winning". Real bets only when the coin's typical 1-minute move is at least BUSY_MIN_MOVE (runs: 0.106% Dec 7, 0.122% Dec 9;
# slumps 0.074-0.083%). On the original's paper record: 0.10%+ won 45%, +20c per $1 (n 482); under it won 36%, -8c (n 1069).
# Mel's choice: the 30-day real-price test did not back a volatility filter.
BUSY_MIN_MOVE = 0.10  # percent
DEEP_LONGSHOT_MAX = 0.03  # Mel, Dec 15 12:06 UTC: the original's bets priced under 3c go to real money in any market (paper: 78 bets, 4 won, +55c per $1, t 0.7; not a passed test)
DEEP_LONGSHOT_BET = 1.00  # Mel, Dec 15 12:06 UTC: slightly smaller than the usual $1.50 for these
BUSY_EXEMPT = {"fifteen_fadeq", "fifteen_fadeqa", "fifteen_fadeqv"}  # Mel, Dec 10 12:09 UTC (card): the quiet-market reversal is built for quiet markets, so the busy rule does not apply to it


def busy(notes):
    m = re.search(r"typical 1-min move ([\d.]+)%", notes or "")
    return bool(m) and float(m.group(1)) >= BUSY_MIN_MOVE
LIVE_SLIP_CENTS = 2  # Dec 7: the first real try (3 contracts at 45c, fill-or-cancel at the ask) missed by moving price


LIVE_OFF = set()  # was {"fifteen"} Dec 9 02:47-15:21
# Mel, Dec 8 13:32 UTC: "Bet as it did during that stretch of time" / "Whatever model was running then": real money mirrors the
# original paper wallet (same model and entry code as Dec 7 8 AM-9 PM ET: any 5c+ edge, every 15-s look, no timing rules),
# at $1.50 a bet with the $15 open limit and daily stop. The chooser and the other versions stay on paper.
ORIGINAL_REAL_ONLY = False  # was True (Dec 8 13:32 - Dec 9 02:50)
# Mel, Dec 9 02:50 UTC: real 15-min money on exactly these three versions, mirroring their paper bets: the quiet-market
# reversal, the Kronos version and the 15c+ edge version. Everything else (the original included) is paper only.
REAL_ONLY = {"fifteen_fadeqa"}  # Mel, Dec 28 02:37 UTC (card): VWAP version fifteen_fadeqv off real money (-18c on 21 bets since its pass); paper continues.  # Mel, Dec 23 15:21 UTC: "trade with the strategies that passed": fifteen_fadeq (any-hour quiet reversal, never passed the pipeline) off real money, paper continues.  # fadeqv: passed Dec 22 (wave13). fadeqa: passed the 15-min pipeline Dec 20 (Mel, Dec 15: passes go to real money right away). Mel, Dec 16 19:22 UTC: "don't use the strategy that lost the entire wallet ... just use the ones that are good": the original ("fifteen") is off real money (paper continues)
_REAL_ONLY_BEFORE_DEC16 = {"fifteen_fadeq", "fifteen"}  # Mel, Dec 9 15:21 UTC: "apply any passing strategy and use the strategy from the original successful run": the quiet reversal (only pass) + the original as it ran Dec 7; Kronos and 15c+ (not passed) back to paper
LIVE_SYMBOLS = {"BTC-USD", "ETH-USD", "SOL-USD"}  # BTC-only rule of Dec 8 16:57 replaced by Mel's Dec 9 pick  # Mel, Dec 8 16:57 UTC: real 15-min bets on BTC only for now (ETH/SOL paper only)


def chooser_live():
    """Real money through the chooser: on whenever real 15-minute bets are not paused (switch and keys present)."""
    return (not LIVE_PAUSED and os.environ.get("LIVE_TRADING_ENABLED") == "true" and bool(os.environ.get("KALSHI_LIVE_API_KEY_ID"))
            and bool(os.environ.get("KALSHI_LIVE_PRIVATE_KEY")) and not os.path.exists(os.path.join(HERE, "KILL_SWITCH")))


def live_enabled(key="fifteen"):
    import promoter  # moved back to paper if the paper 15-minute bets start losing (Mel, Dec 7)
    if ORIGINAL_REAL_ONLY and key != "fifteen": return False
    if REAL_ONLY and key not in REAL_ONLY: return False
    return (not LIVE_PAUSED and key not in LIVE_OFF and (promoter.is_real(key) or (ORIGINAL_REAL_ONLY and key == "fifteen") or key in REAL_ONLY) and os.environ.get("LIVE_TRADING_ENABLED") == "true" and os.environ.get("KALSHI_LIVE_API_KEY_ID")
            and os.environ.get("KALSHI_LIVE_PRIVATE_KEY") and not os.path.exists(os.path.join(HERE, "KILL_SWITCH")))


def live_settle(L, log):
    for b in list(L["open"]):
        end = dt.datetime.fromisoformat(b["window_end"])
        if dt.datetime.now(dt.timezone.utc) < end + dt.timedelta(minutes=6): continue
        try:
            result = (get(f"/markets/{b['ticker']}").get("market") or {}).get("result")
        except Exception:
            continue
        if result not in ("yes", "no"): continue
        payout = b["filled"] * (1.0 if result == b["pick"] else 0.0)
        b.update({"result": result, "won": result == b["pick"], "payout": payout, "pnl": round(payout - b["cost"], 2)})
        L["open"].remove(b); L["closed"].append(b)
        day = b["window_end"][:10]
        L.setdefault("days", {}).setdefault(day, 0.0); L["days"][day] = round(L["days"][day] + b["pnl"], 2)


def live_bet(L, look, pick, ask, log, strategy="fifteen", edge=None):
    """Place one small real bet mirroring a paper bet. Returns a note."""
    today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    if not LIVE_DAY_STOP_OFF and L.get("days", {}).get(today, 0.0) <= -LIVE_DAY_LOSS and dt.datetime.now(dt.timezone.utc) >= dt.datetime.fromisoformat(LIVE_DAY_STOP_OFF_UNTIL): return f"real: skipped, down ${-L['days'][today]:.2f} today"
    if edge is not None and edge < LIVE_MIN_EDGE: return f"real: skipped, edge under {LIVE_MIN_EDGE * 100:.0f}c"
    same = [b for b in L["open"] if b.get("ticker") == look.get("ticker")]
    if same and any(b.get("pick") != pick for b in same): return "real: skipped, already on the other side of this market"
    in_play = sum(b["cost"] for b in L["open"])
    # the order allows LIVE_SLIP_CENTS over the ask, so a fill can cost a few cents per contract more than the target
    cents = min(99, math.ceil(ask * 100) + LIVE_SLIP_CENTS)
    per = ask + fee(ask)  # Mel, Dec 7 16:05: size on the ask; a fill a little over the target is fine
    in_window = sum(b["cost"] for b in L["open"] if b.get("window_end") == look.get("window_end"))  # whole 15-min window, every coin
    wmax = LIVE_WINDOW_STRONG_MAX if edge is not None and edge >= LIVE_STRONG_EDGE else LIVE_WINDOW_MAX
    room = min(live_size(edge if edge is not None else LIVE_MIN_EDGE), LIVE_BUDGET - in_play, wmax - in_window)
    # Mel, Dec 8 11:10: $7.50 per version per 15-min window (all coins together)
    in_window_strat = sum(b["cost"] for b in L["open"] if b.get("window_end") == look.get("window_end") and b.get("strategy", "fifteen") == strategy)
    room = min(room, LIVE_STRAT_WINDOW_MAX - in_window_strat)
    if same: room = min(room, LIVE_ADDON_BET)
    if ask < DEEP_LONGSHOT_MAX: room = min(room, DEEP_LONGSHOT_BET)
    if room <= 0: return f"real: skipped, {strategy} already has the ${LIVE_STRAT_WINDOW_MAX:.2f} window limit in play"
    import time
    bal, err = None, None
    for i in range(4):  # Kalshi can briefly refuse when the swing bot is busy on the same account: retry
        bal, err = live_call("GET", "/portfolio/balance")
        if not err and bal and bal.get("balance") is not None: break
        time.sleep(1 + i)
    if err or not bal or bal.get("balance") is None:
        log["errors"].append(f"real balance: {err}")
        return f"real: skipped, balance unreadable (status {(err or {}).get('status') or (err or {}).get('error')})"
    cash = float(bal.get("balance", 0)) / 100
    room = min(room, cash)
    n = math.floor(room / per)
    if n < 1:
        why = ("predictions balance" if cash < min(LIVE_MAX_BET, LIVE_BUDGET - in_play, wmax - in_window)
               else "the window limit" if wmax - in_window < LIVE_BUDGET - in_play else "budget left after open bets")
        return f"real: skipped, ${room:.2f} room is under one contract (${per:.2f}); limited by {why}"
    # cents (set above): a little room so the order fills when the ask moves
    # V2 order endpoint: side refers to the YES leg only. Buying NO at c cents = selling YES at (100 - c) cents.
    body = {"ticker": look["ticker"], "side": "bid" if pick == "yes" else "ask", "count": f"{n}.00",
            "price": f"{(cents if pick == 'yes' else 100 - cents) / 100:.2f}", "time_in_force": "immediate_or_cancel",
            "self_trade_prevention_type": "taker_at_cross", "client_order_id": __import__("uuid").uuid4().hex}
    res, err = live_call("POST", "/portfolio/events/orders", body)
    o = (res or {}).get("order") or res or {}
    filled = float(o.get("fill_count") or 0)
    rec = {"ticker": look["ticker"], "symbol": look["symbol"], "pick": pick, "limit_cents": cents, "asked": n, "filled": filled,
           "cost": round(filled * (cents / 100 + fee(cents / 100)), 2), "window_end": look["window_end"],
           "placed_at": dt.datetime.now(dt.timezone.utc).isoformat(), "order_id": o.get("order_id"), "error": err, "strategy": strategy,
           # Dec 15 (Mel: use real trades in the tests): the quoted ask and Kalshi's own fill/fee fields, so the pipeline can
           # measure real fill costs (fill_costs.py)
           "quoted_ask": round(float(ask), 4),
           "fill_info": {k: v for k, v in o.items() if any(x in k for x in ("fill", "fee", "cost", "price"))}}
    L.setdefault("log", []).append(rec)
    if filled: L["open"].append(rec)
    return f"real: {'error ' + str(err.get('status')) if err else f'{filled:.0f} of {n} filled at up to {cents}c'}"


L2_DIR = os.path.join(HERE, "data", "fifteen_l2")


def record_l2(sym, look, now):
    """Level 2 snapshot once a minute per coin (Mel, Dec 7: "Level 2 market data may help"): Kalshi's order book for the
    15-minute market and Coinbase's spot book. Public market data only. Outcomes are joined later by the L2 study; nothing
    trades on this until a test on the collected data passes."""
    os.makedirs(L2_DIR, exist_ok=True)
    path = os.path.join(L2_DIR, now.strftime("%Y-%m-%d") + ".jsonl")
    key = now.strftime("%H:%M")
    seen = os.path.join(L2_DIR, ".last.json")
    last = json.load(open(seen)) if os.path.exists(seen) else {}
    if last.get(sym) == now.strftime("%Y-%m-%d ") + key: return
    row = {"t": now.isoformat(timespec="seconds"), "symbol": sym, "ticker": look.get("ticker"), "window": look.get("window"),
           "minutes_left": look.get("minutes_left"), "p_up": look.get("p_up"), "yes_ask": look.get("yes_ask"), "no_ask": look.get("no_ask"), "target": look.get("target")}
    try:
        ob = get(f"/markets/{look['ticker']}/orderbook").get("orderbook") or {}
        def lv(side):  # resting bids for YES / for NO, as (price in dollars, contracts)
            if ob.get(side + "_dollars"): return [(float(p), float(q)) for p, q in ob[side + "_dollars"]]
            return [(float(p) / 100, float(q)) for p, q in (ob.get(side) or [])]
        yes, no = lv("yes"), lv("no")
        row["k_yes_depth"], row["k_no_depth"] = round(sum(q for _, q in yes), 2), round(sum(q for _, q in no), 2)
        row["k_yes_top"], row["k_no_top"] = (max(yes)[0] if yes else None), (max(no)[0] if no else None)
    except Exception as e:
        row["k_err"] = type(e).__name__
    try:
        req = urllib.request.Request(f"https://api.exchange.coinbase.com/products/{sym}/book?level=2", headers={"User-Agent": "paper-trading-bot"})
        with urllib.request.urlopen(req, timeout=8) as r: bk = json.load(r)
        bids = [(float(p), float(q)) for p, q, *_ in bk.get("bids", [])]; asks = [(float(p), float(q)) for p, q, *_ in bk.get("asks", [])]
        mid = (bids[0][0] + asks[0][0]) / 2
        for bp in (10, 25, 50):  # resting size within 0.10%, 0.25%, 0.50% of mid, in coins
            w = mid * bp / 10000
            bv = sum(q for p, q in bids if p >= mid - w); av = sum(q for p, q in asks if p <= mid + w)
            row[f"cb_imb_{bp}"] = round((bv - av) / (bv + av), 4) if bv + av else None
        row["cb_mid"], row["cb_spread_bps"] = round(mid, 4), round((asks[0][0] - bids[0][0]) / mid * 10000, 3)
        look["cb_imb_50"] = row.get("cb_imb_50")  # for the order-book paper version (fifteen_book)
    except Exception as e:
        row["cb_err"] = type(e).__name__
    with open(path, "a") as fh: fh.write(json.dumps(row) + "\n")
    last[sym] = now.strftime("%Y-%m-%d ") + key; json.dump(last, open(seen, "w"))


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


# Paper variants (Mel, Dec 7 12:03 UTC: if none beats the current bot right away, paper trade them like the other strategies and
# use one with the original once it does better). Each has its own paper wallet; the promoter moves one to real money when
# its paper record over the last 14 days is profitable AND beats the original 15-minute bot's per-dollar return.
VARIANTS = {
    "fifteen_fadeqv": "quiet reversal, low volume, Asia hours, move pushed price away from the day's VWAP (passed the 15-min pipeline Dec 22: +13.0c/bet on 218, t 3.97; holdout +11.2c on 66, t 1.94)",
    "fifteen_fadeqa": "quiet reversal, low volume, Asia hours (passed the 15-min pipeline Dec 20: +10.9c/bet on 261, t 3.68; holdout +9.8c on 91, t 2.0): quiet-market reversal only when the window ends 00:00-07:45 UTC and Coinbase volume over the last hour is under the past day's median hour",
    "fifteen_fadeq": "quiet-market reversal (real money, Mel Dec 8 10:23): bets AGAINST a 15-min move of 1.5+ typical moves when the last hour is quieter than the day (passed the 30-day test)",  # checked first on every look (Mel, Dec 8 10:32), then all trade as normal
    "fifteen_peak": "waits until the 5c+ edge stops growing (compared with about a minute earlier)",
    "fifteen_m7": "waits until minute 7, then takes the first 5c edge",
    "fifteen_e10": "only bets on a 10c+ edge",
    "fifteen_mid": "only bets on a 5c+ edge when the contract costs 45-55c (Mel, Dec 7)",
    "fifteen_kronos": "uses the Kronos candle forecast's odds instead of the bot's model (5c+ edge)",
    "fifteen_o5": "original rule as it was: first 5c+ edge, no wait (Mel, Dec 8 11:58)",
    "fifteen_e15": "only bets on a 15c+ edge (Mel, Dec 8 10:21: real money)",
    "fifteen_book": "order book (paper): bets the side Coinbase's book leans toward when resting size within 0.5% of the price is 20%+ one-sided (fifteen_ideas.py: +28c on 28 bets, too few to trust yet)",
    "fifteen_fade": "reversal: bets AGAINST a 15-min move of 1+ typical moves, contract 25-75c, no model edge needed (Mel, Dec 8: real-money test)",
}
FADE_Z, FADE_LO, FADE_HI = 1.0, 0.25, 0.75
QUIET_Z, QUIET_VOLR = 1.5, 0.90
ASIA_END_HOUR, LOWVOL_SV = 8, 1.0  # fifteen_fadeqa (ideas15/wave7.py): window end hour < 8 UTC, spot volume ratio < 1.0
FADEQ_QUIET_ONLY = True  # Mel, Dec 17 02:48 UTC (card): back to quiet markets only (60-day test: quiet +2.3c/bet on 1,111, busy -2.3c on 2,111). Was False from Dec 16 19:22.


def promoter_real(key):
    try:
        import promoter
        return promoter.is_real(key)
    except Exception:
        return False  # fifteen_regime.py: low third of (60-min typical move / 1-day typical move), cut set on the first half


def vol_ratio(sym, closes):
    """Typical 1-min move over the last hour vs over the last day (day value cached 15 min in /tmp)."""
    path = "/tmp/vol_day.json"
    try: cache = json.load(open(path))
    except Exception: cache = {}
    c = cache.get(sym) or {}
    if not c or dt.datetime.now(dt.timezone.utc).timestamp() - c.get("at", 0) > 900:
        day = [x for _, x in coinbase_hist(sym, 1)]
        r = sorted(abs(math.log(b / a)) for a, b in zip(day[:-1], day[1:]))
        if len(r) < 600: return None
        c = {"at": dt.datetime.now(dt.timezone.utc).timestamp(), "sday": r[len(r) // 2]}
        cache[sym] = c; json.dump(cache, open(path, "w"))
    r60 = sorted(abs(math.log(b / a)) for a, b in zip(closes[-61:-1], closes[-60:]))
    return r60[30] / max(c["sday"], 1e-9) if len(r60) >= 60 else None


def spot_vol_ratio(sym, want_vwap=False):
    """Coinbase volume of the last 60 min vs the median 60-min volume over the past day (as fifteen_rr3.spot_volr; cached 2 min).
    want_vwap=True returns (sv, day_vwap): volume-weighted price of completed 1-min bars since 00:00 UTC (as fifteen_rr3.trend_fields vwd)."""
    path = "/tmp/vol_spot.json"
    try: cache = json.load(open(path))
    except Exception: cache = {}
    c = cache.get(sym) or {}
    now = dt.datetime.now(dt.timezone.utc).timestamp()
    if c and now - c.get("at", 0) < 120: return (c.get("sv"), c.get("vwap")) if want_vwap else c.get("sv")
    import time as _t
    end = dt.datetime.now(dt.timezone.utc).replace(second=0, microsecond=0); out = {}; t = end
    while t > end - dt.timedelta(days=1.05):
        s = t - dt.timedelta(minutes=300)
        req = urllib.request.Request(f"https://api.exchange.coinbase.com/products/{sym}/candles?granularity=60&start={s.isoformat()}&end={t.isoformat()}",
                                     headers={"Accept": "application/json", "User-Agent": "paper-trading-bot"})
        rows = []
        for k in range(3):
            try:
                with urllib.request.urlopen(req, timeout=15) as r: rows = json.load(r); break
            except Exception: _t.sleep(1 + k)
        for ts, _l, _h, _o, _c, v, *_ in rows: out[int(ts)] = (float(v), float(_c))
        t = s; _t.sleep(0.12)
    keys = [k for k in sorted(out) if k < end.timestamp()]  # completed 1-min bars only, like the test
    vols = [out[k][0] for k in keys]
    day0 = end.replace(hour=0, minute=0).timestamp()
    pv = sum(out[k][0] * out[k][1] for k in keys if k >= day0); vv = sum(out[k][0] for k in keys if k >= day0)
    vwap = pv / vv if vv > 0 else None
    sv = None
    if len(vols) >= 1440:
        j = len(vols) - 1
        hv = [sum(vols[j - k * 60 - 59:j - k * 60 + 1]) for k in range(24)]
        sv = round(hv[0] / max(sorted(hv)[12], 1e-9), 3)
    cache[sym] = {"at": now, "sv": sv, "vwap": vwap}; json.dump(cache, open(path, "w"))
    return (sv, vwap) if want_vwap else sv


def fade_pick(notes, yes_ask, no_ask, zmin=None):
    """Reversal version: the side against the last 15 minutes' move, when that move is 1+ typical 15-min moves."""
    try:
        sig = float(re.search(r"typical 1-min move ([\d.]+)%", notes).group(1)) / 100
        m15 = float(re.search(r"15-min momentum ([+-]?[\d.]+)%", notes).group(1)) / 100
    except Exception:
        return None, "skip: no momentum read"
    z = m15 / max(sig * math.sqrt(15), 1e-6)
    if abs(z) < (zmin or FADE_Z): return None, f"pass: 15-min move {z:+.1f} typical moves"
    pick = "no" if z > 0 else "yes"; ask = yes_ask if pick == "yes" else no_ask
    if not FADE_LO <= ask <= FADE_HI: return None, f"pass: {pick} costs {ask * 100:.0f}c"
    return (pick, ask, z), ""


def kronos_p(sym, end, now):
    """Kronos odds from the background forecaster (kronos_live.py), if fresh and for this window."""
    try:
        k = json.load(open("/tmp/kronos_live.json")).get(sym) or {}
        if k.get("window_end") == end.isoformat() and (now - dt.datetime.fromisoformat(k["at"])).total_seconds() < 150: return k["p_up"]
    except Exception:
        pass
    return None


MAX_BETS_PER_WINDOW = 99  # Mel, Dec 8 10:30: no window limit, only per-bet size; a repeat bet still needs a new edge (same side, 5c+ cheaper)


def second_bet_ok(prior, pick, ask, edge, now=None):
    """A new edge after a first bet in this window: same side at least 5c cheaper than the last entry. Not just the same signal again."""
    if not prior: return True, ""
    if len(prior) >= MAX_BETS_PER_WINDOW: return False, f"already bet {len(prior)} times this window"
    last = prior[-1]
    if now is not None and (now - dt.datetime.fromisoformat(last["opened_at"])).total_seconds() < GAP_BETWEEN_BETS_S:
        return False, f"wait: under {GAP_BETWEEN_BETS_S} s since the last bet"
    if pick == last["pick"] and ask <= last["price"] - 0.05 and edge >= EDGE_MIN: return True, "second bet: same side, 5c+ cheaper"
    # Mel, Dec 7 13:08: same side only (no second bet on the other side)
    return False, "already bet this window (no new edge)"


# Real-money chooser (Mel, Dec 8 11:58: "allow each strategy to be used as the bot feels best, not with certain allocations
# or requirements" and "it doesn't need to enter immediately"). Every version still finds its own signals on paper. For real
# money, on each look the bot takes the signals for one coin and picks the one whose version has done best lately: paper
# return per $1 over the last CHOOSER_DAYS days, blended with its 30-day real-price test (worth 30 bets) so a few lucky or
# unlucky bets can't decide it. It skips
# versions that are clearly losing lately (score under CHOOSER_MIN). It does not have to enter at once: a pick must still be
# there on a later look (25 s+) at the same or a better price before money goes in; if the price is moving its way it waits a
# look for the better price. One real position per coin per window (a second only on the same side, 5c+ cheaper).
CHOOSER_DAYS, CHOOSER_MIN, CHOOSER_CONFIRM_S = 3, -0.05, 25
CHOOSER_EXCLUDE = {"fifteen_book"}  # research-only until its own test passes (100+ bets)
_SCORES = {}


_HIST = {}


def _version_bets(key):
    if key not in _HIST:
        try: _HIST[key] = [b for b in json.load(open(os.path.join(HERE, "wallets", f"{key}.json"))).get("closed", []) if b.get("cost")]
        except Exception: _HIST[key] = []
    return _HIST[key]


def _ret(bs):
    c = sum(b["cost"] for b in bs); return (sum(b.get("pnl", 0) for b in bs) / c if c else 0.0), len(bs)


def chooser_score(key, now, cand=None):
    """Mel, Dec 8 12:01: rate each setup by how often matching or similar setups have won across the version's WHOLE record,
    the last 3 days adding some weight. Layers, each shrunk toward the one above by 20 bets' worth:
      version's 30-day real-price test -> version's whole paper record -> same coin and side -> same coin, side, price band and
      momentum direction (the closest match). Then 80% that, 20% the version's last 3 days (shrunk)."""
    ck = (key, json.dumps(learn_features(cand), sort_keys=True) if cand else "")
    if ck in _SCORES: return _SCORES[ck]
    prior = 0.0
    try:
        t = {x["key"]: x for x in json.load(open(os.path.join(HERE, "dashboard", "fifteen_tests.json")))["rows"]}.get(key) or {}
        if t.get("test_cents_per_bet") is not None and (t.get("test_bets") or 0) >= 100: prior = t["test_cents_per_bet"] / 50
    except Exception:
        pass
    bets = _version_bets(key)
    def shrink(r, n, above, k=20): return (r * n + above * k) / (n + k)
    s0 = shrink(*_ret(bets), prior, 30)
    score = s0
    if cand:
        f = learn_features(cand)
        fb = [(b, learn_features(b)) for b in bets]
        lvl1 = [b for b, g in fb if g.get("coin") == f.get("coin") and g.get("side") == f.get("side")]
        s1 = shrink(*_ret(lvl1), s0)
        lvl2 = [b for b in lvl1 if all(learn_features(b).get(x) == f.get(x) for x in ("price", "momentum"))]
        score = shrink(*_ret(lvl2), s1)
    since = (now - dt.timedelta(days=CHOOSER_DAYS)).isoformat()
    r3, n3 = _ret([b for b in bets if b.get("opened_at", "") >= since])
    final = 0.8 * score + 0.2 * (r3 * n3 / (n3 + 30))
    _SCORES[ck] = round(final, 4); return _SCORES[ck]


def learn_features(b):
    import learn_review
    try: return learn_review.features(b)
    except Exception: return {}


def choose_real(look, sym, end, now, live, L, log):
    cands = look.get("_cands") or []
    wend = end.isoformat()
    pend = L.setdefault("chooser_pending", {})
    for k in [k for k, v in pend.items() if v.get("window_end", "") < now.isoformat()]: pend.pop(k)
    if not cands: pend.pop(sym, None); return
    for c in cands:
        c["score"] = chooser_score(c["key"], now, {"symbol": sym, "pick": c["pick"], "price": c["ask"], "edge": c["edge"],
                                                   "analysis": look.get("analysis"), "opened_at": now.isoformat()})
    best = max(cands, key=lambda c: (c["score"], c["edge"]))
    look["chooser"] = f"best: {best['key']} {best['pick']} at {best['ask'] * 100:.0f}c (similar-setup score {best['score']:+.3f})"
    if best["score"] < CHOOSER_MIN: look["chooser"] += "; skip: that version is losing lately"; return
    prior = [b for b in L["open"] if b.get("window_end") == wend and b.get("symbol") == sym]
    if prior:
        last = prior[-1]
        if len(prior) >= MAX_BETS_PER_WINDOW or best["pick"] != last["pick"] or best["ask"] > last.get("limit_cents", 100) / 100 - 0.05:
            look["chooser"] += "; already in this window"; return
    p = pend.get(sym)
    if not p or p.get("window_end") != wend or p.get("key") != best["key"] or p.get("pick") != best["pick"]:
        pend[sym] = {"window_end": wend, "key": best["key"], "pick": best["pick"], "ask": best["ask"], "at": now.isoformat()}
        look["chooser"] += "; waiting one more look to confirm"; return
    if (now - dt.datetime.fromisoformat(p["at"])).total_seconds() < CHOOSER_CONFIRM_S: return
    if best["ask"] > p["ask"] + 0.01:
        p.update({"ask": best["ask"], "at": now.isoformat()}); look["chooser"] += "; price got worse, re-checking"; return
    if best["ask"] <= p["ask"] - 0.02 and not p.get("waited"):
        p.update({"ask": best["ask"], "at": now.isoformat(), "waited": True}); look["chooser"] += "; price improving, waiting for a better fill"; return
    pend.pop(sym, None)
    if not (live and look.get("ticker")): look["chooser"] += "; would bet (real money paused)"; return
    r = live_bet(L, {**look, "window_end": wend}, best["pick"], best["ask"], log, strategy=best["key"], edge=max(best["edge"], LIVE_MIN_EDGE))
    L["last_notes"] = (L.get("last_notes", []) + [{"at": now.strftime("%Y-%m-%d %H:%M"), "note": f"chooser {best['key']} {r}"}])[-20:]
    look.setdefault("real_variants", []).append(f"chooser {best['key']}: {r}")


def variant_step(key, vw, sym, look, p_up, yes_ask, no_ask, target, notes, start, end, left, now, live, L, log, dry=False):
    """One look for one paper variant: settle-free (run() settles), returns a short decision string.
    dry=True: only says whether the version has a signal right now (for the real-money chooser), ignoring its paper bets."""
    wend = end.isoformat()
    if 15 - left < EARLY_MINUTES_IN: return f"wait: first {EARLY_MINUTES_IN * 60:.0f} s of the window"
    prior = [b for b in vw["open"] if b["window_end"] == wend and b["symbol"] == sym]
    if not dry and len(prior) >= MAX_BETS_PER_WINDOW: return f"already bet {len(prior)} times this window"
    if key == "fifteen_kronos":
        p_up = kronos_p(sym, end, now)
        if p_up is None: return "skip: no fresh Kronos forecast"
    options = [("yes", p_up, yes_ask), ("no", 1 - p_up, no_ask)]
    pick, prob, ask = max(options, key=lambda o: o[1] - o[2] - fee(o[2]))
    edge = prob - ask - fee(ask)
    if key == "fifteen_book":
        imb = look.get("cb_imb_50")
        if imb is None or abs(imb) < 0.2 or left < 3: return f"pass: book imbalance {imb}"
        pick = "yes" if imb > 0 else "no"; ask = yes_ask if pick == "yes" else no_ask
        if not 0.05 <= ask <= 0.90: return f"pass: {pick} costs {ask * 100:.0f}c"
        prob = p_up if pick == "yes" else 1 - p_up; edge = prob - ask - fee(ask)
    if key in ("fifteen_fade", "fifteen_fadeq", "fifteen_fadeqa", "fifteen_fadeqv"):
        if left < 3: return "pass: under 3 min left"
        if key in ("fifteen_fadeqa", "fifteen_fadeqv") and end.hour >= ASIA_END_HOUR: return "pass: outside Asia hours (windows ending 00:00-07:45 UTC)"
        if key in ("fifteen_fadeqa", "fifteen_fadeqv") or (key == "fifteen_fadeq" and FADEQ_QUIET_ONLY):
            vr = look.get("vol_ratio")
            if vr is None or vr > QUIET_VOLR: return f"pass: market not quiet (hour/day move {vr})"
        fp, why = fade_pick(notes, yes_ask, no_ask, QUIET_Z if key in ("fifteen_fadeq", "fifteen_fadeqa", "fifteen_fadeqv") else FADE_Z)
        if not fp: return why
        if key in ("fifteen_fadeqa", "fifteen_fadeqv"):
            try: sv, vwap = spot_vol_ratio(sym, want_vwap=True)
            except Exception: sv, vwap = None, None
            if sv is None or sv >= LOWVOL_SV: return f"pass: Coinbase hour volume {sv} of the day's median hour"
            if key == "fifteen_fadeqv":  # ideas15/wave13.py: the move pushed price AWAY from the day's VWAP (pick fades it)
                px = look.get("spot")
                if not vwap or not px: return "pass: no day VWAP / price"
                if (px > vwap) != (fp[0] == "no"): return f"pass: move not away from the day's VWAP ({px:.6g} vs {vwap:.6g})"
        pick, ask, fade_z = fp; prob = p_up if pick == "yes" else 1 - p_up; edge = prob - ask - fee(ask)
    if not dry:
        ok2, why2 = second_bet_ok(prior, pick, ask, 1.0 if key in ("fifteen_fade", "fifteen_fadeq", "fifteen_fadeqa", "fifteen_fadeqv", "fifteen_book") else edge, now)
        if not ok2: return why2
    hist = vw.setdefault("edge_hist", {}).setdefault(sym, [])
    if not dry: hist[:] = [h for h in hist if h[0] >= start.timestamp()] + [[now.timestamp(), edge]]
    if not 0.02 <= ask <= 0.98: return "pass: price out of range"
    if key == "fifteen_peak":
        prev = [h[1] for h in hist if now.timestamp() - 90 <= h[0] <= now.timestamp() - 50]
        ok = bool(prev) and prev[-1] >= EDGE_MIN and EDGE_MIN <= edge <= prev[-1]
    elif key == "fifteen_m7":
        ok = 15 - left >= 7 and edge >= EDGE_MIN
    elif key == "fifteen_mid":
        ok = edge >= EDGE_MIN and 0.45 <= ask < 0.55
    elif key in ("fifteen_fade", "fifteen_fadeq", "fifteen_fadeqa", "fifteen_fadeqv", "fifteen_book"):
        ok = True
    elif key == "fifteen_e15":
        ok = edge >= 0.15
    elif key == "fifteen_o5":
        ok = edge >= EDGE_MIN  # Mel, Dec 8 11:58: wait rule off, back to the original 5c+
    else:
        ok = edge >= 0.10
    if not ok: return f"pass: edge {edge * 100:+.1f}c"
    try:  # Mel, Dec 8 11:26: learn from losing bets (learn_review.py, checked in both halves of the record)
        import learn_review
        rule = learn_review.blocked(key, {"symbol": sym, "pick": pick, "price": ask, "edge": edge, "analysis": notes, "opened_at": now.isoformat()})
        if rule: return f"skip: learned from losses ({rule})"
    except Exception:
        pass
    if dry: return {"key": key, "pick": pick, "ask": ask, "edge": edge}
    kelly = edge / (1 - ask)
    stake = vw["cash"] * MAX_STAKE if key in ("fifteen_fade", "fifteen_fadeq", "fifteen_fadeqa", "fifteen_fadeqv", "fifteen_book") else min(vw["cash"] * MAX_STAKE, vw["cash"] * kelly * KELLY_FRAC)
    contracts = math.floor(stake / (ask + fee(ask)))
    if contracts < 1: return "pass: stake under one contract"
    cost = contracts * (ask + fee(ask)); strength = round(min(100, max(1, 30 + edge * 400)))
    b = {"id": vw["next_id"], "symbol": sym, "ticker": look.get("ticker"), "pick": pick, "price": ask, "contracts": contracts,
         "cost": round(cost, 2), "target": float(target), "p_model": round(prob, 3), "edge": round(edge, 3), "strength": strength,
         "opened_at": now.isoformat(), "window_end": wend, "closes_at": wend, "variant": key, "analysis": notes,
         "verdict": f"{pick.upper()} {strength}/100 ({VARIANTS[key]}): model {prob:.0%} vs {ask * 100:.0f}c + fee, edge {edge * 100:.0f}c, {contracts} contracts for ${cost:.2f}."}
    vw["next_id"] += 1; vw["cash"] -= cost; vw["open"].append(b)
    note = b["verdict"]
    if key in REAL_ONLY and live and look.get("ticker") and sym in LIVE_SYMBOLS and (busy(notes) or key in BUSY_EXEMPT) and live_enabled(key):  # Mel, Dec 9: real money mirrors these versions' paper bets
        r = live_bet(L, {**look, "window_end": wend}, pick, ask, log, strategy=key, edge=max(edge, LIVE_MIN_EDGE))
        L["last_notes"] = (L.get("last_notes", []) + [{"at": now.strftime("%Y-%m-%d %H:%M"), "note": f"{key} {r}"}])[-20:]
        look.setdefault("real_variants", []).append(f"{key}: {r}")
    return note


COMBO_WALLET = os.path.join(HERE, "wallets", "fifteen_combo.json")
COMBO_LO, COMBO_HI, COMBO_STAKE = 0.60, 0.95, 10.0
COMBO_OTHER = ["KXXRP15M", "KXDOGE15M", "KXADA15M", "KXBCH15M", "KXBNB15M", "KXHYPE15M", "KXTON15M", "KXNEAR15M", "KXZEC15M"]


def other_coin_quotes(end):
    """Quotes for the other coins' 15-min markets closing at `end` (paper combos only), read in parallel with short
    timeouts so the live look is not slowed much; called at most once per window."""
    import concurrent.futures as cf
    def one(series):
        try:
            req = urllib.request.Request(API + f"/markets?series_ticker={series}&status=open&limit=20", headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=4) as r: ms = json.load(r).get("markets", [])
            for m in ms:
                if m.get("close_time") and abs((dt.datetime.fromisoformat(m["close_time"].replace("Z", "+00:00")) - end).total_seconds()) < 90:
                    ya, na = dollars(m, "yes_ask"), dollars(m, "no_ask")
                    if ya and na: return {"symbol": series[2:-3], "ticker": m["ticker"], "yes_ask": ya, "no_ask": na}
        except Exception: return None
    with cf.ThreadPoolExecutor(9) as ex: return [q for q in ex.map(one, COMBO_OTHER) if q]


def combo_step(looks, end, left, now, vws=None):
    """PAPER ONLY combo (Mel, Dec 22: "paper trade combos also"): when BTC, ETH and SOL all lean the same way (each leg's
    ask on that side 60-95c) at any look in the window, paper-buy the same-side combo (once per combo and side per window), $10 a bet.
    Real combo prices are not read, so the price is an ASSUMPTION, recorded two ways:
      price_cautious = the cheapest leg's ask (the all-three chance can't be above any one leg's, so this is the most a
                       fair combo could cost; P/L at this price is the cautious figure);
      price_multiplied = the three asks multiplied (only right if the coins moved independently; flatters the result).
    Mel, Dec 22 ("Try the already used strategies with combos but have the results separately"): also, when a 15-min
    version's own paper bets take the same side on 2+ coins in one window, paper-buy those legs as a combo, kept per
    version under its own key (strategy field), apart from its single bets. Same assumed pricing.
    Never real money: not in VARIANTS, the promoter or REAL_ONLY."""
    cw = json.load(open(COMBO_WALLET)) if os.path.exists(COMBO_WALLET) else {"start_cash": 1000.0, "open": [], "closed": [], "next_id": 1,
        "rule": "paper only: BTC+ETH+SOL same-side combo when every leg's ask is 60-95c, any time in the window; prices assumed (cautious = cheapest leg, multiplied = product)"}
    got = {}
    for c in list(cw["open"]):  # settle from Kalshi results once every leg has settled
        if now < dt.datetime.fromisoformat(c["window_end"]) + dt.timedelta(minutes=2): continue
        res = []
        for leg in c["legs"]:
            if leg["ticker"] not in got:
                try: got[leg["ticker"]] = get(f"/markets/{leg['ticker']}").get("market", {}).get("result")
                except Exception: got[leg["ticker"]] = None
            res.append(got[leg["ticker"]])
        if any(r not in ("yes", "no") for r in res): continue
        won = all(r == c["side"] for r in res)
        for k in ("cautious", "multiplied"):
            n = COMBO_STAKE / c[f"price_{k}"]; c[f"pnl_{k}"] = round((n if won else 0) - COMBO_STAKE, 2)
        c.update({"results": res, "won": won}); cw["open"].remove(c); cw["closed"].append(c)
    wend = end.isoformat()
    legs = {l.get("symbol"): l for l in looks if l.get("ticker") and l.get("yes_ask") is not None and l.get("no_ask") is not None}
    note = "no combo"
    # Mel, Dec 22: "Make it so a combo can be just 2 coins too": each pair leaning the same way has its own record too
    sets = {"lean3": ("BTC-USD", "ETH-USD", "SOL-USD"), "lean2_btc_eth": ("BTC-USD", "ETH-USD"),
            "lean2_btc_sol": ("BTC-USD", "SOL-USD"), "lean2_eth_sol": ("ETH-USD", "SOL-USD")}
    # Mel, Dec 22: "trade them throughout the window like the rest of the strategies": checked on every look; one entry
    # per combo and side per window, with the entry minute recorded.
    seen = cw.setdefault("seen", {}); seen = {k: v for k, v in seen.items() if k >= (end - dt.timedelta(minutes=30)).isoformat()}
    cw["seen"] = seen; sw = seen.setdefault(wend, [])
    minute = round(15 - left, 1)
    if left >= 1:
        for key, coins in sets.items():
            if any(s not in legs for s in coins): continue
            for side in ("yes", "no"):
                if f"{key}|{side}" in sw: continue
                asks = [legs[s][f"{side}_ask"] for s in coins]
                if all(COMBO_LO <= a <= COMBO_HI for a in asks):
                    prod = 1.0
                    for a in asks: prod *= a
                    sw.append(f"{key}|{side}")
                    c = {"id": cw["next_id"], "strategy": key, "window_end": wend, "side": side, "opened_at": now.isoformat(), "minute": minute, "stake": COMBO_STAKE,
                         "legs": [{"symbol": s, "ticker": legs[s]["ticker"], "ask": legs[s][f"{side}_ask"]} for s in coins],
                         "price_cautious": round(min(asks), 4), "price_multiplied": round(prod, 4), "price_assumed": True}
                    cw["next_id"] += 1; cw["open"].append(c); note = f"paper combo {key} {side.upper()} at {min(asks) * 100:.0f}c cautious / {prod * 100:.0f}c multiplied"
    # Mel, Dec 22: "include all coins for combos so it can catch all possible combos": checked through the window (other coins once a minute),
    # every pair and every triple among ALL Kalshi 15-min coins leaning the same side at 60-95c, recorded under two
    # keys by size (all_coins_pairs / all_coins_triples; legs kept per combo for a per-pair breakdown later).
    import itertools
    # other coins' quotes are read at most once a minute (9 parallel reads, 4 s timeout) to keep the live looks fast
    if left >= 1 and cw.get("all_checked") != f"{wend}|{int(15 - left)}":
        cw["all_checked"] = f"{wend}|{int(15 - left)}"
        allq = [{"symbol": l["symbol"].replace("-USD", ""), "ticker": l["ticker"], "yes_ask": l["yes_ask"], "no_ask": l["no_ask"]} for l in legs.values()] + other_coin_quotes(end)
        for side in ("yes", "no"):
            lean = [q for q in allq if COMBO_LO <= q[f"{side}_ask"] <= COMBO_HI]
            for size, key in ((2, "all_coins_pairs"), (3, "all_coins_triples")):
                for grp in itertools.combinations(lean, size):
                    gk = f"{key}|{side}|" + "+".join(sorted(q["symbol"] for q in grp))
                    if gk in sw: continue
                    sw.append(gk)
                    asks = [q[f"{side}_ask"] for q in grp]; prod = 1.0
                    for a in asks: prod *= a
                    cw["open"].append({"id": cw["next_id"], "strategy": key, "window_end": wend, "side": side, "opened_at": now.isoformat(), "minute": minute, "stake": COMBO_STAKE,
                                       "legs": [{"symbol": q["symbol"], "ticker": q["ticker"], "ask": q[f"{side}_ask"]} for q in grp],
                                       "price_cautious": round(min(asks), 4), "price_multiplied": round(prod, 4), "price_assumed": True})
                    cw["next_id"] += 1
    for c in cw["open"] + cw["closed"]: c.setdefault("strategy", "lean3")
    for key, vw in (vws or {}).items():
        mine = [b for b in vw["open"] if b["window_end"] == wend and b.get("ticker")]
        for side in ("yes", "no"):
            bs = {}
            for b in mine:
                if b["pick"] == side: bs.setdefault(b["symbol"], b)
            if len(bs) < 2 or any(c["strategy"] == key and c["window_end"] == wend and c["side"] == side for c in cw["open"] + cw["closed"][-50:]): continue
            asks = [b["price"] for b in bs.values()]
            prod = 1.0
            for a in asks: prod *= a
            cw["open"].append({"id": cw["next_id"], "strategy": key, "window_end": wend, "side": side, "opened_at": now.isoformat(), "minute": round(15 - left, 1), "stake": COMBO_STAKE,
                               "legs": [{"symbol": b["symbol"], "ticker": b["ticker"], "ask": b["price"]} for b in bs.values()],
                               "price_cautious": round(min(asks), 4), "price_multiplied": round(prod, 4), "price_assumed": True})
            cw["next_id"] += 1
    done = cw["closed"]
    by = {}
    for c in done: by.setdefault(c["strategy"], []).append(c)
    cw["by_strategy"] = {k: {"bets": len(v), "windows": len({c["window_end"] for c in v}), "won": sum(1 for c in v if c["won"]), "pnl_cautious": round(sum(c["pnl_cautious"] for c in v), 2),
                             "pnl_multiplied": round(sum(c["pnl_multiplied"] for c in v), 2)} for k, v in by.items()}
    cw["summary"] = {"bets": len(done), "won": sum(1 for c in done if c["won"]), "open": len(cw["open"]),
                     "pnl_cautious": round(sum(c["pnl_cautious"] for c in done), 2), "pnl_multiplied": round(sum(c["pnl_multiplied"] for c in done), 2)}
    json.dump(cw, open(COMBO_WALLET, "w"), indent=1)
    return {"note": note, **cw["summary"]}


def run():
    now = dt.datetime.now(dt.timezone.utc)
    os.makedirs(os.path.dirname(WALLET), exist_ok=True)
    w = json.load(open(WALLET)) if os.path.exists(WALLET) else {"start_cash": START_CASH, "cash": START_CASH, "open": [], "closed": [], "next_id": 1}
    if not w.get("refill_2026_12_16"):  # Mel, Dec 16 19:21 UTC (card): refill the original's paper wallet to $1,000 so its paper
        # bets, and the real bets that mirror them, resume (it had $1.54 left). Past record kept; the refill is logged.
        add = round(START_CASH - w["cash"], 2)
        w["cash"] = float(START_CASH); w["refill_2026_12_16"] = True
        w.setdefault("refills", []).append({"at": now.isoformat(), "added": add, "why": "Mel, Dec 16: refill to $1,000"})
    if not w.get("refill_2026_12_28"):  # Mel, Dec 28 02:36 UTC: "Refill it": second refill of the original's paper wallet (it had $1.49 left).
        # Paper only: the original isn't in REAL_ONLY, so no real bets follow.
        add = round(START_CASH - w["cash"], 2)
        w["cash"] = float(START_CASH); w["refill_2026_12_28"] = True
        w.setdefault("refills", []).append({"at": now.isoformat(), "added": add, "why": "Mel, Dec 28: refill to $1,000"})
    log = {"run_at": now.strftime("%Y-%m-%d %H:%M UTC"), "looks": [], "placed": [], "errors": []}
    settle(w, log)
    try:  # Mel, Dec 28: the original learns from its results (fifteen_learner.py). Without its learner it does not bet.
        import fifteen_learner
        LR = fifteen_learner.Live(); LR.settle(get, now)
    except Exception as e:
        LR = None; log["errors"].append(f"learner: {type(e).__name__}")
    vws = {}
    for k in VARIANTS:
        vp = os.path.join(HERE, "wallets", f"{k}.json")
        vws[k] = json.load(open(vp)) if os.path.exists(vp) else {"start_cash": START_CASH, "cash": START_CASH, "open": [], "closed": [], "next_id": 1, "rule": VARIANTS[k]}
        settle(vws[k], log)
    live = bool(live_enabled()) or any(live_enabled(k) for k in VARIANTS) or bool(chooser_live())
    live_main = bool(live_enabled())
    L = json.load(open(LIVE_STATE)) if os.path.exists(LIVE_STATE) else {"open": [], "closed": [], "days": {}}
    real_cash = None
    if live:
        live_settle(L, log)
        b_, e_ = live_call("GET", "/portfolio/balance")
        if e_: __import__("time").sleep(1); b_, e_ = live_call("GET", "/portfolio/balance")
        if b_ and b_.get("balance") is not None: real_cash = round(float(b_["balance"]) / 100, 2)
        elif e_: log["errors"].append(f"real balance: {e_}")
    log["real_money"] = live
    start, end = window_bounds(now)
    left = (end - now).total_seconds() / 60
    try: last_bet_look = float(open(_BET_CLOCK).read())
    except Exception: last_bet_look = 0.0
    bet_look = now.timestamp() - last_bet_look >= BET_EVERY_S - 5
    if bet_look: open(_BET_CLOCK, "w").write(str(now.timestamp()))
    log["bet_look"] = bet_look
    try:
        import news
        blackout = news.high_impact_within(now, 0.25, 0.75)
    except Exception:
        blackout = []
    for sym, series in SERIES.items():
        look = {"symbol": sym, "series": series, "window": f"{start:%H:%M}-{end:%H:%M} UTC", "minutes_left": round(left, 1)}
        try:
            bars = prices_1m(sym)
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
        opens = [c for t, c in bars if t < start]  # last close at or before the window start
        target = (market or {}).get("floor_strike") or (opens[-1] if opens else None)
        if not target:
            look["decision"] = "skip: no target price"; log["looks"].append(look); continue
        p_up, notes = model([c for _, c in bars], float(target), left)
        look["spot"] = bars[-1][1]
        try: look["vol_ratio"] = round(vol_ratio(sym, [c for _, c in bars]), 3)
        except Exception: look["vol_ratio"] = None
        yes_ask, no_ask = (dollars(market, "yes_ask"), dollars(market, "no_ask")) if market else (None, None)
        look.update({"ticker": (market or {}).get("ticker"), "target": float(target), "p_up": round(p_up, 3),
                     "yes_ask": yes_ask, "no_ask": no_ask, "analysis": notes})
        if look.get("ticker"):
            try: record_l2(sym, look, now)
            except Exception as e: log["errors"].append(f"l2 {sym}: {type(e).__name__}")
        prior = [b for b in w["open"] if b["window_end"] == end.isoformat() and b["symbol"] == sym]
        if len(prior) >= MAX_BETS_PER_WINDOW:
            look["decision"] = f"already bet {len(prior)} times this window"
        elif blackout:
            look["decision"] = f"skip: {blackout[0]['name']} release, no bets from 15 minutes before to 45 after"
        elif 15 - left < EARLY_MINUTES_IN:
            look["decision"] = f"wait: under {EARLY_MINUTES_IN} minutes into the window"
        elif left < MIN_MINUTES_LEFT:
            look["decision"] = f"skip: under {MIN_MINUTES_LEFT} minutes left"
        elif yes_ask is None or no_ask is None:
            look["decision"] = "skip: no Kalshi quote (paper bets need a real price)"
        else:
            closes = [c for _, c in bars]; LK = p0 = None
            if LR:  # the original's plain odds, as in the learner's test (fifteen_ml.py)
                LK = fifteen_learner.live_look(closes, yes_ask, no_ask, float(target), look["vol_ratio"]); p0 = fifteen_learner.raw_p(LK["d"], LK["sig"], left)
            options = [("yes", p0, yes_ask), ("no", 1 - p0, no_ask)] if LR else [("yes", p_up, yes_ask), ("no", 1 - p_up, no_ask)]
            pick, prob, ask = max(options, key=lambda o: o[1] - o[2] - fee(o[2]))
            edge = prob - ask - fee(ask)
            seen = LR.judged(look["ticker"]) if LR else None
            look["edge"] = round(edge, 3)
            early_ok = (min(100, max(1, 30 + edge * 400)) > EARLY_STRENGTH and (1 - ask - fee(ask)) >= EARLY_PAYOFF * (ask + fee(ask)))
            if not bet_look:
                look["decision"] = f"watching: bets are decided every {BET_EVERY_S // 60} minutes (best now {pick.upper()} at {ask * 100:.0f}c, edge {edge * 100:+.1f}c)"
            elif prior:
                look["decision"] = "already bet this window"
            elif seen:  # one judgement per coin and window, as tested
                look["decision"] = f"skip: learned from past results ({seen['pick'].upper()} wins about {seen['q']:.1%}, needs over {seen['cost']:.1%})"
            elif edge < EDGE_MIN or not 0.02 <= ask <= 0.98:
                look["decision"] = f"pass: best edge {edge * 100:+.1f} cents ({pick.upper()} at {ask * 100:.0f}c), need {EDGE_MIN * 100:.0f}"
            elif not LR:
                look["decision"] = "skip: the learner is unavailable"
            else:
                J = LR.judge(sym, look["ticker"], end, left, LK, pick, prob, ask + fee(ask) + fifteen_learner.SLIP); q = J["q"]
                kelly = max(q - ask - fee(ask), 0) / (1 - ask)  # sized on the learned chance, not the model's claim
                stake = min(w["cash"] * MAX_STAKE, w["cash"] * kelly * KELLY_FRAC)
                contracts = math.floor(stake / (ask + fee(ask)))
                if not J["took"]:
                    look["decision"] = f"skip: learned from past results ({pick.upper()} wins about {q:.1%}, needs over {J['cost']:.1%})"
                elif contracts < 1:
                    look["decision"] = "pass: stake under one contract"
                else:
                    strength = round(min(100, max(1, 30 + edge * 400)))
                    cost = contracts * (ask + fee(ask))
                    b = {"id": w["next_id"], "symbol": sym, "ticker": look["ticker"], "pick": pick, "price": ask, "contracts": contracts,
                         "cost": round(cost, 2), "target": float(target), "p_model": round(prob, 3), "p_learned": q, "edge": round(edge, 3),
                         "strength": strength, "opened_at": now.isoformat(), "window_end": end.isoformat(), "closes_at": end.isoformat(),
                         "analysis": notes,
                         "verdict": f"{pick.upper()} {strength}/100: model says {prob:.0%}, Kalshi asks {ask * 100:.0f}c plus "
                                    f"{fee(ask) * 100:.0f}c fee. Learned from {LR.m.n:,} past results, bets like this win about {q:.0%}. "
                                    f"{contracts} contracts for ${cost:.2f}, pays ${contracts:.2f} if right."}
                    w["next_id"] += 1; w["cash"] -= cost; w["open"].append(b); log["placed"].append(b)
                    look["decision"] = b["verdict"]
                    if live_main and look.get("ticker") and sym in LIVE_SYMBOLS and (busy(notes) or ask < DEEP_LONGSHOT_MAX):
                        look["real"] = live_bet(L, {**look, "window_end": end.isoformat()}, pick, ask, log, edge=edge)
                        L["last_notes"] = (L.get("last_notes", []) + [{"at": now.strftime("%Y-%m-%d %H:%M"), "note": look["real"]}])[-20:]
                        pass  # the real-money note stays in fifteen_real.json (encrypted), not in the public log
        if not blackout and left >= MIN_MINUTES_LEFT and yes_ask is not None and no_ask is not None:
            for k, vw in vws.items():
                if look.get("ticker") and k not in CHOOSER_EXCLUDE:  # Mel, Dec 8 11:58: real bets go through the chooser; every version offers its signal each look
                    try:
                        c = variant_step(k, vw, sym, look, p_up, yes_ask, no_ask, target, notes, start, end, left, now, live, L, log, dry=True)
                        if isinstance(c, dict): look.setdefault("_cands", []).append(c)
                    except Exception as e: log["errors"].append(f"chooser signal {k}: {type(e).__name__}")
                try: look.setdefault("variants", {})[k] = variant_step(k, vw, sym, look, p_up, yes_ask, no_ask, target, notes, start, end, left, now, live, L, log)
                except Exception as e: log["errors"].append(f"variant {k}: {type(e).__name__}")
            try:
                if not ORIGINAL_REAL_ONLY and not REAL_ONLY: choose_real(look, sym, end, now, live, L, log)
            except Exception as e: log["errors"].append(f"chooser: {type(e).__name__}")
        look.pop("_cands", None)
        rv = look.pop("real_variants", None)
        if rv: look["real"] = "; ".join(([look["real"]] if look.get("real") else []) + rv)
        log["looks"].append(look)
    try: log["combo"] = combo_step(log["looks"], end, left, now, {"fifteen": w, **vws})
    except Exception as e: log["errors"].append(f"combo: {type(e).__name__}")
    eq = w["cash"] + sum(b["cost"] for b in w["open"])
    done = w["closed"]
    log["summary"] = {"equity": round(eq, 2), "start_cash": w["start_cash"], "bets": len(done), "open": len(w["open"]),
                      "win_rate": round(sum(b["won"] for b in done) / len(done), 3) if done else None,
                      "pnl": round(sum(b["pnl"] for b in done), 2)}
    log["recent"] = done[-50:][::-1]
    log["open"] = w["open"]
    if LR:
        log["learner"] = LR.summary()
        try: LR.save()
        except Exception as e: log["errors"].append(f"learner save: {type(e).__name__}")
    json.dump(w, open(WALLET, "w"), indent=1)
    for k, vw in vws.items():
        json.dump(vw, open(os.path.join(HERE, "wallets", f"{k}.json"), "w"), indent=1)
    log["variants"] = {k: {"rule": VARIANTS[k], "bets": len(vw["closed"]), "open": len(vw["open"]), "pnl": round(sum(b["pnl"] for b in vw["closed"]), 2),
                           "won": sum(1 for b in vw["closed"] if b["won"])} for k, vw in vws.items()}
    json.dump(L, open(LIVE_STATE, "w"), indent=1)
    done_l = L["closed"]
    log["real"] = {"on": live, "cash": real_cash, "checked_at": log["run_at"], "open": L["open"], "recent": done_l[-50:][::-1], "settled": len(done_l),
                   "pnl": round(sum(b["pnl"] for b in done_l), 2), "in_play": round(sum(b["cost"] for b in L["open"]), 2)}
    real = log.pop("real", {}); real["looks"] = [{"ticker": l.get("ticker"), "real": l.pop("real", None)} for l in log["looks"]]
    json.dump(real, open(os.path.join(HERE, "fifteen_real.json"), "w"), indent=1)  # real-account details: kept encrypted
    json.dump(log, open(OUT, "w"), indent=1)
    notes = [l.get("real") for l in real["looks"] if l.get("real")]
    def _code(e):
        d = e.get("detail") if isinstance(e, dict) else None
        d = d.get("error") if isinstance(d, dict) else None
        return str((d.get("code") if isinstance(d, dict) else None) or e.get("status") or e.get("error"))
    errs = sorted({_code(r["error"]) for r in (L.get("log", [])[-len(notes):] if notes else []) if r.get("error")})
    # counts and error codes only: the log is public, so no amounts
    why = sorted({("edge under 10c" if "edge under" in n else "daily loss stop" if "down $" in n else "balance unreadable" if "unreadable" in n else
                   n.split("limited by ")[-1] if "limited by" in n else "under one contract") for n in notes if "skipped" in n})
    print(f"15m: skip reasons {why}" if why else "", end="\n" if why else "")
    print(f"15m: {len(log['placed'])} paper bets placed, {len(log['errors'])} errors; real on={live}, real tries {len(notes)}, "
          f"filled {sum(1 for n in notes if ' filled' in n and not n.startswith('real: 0 of'))}, skipped {sum(1 for n in notes if 'skipped' in n)}, errors {errs}")


def backtest():
    """Calibration check on the last 7 days of 1-minute bars: at minutes 2, 7 and 11 of every window, compare the model's
    chance of UP with what happened. If "70%" calls come true about 70% of the time, the model is calibrated, and only then
    can its gaps with Kalshi's prices be edge rather than error. Kalshi's own past quotes aren't used here."""
    global TILT_MOM, TILT_RSI, _PN
    TILT_MOM = TILT_RSI = 0.0
    _PN = {}  # judge the plain model first, then ask whether momentum or RSI explain what it misses
    res, resid = {}, {"mom": [], "rsi": []}
    for sym in SERIES:
        bars = yahoo_1m(sym, "7d")
        at = {t.replace(second=0, microsecond=0): i for i, (t, _) in enumerate(bars)}
        closes = [c for _, c in bars]
        preds = []
        for t, i in at.items():
            if t.minute % 15 or i < 121: continue
            k = at.get(t + dt.timedelta(minutes=14))
            i = at.get(t - dt.timedelta(minutes=1))  # bar closing at the window start
            if k is None or i is None: continue
            for m in (2, 7, 11):
                j = at.get(t + dt.timedelta(minutes=m - 1))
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
    global _PN
    _PN = {}
    now = dt.datetime.now(dt.timezone.utc)
    out = {"generated": now.strftime("%Y-%m-%d %H:%M UTC"), "minute": minute, "by_asset": {}, "bets": []}
    allp, by_min = [], {}
    MINUTES = (2, 4, 7, 10, 12)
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
            try:
                cs = get(f"/series/{series}/markets/{m['ticker']}/candlesticks?start_ts={int(start.timestamp())}&end_ts={int(end.timestamp())}&period_interval=1").get("candlesticks", [])
                time.sleep(0.08)
            except Exception:
                continue
            by_ts = {x.get("end_period_ts"): x for x in cs}
            for mm in MINUTES:
                t_bet = start + dt.timedelta(minutes=mm)
                j = at.get(t_bet - dt.timedelta(minutes=1))  # Yahoo bars are stamped at their start: this one closes at t_bet
                c = by_ts.get(int(t_bet.timestamp()))
                if j is None or j < 121 or not c: continue
                ya = f((c.get("yes_ask") or {}).get("close_dollars")); yb = f((c.get("yes_bid") or {}).get("close_dollars"))
                if ya is None or yb is None: continue
                na = 1 - yb  # buying NO costs 1 minus the YES bid
                i0 = at.get(start - dt.timedelta(minutes=1))
                target = f(m.get("floor_strike")) or (closes[i0] if i0 is not None else None)
                if not target: continue
                p_up, _ = model(closes[:j + 1], target, 15 - mm)
                options = [("yes", p_up, ya), ("no", 1 - p_up, na)]
                pick, prob, ask = max(options, key=lambda o: o[1] - o[2] - fee(o[2]))
                if prob - ask - fee(ask) < EDGE_MIN or not 0.02 <= ask <= 0.98: continue
                r = (1.0 if m["result"] == pick else 0.0) - ask - fee(ask)
                by_min.setdefault(mm, []).append(r)
                if mm == minute:
                    pnl.append(r); allp.append(r)
                    out["bets"].append({"ticker": m["ticker"], "pick": pick, "ask": ask, "model": round(prob, 3), "result": m["result"], "pnl": round(r, 4)})
        out["by_asset"][sym] = summarize(pnl) | {"windows_seen": len(markets)}
    out["all"] = summarize(allp)
    out["by_minute"] = {str(k): summarize(v) for k, v in sorted(by_min.items())}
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


def check_real():
    """Read-only health check of real 15-minute betting. Prints yes/no answers and counts only (the log is public)."""
    print("live switch and keys present:", bool(live_enabled() or any(live_enabled(k) for k in VARIANTS)), "| paused in code:", LIVE_PAUSED)
    L = json.load(open(LIVE_STATE)) if os.path.exists(LIVE_STATE) else {"open": [], "closed": [], "log": []}
    b, e = live_call("GET", "/portfolio/balance")
    cash = float(b["balance"]) / 100 if b and b.get("balance") is not None else None
    print("balance readable:", cash is not None, "| error:", (e or {}).get("status"))
    _cut = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=24)).isoformat()
    _byw = {}
    for _b in L.get("closed", []) + L.get("open", []):
        if str(_b.get("window_end", "")) >= _cut: _byw.setdefault(_b["window_end"][:16], []).append(float(_b.get("cost") or 0))
    for _w, _cs in sorted(_byw.items()):  # yes/no only: did the shared window limit hold (no amounts printed)
        print("real 15m window", _w, "| bets", len(_cs), "| total stake within the $6 window limit (+50c fill room):", sum(_cs) <= LIVE_WINDOW_MAX + 0.5)
    if cash is not None: print("predictions balance covers one $1.50 bet:", cash >= 1.5, "| covers one 50c contract:", cash >= 0.52)
    # results by strategy (Mel, Dec 7 15:33). Older bets carry no strategy tag: matched to the paper bet placed in the same
    # market within 60 s (45-55c version's paper wallet first, else the original). Counts and percentages only.
    def _strat(b):
        if b.get("strategy"): return b["strategy"]
        try: t = dt.datetime.fromisoformat(b["placed_at"])
        except Exception: return "fifteen"
        for k in list(VARIANTS):
            vp = os.path.join(HERE, "wallets", f"{k}.json")
            if not os.path.exists(vp): continue
            vw = json.load(open(vp))
            for x in vw.get("open", []) + vw.get("closed", []):
                if x.get("ticker") == b.get("ticker") and abs((dt.datetime.fromisoformat(x["opened_at"]) - t).total_seconds()) < 60 and live_enabled(k):
                    return k
        return "fifteen"
    by = {}
    for b in L.get("closed", []):
        k = _strat(b); r = by.setdefault(k, {"settled": 0, "won": 0, "pnl": 0.0, "cost": 0.0})
        r["settled"] += 1; r["won"] += bool(b.get("won")); r["pnl"] += b.get("pnl", 0); r["cost"] += b.get("cost", 0)
    # recent stretch by strategy (since the daily stop was lifted, Dec 7 23:24 UTC) and by hour, counts and % only
    rec = {}
    for b in L.get("closed", []):
        if b.get("placed_at", "") < "2026-12-07T23:24": continue
        keys = [f"since 23:24 UTC {_strat(b)}", f"hour {b['placed_at'][:13]}"]
        _pc = (b.get("limit_cents") or 50) - LIVE_SLIP_CENTS
        keys.append("price band " + ("a under 20c" if _pc < 20 else "b 20-35c" if _pc < 35 else "c 35-50c" if _pc < 50 else "d 50-65c" if _pc < 65 else "e 65c+"))
        if b.get("placed_at", "") >= "2026-12-09T15":  # Dec 9 run vs slump: by stretch, version, coin, side and price
            st = "a 15-17Z run" if b["placed_at"] < "2026-12-09T18" else "b 18Z+ slump"
            pc = (b.get("limit_cents") or 50) - LIVE_SLIP_CENTS
            band = "under 35c" if pc < 35 else "35-65c" if pc <= 65 else "over 65c"
            keys += [f"{st} {_strat(b)}", f"{st} {b.get('symbol')}", f"{st} pick {b.get('pick')}", f"{st} price {band}"]
        for key in keys:
            r = rec.setdefault(key, [0, 0, 0.0, 0.0]); r[0] += 1; r[1] += bool(b.get("won")); r[2] += b.get("pnl", 0); r[3] += b.get("cost", 0)
    for k in sorted(rec):
        r = rec[k]
        if r[3]: print(f"real 15m {k} | settled {r[0]} | won {r[1]} ({r[1] / r[0]:.0%}) | return per $1 {r[2] / r[3]:+.0%}")
    allb = L.get("closed", []) + L.get("open", [])
    _tk = {}
    for b in allb:
        if b.get("placed_at", "") >= "2026-12-10": _tk[b.get("ticker")] = _tk.get(b.get("ticker"), 0) + 1
    print(f"real 15m since Dec 10: markets {len(_tk)} | bets {sum(_tk.values())} | markets with 2+ bets {sum(1 for v in _tk.values() if v > 1)} | most in one market {max(_tk.values() or [0])} | single bets over $2: {sum(1 for b in allb if b.get('placed_at', '') >= '2026-12-10' and b.get('cost', 0) > 2)}")
    print(f"real 15m bets costing over $3.15: {sum(1 for b in allb if b.get('cost', 0) > 3.15)} of {len(allb)} "
          f"| since 10:00 UTC Dec 8: {sum(1 for b in allb if b.get('cost', 0) > 3.15 and b.get('placed_at', '') >= '2026-12-08T10')}")
    for k, r in by.items():
        print(f"real 15m by strategy: {k} | settled {r['settled']} | won {r['won']} ({r['won'] / r['settled']:.0%}) | "
              f"return per $1 staked {r['pnl'] / r['cost']:+.0%}" if r["cost"] else f"real 15m by strategy: {k} | settled {r['settled']}")
    # timing groups (Mel, Dec 7 15:38): bets in the first 45 s of a window, second bets under 60 s after the previous one, the rest
    grp, last = {}, {}
    for b in sorted(L.get("closed", []), key=lambda b: b.get("placed_at", "")):
        try:
            t = dt.datetime.fromisoformat(b["placed_at"]); e = dt.datetime.fromisoformat(b["window_end"])
        except Exception: continue
        k = (b["window_end"], b.get("ticker")); g = "rest"
        if 900 - (e - t).total_seconds() < 45: g = "first 45 s"
        elif k in last and (t - last[k]).total_seconds() < 60: g = "under 60 s after a bet"
        last[k] = t; r = grp.setdefault(g, [0, 0, 0.0, 0.0]); r[0] += 1; r[1] += bool(b.get("won")); r[2] += b.get("pnl", 0); r[3] += b.get("cost", 0)
    for g, r in grp.items():
        print(f"real 15m timing: {g} | settled {r[0]} | won {r[1]} ({r[1] / r[0]:.0%}) | return per $1 {r[2] / r[3]:+.0%}" if r[3] else f"real 15m timing: {g} | settled {r[0]}")
    # by the paper edge of the matching paper bet (same market, within 60 s) (Mel, Dec 7 15:41)
    papers = []
    for k in ["fifteen"] + list(VARIANTS):
        vp = os.path.join(HERE, "wallets", f"{k}.json")
        if os.path.exists(vp):
            vw = json.load(open(vp)); papers += vw.get("open", []) + vw.get("closed", [])
    eg = {}
    for b in L.get("closed", []):
        try: t = dt.datetime.fromisoformat(b["placed_at"])
        except Exception: continue
        m = [x for x in papers if x.get("ticker") == b.get("ticker") and abs((dt.datetime.fromisoformat(x["opened_at"]) - t).total_seconds()) < 60]
        if not m: continue
        e = m[0].get("edge", 0)
        g = "5-7c" if e < 0.07 else "7-10c" if e < 0.10 else "10-15c" if e < 0.15 else "15c+"
        r = eg.setdefault(g, [0, 0, 0.0, 0.0]); r[0] += 1; r[1] += bool(b.get("won")); r[2] += b.get("pnl", 0); r[3] += b.get("cost", 0)
    for g in ("5-7c", "7-10c", "10-15c", "15c+"):
        r = eg.get(g)
        if r and r[3]: print(f"real 15m edge {g} | settled {r[0]} | won {r[1]} ({r[1] / r[0]:.0%}) | return per $1 {r[2] / r[3]:+.0%}")
    lg = L.get("log", [])
    print("real orders sent ever:", len(lg), "| filled:", sum(1 for r in lg if r.get("filled")), "| open now:", len(L.get("open", [])),
          "| settled:", len(L.get("closed", [])), "| last order at:", (lg[-1].get("placed_at") or "")[:16] if lg else None)
    import re
    for x in L.get("last_notes", [])[-10:]:  # amounts masked: the log is public
        print("recent real try:", x["at"], re.sub(r"\$\d+(\.\d+)?", "$#", x["note"]))
    fl, fe = live_call("GET", "/portfolio/fills", query="limit=50")
    fills = (fl or {}).get("fills", []) if fl else []
    today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    f15 = [x for x in fills if str(x.get("ticker", "")).startswith(("KXBTC15M", "KXETH15M", "KXSOL15M"))]
    print("Kalshi fill records: 15-minute fills today:", sum(1 for x in f15 if str(x.get("created_time", "")).startswith(today)),
          "| ever (last 50 fills):", len(f15), "| fills read error:", (fe or {}).get("status"))
    ids = {r.get("order_id") for r in lg if r.get("order_id")}
    print("bot order ids that appear in Kalshi fills:", sum(1 for x in fills if x.get("order_id") in ids), "| bot orders with an id:", len(ids))
    if f15: print("fill record fields:", sorted(f15[0].keys()))
    print("subaccounts/exchange of earlier 15m fills:", sorted({(x.get("subaccount_number"), x.get("exchange_index")) for x in f15}, key=str))
    print("balance response fields:", sorted((b or {}).keys()))
    for x in ((b or {}).get("balance_breakdown") or []):
        if isinstance(x, dict):
            v = float(x.get("balance") or 0) / 100
            print("shard", x.get("exchange_index"), "| covers one $1.50 bet:", v >= 1.5, "| at least $10:", v >= 10)
    import re as _re
    print("balance breakdown (amounts masked):", _re.sub(r"\d+(\.\d+)?", "#", json.dumps((b or {}).get("balance_breakdown"))[:400]),
          "| has funds per entry:", [bool(float(v or 0)) if not isinstance(v, (dict, list)) else None for v in ((b or {}).get("balance_breakdown") or {}).values()] if isinstance((b or {}).get("balance_breakdown"), dict) else
          [{k: (bool(float(v or 0)) if isinstance(v, (int, float, str)) and str(v).replace('.', '', 1).isdigit() else v) for k, v in x.items()} for x in ((b or {}).get("balance_breakdown") or []) if isinstance(x, dict)])
    import re
    for r in lg[-3:]:
        e = r.get("error") or {}
        print("last order error detail:", re.sub(r"\d+\.\d+", "#", json.dumps(e.get("detail"))[:300]) if e else None, "| sent count/price:", r.get("asked"), r.get("limit_cents"), r.get("pick"))
    print("error codes in last 10 orders:", [((r.get("error") or {}).get("detail") or {}).get("error", {}).get("code") if isinstance((r.get("error") or {}).get("detail"), dict) else (r.get("error") or {}).get("status") for r in lg[-10:] if r.get("error")])


def test_fill():
    """One real 1-contract test order on the open Bitcoin 15-minute market (Mel, Dec 7 11:12 UTC: "Run a test fill ... at any
    price"). Buys whichever side is cheaper, at up to 2c over its ask. Prints the outcome only (the log is public)."""
    if not live_enabled(): print("test fill: real trading is not enabled"); return
    ms = get(f"/markets?series_ticker={SERIES['BTC-USD']}&status=open&limit=20").get("markets", [])
    now = dt.datetime.now(dt.timezone.utc)
    ms = [m for m in ms if m.get("close_time") and dt.datetime.fromisoformat(m["close_time"].replace("Z", "+00:00")) > now + dt.timedelta(minutes=2)]
    if not ms: print("test fill: no open market"); return
    m = sorted(ms, key=lambda m: m["close_time"])[0]
    ya, na = dollars(m, "yes_ask"), dollars(m, "no_ask")
    pick, ask = ("yes", ya) if (ya or 1) <= (na or 1) else ("no", na)
    cents = min(99, math.ceil(ask * 100) + 2)
    body = {"ticker": m["ticker"], "side": "bid" if pick == "yes" else "ask", "count": "1.00",
            "price": f"{(cents if pick == 'yes' else 100 - cents) / 100:.2f}", "time_in_force": "immediate_or_cancel",
            "self_trade_prevention_type": "taker_at_cross", "client_order_id": __import__("uuid").uuid4().hex}
    res, err = live_call("POST", "/portfolio/events/orders", body)
    o = (res or {}).get("order") or res or {}
    print("test fill:", m["ticker"], pick.upper(), f"limit {cents}c", "| filled:", o.get("fill_count") or o.get("fill_count_fp"), "| status:", o.get("status"),
          "| error:", ((err or {}).get("detail") or {}).get("error") if err else None, "| response fields:", sorted(o.keys())[:20])


if __name__ == "__main__":
    if "--test-fill" in sys.argv: test_fill(); sys.exit()
    if "--check-real" in sys.argv: check_real(); sys.exit()
    if "--kalshi-backtest" in sys.argv: kalshi_backtest()
    elif "--backtest" in sys.argv: backtest()
    else: run()
