#!/usr/bin/env python3
"""Strong coins against weak coins, PAPER ONLY (Dec 24 2026). Idea from the Qlib factor SUMD20 in github.com/HKUDS/Vibe-Trading; one of
the closest of the 3,744 versions in vibe_trading.py, which did NOT pass. This wallet exists to build a live record. It is separate from
strategies.ALL, so the promoter and live_trader never see it and it cannot reach real money without a code change.

Once a day, after the 00:00 UTC close, every crypto coin Kalshi lists as a perpetual gets a score from -1 to +1:
  score = (sum of up days - sum of down days) / (sum of all daily moves), over the last 20 days, in dollars
  long the top third, short the bottom third, the same size in each, half the wallet long and half short, no leverage
  a coin needs 180 days of prices; a position stays open while its coin stays in its third
Prices: Coinbase. Costs as in the backtest: 0.14% a side (Kalshi 0.12% + slippage); longs pay 0.01% funding every 8 hours, shorts
receive nothing (the cautious assumption). Writes wallets/coinrank.json. Not financial advice.
"""
import json, os, time, urllib.error, urllib.request, datetime as dt

HERE = os.path.dirname(os.path.abspath(__file__))
WALLET = os.path.join(HERE, "wallets", "coinrank.json")
COINS = "AAVE ADA BCH BNB BTC DOGE ETH HYPE LINK LTC NEAR SHIB SOL SUI UNI VVV WLD XRP ZEC".split()   # Kalshi's crypto perpetuals
COST, FUND, H, DAY, N, OLD, MIN_COINS = .0014, .0001, 3600, 86400, 20, 180, 12


def daily(coin, now):
    """(closed daily closes, oldest first; last price). None if Coinbase does not list the coin; raises if the data is not usable now."""
    a = int(now) // DAY * DAY; iso = lambda t: dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    q = f"https://api.exchange.coinbase.com/products/{coin}-USD/candles?granularity=86400&start={iso(a - 290 * DAY)}&end={iso(a)}"
    try: r = json.load(urllib.request.urlopen(urllib.request.Request(q, headers={"User-Agent": "paper-bot"}), timeout=20))
    except urllib.error.HTTPError as e:
        if e.code == 404: return None
        raise
    c = {int(x[0]): float(x[4]) for x in r}
    if a - DAY not in c: raise RuntimeError("yesterday's close is not available yet")
    return [c[t] for t in sorted(c) if t < a], c.get(a, c[a - DAY])


def score(c):
    d = [b - a for a, b in zip(c[-N - 1:-1], c[-N:])]; s = sum(abs(x) for x in d); return sum(d) / s if s else 0.0


def thirds(closes):
    """{coin: +1 / -1} for the top and bottom third."""
    r = sorted((k for k, c in closes.items() if len(c) >= OLD), key=lambda k: score(closes[k])); n = len(r) // 3
    return ({**{k: -1 for k in r[:n]}, **{k: 1 for k in r[-n:]}} if len(r) >= MIN_COINS else {}), len(r)


def pnl(p, px): return p["side"] * p["qty"] * (px - p["entry"]) - p["funding"]
def value(w): return w["cash"] + sum(pnl(p, p["mark"]) for p in w["open"])


def step(w, closes, px, now):
    iso = dt.datetime.fromtimestamp(now, dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"); day = int(now) // DAY
    for p in w["open"]:
        p["mark"] = px.get(p["coin"], p["mark"]); k = int(now) // (8 * H)
        if p["side"] > 0: p["funding"] += FUND * p["qty"] * p["mark"] * (k - p["fund_k"])
        p["fund_k"] = k
    if w["last_day"] != day:
        want, n = thirds(closes)
        if want:
            w["last_day"] = day
            for p in [p for p in w["open"] if p["coin"] in closes and want.get(p["coin"]) != p["side"]]:   # a coin without prices today stays as it is
                fee = COST * p["qty"] * p["mark"]; g = pnl(p, p["mark"]) - fee; w["cash"] += g; w["open"].remove(p)
                w["closed"].append({**p, "exit": p["mark"], "closed_at": iso, "exit_reason": "left its third", "pnl": round(g - p["fee_in"], 2)})
            size = value(w) / (2 * (n // 3)); held = {p["coin"] for p in w["open"]}
            for c, s in want.items():
                if c in held: continue
                fee = COST * size; w["cash"] -= fee
                w["open"].append({"id": w["next_id"], "coin": c, "side": s, "entry": px[c], "mark": px[c], "qty": size / px[c], "stake": size, "fee_in": fee, "funding": 0.0, "fund_k": int(now) // (8 * H), "opened_at": iso,
                                  "why": f"20-day score {score(closes[c]):+.2f}: in the {'strongest' if s > 0 else 'weakest'} third of {n} coins"}); w["next_id"] += 1
    w["equity"] = round(value(w), 2); w["updated"] = iso
    if not w["equity_history"] or w["equity_history"][-1][0][:13] != iso[:13]: w["equity_history"].append([iso, w["equity"]])


def new(): return {"start_cash": 10_000.0, "cash": 10_000.0, "open": [], "closed": [], "next_id": 1, "last_day": 0, "hour": 0, "equity_history": []}


def main():
    now = time.time(); w = json.load(open(WALLET)) if os.path.exists(WALLET) else new()
    if w["hour"] == int(now) // H: return
    closes, px, failed = {}, {}, []
    for c in COINS:
        try: r = daily(c, now)
        except Exception as e: failed.append(c); print(c, "prices:", type(e).__name__, e); continue
        if r: closes[c], px[c] = r
        time.sleep(.12)
    if not px or (failed and w["last_day"] != int(now) // DAY and now % DAY < 2 * H): return   # after midnight: try again next cycle, for up to 2 hours
    w["hour"] = int(now) // H; step(w, closes, px, now)
    os.makedirs(os.path.dirname(WALLET), exist_ok=True); json.dump(w, open(WALLET, "w"), indent=1)
    print(f"Strong vs weak coins (paper): ${w['equity']:,.2f}, {len(closes)} coins, {len(w['open'])} open, {len(w['closed'])} closed")


if __name__ == "__main__": main()
