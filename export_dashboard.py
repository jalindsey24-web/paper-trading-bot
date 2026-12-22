#!/usr/bin/env python3
"""Turn report.json and backtest.json into the dashboard's data files (dashboard/*.json, each {rows, meta})."""
import json, os
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "dashboard"); os.makedirs(OUT, exist_ok=True)
r = json.load(open(os.path.join(HERE, "report.json")))
bt_path = os.path.join(HERE, "backtest.json")
bt = json.load(open(bt_path)) if os.path.exists(bt_path) else None
code = lambda f: open(os.path.join(HERE, f)).read()
meta = [{"label": "bot.py", "value": code("bot.py"), "type": "code", "lang": "python"},
        {"label": "strategies.py", "value": code("strategies.py"), "type": "code", "lang": "python"},
        {"label": "core.py", "value": code("core.py"), "type": "code", "lang": "python"},
        {"label": "Live run", "value": r["generated"]},
        {"label": "Input", "value": "Daily high, low, close from Yahoo Finance via yfinance (5 years)"}]
bt_meta = meta[:3] + [{"label": "backtest.py", "value": code("backtest.py"), "type": "code", "lang": "python"},
                      {"label": "Backtest run", "value": bt["generated"] if bt else "not run"}]
NAMES_ = {"BTC-USD": "Bitcoin", "ETH-USD": "Ether", "SOL-USD": "Solana", "GC=F": "Gold", "SI=F": "Silver", "HG=F": "Copper", "CL=F": "WTI crude oil"}
R = lambda x, n=2: None if x is None else round(float(x), n)


def dump(name, rows, m=meta):
    json.dump({"rows": rows, "meta": m}, open(os.path.join(OUT, name + ".json"), "w"))


btm = {s["key"]: s["metrics"] for s in bt["strategies"]} if bt else {}
srows = []
for s in r["strategies"]:
    m = btm.get(s["key"], {})
    srows.append({"key": s["key"], "strategy": s["name"], "about": s["about"], "equity": R(s["equity"]), "cash": R(s["cash"]),
                  "pnl": R(s["equity"] - s["start_cash"]), "pnl_pct": R((s["equity"] / s["start_cash"] - 1) * 100),
                  "open_positions": len(s["positions"]), "closed_trades": len(s["closed"]),
                  "bt_return_pct": R(m.get("total_return", 0) * 100, 1) if m else None,
                  "bt_cagr_pct": R(m["cagr"] * 100, 1) if m.get("cagr") is not None else None,
                  "bt_max_drawdown_pct": R(m["max_drawdown"] * 100, 1) if m else None,
                  "bt_sharpe": R(m.get("sharpe")), "bt_trades": m.get("trades"),
                  "bt_win_rate_pct": R(m["win_rate"] * 100, 0) if m.get("win_rate") is not None else None,
                  "bt_profit_factor": R(m.get("profit_factor")), "run_at": r["generated"]})
if bt and bt.get("benchmark"):
    m = bt["benchmark"]["metrics"]
    srows.append({"key": "benchmark", "strategy": bt["benchmark"]["name"], "about": "Holds every asset in equal dollar amounts from the start of the test, for comparison.",
                  "equity": None, "cash": None, "pnl": None, "pnl_pct": None, "open_positions": None, "closed_trades": None,
                  "bt_return_pct": R(m["total_return"] * 100, 1), "bt_cagr_pct": R(m["cagr"] * 100, 1) if m.get("cagr") is not None else None,
                  "bt_max_drawdown_pct": R(m["max_drawdown"] * 100, 1), "bt_sharpe": R(m.get("sharpe")), "bt_trades": None,
                  "bt_win_rate_pct": None, "bt_profit_factor": None, "run_at": r["generated"]})
dump("strategies", srows, meta + bt_meta[3:])

eq = []
if bt:
    for s in bt["strategies"]:
        eq += [{"strategy": s["name"], "date": d, "equity": e} for d, e in s["equity"]]
    if bt.get("benchmark"):
        eq += [{"strategy": bt["benchmark"]["name"], "date": d, "equity": e} for d, e in bt["benchmark"]["equity"]]
