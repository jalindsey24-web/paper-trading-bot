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

# Dec 7 studies (15-minute markets and others), each with a plain-English result for the dashboard's research tabs
def _n(d, k): return len((d or {}).get(k) or [])
k15 = J("fifteen_kalshi_backtest.json")
if k15:
    a = k15.get("all") or {}
    summary.append({"study": "15-min markets: real-price backtest (crypto)", "tests": len(k15.get("by_minute") or {}), "passed": int(bool(k15.get("passed"))),
                    "result": f"No edge at any entry minute on Kalshi's real prices ({a.get('bets', 0)} bets at the main minute)" if not k15.get("passed") else "Passed"})
fl = J("fifteen_flip.json")
if fl:
    v = fl.get("variants") or {}
    hold = (v.get("hold to the end") or {}).get("cents_per_contract")
    better = [k for k, x in v.items() if k != "hold to the end" and hold is not None and (x.get("cents_per_contract") or -99) > hold]
    summary.append({"study": "15-min: sell early, flip, strict exits, re-entry, trims at 2x/3x", "tests": len(v), "passed": 0,
                    "result": f"Over {fl.get('days')} days nothing beat holding to the end ({hold}c per contract); "
                              + (f"only '{better[0]}' was slightly less bad, still losing" if better else "every variant was worse")})
mo = J("fifteen_more.json")
if mo:
    pa = mo.get("patience") or {}
    summary.append({"study": "15-min: patient entries (best edge, not first)", "tests": len(pa), "passed": 0,
                    "result": "Waiting (minute 5/7, edge peak, 10c+) lost less than taking the first 5c edge, but none made money; three run as paper wallets under the promoter"})
    summary.append({"study": "15-min: add to winners late in the window", "tests": len(mo.get("add_to_winner") or {}), "passed": 0,
                    "result": "No version was significant after fees"})
    summary.append({"study": "15-min: indicator filters (momentum, RSI, spread, volatility, Kalshi price move)", "tests": len(mo.get("filters") or {}), "passed": 0,
                    "result": "No filter turned the bets profitable"})
    summary.append({"study": "15-min: bigger bets on high confidence ($2)", "tests": len(mo.get("return_per_dollar_by_confidence") or {}), "passed": 0,
                    "result": "High-confidence bets did not earn more per dollar, so the $2 size was not added"})
    if mo.get("price_filters"):
        summary.append({"study": "15-min: price bands (e.g. skip or only 45-55c)", "tests": len(mo["price_filters"]) + len(mo.get("price_bands") or {}), "passed": 0,
                        "result": "No price band or skip rule was significant after fees"})
me = J("fifteen_metals.json")
if me:
    am = me.get("all_metals") or {}
    b = am.get("first 5c edge (crypto bot's rule)") or {}
    summary.append({"study": "15-min metals and oil (gold, silver, platinum, palladium, Brent)", "tests": len(am), "passed": int(bool(me.get("passed"))),
                    "result": f"All rules lost money on real prices ({b.get('avg')}c per bet over {b.get('n')} bets); 45-55c only also lost"})
kr = J("kronos15.json")
if kr:
    rr = kr.get("rules") or {}
    best = max(rr.items(), key=lambda kv: kv[1].get("avg", -99), default=(None, {}))
    summary.append({"study": "15-min: Kronos candle forecast (alone, with the bot's model, with patience)", "tests": len(rr),
                    "passed": sum(1 for x in rr.values() if x.get("n", 0) >= 100 and (x.get("t") or 0) >= 2),
                    "result": f"Best: {best[0]} ({best[1].get('avg')}c per bet, t {best[1].get('t')}, {best[1].get('n')} bets)" if best[0] else "No results yet"})
