#!/usr/bin/env python3
"""Day-trade explorer (Mel, Dec 8 12:04: "active learning on paper trading for the swing and day trading where it tries new
things to test and looks for day trading strategies that work"). Every day it tests a fresh batch of rule ideas it has not
tried before on ~2 years of hourly bars (Yahoo) for BTC, ETH, SOL, gold and silver, with costs (0.10% a side crypto, 0.04%
metals). One trade at a time per asset, entry at the bar close, exit at the stop, the target, a time limit or the end of the
day (day trades only: nothing held overnight, UTC day for crypto, 14:00-21:00 UTC for metals).
Rule ideas = signal x filter x exit:
  signals: EMA cross, N-hour breakout, RSI extreme (n >= 4: RSI(2) pullbacks already failed in daytrade.py), N-hour momentum
           burst, inside-bar breakout, VWAP-of-the-day reclaim
  filters: none, with / against the 20-day trend, Asia / Europe / US hours
  exits: ATR stop + R target, or a fixed hold, always out by the day's end
A rule passes only if: 80+ trades; the first 60% of the history has t >= 2.5; the last 40% (never used to pick it) is
positive with t >= 2; and it makes at least 10% a year at 1x (Mel's floor). Passed rules paper-trade in wallets/explore.json
(--live, every swing cycle). Everything tried is kept in explore_registry.json so nothing is re-tested. PAPER ONLY.
  python explore_day.py           # test the next batch (BATCH ideas)
  python explore_day.py --live    # paper-trade the rules that passed"""
import json, math, os, random, sys, datetime as dt

HERE = os.path.dirname(os.path.abspath(__file__))
REG = os.path.join(HERE, "explore_registry.json"); PASSED = os.path.join(HERE, "explore_passed.json")
WALLET = os.path.join(HERE, "wallets", "explore.json"); DASH = os.path.join(HERE, "dashboard", "explorer.json")
ASSETS = {"BTC-USD": "Bitcoin", "ETH-USD": "Ether", "SOL-USD": "Solana", "GC=F": "Gold", "SI=F": "Silver"}
COST = {"BTC-USD": 0.001, "ETH-USD": 0.001, "SOL-USD": 0.001, "GC=F": 0.0004, "SI=F": 0.0004}
BATCH = int(os.environ.get("EXPLORE_BATCH", "800"))

SIGNALS = [("ema", a, b) for a, b in ((5, 20), (9, 21), (12, 26), (20, 50))] + [("brk", n, 0) for n in (12, 24, 48)] \
    + [("rsi", n, lo) for n, lo in ((4, 15), (4, 25), (14, 25), (14, 30))] + [("mom", n, k) for n, k in ((3, 1.5), (6, 2.0), (12, 2.0))] \
    + [("inside", 0, 0), ("vwap", 0, 0)]
FILTERS = ["none", "trend_with", "trend_against", "asia", "europe", "us"]
EXITS = [(1.0, 2.0, 0), (1.5, 2.0, 0), (2.0, 3.0, 0), (1.0, 1.0, 8), (0, 0, 4), (0, 0, 8)]  # (stop ATR, target R, max hours; 0 = none)


def rkey(sig, filt, ex, sym): return f"{sym}|{sig[0]}:{sig[1]}:{sig[2]}|{filt}|{ex[0]}:{ex[1]}:{ex[2]}"


def describe(sig, filt, ex):
    s = {"ema": f"{sig[1]}/{sig[2]} EMA cross", "brk": f"{sig[1]}-hour breakout", "rsi": f"RSI({sig[1]}) beyond {sig[2]}/{100 - sig[2]}, fade",
         "mom": f"{sig[1]}-hour move of {sig[2]}+ typical moves, follow", "inside": "inside-bar breakout", "vwap": "reclaim of the day's VWAP"}[sig[0]]
    f = {"none": "", "trend_with": ", with the 20-day trend", "trend_against": ", against the 20-day trend", "asia": ", Asia hours (0-8 UTC)",
         "europe": ", Europe hours (7-14 UTC)", "us": ", US hours (13-21 UTC)"}[filt]
    e = (f"; stop {ex[0]} ATR, target {ex[1]}R" if ex[0] else "") + (f"; out after {ex[2]}h" if ex[2] else "") + "; out by day end"
    return s + f + e


def hourly(sym, period="730d"):
    import yfinance as yf
    h = yf.Ticker(sym).history(period=period, interval="1h")
    return [(ts.to_pydatetime().astimezone(dt.timezone.utc), float(o), float(hi), float(lo), float(c), float(v or 0))
            for ts, o, hi, lo, c, v in zip(h.index, h["Open"], h["High"], h["Low"], h["Close"], h["Volume"]) if c == c]