dump("backtest_equity", eq, bt_meta)

dump("positions", [{"pid": f"{s['key']}-{p['id']}", "strategy": s["name"], "asset": p["name"], "side": p["side"], "strength": p["strength"],
                    "entry": R(p["entry"]), "mark": R(p["mark"]), "stop": R(p["stop"]), "target": R(p.get("target")),
                    "size_usd": R(p["notional"]), "leverage": p.get("leverage", 1.0), "margin_usd": R(p.get("margin", p["notional"])),
                    "liquidation": R(p.get("liquidation")), "upnl": R(p["upnl"]), "opened": p["opened_at"],
                    "analysis": p["analysis"], "verdict": p["verdict"]} for s in r["strategies"] for p in s["positions"]])
closed = [{"pid": f"{s['key']}-{p['id']}", "strategy": s["name"], "asset": p["name"], "side": p["side"], "entry": R(p["entry"]),
           "exit": R(p["exit"]), "pnl": R(p["pnl"]), "reason": p["exit_reason"], "closed": str(p["closed_at"])[:16]}
          for s in r["strategies"] for p in s["closed"]]
dump("closed", sorted(closed, key=lambda x: x["closed"], reverse=True))

held = {(s["key"], p["symbol"]) for s in r["strategies"] for p in s["positions"]}
names = {a["symbol"]: a for a in r["assets"]}
sig = []
for s in r["strategies"]:
    for sym, g in s["signals"].items():
        a = names[sym]
        status = ("Open position" if (s["key"], sym) in held else "Data too old" if not a["tradeable"]
                  else "No setup" if g["side"] is None else "Below threshold" if g["strength"] < r["settings"]["min_strength"] else "Signal")
        sig.append({"sid": f"{s['key']}-{sym}", "strategy": s["name"], "asset": a["name"], "side": g["side"], "strength": g["strength"],
                    "stop": R(g.get("stop")), "target": R(g.get("target")), "status": status, "verdict": g["verdict"]})
dump("signals", sig)

dump("assets", [{"asset": a["name"], "class": a["class"], "price": R(a["price"]), "as_of": a["as_of"], "rsi_daily": R(a["rsi"], 1),
                 "rsi_weekly": R(a["rsi_w"], 1), "rsi_2day": R(a["rsi2"], 1), "sma50": R(a["sma50"]), "sma200": R(a["sma200"]),
                 "support": R(a["support"]), "resistance": R(a["resistance"]), "momentum_3m_pct": R((a["ret63"] or 0) * 100, 1),
                 "cycle": a["cycle_txt"], "structure": a.get("structure_txt", "")} for a in r["assets"]])
dump("prices", [{"asset": a["name"], "date": d, "close": R(c)} for a in r["assets"] for d, c in a["series"]])

# ---- Kalshi account (read-only) and sizing on the real balance when connected
import risk
acct_path = os.path.join(HERE, "kalshi_account.json")
acct = json.load(open(acct_path)) if os.path.exists(acct_path) else {"connected": False}
connected = bool(acct.get("connected"))
real_bal = None
if connected:
    m = acct.get("margin") or {}
    real_bal = m.get("available") or m.get("settled_funds") or acct.get("cash")
balance = real_bal or 10_000.0
dump("account", [{"connected": connected, "checked_at": acct.get("checked_at"), "cash": R(acct.get("cash")),
                  "portfolio_value": R(acct.get("portfolio_value")), "margin_available": R((acct.get("margin") or {}).get("available")),
                  "margin_settled": R((acct.get("margin") or {}).get("settled_funds")),
                  "maintenance_margin": R((acct.get("margin") or {}).get("maintenance_margin")),
                  "sizing_balance": R(balance), "sizing_balance_source": "Kalshi available balance" if real_bal else "Paper $10,000 (Kalshi not connected)",
                  "errors": "; ".join(acct.get("errors") or [])}])
