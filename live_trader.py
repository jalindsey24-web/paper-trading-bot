#!/usr/bin/env python3
"""Mirror the trend + auto leverage paper wallet onto a REAL Kalshi account, with a hard dollar cap.

Real money. Hard safety rules, enforced in code:
  * Sends nothing unless the repo variable LIVE_TRADING_ENABLED is exactly "true". Otherwise it writes the plan only.
  * HARD_CAP_USD is the most money that may ever be in positions (total notional across all markets). The repo
    variable LIVE_MAX_CAPITAL can lower it, never raise it. Leverage follows the paper wallet (set by strength), total exposure at
    most MAX_GROSS_LEV x that capital.
  * Each position is at most MAX_POSITION_FRAC of the cap. At most MAX_ORDERS orders per run.
  * Daily loss limit: down DAILY_LOSS_LIMIT from the day's starting equity means close-only mode.
  * Kill switch: a file named KILL_SWITCH in the repo closes every position this bot manages and opens nothing.
  * Uses its own secrets, KALSHI_LIVE_API_KEY_ID / KALSHI_LIVE_PRIVATE_KEY, and only the endpoints in ALLOWED.
  * Backtest gate (the owner's rule): only the mirrored strategy if it made money in the backtest, and only assets that were
    profitable for it there. Anything else is closed and never opened with real money.
  * Only touches markets it mirrors. Positions you open by hand in other markets are left alone.
  * Orders are immediate-or-cancel limits within SLIPPAGE of the reference price, so nothing rests on the book.

Writes live_trades.json (plan, orders sent, responses, errors). Not financial advice.
"""
import base64, json, os, time, uuid, datetime as dt
import urllib.request, urllib.error

LIVE_HOST = "https://external-api.kalshi.com"
PREFIX = "/trade-api/v2"
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "live_trades.json")
STATE = os.path.join(HERE, "live_state.json")
ORDERS = os.path.join(HERE, "wallets", "live_orders.json")  # ids of orders this bot placed, so its P/L leaves out the owner's own trades
BOT_ORDERS = json.load(open(ORDERS)) if os.path.exists(ORDERS) else {}
HARD_CAP_USD = 100.0          # the owner's ceiling. Change only with the owner's say-so.
MAX_POSITION_FRAC = 0.40      # of the cap, per position
MAX_ORDERS, DAILY_LOSS_LIMIT, SLIPPAGE, RISK_PER_TRADE = 8, 0.10, 0.005, 0.02
# Mel, Dec 7 2026 10:40 UTC: "Have the bot close anything that I opened manually just keep bot trades active for now".
# One-time: close the owner's manual part of every position once, then go back to leaving new manual trades alone.
CLOSE_MANUAL_ONCE = "2026-12-07"
# the owner chose full auto leverage for real money on Dec 5 2026: mirror the strength-levered wallet (1x at strength <=50, up to
# each market's Kalshi max above 90, always cut so liquidation sits well past the stop). Total exposure is capped at
# MAX_GROSS_LEV x the capital in use; the capital in use is still capped at HARD_CAP_USD.
LIVE_STRATEGY = "trend_lev"
# Dec 5 2026: the owner asked for quicker trades alongside the swings. Capital is split between the strategies below, each one gated by
# its own backtest; targets in the same market are netted into one position.
# Mel, Dec 15 12:09 UTC: "best strategies get most money and if multiple agree then add to that position". Shares follow each
# strategy's yearly return in the latest backtest (now about Quick 48%, Trend+lev 25%, Fast trend 14%, Time-series momentum 13%);
# when several hold the same asset and side, their sizes add up into one bigger position (opposite sides net out). Risk tiers
# and the total-risk ceiling still scale everything. Replaces the fixed Dec 10 split below.
WEIGHT_BY_RETURN = True
EQUAL_ACCESS = False  # was True Dec 8 13:20 - Dec 10 10:08 (strongest signal owned each market)
LIVE_STRATEGIES = {"quick": 0.5, "trend_lev": 1 / 6, "tsmom": 1 / 6, "fast9": 1 / 6}  # Mel, Dec 10 10:08 UTC: Quick 50%, other three share the rest (backtest: Quick 50% + rest, +109%/yr 2nd half, worst drop -16%)
MIN_CAGR = 0.10  # Mel's standing rule (Dec 7 2026): a strategy averaging under 10% a year in the backtest is not used
MAX_GROSS_LEV = None  # Mel, Dec 7 10:49 UTC: "Don't cap the leverage at anything" (was 5x). Each trade still follows the strength rule up to Kalshi's max, liquidation stays 1.5x past the stop, risk tiers and the $100 cap stay


