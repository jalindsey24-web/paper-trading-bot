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
FUTURES = ["GC=F", "SI=F", "HG=F", "CL=F"]
NAMES = {"BTC-USD": "Bitcoin", "ETH-USD": "Ether", "SOL-USD": "Solana", "GC=F": "Gold", "SI=F": "Silver", "HG=F": "Copper", "CL=F": "WTI crude oil"}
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


RULES = {"orb": ("Opening-range breakout", trade_orb), "imom": ("First hour predicts last hour", trade_imom)}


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
            rs = [r for day in sorted(d) for r in [fn(d[day], COST[sym])] if r is not None]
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
        passed = [(r["symbol"], r["rule"]) for r in json.load(open(BT))["results"] if r.get("passed")]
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
        for p in [p for p in w["open"] if p["symbol"] == sym]:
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
        # open new trades for rules that passed, once a day each
        if len(today) < 1 or not o <= now.hour < cl - 1: continue
        first = today[0]
        for s, rule in passed:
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