dump("kalshi_positions", [{"pid": f"{p['ticker']}-{p.get('subaccount_type')}", **{k: (R(v) if isinstance(v, float) else v) for k, v in p.items()}}
                          for p in acct.get("perp_positions", []) or []])
best = {}
for s in r["strategies"]:
    for sym, g in s["signals"].items():
        if g and g.get("side") and g["strength"] >= r["settings"]["min_strength"] and g.get("stop"):
            if sym not in best or g["strength"] > best[sym][1]["strength"]:
                best[sym] = (s["name"], g)
sz = []
for sym, (sname, g) in sorted(best.items(), key=lambda kv: -kv[1][1]["strength"]):
    a = names[sym]
    mx = risk.KALSHI_MAX_LEVERAGE.get(sym)
    t = risk.size_trade(balance, a["price"], g["stop"], 1.0, 1.0, 0.5, g["side"], mx)
    need = t["suggested_leverage_min"]
    safe = min(t["suggested_leverage_max"] or need, mx or 99)
    t2 = risk.size_trade(balance, a["price"], g["stop"], 1.0, safe, 0.5, g["side"], mx)
    sz.append({"sid": f"{sym}", "asset": a["name"], "strategy": sname, "side": g["side"], "strength": g["strength"],
               "entry": R(a["price"]), "stop": R(g["stop"]), "risk_usd": R(t["risk_usd"]), "units": R(t["qty"], 6),
               "notional": R(t["notional"]), "leverage_needed": R(need, 1), "margin_at_needed": R(t["notional"] / need),
               "max_safe_leverage": R(safe, 1), "kalshi_max_leverage": mx, "liquidation_at_max_safe": R(t2["liquidation_price"]),
               "warnings": " ".join(t["warnings"])})
dump("sizing", sz)

# 15-minute crypto markets (paper)
fp = os.path.join(HERE, "fifteen.json")
if os.path.exists(fp):
    ff = json.load(open(fp))
    fm = [{"label": "fifteen.py", "value": code("fifteen.py"), "type": "code", "lang": "python"},
          {"label": "Last 15-minute run", "value": ff["run_at"]}]
    sm = ff.get("summary", {})
    fm += [{"label": "15-minute wallet", "value": f"${sm.get('equity', 0):,.2f} from ${sm.get('start_cash', 0):,.0f}"},
           {"label": "Settled bets", "value": str(sm.get("bets", 0))}]
    bpath = os.path.join(HERE, "fifteen_backtest.json")
    if os.path.exists(bpath):
        fm.append({"label": "7-day signal check", "value": json.dumps(json.load(open(bpath)))})
    rows = [{"bid": f"open-{b['id']}", "status": "open", **{k: b.get(k) for k in ("symbol", "ticker", "pick", "price", "contracts", "cost", "strength", "verdict", "analysis", "window_end")}, "pnl": None}
            for b in ff.get("open", [])]
    rows += [{"bid": f"done-{b['id']}", "status": "won" if b.get("won") else "lost", **{k: b.get(k) for k in ("symbol", "ticker", "pick", "price", "contracts", "cost", "strength", "verdict", "analysis", "window_end")}, "pnl": R(b.get("pnl"))}
             for b in ff.get("recent", [])]
    dump("fifteen", rows, fm)
    dump("fifteen_looks", [{"lid": l["symbol"], **{k: l.get(k) for k in ("symbol", "window", "minutes_left", "target", "p_up", "yes_ask", "no_ask", "edge", "decision", "analysis")}} for l in ff.get("looks", [])], fm)