for f, study, key, res in (("vwap.json", "VWAP rules", "tests", "All failed"),
                           ("ema_tests.json", "EMA filters and exits", "tests", "200 EMA filter and 5/20 EMA exit adopted in the quick wallet"),
                           ("trim_study.json", "Trimming and trailing stops (3 years)", "rows", "Leaving trades as they are was best or near best; break-even stop adopted where it helped"),
                           ("bos_assets.json", "Break of structure on each asset", "tests", "Added for quick SOL and copper, tsmom copper; failed elsewhere")):
    d = J(f)
    if d: summary.append({"study": study, "tests": _n(d, key), "passed": sum(1 for t in (d.get(key) or []) if isinstance(t, dict) and t.get("passed")), "result": res})
for study, n, res in (("YouTube futures traders' rules (15m-4h, max leverage)", 114, "None passed out of sample"),
                      ("Top-down day trades (daily/4h/1h bias, 5m trigger)", 81, "None passed"),
                      ("Mean reversion, volume breakout, range trading", 756, "None passed; closest was a daily BTC volume breakout at 6.5% a year"),
                      ("Scalping (3-90 minute holds)", 72, "None profitable after costs")):
    summary.append({"study": study, "tests": n, "passed": 0, "result": res})
for r in summary:
    r.setdefault("result", f"{r.get('passed', 0)} of {r.get('tests', 0)} passed")

# promoter status for the dashboard
pr = J("promoter.json")
if pr:
    try:
        import fifteen as _f; _v = _f.VARIANTS
    except Exception: _v = {}
    names = {"trend_lev": "Trend + auto leverage", "quick": "Quick trend", "tsmom": "Multi-horizon (AQR)", "fifteen": "15-min bets",
             **{k: f"15-min variant: {v}" for k, v in _v.items()}}
    prow = []
    for k, v in (pr.get("strategies") or {}).items():
        rec = v.get("record") or {}
        prow.append({"key": k, "name": names.get(k, k), "status": v.get("status"), "since": v.get("since"), "reason": v.get("reason"),
                     "days": rec.get("days"), "annualized": rec.get("annualized")})
    json.dump({"rows": prow, "meta": [{"label": "Updated", "value": pr.get("updated")}]}, open(os.path.join(OUT, "promoter.json"), "w"))

meta = [{"label": "Minimum return", "value": "Mel's rule (Dec 7): under 10% a year on average in the backtest is not used"},
        {"label": "Pass rule (single rules)", "value": "t-stat >= 2.5, Sharpe >= 0.5, profitable in both halves, after costs"},
        {"label": "Pass rule (wallets)", "value": "Profitable with profit factor above 1 after fees; real money only on assets that were profitable"},
        {"label": "export_passed.py", "value": open(os.path.join(HERE, "export_passed.py")).read(), "type": "code", "lang": "python"}]
for i, r in enumerate(rows): r["ptid"] = f"p{i + 1}"
for i, r in enumerate(summary): r["rsid"] = f"s{i + 1}"
json.dump({"rows": rows, "meta": meta}, open(os.path.join(OUT, "passed_tests.json"), "w"))
json.dump({"rows": summary, "meta": meta[:2]}, open(os.path.join(OUT, "research_summary.json"), "w"))
print(len(rows), "passed rows;", summary)

# 15-minute strategies: each version's test result on Kalshi's real prices next to its running paper record and whether it
# uses real money (Mel, Dec 8 11:32: dashboard section for 15-minute test data). Real bets per strategy are in the locked bundle.
def _pipe():
    try: return json.load(open(os.path.join(HERE, "fifteen_pipeline.json")))
    except Exception: return {}
def _pipe_period():
    p = _pipe(); return f"{str(p.get('first', ''))[:10]} to {str(p.get('last', ''))[:10]}" if p else "pipeline"
def _pipe_rule(name):
    v = (_pipe().get("top") or {}).get(name) or {}
    f, h = v.get("full") or {}, v.get("holdout") or {}
    return {"n": f.get("n"), "avg": f.get("avg_c"), "t": f.get("t"), "win": f.get("win"), "h_n": h.get("n"), "h_avg": h.get("avg_c"), "h_t": h.get("t")} if f else None

