#!/usr/bin/env python3
"""Promoter (Mel, Dec 7 2026): "If any paper strategy at any point is passing add it", "let it run and if it fails put it
back until it does well", "Don't re check on old data just use the paper wallets as it runs".

Every run it reads each paper wallet's own running record (not a backtest) and decides which strategies get real money:
  * promote (paper -> real): at least MIN_DAYS of paper record, and over the last WINDOW_DAYS it is earning at least
    PROMOTE_CAGR a year (Mel's 10% rule).
  * demote (real -> paper): at least MIN_DAYS of record, and over the last WINDOW_DAYS it is losing money (below
    DEMOTE_CAGR a year). The gap between 10% and 0% keeps a strategy from flipping in and out every few days.
  * the 15-minute markets use bets instead of days: at least FIFTEEN_MIN_BETS settled bets in the last FIFTEEN_DAYS days;
    promote when they made money after fees, demote when they lost money.
Strategies with too short a record keep their current status. Real money still also needs the backtest gate in
live_trader (Mel's rule: a strategy that fails its backtest never trades real money), the $100 cap and every risk limit.
Writes promoter.json (public: paper results only) and promoter_changes.json (for a GitHub issue to Mel).
"""
import json, os, datetime as dt

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "promoter.json")
CHANGES = os.path.join(HERE, "promoter_changes.json")
MIN_DAYS, WINDOW_DAYS = 30, 60
PROMOTE_CAGR, DEMOTE_CAGR = 0.10, 0.0
FIFTEEN_DAYS, FIFTEEN_MIN_BETS = 14, 100
# real money on Dec 7 2026 when the promoter started: these begin as "real"
START_REAL = {"trend_lev", "quick", "tsmom", "fifteen", "fifteen_mid", "fifteen_fade", "fifteen_e15", "fifteen_fadeq", "fifteen_o5", "fast9"}
# Mel, Dec 7 12:58 UTC: put the 45-55c 15-minute version on real money right away, alongside the original. Set to real once;
# after that the normal 15-minute variant rule applies (100+ bets in 14 days: stays real only while profitable and beating the original).
FORCE_REAL_ONCE = {"fifteen_mid": "2026-12-07", "fifteen_fade": "2026-12-08", "fifteen_e15": "2026-12-08", "fifteen_fadeq": "2026-12-08", "fifteen_o5": "2026-12-08", "fast9": "2026-12-08"}  # fast9: Mel, Dec 8 13:17 "Make that fast trend bot active"  # fadeq: Mel, Dec 8 10:23 "Yes real money"  # fade: Mel, Dec 8 10:11 real-money test


def ts(s):
    return dt.datetime.strptime(s[:16], "%Y-%m-%d %H:%M").replace(tzinfo=dt.timezone.utc) if len(s) >= 16 else \
        dt.datetime.fromisoformat(s[:10]).replace(tzinfo=dt.timezone.utc)


def swing_record(key, now):
    p = os.path.join(HERE, "wallets", f"{key}.json")
    if not os.path.exists(p): return None
    hist = [(ts(str(t)), float(e)) for t, e in json.load(open(p)).get("equity_history", []) if e]
    if len(hist) < 2: return {"days": 0}
    days = (now - hist[0][0]).total_seconds() / 86400
    since = now - dt.timedelta(days=WINDOW_DAYS)
    win = [x for x in hist if x[0] >= since] or hist
    span = max((win[-1][0] - win[0][0]).total_seconds() / 86400, 1e-9)
    ret = win[-1][1] / win[0][1] - 1
    ann = (1 + ret) ** (365 / span) - 1 if ret > -1 and span >= 1 else None
    return {"days": round(days, 1), "window_days": round(span, 1), "window_return": round(ret, 4), "annualized": round(ann, 3) if ann is not None else None}


def fifteen_record(now, key="fifteen"):
    p = os.path.join(HERE, "wallets", f"{key}.json")
    if not os.path.exists(p): return None
    w = json.load(open(p))
    since = now - dt.timedelta(days=FIFTEEN_DAYS)
    closed = [b for b in w.get("closed", []) if b.get("closes_at") and dt.datetime.fromisoformat(b["closes_at"]) >= since]
    first = min((dt.datetime.fromisoformat(b["closes_at"]) for b in w.get("closed", []) if b.get("closes_at")), default=now)
    return {"days": round((now - first).total_seconds() / 86400, 1), "bets": len(closed), "pnl": round(sum(b.get("pnl", 0) for b in closed), 2),
            "won": sum(1 for b in closed if b.get("won")),
            "per_dollar": round(sum(b.get("pnl", 0) for b in closed) / max(sum(b.get("cost", 0) for b in closed), 1e-9), 4)}