# day-trade rules
dbp, dlp = os.path.join(HERE, "daytrade_backtest.json"), os.path.join(HERE, "daytrade.json")
if os.path.exists(dbp):
    db = json.load(open(dbp))
    dm = [{"label": "daytrade.py", "value": code("daytrade.py"), "type": "code", "lang": "python"}, {"label": "Day-rule backtest", "value": db["generated"]}]
    dump("daytrade_rules", [{"rid": f"{r['symbol']}-{r.get('rule')}", **{k: r.get(k) for k in ("asset", "rule_name", "from", "to", "trades", "win_rate", "avg_bps", "t_stat", "total_return_pct", "max_drawdown_pct", "first_half_bps", "second_half_bps", "passed")}}
                             for r in db["results"] if r.get("rule")], dm)
    if os.path.exists(dlp):
        dl = json.load(open(dlp))
        dump("daytrade_trades", [{"tid": f"open-{p['id']}", "status": "open", "asset": p["asset"], "rule": p["rule"], "side": p["side"], "entry": R(p["entry"]), "exit": None, "pnl": None, "opened": p["opened_at"][:16], "verdict": p["verdict"]} for p in dl.get("open", [])]
             + [{"tid": f"done-{p['id']}", "status": p["exit_reason"], "asset": p["asset"], "rule": p["rule"], "side": p["side"], "entry": R(p["entry"]), "exit": R(p["exit"]), "pnl": R(p["pnl"]), "opened": p["opened_at"][:16], "verdict": p["verdict"]} for p in dl.get("recent", [])], dm)

# real 15-minute bets (the owner's one-time exception, $15 budget)
_SN = {"fifteen": "Original (5c+ edge)", "fifteen_mid": "45-55c", "fifteen_e15": "15c+ edge", "fifteen_o5": "Original (5c+, as it was)", "fifteen_fade": "Reversal",
       "fifteen_fadeq": "Quiet-market reversal", "fifteen_fadeqa": "Quiet reversal, low volume, Asia hours", "fifteen_fadeqv": "Quiet reversal, low volume, Asia hours, away from VWAP", "fifteen_e10": "10c+ edge", "fifteen_m7": "Minute 7", "fifteen_peak": "Edge peak", "fifteen_kronos": "Kronos"}
_flp = os.path.join(HERE, "wallets", "fifteen_live.json")
_FL = json.load(open(_flp)) if os.path.exists(_flp) else {"open": [], "closed": [], "log": []}
FL_ = {"pnl": round(sum(b.get("pnl") or 0 for b in _FL["closed"]), 2), "settled": len(_FL["closed"]), "open": len(_FL["open"]),
       "in_play": round(sum(b.get("cost") or 0 for b in _FL["open"]), 2), "wins": sum(1 for b in _FL["closed"] if b.get("won"))}
_bets = [dict(b, _st="open") for b in _FL["open"]] + [dict(b, _st="won" if b.get("won") else "lost") for b in _FL["closed"]] \
    + [dict(b, _st="error" if b.get("error") else "not filled") for b in (_FL.get("log") or []) if not b.get("filled")]
_bets.sort(key=lambda b: b.get("placed_at") or "", reverse=True)
dump("live_bets", [{"bid": b.get("order_id") or (b["ticker"] + (b.get("placed_at") or "")), "placed": (b.get("placed_at") or "")[:16].replace("T", " "),
                    "market": b["ticker"], "asset": NAMES_.get(b.get("symbol"), b.get("symbol")), "pick": "UP" if b["pick"] == "yes" else "DOWN",
                    "contracts": b.get("filled"), "price_cents": b.get("limit_cents"), "cost": b.get("cost"), "status": b["_st"], "pnl": b.get("pnl"),
                    "strategy": _SN.get(b.get("strategy") or "fifteen", b.get("strategy"))}
                   for b in _bets[:400]])
# real 15-minute results per strategy (Mel, Dec 8 11:32)
_ss = {}
for b in _FL["closed"] + _FL["open"]:
    k = b.get("strategy") or "fifteen"; r = _ss.setdefault(k, {"settled": 0, "won": 0, "pnl": 0.0, "cost": 0.0, "open": 0, "last": ""})
    if b in _FL["open"]: r["open"] += 1
    else: r["settled"] += 1; r["won"] += bool(b.get("won")); r["pnl"] += b.get("pnl") or 0; r["cost"] += b.get("cost") or 0
    r["last"] = max(r["last"], (b.get("placed_at") or "")[:16].replace("T", " "))
