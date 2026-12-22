#!/usr/bin/env python3
"""15-minute strategy pipeline (Mel, Dec 15 12:19 UTC: research agents propose new 15-min strategies, test agents check
them, anything that passes moves to real money). Runs every strategy version on the cached real Kalshi data
(data/rr3_windows.json.gz, refreshed daily by research15.yml) and applies a bar that rises with the number of versions
ever tried, so lucky passes don't slip through.

Sources of versions:
  * fifteen_rr3.py (rounds 1 and 2)
  * ideas15/*.py: each module defines versions(wins) -> iterable of (name, rows), rows = [(window_end_iso, net_pnl, risk)]
    built with fifteen_rr3's helpers (asks, bids, hold, bracket; taker fee + 1c slip per fill).

Pass rule (Claude's definition; Mel Dec 15: 3:1 and 25% wins are goals, not gates):
  1. Discovery = first two thirds of the windows: n >= 150, average net > 0, t >= T_BAR, where
     T_BAR = max(2.5, one-sided z at 5% / N) and N = every version ever registered (Bonferroni).
  2. Holdout = last third, never used to choose rules: n >= 50, average net > 0, t >= 1.65.
  3. Forward = windows after the version was first registered (truly unseen): if 50+ trades exist they must be net > 0.
Real-trade data (Mel, Dec 15): slippage comes from the bot's own real fills (fill_costs.json) once measured, and the bot's
per-minute snapshots (data/fifteen_l2: Kalshi depth, Coinbase book) are attached to each window as w["snaps"].
Outputs fifteen_pipeline.json (all results, "live_candidates") and ideas15/registry.json (first-seen dates)."""
import glob, importlib.util, json, math, os, sys, datetime as dt
import fifteen_rr3 as M

HERE = os.path.dirname(os.path.abspath(__file__))
REG = os.path.join(HERE, "ideas15", "registry.json")


def zq(p):  # inverse normal by bisection (no scipy)
    lo, hi = -10.0, 10.0
    for _ in range(100):
        mid = (lo + hi) / 2
        if 0.5 * (1 + math.erf(mid / math.sqrt(2))) < p: lo = mid
        else: hi = mid
    return (lo + hi) / 2


def st(xs):
    n = len(xs)
    if n < 2: return {"n": n, "avg_c": round(sum(xs) / n * 100, 2) if n else None, "t": None}
    mu = sum(xs) / n; sd = (sum((x - mu) ** 2 for x in xs) / (n - 1)) ** 0.5
    return {"n": n, "avg_c": round(mu * 100, 2), "t": round(mu / sd * math.sqrt(n), 2) if sd else None}


def collect(wins):
    out = {}
    M.ROWS.clear()
    import contextlib, io
    with contextlib.redirect_stdout(io.StringIO()):
        M.run(wins); M.run2(wins)
    out.update(M.ROWS)
    for path in sorted(glob.glob(os.path.join(HERE, "ideas15", "*.py"))):
        try:
            spec = importlib.util.spec_from_file_location(os.path.basename(path)[:-3], path); mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            for name, rows in mod.versions(wins): out[f"{os.path.basename(path)[:-3]}: {name}"] = list(rows)
        except Exception as e:
            print("idea module failed:", path, repr(e))
    return out


def real_costs():
    """Slippage from the bot's own real fills (fill_costs.json): measured cents over the ask once 20+ orders have it,
    otherwise 1c. Never below 1c."""
    p = os.path.join(HERE, "fill_costs.json")
    fc = json.load(open(p)) if os.path.exists(p) else {}
    if (fc.get("measured_orders") or 0) >= 20 and fc.get("avg_paid_over_ask") is not None:
        M.SLIP = max(0.01, float(fc["avg_paid_over_ask"]))
    return {"slip_used": M.SLIP, "real_fills": fc}


