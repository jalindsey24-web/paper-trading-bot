#!/usr/bin/env python3
"""Every backtest that passed, across all research files, for the dashboard (Mel, Dec 7 2026: "Show all test results that
pass"). Writes dashboard/passed_tests.json ({rows, meta}) and dashboard/research_summary.json (tests run and passed per study)."""
import json, os
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "dashboard")
R = lambda x, n=2: None if x is None else round(float(x), n)
J = lambda f: json.load(open(os.path.join(HERE, f))) if os.path.exists(os.path.join(HERE, f)) else None
rows, summary = [], []


def _years(period):
    try:
        a, b = [x.strip()[:10] for x in str(period).split(" to ")]
        import datetime as _d
        return round((_d.date.fromisoformat(b) - _d.date.fromisoformat(a)).days / 365.25, 1)
    except Exception:
        return None


def add(study, rule, asset, tf, period, total, ann, sharpe, t, dd, trades, status, note=""):
    rows.append({"years": _years(period), "study": study, "rule": rule, "asset": asset, "timeframe": tf, "period": period, "total_return_pct": R(total, 1),
                 "ann_return_pct": R(ann, 1), "sharpe": R(sharpe), "t_stat": R(t), "max_drawdown_pct": R(dd, 1), "trades": trades,
                 "status": status, "note": note})


# 1. strategy wallets (full backtest with fees) and the assets each passed on
bt = J("backtest.json")
live = {"trend_lev", "quick", "gold_season", "sol_fng"}
if bt:
    for s in bt["strategies"]:
        m = s["metrics"]
        import strategies as _S
        if s["key"] not in {x.key for x in _S.ALL}: continue  # retired wallets
        if m["total_return"] > 0 and (m.get("profit_factor") or 0) > 1 and (m.get("cagr") or 0) >= 0.10:
            good = [a["asset"] for a in s["by_asset"] if a["pnl"] > 0]
            add("Strategy wallets (5-year backtest with fees)", s["name"], ", ".join(good), "1d", f"{bt['start']} to {bt['end']}",
                m["total_return"] * 100, (m.get("cagr") or 0) * 100, m.get("sharpe"), None, m["max_drawdown"] * 100, m["trades"],
                "Paper + real money" if s["key"] in live else "Paper", "Real money only on the assets listed (each profitable in the backtest)" if s["key"] in live else "")
    summary.append({"study": "Strategy wallets", "tests": len(bt["strategies"]), "passed": sum(1 for s in bt["strategies"] if s["metrics"]["total_return"] > 0)})

# 2. active management (Dec 7)
mg = J("manage.json")
if mg:
    names = {"trend": "Trend following", "trend_lev": "Trend + auto leverage", "quick": "Quick trend", "tsmom": "Multi-horizon trend"}
    for key, vs in mg["adopt"].items():
        base = mg["variants"]["current rules (hold until invalid)"][key]
        import strategies
        chosen = {st.key: st.manage for st in strategies.ALL if hasattr(st, "manage")}
        for v in vs:
            x = mg["variants"][v][key]
            used = all(chosen.get(key, {}).get(k) == val for k, val in mg["variants"][v]["_cfg"].items()) if chosen.get(key) else False
            add("Active trade management", f"{names.get(key, key)}: {v}", "All", "1d", f"{mg.get('start')} to {mg.get('end')}", x["return"] * 100,
                None, x["sharpe"], None, x["max_dd"] * 100, x["trades"], ("Paper + real money" if key in live else "Paper") if used else "Not added",
                ("" if used else "A better passing version was chosen. ") + f"vs current rules {base['return']:+.0%}, Sharpe {base['sharpe']:.2f}")
    summary.append({"study": "Active management", "tests": len(mg["variants"]) - 1, "passed": sum(len(v) for v in mg["adopt"].values())})

# 2b. single-asset filters tested inside the wallets (Mel, Dec 7: use a pass only on the asset it helped)
ma = J("manage_assets.json")
if ma:
    for t in ma["tests"]:
        if t["passed"]:
            add("Per-asset filters (inside the wallets)", f"{t['wallet']}: {t['filter']} on {t['asset']} only", t["asset"], "1d",
                f"{bt['start']} to {bt['end']}" if bt else "", t["return"] * 100, None, t["sharpe"], None, t["max_dd"] * 100, None,
                "Paper + real money" if t["wallet"] in live else "Paper",
                f"Wallet {t['base_return']:+.0%} -> {t['return']:+.0%}; {t['asset']} profit {t['base_asset_pnl']:,.0f} -> {t['asset_pnl']:,.0f} (on $10,000)")
    summary.append({"study": "Per-asset filters", "tests": len(ma["tests"]), "passed": sum(1 for t in ma["tests"] if t["passed"])})

# 3. single-rule research (long histories)
STATUS = {"momentum": ("Covered", "Same idea as the trend wallets, which already trade it"),
          "trend": ("Covered", "Same idea as the trend wallets, which already trade it"),
          "bitcoin lead": ("Paper + real money", "In use: Bitcoin-lead filter for Ether and Solana")}