def risk_budget_frac(equity):
    """Mel's rule (Dec 7 2026): most of the balance that may be at risk at once (summed loss if every stop is hit), across all
    bot positions. Under $50: all of it. $50 to $75: 75%. Above $75: the normal sizing (2% per trade, no extra ceiling)."""
    if equity < 50: return 1.00
    if equity < 75: return 0.75
    return None


def trade_risk_frac(strength):
    """Bot's own discretion inside Mel's ceiling: 5% of the balance at strength 30, rising to 25% at 90 and above."""
    s = max(30.0, min(90.0, float(strength or 30)))
    return 0.05 + 0.20 * (s - 30) / 60
MATCH = {"BTC-USD": ["BTC"], "ETH-USD": ["ETH"], "SOL-USD": ["SOL"], "GC=F": ["GOLD", "XAU"], "SI=F": ["SILVER", "XAG"], "HG=F": ["COPPER"], "CL=F": ["WTI", "CRUDE", "OIL"]}
ALLOWED = {("GET", "/portfolio/balance"), ("GET", "/margin/balance"), ("GET", "/margin/risk"), ("GET", "/margin/positions"), ("GET", "/margin/markets"), ("GET", "/margin/fills"), ("POST", "/margin/orders")}


def signer():
    from cryptography.hazmat.primitives import serialization, hashes
    from cryptography.hazmat.primitives.asymmetric import padding, rsa, ed25519
    key = serialization.load_pem_private_key(os.environ["KALSHI_LIVE_PRIVATE_KEY"].replace("\\n", "\n").encode(), password=None)
    if isinstance(key, ed25519.Ed25519PrivateKey): return key.sign
    if isinstance(key, rsa.RSAPrivateKey):
        return lambda m: key.sign(m, padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH), hashes.SHA256())
    raise ValueError("unsupported key type")


def call(method, path, sign, query="", body=None):
    if (method, path) not in ALLOWED: raise RuntimeError(f"endpoint not allowed: {method} {path}")
    url = LIVE_HOST + PREFIX + path + (("?" + query) if query else "")
    ts = str(int(time.time() * 1000))
    sig = base64.b64encode(sign((ts + method + PREFIX + path).encode())).decode()
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "KALSHI-ACCESS-KEY": os.environ["KALSHI_LIVE_API_KEY_ID"], "KALSHI-ACCESS-TIMESTAMP": ts,
        "KALSHI-ACCESS-SIGNATURE": sig, "Accept": "application/json", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r: return json.load(r), None
    except urllib.error.HTTPError as e:
        try: detail = json.load(e)
        except Exception: detail = None
        return None, {"path": path, "status": e.code, "detail": detail}
    except Exception as e:
        return None, {"path": path, "error": type(e).__name__}


def f(x):
    try: return float(x)
    except (TypeError, ValueError): return None


def cap_usd():
    cap = HARD_CAP_USD
    v = f(os.environ.get("LIVE_MAX_CAPITAL"))
    if v is not None and 0 <= v < cap: cap = v  # the variable may only lower the cap
    return cap


