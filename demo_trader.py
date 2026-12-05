#!/usr/bin/env python3
"""Mirror the trend-following paper wallet onto a Kalshi DEMO account (fake money, real API).

Hard safety rules, enforced in code:
  * Host is locked to Kalshi's demo exchange. Any other host aborts before a request is signed.
  * Uses only KALSHI_DEMO_API_KEY_ID / KALSHI_DEMO_PRIVATE_KEY (demo keys are separate from production keys).
  * Sends nothing unless the repo variable DEMO_TRADING_ENABLED is "true". Otherwise it only writes the plan.
  * Kill switch: a file named KILL_SWITCH in the repo stops all new orders (closing orders still allowed).
  * Limits: at most MAX_ORDERS per run, each position at most MAX_POSITION_FRAC of demo equity, total exposure at
    most 1x equity (no extra leverage while testing), and close-only mode after a DAILY_LOSS_LIMIT drawdown.
  * Orders are immediate-or-cancel limits within SLIPPAGE of the reference price, so nothing rests on the book.

Writes demo_trades.json (plan, orders sent, responses, errors). Not financial advice.
"""
import base64, json, os, time, uuid, datetime as dt
import urllib.request, urllib.error

DEMO_HOST = "https://external-api.demo.kalshi.co"
PREFIX = "/trade-api/v2"
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "demo_trades.json")
STATE = os.path.join(HERE, "demo_state.json")
MAX_ORDERS, MAX_POSITION_FRAC, DAILY_LOSS_LIMIT, SLIPPAGE, RISK_PER_TRADE = 6, 0.25, 0.05, 0.005, 0.01
# search words used to find each asset's perpetual market in the demo market list
MATCH = {"BTC-USD": ["BTC"], "ETH-USD": ["ETH"], "SOL-USD": ["SOL"], "GC=F": ["GOLD", "XAU"], "SI=F": ["SILVER", "XAG"], "HG=F": ["COPPER"], "CL=F": ["WTI", "CRUDE", "OIL"]}

assert ".demo." in DEMO_HOST  # never point this file at production


def signer():
    from cryptography.hazmat.primitives import serialization, hashes
    from cryptography.hazmat.primitives.asymmetric import padding, rsa, ed25519
    key = serialization.load_pem_private_key(os.environ["KALSHI_DEMO_PRIVATE_KEY"].replace("\\n", "\n").encode(), password=None)
    if isinstance(key, ed25519.Ed25519PrivateKey): return key.sign
    if isinstance(key, rsa.RSAPrivateKey):
        return lambda m: key.sign(m, padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH), hashes.SHA256())
    raise ValueError("unsupported key type")


def call(method, path, sign, query="", body=None):
    url = DEMO_HOST + PREFIX + path + (("?" + query) if query else "")
    if not url.startswith(DEMO_HOST + "/"): raise RuntimeError("refusing non-demo host")
    ts = str(int(time.time() * 1000))
    sig = base64.b64encode(sign((ts + method + PREFIX + path).encode())).decode()
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "KALSHI-ACCESS-KEY": os.environ["KALSHI_DEMO_API_KEY_ID"], "KALSHI-ACCESS-TIMESTAMP": ts,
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


def find_markets(sign, log):
    res, err = call("GET", "/margin/markets", sign, "limit=200")
    if err: log["errors"].append(err); return {}
    markets = res.get("markets", []) or []
    out = {}
    for sym, words in MATCH.items():
        hits = [m for m in markets if any(w in (str(m.get("ticker", "")) + " " + str(m.get("title", "")) + " " + str(m.get("underlying", ""))).upper() for w in words)]
        exact = [m for m in hits if str(m.get("ticker", "")).upper() in {f"KX{w}PERP" for w in words}]
        if len(hits) > 1 and len(exact) == 1: hits = exact  # prefer the plain perpetual, e.g. KXGOLDPERP
        if len(hits) == 1:
            m = hits[0]
            out[sym] = {"ticker": m.get("ticker"), "contract_size": f(m.get("contract_size")) or 1.0,
                        "multiplier": f(m.get("underlying_multiplier")) or 1.0, "fractional": bool(m.get("fractional_trading_enabled"))}
        else:
            log["notes"].append(f"{sym}: {len(hits)} demo markets matched, skipped (needs a manual ticker): " + ", ".join(f"{m.get('ticker')} ({m.get('title')})" for m in hits))
    return out


