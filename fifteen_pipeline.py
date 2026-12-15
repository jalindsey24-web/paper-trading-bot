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


def main(wins):
    now = dt.datetime.now(dt.timezone.utc)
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
        res[k] = {"full": full, "discovery": sd, "holdout": sh, "forward": sf, "passed": bool(ok_d and ok_h and ok_f),
                  "meets_goal_3to1_25pct": full.get("meets_goal", False)}
    os.makedirs(os.path.dirname(REG), exist_ok=True)
    json.dump(reg, open(REG, "w"), indent=1)
    out = {"generated": now.strftime("%Y-%m-%d %H:%M UTC"), "windows": len(wins), "first": ends[0], "last": ends[-1],
           "holdout_from": cut, "versions_ever": N, "t_bar": t_bar,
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