def decide(key, status, rec, base=None):
    if not rec: return status, "no paper wallet"
    if key.startswith("fifteen_"):  # 15-minute variants: must make money AND beat the original 15-minute bot per dollar (Mel, Dec 7)
        if rec["bets"] < FIFTEEN_MIN_BETS: return status, f"only {rec['bets']} settled bets in {FIFTEEN_DAYS} days (need {FIFTEEN_MIN_BETS})"
        better = base is not None and rec.get("per_dollar", 0) > base.get("per_dollar", 0)
        if status == "paper" and rec["pnl"] > 0 and better:
            return "real", f"paper made ${rec['pnl']:.2f} on {rec['bets']} bets, {rec['per_dollar']:+.1%} per $ vs the original's {base['per_dollar']:+.1%}"
        if status == "real" and (rec["pnl"] < 0 or not better): return "paper", f"paper ${rec['pnl']:+.2f} on {rec['bets']} bets, no longer beating the original"
        return status, f"paper ${rec['pnl']:+.2f} on {rec['bets']} bets ({rec.get('per_dollar', 0):+.1%} per $ vs original {(base or {}).get('per_dollar', 0):+.1%})"
    if key == "fifteen":
        if rec["bets"] < FIFTEEN_MIN_BETS: return status, f"only {rec['bets']} settled bets in {FIFTEEN_DAYS} days (need {FIFTEEN_MIN_BETS})"
        if status == "paper" and rec["pnl"] > 0: return "real", f"paper made ${rec['pnl']:.2f} on {rec['bets']} bets in {FIFTEEN_DAYS} days"
        if status == "real" and rec["pnl"] < 0: return "paper", f"paper lost ${-rec['pnl']:.2f} on {rec['bets']} bets in {FIFTEEN_DAYS} days"
        return status, f"paper ${rec['pnl']:+.2f} on {rec['bets']} bets in {FIFTEEN_DAYS} days"
    if rec["days"] < MIN_DAYS or rec.get("annualized") is None:
        return status, f"only {rec['days']:.0f} days of paper record (need {MIN_DAYS})"
    a = rec["annualized"]
    if status == "paper" and a >= PROMOTE_CAGR: return "real", f"paper is earning {a:.0%} a year over the last {rec['window_days']:.0f} days"
    if status == "real" and a < DEMOTE_CAGR: return "paper", f"paper is losing {a:.0%} a year over the last {rec['window_days']:.0f} days"
    return status, f"paper {a:+.0%} a year over the last {rec['window_days']:.0f} days"


def run():
    import strategies
    now = dt.datetime.now(dt.timezone.utc)
    st = json.load(open(STATE)) if os.path.exists(STATE) else {"strategies": {}}
    import fifteen
    keys = [s.key for s in strategies.ALL] + ["fifteen"] + list(fifteen.VARIANTS)
    base15 = fifteen_record(now)
    changes = []
    for k in keys:
        cur = st["strategies"].get(k) or {"status": "real" if k in START_REAL else "paper", "since": now.strftime("%Y-%m-%d %H:%M UTC")}
        if k in FORCE_REAL_ONCE and cur.get("forced") != FORCE_REAL_ONCE[k]:
            cur = {"status": "real", "since": now.strftime("%Y-%m-%d %H:%M UTC"), "forced": FORCE_REAL_ONCE[k]}
            changes.append(f"{k}: moved to REAL money at the owner's request.")
        rec = fifteen_record(now, k) if k.startswith("fifteen") else swing_record(k, now)
        new, why = decide(k, cur["status"], rec, base15)
        if new != cur["status"]:
            changes.append(f"{k}: {'moved to REAL money' if new == 'real' else 'moved back to paper only'} ({why}).")
            cur = {"status": new, "since": now.strftime("%Y-%m-%d %H:%M UTC"), "forced": cur.get("forced")}
        cur.update({"record": rec, "reason": why, "checked": now.strftime("%Y-%m-%d %H:%M UTC")})
        st["strategies"][k] = cur
    for k in list(st["strategies"]):
        if k not in keys: st["strategies"].pop(k)  # retired wallets drop out
    st["rules"] = {"min_days": MIN_DAYS, "window_days": WINDOW_DAYS, "promote_at": PROMOTE_CAGR, "demote_below": DEMOTE_CAGR,
                   "fifteen_days": FIFTEEN_DAYS, "fifteen_min_bets": FIFTEEN_MIN_BETS}
    st["updated"] = now.strftime("%Y-%m-%d %H:%M UTC")
    json.dump(st, open(STATE, "w"), indent=1)
    old = json.load(open(CHANGES)) if os.path.exists(CHANGES) else []
    json.dump(old + changes, open(CHANGES, "w"), indent=1)
    print("promoter:", {k: v["status"] for k, v in st["strategies"].items()}, "changes:", changes)


def is_real(key):
    """True when the promoter has this strategy on real money (no promoter file yet: the Dec 7 set)."""
    if not os.path.exists(STATE): return key in START_REAL
    s = json.load(open(STATE)).get("strategies", {}).get(key)
    if key in FORCE_REAL_ONCE and (s or {}).get("forced") != FORCE_REAL_ONCE[key]: return True  # owner's order, before the next promoter run
    return (s or {}).get("status", "real" if key in START_REAL else "paper") == "real"


if __name__ == "__main__":
    run()
