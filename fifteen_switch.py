#!/usr/bin/env python3
"""Can the bot catch runs like the paper +160%..+459% of Dec 7 13:00 -> Dec 8 02:00 UTC? (Mel, Dec 8 13:21.)
In that run the winning bets were against 15-min momentum in busy (higher volatility) markets; after it, volatility fell
~40% and everything lost. Tested on DAYS days of real Kalshi BTC/ETH/SOL 15-min prices (same data as fifteen_regime):
  * absolute volatility (typical 1-min move) thirds, cut on the first half: bot entry, bot entry against momentum, fade
  * hot hand: take a version's bet only when its last N settled bets made money
  * switch: each window, use whichever of follow (bot entry) / fade made more over the last N windows
Rule passes: n >= 100, avg > 0, t >= 2, both halves positive. Taker fee in. Cents per contract. PAPER research."""
import json, os
import fifteen as F
import fifteen_regime as R


def fade_entry(w, z=1.0):
    for mm in range(2, 13):
        L = w["looks"].get(mm)
        if not L or abs(L["m15"]) < z: continue
        s = "no" if L["m15"] > 0 else "yes"; a = L["ask"][s]
        if 0.25 <= a <= 0.75: return L, s, a
    return None


def run():
    now, wins = R.load()
    cut = wins[len(wins) // 2]["end"] if wins else ""
    xs = sorted(L["s60"] for w in wins if w["end"] < cut for L in w["looks"].values())
    lo, hi = (xs[len(xs) // 3], xs[2 * len(xs) // 3]) if xs else (0, 0)
    res = {}
    def add(name, rows):
        v = [x for _, x in rows]; h1 = [x for w, x in rows if w["end"] < cut]; h2 = [x for w, x in rows if w["end"] >= cut]
        s = R.stats(v); s["half1"] = R.stats(h1)["avg"]; s["half2"] = R.stats(h2)["avg"]
        s["passed"] = bool(s["n"] >= 100 and s["avg"] > 0 and (s["t"] or 0) >= 2 and s["half1"] > 0 and s["half2"] > 0)
        res[name] = s
    vers = {"bot entry (5c edge)": lambda w: R.first_entry(w, "first 5c edge"),
            "45-55c": lambda w: R.first_entry(w, "45-55c"),
            "fade 1+ typical moves": lambda w: fade_entry(w, 1.0),
            "fade 1.5+ typical moves": lambda w: fade_entry(w, 1.5)}
    bets = {k: [(w, f(w)) for w in wins] for k, f in vers.items()}
    bets = {k: [(w, e) for w, e in b if e] for k, b in bets.items()}
    against = [(w, e) for w, e in bets["bot entry (5c edge)"] if (e[0]["m15"] > 0) != (e[1] == "yes")]
    withm = [(w, e) for w, e in bets["bot entry (5c edge)"] if (e[0]["m15"] > 0) == (e[1] == "yes")]
    for k, b in list(bets.items()) + [("bot entry, against momentum", against), ("bot entry, with momentum", withm)]:
        add(f"{k}: all", [(w, R.pnl(w, s, a)) for w, (L, s, a) in b])
        add(f"{k}: busy (volatility high third)", [(w, R.pnl(w, s, a)) for w, (L, s, a) in b if L["s60"] > hi])
        add(f"{k}: quiet (volatility low third)", [(w, R.pnl(w, s, a)) for w, (L, s, a) in b if L["s60"] <= lo])
        add(f"{k}: skip quiet third", [(w, R.pnl(w, s, a)) for w, (L, s, a) in b if L["s60"] > lo])
        for n in (20, 50):  # hot hand: only after the version's last n bets (settled before this window starts) made money
            rows, past = [], []
            for w, (L, s, a) in b:
                p = R.pnl(w, s, a)
                if len(past) >= n and sum(past[-n:]) > 0: rows.append((w, p))
                past.append(p)
            add(f"{k}: only when its last {n} bets made money", rows)
    # switch between follow and fade by which did better over the last n windows (all coins)
    fol = {id(w): R.pnl(w, s, a) for w, (L, s, a) in bets["bot entry (5c edge)"]}
    fad = {id(w): R.pnl(w, s, a) for w, (L, s, a) in bets["fade 1+ typical moves"]}
    for n in (12, 36, 96):
        rows, hf, hd = [], [], []
        for w in wins:
            pick = "fol" if sum(hf[-n:]) >= sum(hd[-n:]) else "fad"
            if len(hf) >= n:
                d = fol if pick == "fol" else fad
                if id(w) in d: rows.append((w, d[id(w)]))
            hf.append(fol.get(id(w), 0.0)); hd.append(fad.get(id(w), 0.0))
        add(f"switch follow/fade by last {n} windows", rows)
    out = {"generated": now.strftime("%Y-%m-%d %H:%M UTC"), "days": R.DAYS, "windows": len(wins),
           "vol_cuts_pct": [round(lo * 100, 4), round(hi * 100, 4)], "passed": [k for k, v in res.items() if v["passed"]],
           "rules": dict(sorted(res.items(), key=lambda kv: -kv[1]["avg"]))}
    for k, v in out["rules"].items(): print(k, v)
    json.dump(out, open(os.path.join(F.HERE, "fifteen_switch.json"), "w"), indent=1)


if __name__ == "__main__":
    run()
