#!/usr/bin/env python3
"""Turn report.json into the dashboard's data files (dashboard/*.json, each {rows, meta})."""
import json, os
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "dashboard"); os.makedirs(OUT, exist_ok=True)
r = json.load(open(os.path.join(HERE, "report.json")))
code = open(os.path.join(HERE, "bot.py")).read()
meta = [{"label": "bot.py", "value": code, "type": "code", "lang": "python"},
        {"label": "Run", "value": r["generated"]},
        {"label": "Input", "value": "data/*.csv: daily high, low, close from Yahoo Finance history pages"}]
R = lambda x, n=2: None if x is None else round(x, n)
def dump(name, rows):
    json.dump({"rows": rows, "meta": meta}, open(os.path.join(OUT, name + ".json"), "w"))
pnl = r["equity"] - r["start_cash"]
dump("wallet", [{"equity": R(r["equity"]), "cash": R(r["cash"]), "start_cash": R(r["start_cash"]),
                 "pnl": R(pnl), "pnl_pct": R(pnl / r["start_cash"] * 100, 2), "open_positions": len(r["positions"]),
                 "invested": R(sum(p["notional"] for p in r["positions"])), "run_at": r["generated"]}])
dump("positions", [{"id": p["id"], "asset": p["name"], "side": p["side"], "strength": p["strength"],
                    "entry": R(p["entry"]), "mark": R(p["mark"]), "stop": R(p["stop"]), "target": R(p["target"]),
                    "size_usd": R(p["notional"]), "qty": R(p["qty"], 6), "upnl": R(p["upnl"]), "opened": p["opened_at"],
                    "analysis": p["analysis"], "verdict": p["verdict"]} for p in r["positions"]])
dump("closed", [{"id": p["id"], "asset": p["name"], "side": p["side"], "entry": R(p["entry"]), "exit": R(p["exit"]),
                 "pnl": R(p["pnl"]), "reason": p["exit_reason"], "closed": p["closed_at"]} for p in r["closed"]])
held = {p["symbol"] for p in r["positions"]}
sig = []
for a in sorted(r["assets"], key=lambda a: -a["strength"]):
    status = "Open position" if a["symbol"] in held else ("Data too old" if not a["tradeable"] else
             ("No trade: below threshold" if a["strength"] < r["settings"]["min_strength"] else "Signal"))
    sig.append({"asset": a["name"], "class": a["class"], "price": R(a["price"]), "as_of": a["as_of"],
                "rsi_daily": R(a["rsi_d"], 1), "rsi_weekly": R(a["rsi_w"], 1), "sma50": R(a["sma50"]),
                "support": R(a["support"]), "resistance": R(a["resistance"]), "side": a["side"],
                "strength": a["strength"], "reward_risk": R(a["rr"], 2), "stop": R(a["stop"]), "target": R(a["target"]),
                "status": status, "analysis": a["analysis"], "verdict": a["verdict"]})
for s in r["skipped"]:
    sig.append({"asset": s["name"], "class": s["class"], "price": None, "as_of": None, "rsi_daily": None,
                "rsi_weekly": None, "sma50": None, "support": None, "resistance": None, "side": None, "strength": None,
                "reward_risk": None, "stop": None, "target": None, "status": "No fresh data",
                "analysis": s["reason"], "verdict": "Not analysed this run."})
dump("signals", sig)
dump("prices", [{"asset": a["name"], "date": d, "close": R(c)} for a in r["assets"] for d, c in a["series"]])
print("wrote", os.listdir(OUT))