def prep(bars):
    c = [b[4] for b in bars]; n = len(c)
    def ema(k):
        out, e, a = [], c[0], 2 / (k + 1)
        for x in c: e = x * a + e * (1 - a); out.append(e)
        return out
    emas = {k: ema(k) for k in (5, 9, 12, 20, 21, 26, 50)}
    tr = [max(b[2] - b[3], abs(b[2] - bars[i - 1][4]), abs(b[3] - bars[i - 1][4])) if i else b[2] - b[3] for i, b in enumerate(bars)]
    atr, a = [], tr[0]
    for x in tr: a = (a * 13 + x) / 14; atr.append(a)
    rsis = {}
    for k in (4, 14):
        r, g, l = [], 0.0, 0.0
        for i in range(n):
            d = c[i] - c[i - 1] if i else 0.0
            g = (g * (k - 1) + max(d, 0)) / k; l = (l * (k - 1) + max(-d, 0)) / k
            r.append(100 - 100 / (1 + g / l) if l else 100.0)
        rsis[k] = r
    rets = [abs(math.log(c[i] / c[i - 1])) if i else 0 for i in range(n)]
    sig = []; s = 0.0
    for i in range(n):
        s = s * 0.98 + rets[i] * 0.02 if i else rets[0]; sig.append(max(s * 1.25, 1e-5))
    trend, acc = [], 0.0
    for i in range(n):
        acc += c[i]
        if i >= 480: acc -= c[i - 480]
        trend.append(1 if i >= 479 and c[i] > acc / 480 else -1 if i >= 479 else 0)
    vw, day, pv, vv = [], None, 0.0, 0.0
    for b in bars:
        if b[0].date() != day: day, pv, vv = b[0].date(), 0.0, 0.0
        tp = (b[2] + b[3] + b[4]) / 3; pv += tp * (b[5] or 1); vv += (b[5] or 1); vw.append(pv / vv)
    return {"c": c, "ema": emas, "atr": atr, "rsi": rsis, "sig": sig, "trend": trend, "vwap": vw}


def session_ok(sym, t): return True if sym in ("BTC-USD", "ETH-USD", "SOL-USD") else 14 <= t.hour < 21


def last_bar_of_day(sym, bars, i):
    if i + 1 >= len(bars): return True
    t, t2 = bars[i][0], bars[i + 1][0]
    if t2.date() != t.date(): return True
    return sym not in ("BTC-USD", "ETH-USD", "SOL-USD") and t2.hour >= 21


def signal_at(sig, filt, sym, bars, P, i):
    if i < 481: return 0
    c = P["c"]; d = 0; k = sig[0]
    if k == "ema":
        fa, sl = P["ema"][sig[1]], P["ema"][sig[2]]
        if fa[i] > sl[i] and fa[i - 1] <= sl[i - 1]: d = 1
        elif fa[i] < sl[i] and fa[i - 1] >= sl[i - 1]: d = -1
    elif k == "brk":
        hi = max(b[2] for b in bars[i - sig[1]:i]); lo = min(b[3] for b in bars[i - sig[1]:i])
        d = 1 if c[i] > hi else -1 if c[i] < lo else 0
    elif k == "rsi":
        r = P["rsi"][sig[1]][i]; d = 1 if r < sig[2] else -1 if r > 100 - sig[2] else 0
    elif k == "mom":
        z = math.log(c[i] / c[i - sig[1]]) / (P["sig"][i] * math.sqrt(sig[1])); d = 1 if z > sig[2] else -1 if z < -sig[2] else 0
    elif k == "inside":
        m, ib = bars[i - 2], bars[i - 1]
        if ib[2] <= m[2] and ib[3] >= m[3]: d = 1 if c[i] > m[2] else -1 if c[i] < m[3] else 0
    elif k == "vwap":
        v = P["vwap"]; d = 1 if c[i] > v[i] and c[i - 1] <= v[i - 1] else -1 if c[i] < v[i] and c[i - 1] >= v[i - 1] else 0
    if not d: return 0
    t = bars[i][0]
    if filt == "trend_with" and P["trend"][i] != d: return 0
    if filt == "trend_against" and P["trend"][i] != -d: return 0
    if filt == "asia" and not 0 <= t.hour < 8: return 0
    if filt == "europe" and not 7 <= t.hour < 14: return 0
    if filt == "us" and not 13 <= t.hour < 21: return 0
    return d