dump("live_strats", [{"sid": k, "strategy": _SN.get(k, k), "settled": r["settled"], "won": r["won"],
                      "win_rate": round(r["won"] / r["settled"], 3) if r["settled"] else None, "pnl": round(r["pnl"], 2),
                      "staked": round(r["cost"], 2), "return_per_dollar": round(r["pnl"] / r["cost"], 3) if r["cost"] else None,
                      "open": r["open"], "last_bet": r["last"]} for k, r in sorted(_ss.items())])

# live Kalshi wallet: open positions and every fill
if os.path.exists(os.path.join(HERE, "live_trades.json")):
    L0 = json.load(open(os.path.join(HERE, "live_trades.json")))
    dump("live_positions", [{"lpid": p["market_ticker"], "market": p["market_ticker"], "side": "long" if (float(p.get("position") or 0)) > 0 else "short",
                             "contracts": abs(float(p.get("position") or 0)), "entry": R(p.get("entry_price"), 4), "upnl": R(p.get("unrealized_pnl"), 4),
                             "margin": R(p.get("margin_used"), 4), "roe_pct": R(float(p["roe"]) * 100 if p.get("roe") not in (None, "") else None)}
                            for p in L0.get("positions", [])])
fills_p = os.path.join(HERE, "live_fills.json")
_BOT_IDS = json.load(open(os.path.join(HERE, "wallets", "live_orders.json"))) if os.path.exists(os.path.join(HERE, "wallets", "live_orders.json")) else {}
if os.path.exists(fills_p):
    dump("live_fills", [{"fid": x["fill_id"], "time": (x.get("created_time") or "")[:16].replace("T", " "), "market": x.get("ticker"),
                         "side": "buy" if x.get("side") == "bid" else "sell", "contracts": x.get("count"), "price": R(x.get("price"), 4),
                         "fees": R(x.get("fees"), 4), "realized_pnl": R(x.get("realized_pnl"), 4), "by": "bot" if x.get("order_id") in _BOT_IDS else "you (manual)"}
                        for x in reversed(json.load(open(fills_p)))])

# what the bot has learned from closed trades
lp_ = os.path.join(HERE, "learned.json")
if os.path.exists(lp_):
    LN = json.load(open(lp_))
    rows = []
    for b, v in (LN["swing"].get("by_strength") or {}).items(): rows.append({"lid": f"s-{b}", "group": "Swing trades by strength", "item": b, "n": v["n"], "win_rate": v["win_rate"], "avg_r": v["avg_r"], "effect": None})
    for a, v in (LN["swing"].get("by_asset") or {}).items(): rows.append({"lid": f"a-{a}", "group": "Swing trades by asset", "item": NAMES_.get(a, a), "n": v["n"], "win_rate": v["win_rate"], "avg_r": v["avg_r"], "effect": f"strength {v['nudge']:+.1f}" if v["nudge"] else "none yet"})
    for k, v in (LN["swing"].get("by_confluence") or {}).items(): rows.append({"lid": f"c-{k}", "group": "When this signal agreed", "item": k, "n": v["n"], "win_rate": v["win_rate"], "avg_r": None, "effect": None})
    for k, v in (LN["fifteen"].get("calibration") or {}).items(): rows.append({"lid": f"f-{k}", "group": "15-minute bets: model said vs won", "item": f"model {k}", "n": v["n"], "win_rate": v["actually_won"], "avg_r": None, "effect": f"chance {v['nudge'] * 100:+.1f} pts" if v["nudge"] else "none yet"})
    dump("learned", rows)
jp_ = os.path.join(HERE, "journal.json")
if os.path.exists(jp_):
    dump("journal", [{"jid": f"{t['wallet']}-{t['opened']}-{t['symbol']}", **{k: t[k] for k in ("wallet", "asset", "side", "strength", "leverage", "pnl", "reason", "closed")},
                      "r": round(t["r"], 2), "confluence": ", ".join(t["confluence"])} for t in json.load(open(jp_))])