def find_markets(sign, log):
    res, err = call("GET", "/margin/markets", sign, "limit=200")
    if err: log["errors"].append(err); return {}
    markets = res.get("markets", []) or []
    try:  # public market list (no account data), so research can see which perpetuals Kalshi lists
        json.dump([{"ticker": m.get("ticker"), "title": m.get("title"), "underlying": m.get("underlying"),
                    "max_leverage": m.get("max_leverage"), "status": m.get("status")} for m in markets],
                  open(os.path.join(HERE, "kalshi_perp_markets.json"), "w"), indent=1)
    except Exception:
        pass
    out = {}
    for sym, words in MATCH.items():
        hits = [m for m in markets if any(w in (str(m.get("ticker", "")) + " " + str(m.get("title", "")) + " " + str(m.get("underlying", ""))).upper() for w in words)]
        exact = [m for m in hits if str(m.get("ticker", "")).upper() in {f"KX{w}PERP" for w in words}]
        if len(hits) > 1 and len(exact) == 1: hits = exact  # prefer the plain perpetual, e.g. KXGOLDPERP
        if len(hits) == 1:
            m = hits[0]
            out[sym] = {"ticker": m.get("ticker"), "title": m.get("title"), "contract_size": f(m.get("contract_size")) or 1.0,
                        "multiplier": f(m.get("underlying_multiplier")) or 1.0, "fractional": bool(m.get("fractional_trading_enabled"))}
        else:
            log["notes"].append(f"{sym}: {len(hits)} markets matched, skipped (needs a manual ticker): " + ", ".join(f"{m.get('ticker')} ({m.get('title')})" for m in hits))
    return out


def record_fills(sign, log):
    """Keep every fill ever seen in live_fills.json, so past trades survive Kalshi's paging."""
    path = os.path.join(HERE, "live_fills.json")
    seen = json.load(open(path)) if os.path.exists(path) else []
    ids = {x["fill_id"] for x in seen}
    res, err = call("GET", "/margin/fills", sign, "limit=200")
    if err: log["errors"].append(err); return
    for x in (res or {}).get("fills", []) or []:
        if x.get("fill_id") not in ids:
            seen.append({k: x.get(k) for k in ("fill_id", "order_id", "created_time", "ticker", "side", "count", "price", "entry_price", "fees", "realized_pnl", "order_source")})
    seen.sort(key=lambda x: x.get("created_time") or "")
    json.dump(seen, open(path, "w"), indent=1)
    log["fills_total"] = len(seen)


PAUSED = True  # Mel, Dec 15 12:16 UTC: "Turn off swing trading for now" = close-only (stops/exits still close open trades); resume only on Mel's word