rs = J("research.json")
if rs:
    for t in rs["tests"]:
        if t.get("passed"):
            st, note = STATUS.get(t["family"], ("Not added", "Passed on one asset only and overlaps the trend wallets"))
            if t["idea"].startswith("Long only in January-February") and t["symbol"] == "GC=F":
                st, note = "Removed", "Added Dec 7 as a wallet, removed the same day: about 6% a year in the wallet backtest, under Mel's 10% minimum"
            if t["idea"].startswith("Fear & Greed with the crowd") and t["symbol"] == "SOL-USD":
                st, note = "Removed", "Added Dec 7 as a wallet, removed the same day: about 9% a year in the wallet backtest, under Mel's 10% minimum"
            add("Rule research (long history)", t["idea"], t["asset"], "1d", f"{t['from']} to {t['to']}", None, t.get("ann_return_pct"),
                t.get("sharpe"), t.get("t_stat"), t.get("max_drawdown_pct"), None, st, note)
    summary.append({"study": "Rule research", "tests": len(rs["tests"]), "passed": sum(1 for t in rs["tests"] if t.get("passed"))})

# 4. market structure, multi-timeframe and the rest
SNOTE = {"trend_alone": ("Covered", "Baseline trend rule, already traded"),
         "confluence_structure": ("Info only", "Tried per asset inside the wallets (Dec 7): lowered returns; shown in the chart read"),
         "confluence_bos": ("Paper", "Bitcoin-only filter in the Multi-horizon wallet (helped inside the wallet backtest); shown in the chart read"),
         "trend_against_structure": ("Not added", "Tried on gold alone inside the wallets (Dec 7): it cut gold's profit"),
         "daily_trend": ("Covered", "Baseline trend rule, already traded"),
         "daily_trend_with_weekly": ("Not added", "Tried on Bitcoin alone inside the wallets (Dec 7): it lowered their returns"),
         "weekly_trend": ("Not added", "Tried on Bitcoin alone inside the wallets (Dec 7): it lowered their returns")}
for f, study, lists in (("structure.json", "Market structure (HH/HL, BOS, FVG, sweeps)", ["tests"]),
                        ("mtf.json", "Multi-timeframe (5m to weekly)", ["entry_timing", "lower_tf", "higher_tf"]),
                        ("orb.json", "Opening range breakout (indices)", ["tests"]),
                        ("reversals.json", "Reversal rules", ["tests"]),
                        ("sentiment.json", "News and sentiment", ["tests"]),
                        ("active.json", "Active 1h/4h Supertrend sleeve", ["tests"]),
                        ("bos_rr.json", "Break-of-structure day trades with ICT filters", ["tests"]),
                        ("fng_sr.json", "Fear & Greed with support and resistance", ["tests"])):
    d = J(f)
    if not d: continue
    n = p = 0
    for k in lists:
        for t in d.get(k) or []:
            if not isinstance(t, dict): continue
            n += 1
            if not t.get("passed"): continue
            p += 1
            st, note = SNOTE.get(t.get("rule"), ("Covered", "Baseline trend rule, already traded") if "alone" in str(t.get("rule") or t.get("idea")) else ("Not added", ""))
            if f == "fng_sr.json": st, note = "Covered", ("Same as the Solana Fear & Greed wallet already trading" if t.get("rule") == "crowd" else "Slightly worse than plain Fear & Greed on Solana, so not added")
            if f == "structure.json" and t.get("rule") == "confluence_bos" and t.get("asset") == "Solana": st, note = "Paper", "Added as a Solana-only filter in Trend following (helped inside the wallet backtest)"
            add(study, t.get("rule") or t.get("idea"), t.get("asset") or t.get("index"), t.get("timeframe", "1d"),
                f"{t.get('from', '')} to {t.get('to', '')}".strip(" to"), t.get("total_return_pct"), t.get("ann_return_pct"), t.get("sharpe"),
                t.get("t_stat"), t.get("max_drawdown_pct"), t.get("trades"), st, note)
    summary.append({"study": study, "tests": n, "passed": p})

dt_ = J("daytrade_backtest.json")
if dt_:
    for t in dt_["results"]:
        if t.get("passed"):
            add("Day-trade rules (hourly)", t.get("rule_name") or t["rule"], t["asset"], "1h", f"{t['from']} to {t['to']}", t.get("total_return_pct"),
                None, None, t.get("t_stat"), t.get("max_drawdown_pct"), t.get("trades"), "Paper", "")
    summary.append({"study": "Day-trade rules", "tests": len(dt_["results"]), "passed": sum(1 for t in dt_["results"] if t.get("passed"))})

meta = [{"label": "Minimum return", "value": "Mel's rule (Dec 7): under 10% a year on average in the backtest is not used"},
        {"label": "Pass rule (single rules)", "value": "t-stat >= 2.5, Sharpe >= 0.5, profitable in both halves, after costs"},
        {"label": "Pass rule (wallets)", "value": "Profitable with profit factor above 1 after fees; real money only on assets that were profitable"},
        {"label": "export_passed.py", "value": open(os.path.join(HERE, "export_passed.py")).read(), "type": "code", "lang": "python"}]
for i, r in enumerate(rows): r["ptid"] = f"p{i + 1}"
for i, r in enumerate(summary): r["rsid"] = f"s{i + 1}"
json.dump({"rows": rows, "meta": meta}, open(os.path.join(OUT, "passed_tests.json"), "w"))
json.dump({"rows": summary, "meta": meta[:2]}, open(os.path.join(OUT, "research_summary.json"), "w"))
print(len(rows), "passed rows;", summary)