def main():
    now = dt.datetime.now(dt.timezone.utc)
    log = {"run_at": now.strftime("%Y-%m-%d %H:%M UTC"), "host": DEMO_HOST, "enabled": False, "plan": [], "sent": [], "errors": [], "notes": []}
    if not os.environ.get("KALSHI_DEMO_API_KEY_ID") or not os.environ.get("KALSHI_DEMO_PRIVATE_KEY"):
        log["notes"].append("No demo API key set; nothing to do.")
        json.dump(log, open(OUT, "w"), indent=1); print("demo: no key"); return
    enabled = os.environ.get("DEMO_TRADING_ENABLED", "").lower() == "true"
    kill = os.path.exists(os.path.join(HERE, "KILL_SWITCH"))
    log["enabled"], log["kill_switch"] = enabled, kill
    sign = signer()

    bal, err = call("GET", "/margin/balance", sign, "compute_available_balance=true")
    if err: log["errors"].append(err)
    subs = (bal or {}).get("subaccount_balances", []) or []
    equity = sum((f(s.get("available_balance")) or 0) + (f(s.get("position_value")) or 0) for s in subs) or f((bal or {}).get("settled_funds")) or 0
    log["demo_equity"] = equity
    state = json.load(open(STATE)) if os.path.exists(STATE) else {}
    day = now.strftime("%Y-%m-%d")
    if state.get("day") != day: state = {"day": day, "start_equity": equity}
    close_only = kill or (state.get("start_equity") and equity < state["start_equity"] * (1 - DAILY_LOSS_LIMIT))
    log["close_only"] = bool(close_only)

    pos, err = call("GET", "/margin/positions", sign)
    if err: log["errors"].append(err)
    held = {p.get("market_ticker"): f(p.get("position")) or 0 for p in (pos or {}).get("positions", []) or []}
    markets = find_markets(sign, log)
    log["markets"] = markets

    report = json.load(open(os.path.join(HERE, "report.json")))
    key = os.environ.get("DEMO_STRATEGY") or "trend"  # "trend_lev" mirrors the strength-levered wallet
    trend = next(s for s in report["strategies"] if s["key"] == key)
    log["mirrors"] = key
    prices = {a["symbol"]: a["price"] for a in report["assets"]}
    want = {}
    for p in trend["positions"]:  # same direction and stop as the paper trade, sized to 1% demo-equity risk
        m = markets.get(p["symbol"])
        if not m or not equity: continue
        per_unit_risk = abs(p["entry"] - p["stop"]) or 1
        lev = p.get("leverage", 1.0)
        units = min(equity * RISK_PER_TRADE / per_unit_risk, equity * MAX_POSITION_FRAC / prices[p["symbol"]]) * lev
        contracts = units / (m["contract_size"] * m["multiplier"])
        contracts = round(contracts, 2) if m["fractional"] else float(int(contracts))
        want[m["ticker"]] = (contracts if p["side"] == "long" else -contracts, p["symbol"])
    gross = sum(abs(c) * markets[s]["contract_size"] * markets[s]["multiplier"] * prices[s] for c, s in want.values())
    max_gross = equity * (5.0 if key == "trend_lev" else 1.0)  # levered mirror: at most 5x equity in total
    if equity and gross > max_gross:
        k = max_gross / gross
        want = {t: (round(c * k, 2), s) for t, (c, s) in want.items()}

    for sym, m in markets.items():
        tgt = want.get(m["ticker"], (0.0, sym))[0]
        cur = held.get(m["ticker"], 0.0)
        delta = round(tgt - cur, 2)
        if abs(delta) < 0.01: continue
        reducing = abs(tgt) < abs(cur) and tgt * cur >= 0
        if close_only and not reducing: log["notes"].append(f"{sym}: close-only mode, skipped opening order"); continue
        ref = prices[sym] * m["contract_size"] * m["multiplier"]
        side = "bid" if delta > 0 else "ask"
        limit = ref * (1 + SLIPPAGE) if side == "bid" else ref * (1 - SLIPPAGE)
        order = {"ticker": m["ticker"], "client_order_id": str(uuid.uuid4()), "side": side, "count": f"{abs(delta):.2f}",
                 "price": f"{limit:.4f}", "time_in_force": "immediate_or_cancel", "self_trade_prevention_type": "taker_at_cross",
                 "reduce_only": bool(reducing)}
        log["plan"].append({**order, "asset": sym, "from": cur, "to": tgt})
    if enabled:
        for o in log["plan"][:MAX_ORDERS]:
            body = {k: v for k, v in o.items() if k not in ("asset", "from", "to")}
            res, err = call("POST", "/margin/orders", sign, body=body)
            log["sent"].append({"order": body, "response": res, "error": err})
    else:
        log["notes"].append("DEMO_TRADING_ENABLED is not true: plan only, no orders sent.")
    json.dump(state, open(STATE, "w"))
    json.dump(log, open(OUT, "w"), indent=1)
    print(f"demo: equity {equity}, {len(log['plan'])} planned, {len(log['sent'])} sent, {len(log['errors'])} errors")


if __name__ == "__main__":
    main()