def attach_snaps(wins):
    """The bot's own snapshots (data/fifteen_l2, one per coin per minute since Dec 7): Kalshi ask, Kalshi book depth and
    Coinbase book imbalance. Added to each window as w["snaps"] = [[seconds_into_window, yes_ask, no_ask, k_yes_depth,
    k_no_depth, cb_imb_10, cb_imb_50], ...] for idea modules; windows before Dec 7 have none."""
    by = {}
    for path in sorted(glob.glob(os.path.join(HERE, "data", "fifteen_l2", "*.jsonl"))):
        for line in open(path):
            try: r = json.loads(line)
            except Exception: continue
            ml = r.get("minutes_left")
            if ml is None: continue
            t = dt.datetime.fromisoformat(r["t"]); end = t + dt.timedelta(minutes=ml)
            end = end.replace(second=0, microsecond=0) + dt.timedelta(minutes=round(end.second / 60))
            by.setdefault((r["symbol"], end.isoformat()), []).append(
                [round(900 - ml * 60), r.get("yes_ask"), r.get("no_ask"), r.get("k_yes_depth"), r.get("k_no_depth"), r.get("cb_imb_10"), r.get("cb_imb_50")])
    n = 0
    for w in wins:
        s = by.get((w["sym"], w["end"]))
        if s: w["snaps"] = sorted(s); n += 1
    return n


def main(wins):
    now = dt.datetime.now(dt.timezone.utc)
    costs = real_costs(); snapped = attach_snaps(wins)
    reg = json.load(open(REG)) if os.path.exists(REG) else {"versions": {}}
    allrows = collect(wins)
    for k in allrows: reg["versions"].setdefault(k, now.isoformat())
    N = len(reg["versions"])
    t_bar = round(max(2.5, zq(1 - 0.05 / max(N, 1))), 2)
    ends = sorted(w["end"] for w in wins); cut = ends[2 * len(ends) // 3]
    res = {}
    for k, rows in allrows.items():
        d = [p for e, p, _ in rows if e < cut]; h = [p for e, p, _ in rows if e >= cut]
        f = [p for e, p, _ in rows if e >= reg["versions"][k]]
        full = M.summarize(rows, cut) if rows else {"n": 0}
        sd, sh, sf = st(d), st(h), st(f)
        ok_d = sd["n"] >= 150 and (sd["avg_c"] or 0) > 0 and (sd["t"] or 0) >= t_bar
        ok_h = sh["n"] >= 50 and (sh["avg_c"] or 0) > 0 and (sh["t"] or 0) >= 1.65
        ok_f = sf["n"] < 50 or (sf["avg_c"] or 0) > 0
        passed_now = bool(ok_d and ok_h and ok_f)
        if passed_now: reg.setdefault("passed", {}).setdefault(k, now.isoformat())
        # Once a version has passed and gone live, the growing data moves the 2/3 split; it is then judged on what came
        # after its pass (stays a candidate unless 50+ later bets average <= 0), not re-tested on a shifting split.
        pa = reg.get("passed", {}).get(k); sp = st([p for e, p, _ in rows if e >= pa]) if pa else None
        kept = bool(pa) and (sp["n"] < 50 or (sp["avg_c"] or 0) > 0)
        res[k] = {"full": full, "discovery": sd, "holdout": sh, "forward": sf, "passed": passed_now or kept, "passed_now": passed_now,
                  "passed_at": pa, "since_pass": sp, "meets_goal_3to1_25pct": full.get("meets_goal", False)}
    os.makedirs(os.path.dirname(REG), exist_ok=True)
    json.dump(reg, open(REG, "w"), indent=1)
    out = {"generated": now.strftime("%Y-%m-%d %H:%M UTC"), "windows": len(wins), "first": ends[0], "last": ends[-1],
           "holdout_from": cut, "versions_ever": N, "t_bar": t_bar, "costs": costs, "windows_with_bot_snapshots": snapped,
           "live_candidates": [k for k, v in res.items() if v["passed"]],
           "top": dict(sorted(res.items(), key=lambda kv: -((kv[1]["discovery"]["t"] or -99)))[:40])}
    json.dump(out, open(os.path.join(HERE, "fifteen_pipeline.json"), "w"), indent=1)
    print(f"{len(res)} versions now, {N} ever, t bar {t_bar}, holdout from {cut}")
    for k, v in list(out["top"].items())[:15]:
        print(f"{k} | disc {v['discovery']} | hold {v['holdout']} | fwd {v['forward']} | pass {v['passed']}")
    print("live candidates:", out["live_candidates"])
    return out


if __name__ == "__main__":
    main(M.cached() if "--cached" in sys.argv or os.path.exists(M.CACHE) and "--fresh" not in sys.argv else M.load())