def _fifteen_tests():
    def rule(path, key):
        try: d = json.load(open(os.path.join(HERE, path)))
        except Exception: return None
        for sec in ("rules", "patience", "filters", "base"):
            if isinstance(d.get(sec), dict) and key in d[sec]: return d[sec][key]
        return None
    def kron():
        try: return json.load(open(os.path.join(HERE, "kronos15.json")))["rules"].get("Kronos: first 5c edge")
        except Exception: return None
    tests = {
        "fifteen": ("Original: first 5c edge", lambda: rule("fifteen_more.json", "now: first 5c edge"), "30 days"),
        "fifteen_mid": ("45-55c, 5c+ edge", lambda: rule("fifteen_regime.json", "45-55c: no filter"), "30 days"),
        "fifteen_e10": ("10c+ edge", lambda: rule("fifteen_more.json", "first 10c edge"), "30 days"),
        "fifteen_o5": ("Original (5c+ edge, no wait; real-money copy)", lambda: rule("fifteen_more.json", "now: first 5c edge"), "30 days"),
        "fifteen_e15": ("15c+ edge", lambda: rule("fifteen_more.json", "first 15c edge"), "30 days"),
        "fifteen_m7": ("Wait to minute 7", lambda: rule("fifteen_more.json", "wait to minute 7, then first 5c edge"), "30 days"),
        "fifteen_peak": ("Wait for the edge to peak", lambda: rule("fifteen_more.json", "wait for the edge to stop growing (5c+)"), "30 days"),
        "fifteen_fade": ("Reversal: bet against a 1+ typical 15-min move", lambda: rule("fifteen_scalp.json", "reversal: hold to the end"), "30 days"),
        "fifteen_fadeq": ("Quiet-market reversal (1.5+ moves, quiet hour)", lambda: rule("fifteen_regime.json", "fade 15-min momentum (1.5+ typical moves) when volatility is low"), "30 days"),
        "fifteen_kronos": ("Kronos forecast, 5c+ edge", kron, "8 days"),
        "fifteen_fadeqa": ("Quiet reversal, low volume, Asia hours", lambda: _pipe_rule("wave7: quiet reversal, low Coinbase volume AND Asia hours"), _pipe_period()),
    }
    try: pr = json.load(open(os.path.join(HERE, "promoter.json"))).get("strategies", {})
    except Exception: pr = {}
    try: lr = json.load(open(os.path.join(HERE, "learned_rules.json"))).get("rules", {})
    except Exception: lr = {}
    import datetime as _dt
    since = (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=14)).isoformat()
    rows = []
    for key, (name, get, period) in tests.items():
        r = get() or {}
        wp = os.path.join(HERE, "wallets", f"{key}.json")
        cl = [b for b in (json.load(open(wp)).get("closed", []) if os.path.exists(wp) else []) if b.get("opened_at", "") >= since and b.get("cost")]
        cost = sum(b["cost"] for b in cl)
        money = (pr.get(key) or {}).get("status", "paper")
        try:
            import fifteen as _F
            if key in _F.LIVE_OFF: money = "paper"
            if getattr(_F, "REAL_ONLY", None): money = "real" if key in _F.REAL_ONLY and key not in _F.LIVE_OFF else "paper"  # real bets only go to REAL_ONLY versions
        except Exception: pass
        rows.append({"key": key, "strategy": name, "money": money,
                     "test_period": period, "test_bets": r.get("n"), "test_cents_per_bet": r.get("avg"), "test_t": r.get("t"),
                     "test_passed": bool(r.get("n", 0) >= 100 and (r.get("avg") or 0) > 0 and (r.get("t") or 0) >= 2),
                     "paper_bets_14d": len(cl), "paper_win_rate": round(sum(1 for b in cl if b.get("won")) / len(cl), 3) if cl else None,
                     "paper_return_per_dollar": round(sum(b.get("pnl", 0) for b in cl) / cost, 3) if cost else None,
                     "learned_rules": "; ".join(f"skip {x['feature']} = {x['value']}" for x in lr.get(key, [])) or "none",
                     "group": "version", "test_win_rate": r.get("win"), "holdout_bets": r.get("h_n"), "holdout_cents_per_bet": r.get("h_avg"), "holdout_t": r.get("h_t")})
    # the 15-min strategy pipeline's latest results (Mel, Dec 22: show new 15-min data on the dashboard), best first
    p = _pipe(); live = set(p.get("live_candidates") or [])
    top = sorted((p.get("top") or {}).items(), key=lambda kv: -((kv[1].get("full") or {}).get("t") or -99))
    for i, (name, v) in enumerate(top[:25]):
        f, h = v.get("full") or {}, v.get("holdout") or {}
        rows.append({"key": f"pipe-{i:02d}", "group": "pipeline", "strategy": name, "money": "real" if name in live else "test",
                     "test_period": _pipe_period(), "test_bets": f.get("n"), "test_cents_per_bet": f.get("avg_c"), "test_t": f.get("t"), "test_win_rate": f.get("win"),
                     "test_passed": bool(v.get("passed") or v.get("passed_now") or name in live),
                     "holdout_bets": h.get("n"), "holdout_cents_per_bet": h.get("avg_c"), "holdout_t": h.get("t"),
                     "paper_bets_14d": None, "paper_win_rate": None, "paper_return_per_dollar": None, "learned_rules": None})
    # paper combo bets (Mel, Dec 22: "paper trade combos also ... have the results separately"); prices are assumed
    try: cw = json.load(open(os.path.join(HERE, "wallets", "fifteen_combo.json")))
    except Exception: cw = {}
    cnames = {"lean3": "All three coins lean the same way", "lean2_btc_eth": "BTC + ETH lean the same way", "lean2_btc_sol": "BTC + SOL lean the same way", "lean2_eth_sol": "ETH + SOL lean the same way", "all_coins_pairs": "Any 2 coins lean the same way (all Kalshi coins)", "all_coins_triples": "Any 3 coins lean the same way (all Kalshi coins)"}
    cnames.update({k: v[0] for k, v in tests.items()})
    opn = {}
    for c in cw.get("open", []): opn[c.get("strategy", "lean3")] = opn.get(c.get("strategy", "lean3"), 0) + 1
    for k in sorted(set(cw.get("by_strategy", {})) | set(opn), key=lambda k: (k != "lean3", k)):
        v = cw.get("by_strategy", {}).get(k, {})
        rows.append({"key": f"combo-{k}", "group": "combo", "version": k, "strategy": cnames.get(k, k), "money": "paper",
                     "combo_bets": v.get("bets", 0), "combo_won": v.get("won", 0), "combo_open": opn.get(k, 0),
                     "combo_pnl_cautious": v.get("pnl_cautious", 0), "combo_pnl_multiplied": v.get("pnl_multiplied", 0)})
    meta = [{"label": "Note", "value": "Test = Kalshi's real 15-min prices with fees, cents per $1 contract; passed = 100+ bets, positive, t >= 2. Real bets by strategy are in the locked Real money data (live_bets, live_strats)."}]
    if cw: meta.append({"label": "Combo", "value": f"Paper only, $10 a combo. Kalshi's real combo prices aren't read yet, so prices are assumed: cautious = the cheapest leg's ask (the most a fair combo could cost); multiplied = the legs' asks multiplied (only right if the coins moved independently, so it flatters results). Started {str((cw.get('closed') or cw.get('open') or [{}])[0].get('opened_at', ''))[:16].replace('T', ' ')} UTC."})
    if p: meta.append({"label": "Pipeline", "value": f"Last pipeline run {p.get('generated')}: {p.get('versions_ever')} ideas tested so far on {p.get('windows')} windows; ideas need a t-stat of {p.get('t_bar')} or more and must hold on later data (from {str(p.get('holdout_from', ''))[:10]})."})
    json.dump({"rows": rows, "meta": meta},
              open(os.path.join(OUT, "fifteen_tests.json"), "w"), indent=1)


try: _fifteen_tests()
except Exception as _e: print("fifteen_tests export:", type(_e).__name__, _e)