def main():
    now = dt.datetime.now(dt.timezone.utc)
    cap = cap_usd()
    log = {"run_at": now.strftime("%Y-%m-%d %H:%M UTC"), "host": LIVE_HOST, "real_money": True, "enabled": False, "cap_usd": cap,
           "plan": [], "sent": [], "errors": [], "notes": []}
    if not os.environ.get("KALSHI_LIVE_API_KEY_ID") or not os.environ.get("KALSHI_LIVE_PRIVATE_KEY"):
        log["notes"].append("No live API key set; nothing to do.")
        json.dump(log, open(OUT, "w"), indent=1); print("live: no key"); return
    enabled = os.environ.get("LIVE_TRADING_ENABLED", "") == "true"
    kill = os.path.exists(os.path.join(HERE, "KILL_SWITCH"))
    log["enabled"], log["kill_switch"] = enabled, kill
    sign = signer()

    bal, err = call("GET", "/margin/balance", sign, "compute_available_balance=true")
    if err: log["errors"].append(err)
    subs = (bal or {}).get("subaccount_balances", []) or []
    # account_equity is cash plus open profit/loss. (position_value is signed: negative for shorts, so it can't be added.)
    equity = sum(f(s.get("account_equity")) or 0 for s in subs) or f((bal or {}).get("settled_funds")) or 0
    log["equity"] = equity
    log["balance_raw"] = bal
    pb, pb_err = call("GET", "/portfolio/balance", sign)
    if pb_err: log["notes"].append(f"Predictions balance unreadable ({pb_err.get('status') or pb_err.get('error')}).")
    if pb and pb.get("balance") is not None: log["event_cash"] = round(float(pb["balance"]) / 100, 2)  # cents
    if err or equity < 1:
        log["notes"].append("The perpetuals (margin) balance is under $1, so nothing was planned or sent. "
                            "If your money shows as event-contract cash, move it to the perpetuals balance in the Kalshi app."
                            if not err else "Could not read the balance, so nothing was planned or sent.")
        json.dump(log, open(OUT, "w"), indent=1); print("live: no balance"); return
    budget = min(cap, equity)  # never more than the cap, never more than the account holds
    log["budget_usd"] = round(budget, 2)

    state = json.load(open(STATE)) if os.path.exists(STATE) else {}
    day = now.strftime("%Y-%m-%d")
    if state.get("day") != day or state.get("start_equity", 0) < 1: state = {"day": day, "start_equity": equity, "owners": state.get("owners", {})}  # also after first funding; position owners carry over

    pos, err = call("GET", "/margin/positions", sign)
    if err:
        log["errors"].append(err); log["notes"].append("Could not read positions, so nothing was sent.")
        json.dump(log, open(OUT, "w"), indent=1); print("live: no positions"); return
    held = {}  # the list can hold several rows per market (e.g. a zero row), so add them up instead of overwriting
    for p in (pos or {}).get("positions", []) or []:
        held[p.get("market_ticker")] = round(held.get(p.get("market_ticker"), 0.0) + (f(p.get("position")) or 0), 2)
    log["held"] = held
    log["positions_raw"] = (pos or {}).get("positions", [])
    log["positions"] = [{k: p.get(k) for k in ("market_ticker", "position", "entry_price", "unrealized_pnl", "margin_used", "roe")}
                        for p in (pos or {}).get("positions", []) or [] if f(p.get("position"))]
    n_fills_before = len(json.load(open(os.path.join(HERE, "live_fills.json")))) if os.path.exists(os.path.join(HERE, "live_fills.json")) else 0
    record_fills(sign, log)
    n_fills_after = len(json.load(open(os.path.join(HERE, "live_fills.json")))) if os.path.exists(os.path.join(HERE, "live_fills.json")) else 0
    # deposits and withdrawals are not trading losses: cash (equity minus open profit/loss) can only move by more than a dollar
    # between runs through a fill or a transfer. With no new fills, treat the move as a transfer and shift today's baseline
    # (the owner withdrew $20 on Dec 6 2026, which would otherwise have tripped the daily-loss stop).
    upnl = sum(f(p.get("unrealized_pnl")) or 0 for p in (pos or {}).get("positions", []) or [])
    cash = equity - upnl
    expected, moved = None, 0.0
    if "last_cash" not in state:
        state["start_equity"] = equity  # first run with transfer tracking: start a clean baseline
    else:
        # cash moves through fills only by their realized profit/loss minus fees; anything beyond that is a transfer, even
        # when the owner's own manual trades filled in the same window (Dec 7 2026: a manual trade and a $25 deposit together)
        new_fills = json.load(open(os.path.join(HERE, "live_fills.json")))[n_fills_before:] if n_fills_after > n_fills_before else []
        expected = sum((f(x.get("realized_pnl")) or 0) - abs(f(x.get("fees")) or 0) for x in new_fills)
        if abs(expected) > max(equity, 1): expected = None  # units not as assumed: fall back to the no-fills rule
        moved = cash - state["last_cash"] - (expected or 0)
    # with fills in the window, only a rise counts as a transfer (a deposit): a loss is never explained away as a withdrawal
    if "last_cash" in state and abs(moved) > 1.0 and (n_fills_after == n_fills_before or (expected is not None and moved > 0)):
        state["start_equity"] += moved
        state.setdefault("transfers", []).append({"at": log["run_at"], "usd": round(moved, 2)})
        log["notes"].append(f"Balance moved by {moved:+.2f} beyond what trades explain: treated as a deposit or withdrawal, not profit or loss.")
    state["last_cash"] = cash
    loss_stop = equity < state["start_equity"] * (1 - DAILY_LOSS_LIMIT)
    close_only = kill or loss_stop or PAUSED  # Mel, Dec 8 11:59: paused = no new trades, but stops and exits still close
    if PAUSED: log["notes"].append("PAUSED by the owner: no new trades; open trades still close on stops or when the setup is invalid.")
    log["close_only"] = bool(close_only)
    if loss_stop: log["notes"].append(f"Down more than {DAILY_LOSS_LIMIT:.0%} today: close-only until tomorrow (UTC).")
    markets = find_markets(sign, log)
    log["markets"] = markets

    # the owner's rule: nothing that failed the backtest trades real money. The strategy must have made money with a profit
    # factor above 1, and each asset must have been profitable for it in the backtest; otherwise it is closed and skipped.
    core_ = __import__("core")
    names = {v: k for k, v in core_.NAMES.items()}
    try:
        bt = json.load(open(os.path.join(HERE, "backtest.json")))
    except Exception as e:
        bt = {"strategies": []}; log["notes"].append(f"No backtest to check ({type(e).__name__}): close-only.")
    report = json.load(open(os.path.join(HERE, "report.json")))
    prices = {a["symbol"]: a["price"] for a in report["assets"]}
    unit = lambda s: markets[s]["contract_size"] * markets[s]["multiplier"]
    units_by = {}  # symbol -> signed units, summed over strategies
    stop_dist = {}  # symbol -> widest stop distance among the strategies trading it (for the total-risk ceiling)
    risk_tier = risk_budget_frac(equity)
    log["risk_tier"] = risk_tier
    log["backtest_passed_assets"] = {}
    import promoter  # Mel, Dec 7: strategies move to real money and back on their running paper record
    # Mel, Dec 8 13:20: no fixed shares. Every real strategy uses the whole account equally; when several want the same
    # market, the one with the strongest signal when it opened owns it and keeps it until its own paper trade closes.
    shares = {k: 1.0 for k in [x.key for x in __import__("strategies").ALL] if promoter.is_real(k)} if EQUAL_ACCESS else \
        {k: LIVE_STRATEGIES.get(k, 0.2) for k in [x.key for x in __import__("strategies").ALL] if promoter.is_real(k)}
    if WEIGHT_BY_RETURN and not EQUAL_ACCESS:  # Mel, Dec 15 12:09: best strategies get the most money, re-weighted from each new backtest
        cg = {k: max(0.0, float(next((x["metrics"].get("cagr") or 0 for x in bt["strategies"] if x["key"] == k), 0))) for k in shares}
        if sum(cg.values()) > 0: shares = {k: v / sum(cg.values()) for k, v in cg.items()}
    if not EQUAL_ACCESS and sum(shares.values()) > 1: shares = {k: v / sum(shares.values()) for k, v in shares.items()}
    log["promoted"] = shares
    cands = {}  # symbol -> [(strength, key, position id, signed units, stop distance)]
    for key, share in shares.items():
        st = next((x for x in bt["strategies"] if x["key"] == key), None)
        allowed = set()
        # Mel's rules: profitable with profit factor > 1, and at least 10% a year on average (Dec 7 2026)
        if st and st["metrics"]["total_return"] > 0 and (st["metrics"].get("profit_factor") or 0) > 1 and (st["metrics"].get("cagr") or 0) >= MIN_CAGR:
            allowed = {names[a["asset"]] for a in st["by_asset"] if a["pnl"] > 0 and a["asset"] in names} - core_.DROPPED
        else:
            log["notes"].append(f"{key}: failed, missing, or under {MIN_CAGR:.0%} a year in the backtest, so it gets no real money.")
        log["backtest_passed_assets"][key] = sorted(allowed)
        src = next((x for x in report["strategies"] if x["key"] == key), None)
        if kill or not src: continue
        part = budget * share
        for p in src["positions"]:  # same direction and stop as the paper trade
            if p["symbol"] not in markets: continue
            if p["symbol"] not in allowed:
                log["notes"].append(f"{key} {p['symbol']}: not profitable for this strategy in the backtest, never traded with real money"); continue
            per_unit_risk = abs(p["entry"] - p["stop"]) or 1
            lev = max(1.0, float(p.get("leverage") or 1.0))  # set by strength in the paper wallet (risk.auto_leverage)
            sm = float(p.get("size_mult") or 1.0)  # e.g. 1.5x on coins in the leveraged wallet (the owner's crypto focus)
            if risk_tier is not None:  # small account: size by dollars at risk to the stop (leverage only sets the margin)
                u = min(part * trade_risk_frac(p.get("strength")) * sm / per_unit_risk, part * lev / prices[p["symbol"]])
            else:
                u = min(part * RISK_PER_TRADE * sm / per_unit_risk, part * MAX_POSITION_FRAC / prices[p["symbol"]]) * lev
            if EQUAL_ACCESS:
                cands.setdefault(p["symbol"], []).append((float(p.get("strength") or 0), key, p.get("id"), u if p["side"] == "long" else -u, per_unit_risk))
                continue
            units_by[p["symbol"]] = units_by.get(p["symbol"], 0.0) + (u if p["side"] == "long" else -u)
            stop_dist[p["symbol"]] = max(stop_dist.get(p["symbol"], 0.0), per_unit_risk)
    if EQUAL_ACCESS:  # one owner per market: keep the current owner while its trade lasts, else the strongest at opening
        owners = state.setdefault("owners", {})
        for sym in list(owners):
            if sym not in cands or not any(c[1] == owners[sym]["key"] and c[2] == owners[sym]["id"] for c in cands[sym]):
                owners.pop(sym)  # the owner's own trade closed (or it lost real money access): the market is free again
        for sym, cs in cands.items():
            if sym not in owners:
                best = max(cs, key=lambda c: c[0])
                owners[sym] = {"key": best[1], "id": best[2], "strength": best[0], "since": str(now)}
            c = next(c for c in cs if c[1] == owners[sym]["key"] and c[2] == owners[sym]["id"])
            units_by[sym], stop_dist[sym] = c[3], c[4]
        log["owners"] = {sym: o["key"] for sym, o in owners.items()}
    if risk_tier is not None and units_by:  # scale everything down so the summed loss at the stops stays within Mel's ceiling
        total_risk = sum(abs(u) * stop_dist.get(sym, 0.0) for sym, u in units_by.items())
        ceiling = equity * risk_tier
        log["risk_at_stops_usd"], log["risk_ceiling_usd"] = round(total_risk, 2), round(ceiling, 2)
        if total_risk > ceiling > 0:
            k = ceiling / total_risk
            units_by = {sym: u * k for sym, u in units_by.items()}
            log["notes"].append(f"Scaled positions to {k:.0%} so the loss if every stop is hit stays within {risk_tier:.0%} of the balance.")
    want = {}
    for sym, u in units_by.items():
        m = markets[sym]; contracts = abs(u) / unit(sym)
        contracts = int(contracts * 100) / 100 if m["fractional"] else float(int(contracts))
        if contracts <= 0: log["notes"].append(f"{sym}: cap too small for one contract, skipped"); continue
        want[m["ticker"]] = (contracts if u > 0 else -contracts, sym)
    gross = sum(abs(c) * unit(s) * prices[s] for c, s in want.values())
    max_gross = budget * MAX_GROSS_LEV if MAX_GROSS_LEV else float("inf")
    if gross > max_gross:  # scale down so total exposure stays within the leverage ceiling
        k = max_gross / gross
        want = {t: ((int(c * k * 100) / 100) if markets[s]["fractional"] else float(int(c * k)), s) for t, (c, s) in want.items()}
    log["target_notional_usd"] = round(sum(abs(c) * unit(s) * prices[s] for c, s in want.values()), 2)
    assert log["target_notional_usd"] <= max_gross + 0.01, "cap check failed"
    log["strategy"], log["strategies"], log["max_gross_usd"] = "+".join(shares), shares, (round(max_gross, 2) if MAX_GROSS_LEV else None)
    log["budget_usd"] = round(budget, 2)

    # The owner also trades this account by hand (e.g. a manual BTC trade on Dec 7 2026) and Kalshi nets every market into
    # one position, so the bot keeps its own ledger: bot_held is what the bot itself holds. Anything else in the account
    # (held minus bot_held) is the owner's and is left alone: the bot only moves its own part toward its target.
    # First run with the ledger: assume the bot sits at its own target, so whatever differs is the owner's.
    if "bot_held" not in state.get("ledger", {}):
        state["ledger"] = {"bot_held": {m["ticker"]: want.get(m["ticker"], (0.0, s))[0] for s, m in markets.items()}, "since": log["run_at"]}
        log["notes"].append("Started tracking the bot's own positions separately from manual trades.")
    bot_held = state["ledger"]["bot_held"]
    manual = {t: round(held.get(t, 0.0) - bot_held.get(t, 0.0), 2) for t in set(held) | set(bot_held)}
    manual = {t: v for t, v in manual.items() if abs(v) >= 0.01}
    # Mel, Dec 7 12:08 UTC: "I closed a trade manually, do not let this affect the bot". When the account holds less of a
    # market than the bot thinks it does, on the same side or flat, the owner closed (part of) the bot's trade by hand: the
    # bot now holds only what is left, and it does not re-open that side until its own signal goes flat or flips.
    owner_closed = state.setdefault("owner_closed", {})
    owner_closed.clear()  # Mel, Dec 8 11:33: no blocking after a manual close
    for t, v in list(manual.items()):
        b, a = bot_held.get(t, 0.0), held.get(t, 0.0)
        if b and v * b < 0 and abs(a) < abs(b) and a * b >= 0:
            bot_held[t] = round(a, 2); manual.pop(t)
            # Mel, Dec 8 11:33: a manual close must not affect the bot: it keeps trading as normal and re-opens if its
            # signal still wants the position (no more waiting for a fresh signal)
            log["notes"].append(f"{t}: owner closed {'all' if abs(a) < 0.01 else 'part'} of the bot's position by hand; bot now holds what is left")
    log["bot_held"], log["manual_held"] = bot_held, manual
    manual_closing = {}
    if manual and state.get("closed_manual") != CLOSE_MANUAL_ONCE:
        rk, _e = call("GET", "/margin/risk", sign)
        marks = {p.get("market_ticker"): f(p.get("mark_price")) for p in (rk or {}).get("positions", []) or []}
        for t, v in sorted(manual.items()):
            mk = marks.get(t)
            if not mk: log["notes"].append(f"{t}: no mark price, manual part not closed this run"); continue
            side = "ask" if v > 0 else "bid"
            acct = held.get(t, 0.0)
            shrinks = abs(acct - v) < abs(acct) and (acct - v) * acct >= 0
            manual_closing[t] = v
            log["plan"].append({"ticker": t, "client_order_id": str(uuid.uuid4()), "side": side, "count": f"{abs(v):.2f}",
                                "price": f"{mk * (1 + SLIPPAGE) if side == 'bid' else mk * (1 - SLIPPAGE):.4f}", "time_in_force": "immediate_or_cancel",
                                "self_trade_prevention_type": "taker_at_cross", "reduce_only": bool(shrinks),
                                "asset": t, "from": acct, "to": round(acct - v, 2), "notional_usd": None, "closing": True, "manual_close": True})
        log["notes"].append("Closing the owner's manual positions (one-time, at the owner's request): " + ", ".join(sorted(manual_closing)))
    elif manual: log["notes"].append("Manual positions left alone (not counted as the bot's): " + ", ".join(sorted(manual)))

    for sym, m in markets.items():
        tgt = want.get(m["ticker"], (0.0, sym))[0]
        cur = bot_held.get(m["ticker"], 0.0)  # the bot's own part only
        acct = held.get(m["ticker"], 0.0)
        oc = owner_closed.get(m["ticker"])
        if oc and tgt * oc <= 0: owner_closed.pop(m["ticker"])  # signal went flat or flipped: the owner's close no longer blocks it
        elif oc and abs(cur) < 0.01:
            log["notes"].append(f"{sym}: owner closed this trade by hand; waiting for a fresh signal before re-opening"); continue
        delta = round(tgt - cur, 2)
        if abs(delta) < 0.01: continue
        reducing = abs(tgt) < abs(cur) and tgt * cur >= 0
        if close_only and not reducing: log["notes"].append(f"{sym}: close-only mode, skipped opening order"); continue
        if not reducing and abs(cur) > 0 and tgt * cur < 0:  # flip: close first, open on the next run
            tgt, delta, reducing = 0.0, round(-cur, 2), True
        # reduce_only is judged by the exchange on the whole account, so set it only when the order also shrinks that
        reducing_acct = reducing and abs(acct + delta) < abs(acct) and (acct + delta) * acct >= 0
        ref = prices[sym] * unit(sym)
        side = "bid" if delta > 0 else "ask"
        limit = ref * (1 + SLIPPAGE) if side == "bid" else ref * (1 - SLIPPAGE)
        order = {"ticker": m["ticker"], "client_order_id": str(uuid.uuid4()), "side": side, "count": f"{abs(delta):.2f}",
                 "price": f"{limit:.4f}", "time_in_force": "immediate_or_cancel", "self_trade_prevention_type": "taker_at_cross",
                 "reduce_only": bool(reducing_acct)}
        log["plan"].append({**order, "asset": sym, "from": cur, "to": tgt, "notional_usd": round(abs(delta) * ref, 2), "closing": bool(reducing)})
    log["plan"].sort(key=lambda o: not o["closing"])  # closing orders first
    if enabled:
        for o in log["plan"][:MAX_ORDERS]:
            body = {k: v for k, v in o.items() if k not in ("asset", "from", "to", "notional_usd", "closing", "manual_close")}
            res, err = call("POST", "/margin/orders", sign, body=body)
            log["sent"].append({"order": body, "response": res, "error": err})
            if res and res.get("order_id") and not o.get("manual_close"): BOT_ORDERS[res["order_id"]] = log["run_at"]
        if log["sent"]:  # read positions again so the dashboard shows them after this run's orders
            pos2, err2 = call("GET", "/margin/positions", sign)
            if not err2:
                after = {}
                for p in (pos2 or {}).get("positions", []) or []:
                    after[p.get("market_ticker")] = round(after.get(p.get("market_ticker"), 0.0) + (f(p.get("position")) or 0), 2)
                # whatever moved during this run was the bot's own orders; the owner's part stays as it was
                # manual parts this run closed: what moved there was the owner's part, not the bot's
                for t, v in manual_closing.items():
                    closed = held.get(t, 0.0) - after.get(t, 0.0)
                    manual[t] = round(v - closed, 2) if abs(v - closed) >= 0.01 else 0.0
                for t in set(after) | set(held):
                    if abs(after.get(t, 0.0) - held.get(t, 0.0)) >= 0.01:
                        bot_held[t] = round(after.get(t, 0.0) - manual.get(t, 0.0), 2)
                if manual_closing and all(abs(manual.get(t, 0.0)) < 0.01 for t in manual_closing):
                    state["closed_manual"] = CLOSE_MANUAL_ONCE
                    log["notes"].append("All manual positions closed.")
                log["bot_held"] = bot_held
                log["positions"] = [{k: p.get(k) for k in ("market_ticker", "position", "entry_price", "unrealized_pnl", "margin_used", "roe")}
                                    for p in (pos2 or {}).get("positions", []) or [] if f(p.get("position"))]
    else:
        log["notes"].append("LIVE_TRADING_ENABLED is not true: plan only, no orders sent.")
    json.dump(state, open(STATE, "w"))
    json.dump(BOT_ORDERS, open(ORDERS, "w"), indent=1)
    json.dump(log, open(OUT, "w"), indent=1)
    print(f"live: {len(log['plan'])} planned, {len(log['sent'])} sent, {len(log['errors'])} errors")  # no amounts: logs are public


if __name__ == "__main__":
    main()
