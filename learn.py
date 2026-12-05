#!/usr/bin/env python3
"""Trade journal and slow learning from every closed paper trade and settled 15-minute bet. PAPER ONLY.

What it records: strength, leverage, confluence families and outcome of each closed swing trade (all wallets), and model
probability vs result for each 15-minute bet.
What it learns, conservatively (shrunk toward "no change" so a handful of trades can't swing anything):
  * Per asset: a strength nudge of at most +-10 points, scaled by n / (n + 40) where n is that asset's closed trades.
    Assets that keep losing get rated lower, ones that keep winning a little higher. Needs 10+ trades to start.
  * Per confluence family: win rate when it agreed vs overall (reported only, not yet fed back).
  * 15-minute bets: for each probability band, how often bets in it actually won. The model's chance is nudged toward
    reality by n / (n + 100) of the gap, capped at 10 points. Needs 20+ bets in a band.
Writes learned.json (read by strategies.py and fifteen.py) and journal.json for the dashboard.
"""
import json, os, glob

HERE = os.path.dirname(os.path.abspath(__file__))


def shrink(n, k): return n / (n + k)


def main():
    trades = []
    for path in glob.glob(os.path.join(HERE, "wallets", "*.json")):
        key = os.path.basename(path)[:-5]
        if key in ("fifteen", "fifteen_live", "daytrade"): continue
        w = json.load(open(path))
        for t in w.get("closed", []):
            if "pnl" not in t: continue
            risk = abs(t["entry"] - (t.get("stop") or t["entry"])) * t["qty"] or 1
            trades.append({"wallet": key, "symbol": t["symbol"], "asset": t.get("name", t["symbol"]), "side": t["side"],
                           "strength": t.get("strength"), "leverage": t.get("leverage", 1.0),
                           "confluence": (t.get("confluence") or {}).get("agree", []), "pnl": t["pnl"], "r": t["pnl"] / risk,
                           "reason": t.get("exit_reason"), "opened": str(t.get("opened_at"))[:16], "closed": str(t.get("closed_at"))[:16]})
    out = {"swing": {}, "fifteen": {}, "asset_nudge": {}, "prob_nudge": {}}
    n_all = len(trades)
    base = sum(t["pnl"] > 0 for t in trades) / n_all if n_all else 0.5
    out["swing"]["trades"] = n_all
    out["swing"]["win_rate"] = round(base, 3) if n_all else None
    bands = {}
    for t in trades:
        s = t["strength"] or 0
        b = "30-49" if s < 50 else "50-69" if s < 70 else "70+"
        bands.setdefault(b, []).append(t)
    out["swing"]["by_strength"] = {b: {"n": len(v), "win_rate": round(sum(x["pnl"] > 0 for x in v) / len(v), 3),
                                        "avg_r": round(sum(x["r"] for x in v) / len(v), 2)} for b, v in sorted(bands.items())}
    by_asset = {}
    for t in trades: by_asset.setdefault(t["symbol"], []).append(t)
    for sym, v in by_asset.items():
        n = len(v); wr = sum(x["pnl"] > 0 for x in v) / n; ar = sum(x["r"] for x in v) / n
        nudge = 0.0
        if n >= 10: nudge = max(-10.0, min(10.0, ar * 10 * shrink(n, 40)))
        out["asset_nudge"][sym] = round(nudge, 1)
        out["swing"].setdefault("by_asset", {})[sym] = {"n": n, "win_rate": round(wr, 3), "avg_r": round(ar, 2), "nudge": round(nudge, 1)}
    fam = {}
    for t in trades:
        for f_ in t["confluence"]: fam.setdefault(f_, []).append(t["pnl"] > 0)
    out["swing"]["by_confluence"] = {k: {"n": len(v), "win_rate": round(sum(v) / len(v), 3)} for k, v in fam.items()}

    bets = []
    fw = os.path.join(HERE, "wallets", "fifteen.json")
    if os.path.exists(fw):
        bets = [b for b in json.load(open(fw)).get("closed", []) if "won" in b]
    out["fifteen"]["bets"] = len(bets)
    pb = {}
    for b in bets:
        p = b.get("p_model") or 0.5
        k = f"{int(p * 10) * 10}-{int(p * 10) * 10 + 10}%"
        pb.setdefault(k, []).append((p, b["won"]))
    for k, v in sorted(pb.items()):
        n = len(v); avg_p = sum(p for p, _ in v) / n; hit = sum(w for _, w in v) / n
        nudge = max(-0.10, min(0.10, (hit - avg_p) * shrink(n, 100))) if n >= 20 else 0.0
        out["fifteen"].setdefault("calibration", {})[k] = {"n": n, "model_said": round(avg_p, 3), "actually_won": round(hit, 3), "nudge": round(nudge, 3)}
        out["prob_nudge"][k] = round(nudge, 3)
    if bets:
        out["fifteen"]["win_rate"] = round(sum(b["won"] for b in bets) / len(bets), 3)
        out["fifteen"]["pnl"] = round(sum(b["pnl"] for b in bets), 2)
    json.dump(out, open(os.path.join(HERE, "learned.json"), "w"), indent=1)
    json.dump(sorted(trades, key=lambda t: t["closed"], reverse=True)[:300], open(os.path.join(HERE, "journal.json"), "w"), indent=1)
    print(f"learn: {n_all} swing trades, {len(bets)} 15-min bets; nudges {out['asset_nudge']}")


if __name__ == "__main__":
    main()
