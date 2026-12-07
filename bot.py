#!/usr/bin/env python3
"""Live paper trading run: three strategies, three paper wallets. PAPER ONLY, never places real orders.

  python bot.py --live     fetch fresh Yahoo Finance prices (pip install yfinance), then trade
  python bot.py            reuse data/*.csv
  python bot.py --reset    start every wallet again at $10,000

Not financial advice. Simple rules-based models for learning and paper trading.
"""
import json, os, sys, datetime as dt, bisect
import core
from strategies import ALL

HERE = core.HERE
WALLETS = os.path.join(HERE, "wallets")
REPORT = os.path.join(HERE, "report.json")


def wallet_path(key):
    return os.path.join(WALLETS, f"{key}.json")


def load_wallet(key, reset):
    p = wallet_path(key)
    if not reset and os.path.exists(p):
        return json.load(open(p))
    old = os.path.join(HERE, "wallet.json")  # carry the original single wallet over into the blend strategy
    if key == "blend" and not reset and os.path.exists(old):
        w = json.load(open(old))
        for x in w["positions"]:
            x.setdefault("last_checked", x.get("opened_on", ""))
        return w
    return core.new_wallet()


def run(live=False, reset=False, today=None):
    today = today or dt.date.today()
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    os.makedirs(WALLETS, exist_ok=True)
    rows_by, ctxs, skipped = {}, {}, []
    if live and os.environ.get("SEPARATE_ALERTS") != "1":  # same-day crypto readings and alerts (4h/1h Supertrend, 4h break of structure, big 24h moves)
        try:
            import alerts
            for a in alerts.intraday(): print("ALERT:", a)
        except Exception as e:
            print(f"intraday alerts failed: {type(e).__name__}: {e}")
    for sym, name, klass, stale_max in core.UNIVERSE:
        rows = None
        if live:
            try: rows = core.load_live(sym)
            except Exception as e: print(f"live fetch failed for {sym}: {e}")
        rows = rows or core.load_csv(sym)
        if not rows or len(rows) < 210:
            skipped.append({"symbol": sym, "name": name, "class": klass, "reason": "not enough recent price history"}); continue
        rows_by[sym] = rows
        c = core.context(sym, rows, today)
        c["class"] = klass
        c["stale_days"] = (today - c["as_of"]).days
        c["tradeable"] = c["stale_days"] <= stale_max and sym not in core.DROPPED
        ctxs[sym] = c

    import patterns
    patterns.prepare(rows_by)
    for sym, c in ctxs.items(): c["pattern"] = patterns.BOOK.lookup(sym, c["as_of"])

    def bars_since(sym, date_str):
        rows = rows_by[sym]
        # >= so the latest (still forming) daily bar is re-checked on every run that day: stops can fire within the day
        i = bisect.bisect_left([str(r[0]) for r in rows], date_str)
        return rows[i:]

    out = []
    for s in ALL:
        w = load_wallet(s.key, reset)
        for p in [p for p in w["positions"] if p["symbol"] in core.DROPPED and p["symbol"] in ctxs]:
            core.close(w, p, ctxs[p["symbol"]]["price"], "market dropped (the owner moved the bot to crypto)", now)
        sigs, opened = s_step = core.step(w, s, ctxs, bars_since, now)
        json.dump(w, open(wallet_path(s.key), "w"), indent=1, default=str)
        prices = {k: c["price"] for k, c in ctxs.items()}
        out.append({"key": s.key, "name": s.name, "about": s.about, "equity": core.equity(w, prices), "cash": w["cash"],
                    "start_cash": w["start_cash"], "opened_this_run": opened,
                    "positions": [{**p, "strategy": s.key, "mark": prices.get(p["symbol"]), "upnl": core.pnl(p, prices.get(p["symbol"], p["entry"]))} for p in w["positions"]],
                    "closed": [{**p, "strategy": s.key} for p in w["closed"]],
                    "equity_history": w["equity_history"],
                    "signals": {k: g for k, g in sigs.items() if g}})
    assets = []
    for sym, c in ctxs.items():
        assets.append({"symbol": sym, "name": c["name"], "class": c["class"], "price": c["price"], "as_of": str(c["as_of"]),
                       "stale_days": c["stale_days"], "tradeable": c["tradeable"], "rsi": c["rsi"], "rsi_w": c["rsi_w"], "rsi2": c["rsi2"],
                       "sma50": c["sma50"], "sma200": c["sma200"], "support": c["support"][0] if c["support"] else None,
                       "resistance": c["resistance"][0] if c["resistance"] else None, "ret63": c["ret63"], "cycle_txt": c["cycle_txt"], "structure_txt": c.get("structure_txt", ""),
                       "series": [[str(r[0]), r[3]] for r in rows_by[sym][-180:]]})
    report = {"generated": now, "today": str(today), "strategies": out, "assets": assets, "skipped": skipped,
              "settings": {"min_strength": core.MIN_STRENGTH, "risk_per_trade": core.RISK_PER_TRADE, "max_notional": core.MAX_NOTIONAL}}
    json.dump(report, open(REPORT, "w"), indent=1, default=str)
    if live and os.environ.get("SEPARATE_ALERTS") != "1":  # the alerts bot does this when the bots run separately
        try:
            import alerts
            for a in alerts.check(rows_by, today): print("ALERT:", a)
        except Exception as e:
            print(f"alerts failed: {type(e).__name__}: {e}")
    return report


if __name__ == "__main__":
    r = run(live="--live" in sys.argv, reset="--reset" in sys.argv)
    for s in r["strategies"]:
        print(f"{s['name']}: equity ${s['equity']:,.2f}, {len(s['positions'])} open")
        for p in s["positions"]:
            print(f"   #{p['id']} {p['side']} {p['name']} @ {p['entry']:,.2f} stop {p['stop']:,.2f} strength {p['strength']}")