# chart patterns and their measured record
pp_ = os.path.join(HERE, "patterns.json")
if os.path.exists(pp_):
    PT = json.load(open(pp_))
    dump("patterns", [{"pname": k, "pattern": v["pattern"], "direction": v["direction"], "n": v["n"], "hit_rate": v["hit_rate"],
                       "vs_chance_pts": v.get("vs_chance_pts"), "used": bool(v["n"] >= 15 and v.get("vs_chance_pts") is not None and (v["hit_rate"] - PT.get("chance_rate", 0.4)) * v["n"] / (v["n"] + 30) >= 0.05)}
                      for k, v in sorted(PT["stats"].items(), key=lambda kv: -kv[1]["n"])])

# events and headlines
np_ = os.path.join(HERE, "news.json")
if os.path.exists(np_):
    NW = json.load(open(np_))
    dump("events", [{"eid": f"{x['time']}-{x['name']}", "time_utc": x["time"][:16].replace("T", " "), "event": x["name"], "impact": x["impact"],
                     "assets": "all" if x["assets"] == "all" else NAMES_.get(x["assets"], x["assets"])} for x in NW.get("events", [])])
    dump("headlines", [{"hid": f"{k}-{i}", "asset": NAMES_.get(k, "Economy"), "title": h["title"], "source": h.get("source"), "published": h.get("published"), "link": h.get("link")}
                       for k, v in NW.get("headlines", {}).items() for i, h in enumerate(v)])

# real-money mirror status (plan or orders)
lp = os.path.join(HERE, "live_trades.json")
if os.path.exists(lp):
    L = json.load(open(lp))
    # the bot's own profit/loss: only fills from orders it placed (the owner's manual trades, e.g. event bets, are left out)
    _ids = json.load(open(os.path.join(HERE, "wallets", "live_orders.json"))) if os.path.exists(os.path.join(HERE, "wallets", "live_orders.json")) else {}
    _fl = json.load(open(os.path.join(HERE, "live_fills.json"))) if os.path.exists(os.path.join(HERE, "live_fills.json")) else []
    _bf = [x for x in _fl if x.get("order_id") in _ids]
    _mk = {m["ticker"] for m in (L.get("markets") or {}).values()}
    BOT_PNL_ = round(sum(float(x.get("realized_pnl") or 0) - float(x.get("fees") or 0) for x in _bf)
                     + sum(float(p.get("unrealized_pnl") or 0) for p in L.get("positions", []) if p.get("market_ticker") in _mk), 2)
    _fj = json.load(open(os.path.join(HERE, "fifteen_real.json"))) if os.path.exists(os.path.join(HERE, "fifteen_real.json")) else {}
    EC_ = _fj.get("cash")
    if EC_ is None: EC_ = L.get("event_cash")
    dump("live", [{"lid": "status", "run_at": L.get("run_at"), "enabled": bool(L.get("enabled")), "connected": "equity" in L,
                   "perps_balance": R(L.get("equity")), "event_cash": R(EC_),
                   "total_balance": R((L.get("equity") or 0) + (EC_ or 0)) if "equity" in L else None,
                   "bot_pnl": BOT_PNL_, "bot_fills": len(_bf), "strategy": L.get("strategy", "trend"),
                   "fifteen_pnl": FL_["pnl"], "fifteen_settled": FL_["settled"], "fifteen_open": FL_["open"], "fifteen_in_play": FL_["in_play"],
                   "fifteen_wins": FL_["wins"], "fifteen_budget": 15.0, "cap_usd": L.get("cap_usd"),
                   "target_usd": L.get("target_notional_usd"), "orders_planned": len(L.get("plan", [])), "orders_sent": len(L.get("sent", [])),
                   "notes": " ".join(L.get("notes", [])), "errors": len(L.get("errors", []))}]
         + [{"lid": f"o{i}", "asset": o.get("asset"), "ticker": o.get("ticker"), "side": o.get("side"), "count": o.get("count"),
             "price": o.get("price"), "usd": o.get("notional_usd"), "reduce_only": o.get("reduce_only")} for i, o in enumerate(L.get("plan", []))])

print("wrote", sorted(os.listdir(OUT)))
