#!/usr/bin/env python3
"""Long shots that keep hitting (Mel, Dec 10 10:08: "a common denominator to spot them"). On the bot's paper long shots
(<35c, 1,721 unique bets, split in time) one pattern held in both halves: quiet market (typical 1-min move under 0.08%)
and the last hour drifting slightly TOWARD the long shot (0 to +0.3%): +60c/$ (n 70, t 2.0) then +61c/$ (n 127, t 2.3).
This checks it on DAYS days of real Kalshi BTC/ETH/SOL 15-min prices (first look per window, minutes 2-12, taker fee in):
  * with the bot's model edge of 5c+ (how the paper bets were made), and without (any cheap side that fits)
  * BTC only, and a few nearby cut-offs to see whether it is a ridge or a lucky spike
Pass: n >= 100, avg > 0, t >= 2, both halves positive. Cents per contract. PAPER research."""
import json, os
import fifteen as F
import fifteen_regime as R


def pick(w, sym_ok, vmax, lo, hi, need_edge, pmax=0.35):
    for mm in range(2, 13):
        L = w["looks"].get(mm)
        if not L or not sym_ok(w) or L["sig"] * 100 >= vmax: continue
        for s in ("yes", "no"):
            a = L["ask"][s]
            if not 0.02 <= a < pmax: continue
            drift = L["m60"] * 100 * (1 if s == "yes" else -1)
            if not lo <= drift < hi: continue
            if need_edge and R.edge(L["pm"] if s == "yes" else 1 - L["pm"], a) < F.EDGE_MIN: continue
            return s, a
    return None


def run():
    now, wins = R.load()
    for w in wins: w["sym"] = w.get("sym")
    cut = wins[len(wins) // 2]["end"] if wins else ""
    res = {}
    def add(name, **kw):
        rows = [(w, e) for w in wins for e in [pick(w, **kw)] if e]
        rows = [(w, R.pnl(w, s, a)) for w, (s, a) in rows]
        v = [x for _, x in rows]; h1 = [x for w, x in rows if w["end"] < cut]; h2 = [x for w, x in rows if w["end"] >= cut]
        st = R.stats(v); st["half1"] = R.stats(h1)["avg"]; st["half2"] = R.stats(h2)["avg"]
        st["passed"] = bool(st["n"] >= 100 and st["avg"] > 0 and (st["t"] or 0) >= 2 and st["half1"] > 0 and st["half2"] > 0)
        res[name] = st
    anyc = lambda w: True
    for need in (True, False):
        tag = "model edge 5c+" if need else "no model edge"
        add(f"{tag}: quiet <0.08%, hour drift 0 to +0.3% toward pick", sym_ok=anyc, vmax=0.08, lo=0, hi=0.3, need_edge=need)
        for vmax in (0.07, 0.09, 0.10):
            add(f"{tag}: quiet <{vmax}%, drift 0 to +0.3%", sym_ok=anyc, vmax=vmax, lo=0, hi=0.3, need_edge=need)
        for lo, hi in ((0, 0.2), (0, 0.4), (0.1, 0.3), (-0.1, 0.3)):
            add(f"{tag}: quiet <0.08%, drift {lo} to +{hi}%", sym_ok=anyc, vmax=0.08, lo=lo, hi=hi, need_edge=need)
        add(f"{tag}: any market, drift 0 to +0.3%", sym_ok=anyc, vmax=99, lo=0, hi=0.3, need_edge=need)
        add(f"{tag}: quiet <0.08%, any drift", sym_ok=anyc, vmax=0.08, lo=-99, hi=99, need_edge=need)
    out = {"generated": now.strftime("%Y-%m-%d %H:%M UTC"), "days": R.DAYS, "windows": len(wins),
           "passed": [k for k, v in res.items() if v["passed"]], "rules": dict(sorted(res.items(), key=lambda kv: -kv[1]["avg"]))}
    for k, v in out["rules"].items(): print(k, v)
    json.dump(out, open(os.path.join(F.HERE, "fifteen_longshot2.json"), "w"), indent=1)


if __name__ == "__main__":
    run()