def simulate(sig, filt, ex, sym, bars, P):
    out, i, n = [], 481, len(bars)
    while i < n - 1:
        if not session_ok(sym, bars[i][0]) or last_bar_of_day(sym, bars, i): i += 1; continue
        d = signal_at(sig, filt, sym, bars, P, i)
        if not d: i += 1; continue
        e = P["c"][i]; a = P["atr"][i]
        stop = e - d * ex[0] * a if ex[0] else None
        tgt = e + d * ex[1] * ex[0] * a if ex[0] and ex[1] else None
        j = i + 1; x = None
        while j < n:
            b = bars[j]
            if stop is not None and ((d > 0 and b[3] <= stop) or (d < 0 and b[2] >= stop)): x = stop; break
            if tgt is not None and ((d > 0 and b[2] >= tgt) or (d < 0 and b[3] <= tgt)): x = tgt; break
            if (ex[2] and j - i >= ex[2]) or last_bar_of_day(sym, bars, j): x = b[4]; break
            j += 1
        if x is None: break
        out.append((bars[i][0], d * (x / e - 1) - 2 * COST[sym])); i = j + 1
    return out


def judge(trades, years):
    n = len(trades)
    if n < 80: return {"trades": n, "passed": False}
    cut = int(n * 0.6)
    def st(xs):
        m = sum(xs) / len(xs); sd = (sum((x - m) ** 2 for x in xs) / (len(xs) - 1)) ** 0.5 or 1e-9
        return m, m / sd * math.sqrt(len(xs))
    r = [x for _, x in trades]; mi, ti = st(r[:cut]); mo, to = st(r[cut:]); ma, ta = st(r)
    per_year = sum(r) / max(years, 0.1)
    return {"trades": n, "avg_bps": round(ma * 1e4, 1), "t": round(ta, 2), "in_sample_t": round(ti, 2), "out_of_sample_t": round(to, 2),
            "out_of_sample_bps": round(mo * 1e4, 1), "per_year_pct": round(per_year * 100, 1),
            "passed": bool(ti >= 2.5 and mo > 0 and to >= 2 and per_year >= 0.10)}


def explore():
    now = dt.datetime.now(dt.timezone.utc)
    reg = json.load(open(REG)) if os.path.exists(REG) else {"tried": {}}
    space = [(s, f, e, sym) for sym in ASSETS for s in SIGNALS for f in FILTERS for e in EXITS]
    todo = [x for x in space if rkey(x[0], x[1], x[2], x[3]) not in reg["tried"]]
    random.seed(now.strftime("%Y%m%d")); random.shuffle(todo); todo = todo[:BATCH]
    data = {}
    for sym in sorted({x[3] for x in todo}):
        try: b = hourly(sym); data[sym] = (b, prep(b), (b[-1][0] - b[0][0]).days / 365.25)
        except Exception as e: print(sym, "prices:", type(e).__name__)
    passed = json.load(open(PASSED)) if os.path.exists(PASSED) else []
    new_pass = []
    for s, f, e, sym in todo:
        if sym not in data: continue
        bars, P, yrs = data[sym]
        res = judge(simulate(s, f, e, sym, bars, P), yrs)
        k = rkey(s, f, e, sym)
        reg["tried"][k] = {**res, "rule": describe(s, f, e), "asset": ASSETS[sym], "at": now.strftime("%Y-%m-%d")}
        if res["passed"]:
            new_pass.append({"key": k, "symbol": sym, "sig": list(s), "filt": f, "exit": list(e), "rule": describe(s, f, e), **res, "since": now.strftime("%Y-%m-%d")})
    passed += [p for p in new_pass if p["key"] not in {q["key"] for q in passed}]
    reg["runs"] = (reg.get("runs") or []) + [{"at": now.strftime("%Y-%m-%d %H:%M UTC"), "tested": len(todo), "passed": [p["key"] for p in new_pass]}]
    json.dump(reg, open(REG, "w")); json.dump(passed, open(PASSED, "w"), indent=1)
    print(f"explorer: tested {len(todo)}, passed {len(new_pass)}, {len(space) - len(reg['tried'])} ideas left")
    for p in new_pass: print(" PASSED", p["asset"] if "asset" in p else p["symbol"], p["rule"], {k: p[k] for k in ("trades", "t", "out_of_sample_t", "per_year_pct")})
    dash(reg, passed)


