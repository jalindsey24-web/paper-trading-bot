#!/usr/bin/env python3
"""4-hour volume breakout, PAPER ONLY (Dec 23 2026). The closest of the 1,560 versions in perps_freqtrade.py, which did NOT pass:
this wallet exists to build a live record. It is separate from strategies.ALL, so the promoter and live_trader never see it
and it cannot reach real money without a code change.

Long only, BTC / ETH / SOL, one third of the wallet each, no leverage. Read when a 4-hour bar (00, 04, 08 ... UTC) closes:
  buy   close above the highest high of the 20 bars before it, volume at least 2x the average of those 20 bars, close above
        the 200-bar average
  stop  2.5 ATR(14) below the entry
  sell  close below the lowest low of the 10 bars before it, or after 60 bars (10 days)
Prices: Coinbase hourly bars. Costs as in the backtest: 0.14% a side (Kalshi 0.12% + slippage) and 0.01% funding every 8 hours.
Writes wallets/breakout4h.json. Not financial advice.
"""
import json, os, urllib.request, datetime as dt

HERE = os.path.dirname(os.path.abspath(__file__))
WALLET = os.path.join(HERE, "wallets", "breakout4h.json")
COINS = {"BTC-USD": "Bitcoin", "ETH-USD": "Ether", "SOL-USD": "Solana"}
COST, FUND, H = .0014, .0001, 3600


def hourly(sym, now, hours=1000):
    """Closed hourly bars [(open time, o, h, l, c, v)] from Coinbase, oldest first, without gaps at the end."""
    end = int(now) // H * H; out = {}
    for a in range(end - hours * H, end, 300 * H):
        q = f"start={dt.datetime.fromtimestamp(a, dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ}&end={dt.datetime.fromtimestamp(min(a + 299 * H, end - H), dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ}"
        r = urllib.request.Request(f"https://api.exchange.coinbase.com/products/{sym}/candles?granularity=3600&{q}", headers={"User-Agent": "paper-bot"})
        for t, l, h, o, c, v in json.load(urllib.request.urlopen(r, timeout=20)):
            if t < end: out[int(t)] = (int(t), float(o), float(h), float(l), float(c), float(v))
    bars = [out[t] for t in sorted(out)]
    if not bars or bars[-1][0] != end - H: raise RuntimeError("the latest closed hour is not available yet")
    return bars


def four_hour(bars):
    """Closed 4-hour bars only."""
    g = {}
    for b in bars: g.setdefault(b[0] // (4 * H) * 4 * H, []).append(b)
    last = bars[-1][0] + H
    return [(t, x[0][1], max(b[2] for b in x), min(b[3] for b in x), x[-1][4], sum(b[5] for b in x)) for t, x in sorted(g.items()) if t + 4 * H <= last and t >= bars[0][0]]


def atr(b, n=14):
    tr = [max(b[i][2] - b[i][3], abs(b[i][2] - b[i - 1][4]), abs(b[i][3] - b[i - 1][4])) for i in range(1, len(b))]; a = sum(tr[:n]) / n
    for x in tr[n:]: a = (a * (n - 1) + x) / n
    return a


def signal(b):
    """(buy, sell, stop distance) at the close of the last 4-hour bar."""
    if len(b) < 201: return False, False, None
    c, p20, p10 = b[-1][4], b[-21:-1], b[-11:-1]
    sell = c < min(x[3] for x in p10)
    buy = c > max(x[2] for x in p20) and b[-1][5] >= 2 * sum(x[5] for x in p20) / 20 and c > sum(x[4] for x in b[-200:]) / 200
    return buy, sell, 2.5 * atr(b)


def value(w, px): return w["cash"] + sum(p["stake"] + p["qty"] * (px.get(p["symbol"], p["mark"]) - p["entry"]) - p["funding"] for p in w["open"])


def close(w, p, price, why, when):
    pnl = p["qty"] * (price - p["entry"]) - p["funding"] - COST * p["qty"] * price
    w["cash"] += p["stake"] + pnl; w["open"].remove(p)
    w["closed"].append({**p, "exit": price, "exit_reason": why, "closed_at": when, "pnl": round(pnl - p["fee_in"], 2)})


def step(w, data, now):
    """data: {symbol: closed hourly bars}. Handles every hour since the last run: stops on each hour, signals when a 4-hour bar closes."""
    iso = lambda t: dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    px = {s: b[-1][4] for s, b in data.items()}
    for s, bars in data.items():
        for b in bars:
            for p in [p for p in w["open"] if p["symbol"] == s and b[0] >= p["checked_to"]]:
                p["checked_to"] = b[0] + H; p["mark"] = b[4]
                if b[0] % (8 * H) == 0 and b[0] > p["opened_ts"]: p["funding"] += FUND * p["qty"] * b[1]
                if b[3] <= p["stop"]: close(w, p, min(p["stop"], b[1]), "stop", iso(b[0] + H))
        q = four_hour(bars)
        if not q or q[-1][0] <= w["last_bar"].get(s, 0): continue
        first = s not in w["last_bar"]; w["last_bar"][s] = q[-1][0]; buy, sell, dist = signal(q); pos = next((p for p in w["open"] if p["symbol"] == s), None); price = px[s]
        if pos:
            if sell: close(w, pos, price, "closed below the 10-bar low", iso(now))
            elif (q[-1][0] + 4 * H - pos["opened_ts"]) >= 60 * 4 * H: close(w, pos, price, "10-day limit", iso(now))
        elif buy and not sell and not first and now - (q[-1][0] + 4 * H) < 2 * H:  # never chase a signal that is hours old
            size = min(value(w, px) / 3, w["cash"] / (1 + COST)); fee = COST * size; w["cash"] -= size + fee; t0 = (int(now) // H) * H
            w["open"].append({"id": w["next_id"], "symbol": s, "name": COINS[s], "side": "long", "entry": price, "stop": price - dist, "qty": size / price, "stake": size, "fee_in": fee,
                              "funding": 0.0, "mark": price, "opened_at": iso(now), "opened_ts": t0, "checked_to": t0,
                              "why": f"4-hour close at {q[-1][4]:,.2f} above its 20-bar high, on {q[-1][5] / (sum(x[5] for x in q[-21:-1]) / 20):.1f}x normal volume, above the 200-bar average"})
            w["next_id"] += 1
    w["equity"] = round(value(w, px), 2); w["updated"] = iso(now)
    if not w["equity_history"] or w["equity_history"][-1][0][:13] != w["updated"][:13]: w["equity_history"].append([w["updated"], w["equity"]])


def main():
    now = dt.datetime.now(dt.timezone.utc).timestamp()
    w = json.load(open(WALLET)) if os.path.exists(WALLET) else {"start_cash": 10_000.0, "cash": 10_000.0, "open": [], "closed": [], "next_id": 1, "last_bar": {}, "hour": {}, "equity_history": []}
    due = [s for s in COINS if w["hour"].get(s) != int(now) // H]; data = {}   # each coin once an hour
    for s in due:
        try: data[s] = hourly(s, now); w["hour"][s] = int(now) // H
        except Exception as e: print(s, "prices:", type(e).__name__, e)
    if not data: return
    step(w, data, now)
    os.makedirs(os.path.dirname(WALLET), exist_ok=True); json.dump(w, open(WALLET, "w"), indent=1)
    print(f"4-hour breakout (paper): ${w['equity']:,.2f}, {len(w['open'])} open, {len(w['closed'])} closed")


if __name__ == "__main__": main()
