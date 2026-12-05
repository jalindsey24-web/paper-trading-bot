#!/usr/bin/env python3
"""Read-only view of your Kalshi account: balances and open positions. It cannot trade.

Safety by design:
  * Only HTTP GET is ever sent, and only to the four paths in ALLOWED below. There is no order code here.
  * Credentials come from environment variables (GitHub Actions secrets): KALSHI_API_KEY_ID and KALSHI_PRIVATE_KEY.
    They are never printed or written to disk. Create the key with only the `read` scope.
  * With no credentials set, the script writes an empty file and exits quietly.

Output: kalshi_account.json (balance, positions, time). Not financial advice.
"""
import base64, json, os, sys, time, datetime as dt
import urllib.request, urllib.error

HOST = os.environ.get("KALSHI_API_HOST", "https://external-api.kalshi.com")
PREFIX = "/trade-api/v2"
ALLOWED = {"/portfolio/balance", "/portfolio/positions", "/margin/balance", "/margin/positions"}
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "kalshi_account.json")


def _signer():
    from cryptography.hazmat.primitives import serialization, hashes
    from cryptography.hazmat.primitives.asymmetric import padding, rsa, ed25519
    pem = os.environ["KALSHI_PRIVATE_KEY"].replace("\\n", "\n").encode()
    key = serialization.load_pem_private_key(pem, password=None)
    if isinstance(key, ed25519.Ed25519PrivateKey):
        return lambda msg: key.sign(msg)
    if isinstance(key, rsa.RSAPrivateKey):
        return lambda msg: key.sign(msg, padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH), hashes.SHA256())
    raise ValueError("Unsupported key type: use an Ed25519 or RSA key")


def get(path, sign, query=""):
    if path not in ALLOWED:
        raise PermissionError(f"{path} is not on the read-only allow list")
    ts = str(int(time.time() * 1000))
    sig = base64.b64encode(sign((ts + "GET" + PREFIX + path).encode())).decode()
    req = urllib.request.Request(HOST + PREFIX + path + (("?" + query) if query else ""), method="GET", headers={
        "KALSHI-ACCESS-KEY": os.environ["KALSHI_API_KEY_ID"], "KALSHI-ACCESS-TIMESTAMP": ts,
        "KALSHI-ACCESS-SIGNATURE": sig, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r), None
    except urllib.error.HTTPError as e:
        return None, f"{path}: HTTP {e.code}"
    except Exception as e:
        return None, f"{path}: {type(e).__name__}"


def num(x):
    try: return float(x)
    except (TypeError, ValueError): return None


def main():
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    if not os.environ.get("KALSHI_API_KEY_ID") or not os.environ.get("KALSHI_PRIVATE_KEY"):
        json.dump({"connected": False, "checked_at": now, "note": "No Kalshi API key in this environment."}, open(OUT, "w"), indent=1)
        print("Kalshi: no key set, skipped"); return
    sign = _signer()
    errors = []
    bal, e = get("/portfolio/balance", sign); errors += [e] if e else []
    pos, e = get("/portfolio/positions", sign, "limit=200"); errors += [e] if e else []
    mbal, e = get("/margin/balance", sign, "compute_available_balance=true"); errors += [e] if e else []
    mpos, e = get("/margin/positions", sign); errors += [e] if e else []

    # event-contract balance is reported in cents; margin (perpetuals) amounts are dollar strings
    cash = (bal or {}).get("balance")
    cash = cash / 100 if isinstance(cash, (int, float)) else None
    pv = (bal or {}).get("portfolio_value")
    pv = pv / 100 if isinstance(pv, (int, float)) else None
    subs = (mbal or {}).get("subaccount_balances", []) or []
    margin = {"settled_funds": num((mbal or {}).get("settled_funds")),
              "available": sum(num(s.get("available_balance")) or 0 for s in subs),
              "position_value": sum(num(s.get("position_value")) or 0 for s in subs),
              "maintenance_margin": sum(num(s.get("maintenance_margin")) or 0 for s in subs)}
    perps = [{"ticker": p.get("market_ticker"), "contracts": num(p.get("position")),
              "side": "long" if (num(p.get("position")) or 0) > 0 else "short",
              "entry_price": num(p.get("entry_price")), "unrealized_pnl": num(p.get("unrealized_pnl")),
              "margin_used": num(p.get("margin_used")), "roe_pct": num(p.get("roe")), "fees": num(p.get("fees")),
              "subaccount_type": p.get("subaccount_type")} for p in (mpos or {}).get("positions", []) or []]
    events = [{"ticker": p.get("ticker"), "contracts": p.get("position"),
               "exposure": (p.get("market_exposure") or 0) / 100 if isinstance(p.get("market_exposure"), (int, float)) else num(p.get("market_exposure_dollars")),
               "realized_pnl": (p.get("realized_pnl") or 0) / 100 if isinstance(p.get("realized_pnl"), (int, float)) else num(p.get("realized_pnl_dollars"))}
              for p in (pos or {}).get("market_positions", []) or [] if p.get("position")]
    out = {"connected": not errors or bool(bal or mbal), "checked_at": now, "cash": cash, "portfolio_value": pv,
           "margin": margin, "perp_positions": perps, "event_positions": events, "errors": errors}
    json.dump(out, open(OUT, "w"), indent=1)
    print(f"Kalshi: read balance and {len(perps)} perp / {len(events)} event positions" + (f"; errors: {errors}" if errors else ""))


if __name__ == "__main__":
    main()