def dash(reg, passed):
    w = json.load(open(WALLET)) if os.path.exists(WALLET) else {"open": [], "closed": []}
    tried = sorted(reg["tried"].items(), key=lambda kv: -(kv[1].get("t") or -99))
    os.makedirs(os.path.dirname(DASH), exist_ok=True)
    json.dump({"runs": [{"rid": r["at"], "at": r["at"], "tested": r["tested"], "passed": len(r["passed"])} for r in reversed(reg.get("runs", []))][:60],
               "passed": [{"pid": p["key"], "asset": ASSETS[p["symbol"]], "rule": p["rule"], "trades": p["trades"], "t": p["t"],
                           "out_of_sample_t": p["out_of_sample_t"], "per_year_pct": p["per_year_pct"], "since": p["since"]} for p in passed],
               "closest": [{"cid": k, "asset": v["asset"], "rule": v["rule"], "trades": v["trades"], "t": v.get("t"), "in_sample_t": v.get("in_sample_t"),
                            "out_of_sample_t": v.get("out_of_sample_t"), "per_year_pct": v.get("per_year_pct"), "passed": v["passed"]} for k, v in tried[:20]],
               "paper_trades": [{"tid": f"{t['id']}", **{k: t.get(k) for k in ("asset", "rule", "side", "entry", "exit", "opened_at", "closed_at", "ret_pct")}}
                                for t in (w["open"] + w["closed"][-50:])[::-1]],
               "meta": [{"label": "Ideas tried", "value": len(reg["tried"])}, {"label": "Passed", "value": len(passed)}]},
              open(DASH, "w"), indent=1)


def live():
    """Paper-trade the passed rules on the latest hourly bars."""
    now = dt.datetime.now(dt.timezone.utc)
    passed = json.load(open(PASSED)) if os.path.exists(PASSED) else []
    w = json.load(open(WALLET)) if os.path.exists(WALLET) else {"start_cash": 10_000.0, "cash": 10_000.0, "open": [], "closed": [], "next_id": 1}
    syms = sorted({p["symbol"] for p in passed} | {t["symbol"] for t in w["open"]})
    for sym in syms:
        try: bars = hourly(sym, "40d")
        except Exception as e: print(sym, "prices:", type(e).__name__); continue
        bars = [b for b in bars if b[0] + dt.timedelta(hours=1) <= now]  # closed bars only
        if len(bars) < 500: continue
        P = prep(bars); i = len(bars) - 1
        for t in [t for t in w["open"] if t["symbol"] == sym]:
            d = 1 if t["side"] == "long" else -1; x = None
            for b in bars:
                if b[0] <= dt.datetime.fromisoformat(t["entry_bar"]): continue
                if t.get("stop") and ((d > 0 and b[3] <= t["stop"]) or (d < 0 and b[2] >= t["stop"])): x, why = t["stop"], "stop"; break
                if t.get("target") and ((d > 0 and b[2] >= t["target"]) or (d < 0 and b[3] <= t["target"])): x, why = t["target"], "target"; break
                k = bars.index(b)
                held = (b[0] - dt.datetime.fromisoformat(t["entry_bar"])).total_seconds() / 3600
                if (t.get("max_h") and held >= t["max_h"]) or last_bar_of_day(sym, bars, k) and k < len(bars) - 1 or b[0].date() > dt.datetime.fromisoformat(t["entry_bar"]).date():
                    x, why = b[4], "time / day end"; break
            if x is not None:
                r = d * (x / t["entry"] - 1) - 2 * COST[sym]
                w["cash"] += t["stake"] * (1 + r); w["open"].remove(t)
                w["closed"].append({**t, "exit": x, "exit_reason": why, "closed_at": now.isoformat(), "ret_pct": round(r * 100, 3)})
        if not session_ok(sym, bars[i][0]) or last_bar_of_day(sym, bars, i): continue
        for p in [p for p in passed if p["symbol"] == sym]:
            if any(t["key"] == p["key"] for t in w["open"]) or any(t["key"] == p["key"] and t["entry_bar"] == bars[i][0].isoformat() for t in w["closed"]): continue
            d = signal_at(tuple(p["sig"]), p["filt"], sym, bars, P, i)
            if not d: continue
            e, a, ex = P["c"][i], P["atr"][i], p["exit"]
            stake = min(w["cash"], (w["cash"] + sum(t["stake"] for t in w["open"])) * 0.2)
            if stake < 50: continue
            w["cash"] -= stake
            w["open"].append({"id": w["next_id"], "key": p["key"], "symbol": sym, "asset": ASSETS[sym], "rule": p["rule"], "side": "long" if d > 0 else "short",
                              "entry": e, "entry_bar": bars[i][0].isoformat(), "opened_at": now.isoformat(), "stake": round(stake, 2),
                              "stop": e - d * ex[0] * a if ex[0] else None, "target": e + d * ex[1] * ex[0] * a if ex[0] and ex[1] else None, "max_h": ex[2] or None})
            w["next_id"] += 1
    os.makedirs(os.path.dirname(WALLET), exist_ok=True); json.dump(w, open(WALLET, "w"), indent=1)
    reg = json.load(open(REG)) if os.path.exists(REG) else {"tried": {}}
    dash(reg, passed)
    print(f"explorer live: {len(passed)} rules, {len(w['open'])} open, {len(w['closed'])} closed")


if __name__ == "__main__":
    live() if "--live" in sys.argv else explore()
