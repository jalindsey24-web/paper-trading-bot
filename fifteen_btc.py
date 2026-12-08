#!/usr/bin/env python3
"""BTC-only 15-minute study (Mel, Dec 8 16:57: "only trade BTC for now and focus on winning that trade").
Real Kalshi KXBTC15M prices, minute by minute, DAYS days (default 45). Each version takes the FIRST look (minutes 2-12) in a
window that meets its rule. Variants of the bot's own model entry (edge size, price band, entry minute, with/against
15-min momentum, volatility third, model pulled toward Kalshi's price) and plain fades. Pass: n >= 100, avg > 0, t >= 2,
both halves positive. Taker fee in. Cents per contract. PAPER research."""
import json, os
os.environ.setdefault("STUDY_DAYS", "45")
import fifteen as F
F.SERIES = {"BTC-USD": F.SERIES["BTC-USD"]}
import fifteen_regime as R


def side_edge(pm, L):
    s = max(("yes", "no"), key=lambda s: R.edge(pm if s == "yes" else 1 - pm, L["ask"][s]))
    return s, L["ask"][s], R.edge(pm if s == "yes" else 1 - pm, L["ask"][s])


def entry(w, ok, shrink=0.0, m0=2):
    for mm in range(m0, 13):
        L = w["looks"].get(mm)
        if not L: continue
        pm = L["pm"] * (1 - shrink) + L["mid"] * shrink
        s, a, e = side_edge(pm, L)
        r = ok(L, s, a, e, mm)
        if r in ("yes", "no"): s, a = r, L["ask"][r]  # rule picks its own side (fade / follow)
        if r and 0.02 <= a <= 0.98: return L, s, a
    return None


def run():
    now, wins = R.load()
    cut = wins[len(wins) // 2]["end"] if wins else ""
    xs = sorted(L["s60"] for w in wins if w["end"] < cut for L in w["looks"].values())
    lo, hi = (xs[len(xs) // 3], xs[2 * len(xs) // 3]) if xs else (0, 0)
    res = {}
    def add(name, f, **kw):
        rows = [(w, e) for w in wins for e in [entry(w, f, **kw)] if e]
        rows = [(w, R.pnl(w, s, a)) for w, (L, s, a) in rows]
        v = [x for _, x in rows]; h1 = [x for w, x in rows if w["end"] < cut]; h2 = [x for w, x in rows if w["end"] >= cut]
        st = R.stats(v); st["half1"] = R.stats(h1)["avg"]; st["half2"] = R.stats(h2)["avg"]
        st["passed"] = bool(st["n"] >= 100 and st["avg"] > 0 and (st["t"] or 0) >= 2 and st["half1"] > 0 and st["half2"] > 0)
        res[name] = st
    against = lambda L, s: (L["m15"] > 0) != (s == "yes")
    for emin in (0.05, 0.07, 0.10, 0.15):
        c = f"{emin * 100:.0f}c+ edge"
        add(f"bot model, {c}", lambda L, s, a, e, mm, emin=emin: e >= emin)
        add(f"bot model, {c}, against momentum", lambda L, s, a, e, mm, emin=emin: e >= emin and against(L, s))
        add(f"bot model, {c}, with momentum", lambda L, s, a, e, mm, emin=emin: e >= emin and not against(L, s))
        add(f"bot model, {c}, price 35-65c", lambda L, s, a, e, mm, emin=emin: e >= emin and 0.35 <= a <= 0.65)
        add(f"bot model, {c}, price under 35c", lambda L, s, a, e, mm, emin=emin: e >= emin and a < 0.35)
        add(f"bot model, {c}, price over 65c", lambda L, s, a, e, mm, emin=emin: e >= emin and a > 0.65)
        add(f"bot model, {c}, busy markets", lambda L, s, a, e, mm, emin=emin: e >= emin and L["s60"] > hi)
        add(f"bot model, {c}, skip quiet markets", lambda L, s, a, e, mm, emin=emin: e >= emin and L["s60"] > lo)
        add(f"bot model, {c}, quiet markets", lambda L, s, a, e, mm, emin=emin: e >= emin and L["s60"] <= lo)
        for m0 in (5, 8, 10):
            add(f"bot model, {c}, from minute {m0}", lambda L, s, a, e, mm, emin=emin: e >= emin, m0=m0)
        for sh in (0.5, 0.75):
            add(f"bot model pulled {sh:.0%} to Kalshi price, {c}", lambda L, s, a, e, mm, emin=emin: e >= emin, shrink=sh)
    def fade(z, band):
        def f(L, s, a, e, mm):
            if abs(L["m15"]) < z: return False
            side = "no" if L["m15"] > 0 else "yes"
            return side if band[0] <= L["ask"][side] <= band[1] else False
        return f
    def follow(z, band):
        def f(L, s, a, e, mm):
            if abs(L["m15"]) < z: return False
            side = "yes" if L["m15"] > 0 else "no"
            return side if band[0] <= L["ask"][side] <= band[1] else False
        return f
    for z in (0.75, 1.0, 1.5, 2.0):
        for band in ((0.25, 0.75), (0.40, 0.60)):
            add(f"fade {z}+ typical moves, price {band[0] * 100:.0f}-{band[1] * 100:.0f}c", fade(z, band))
            add(f"follow {z}+ typical moves, price {band[0] * 100:.0f}-{band[1] * 100:.0f}c", follow(z, band))
    out = {"generated": now.strftime("%Y-%m-%d %H:%M UTC"), "days": R.DAYS, "windows": len(wins),
           "passed": [k for k, v in res.items() if v["passed"]], "rules": dict(sorted(res.items(), key=lambda kv: -kv[1]["avg"]))}
    for k, v in out["rules"].items(): print(k, v)
    json.dump(out, open(os.path.join(F.HERE, "fifteen_btc.json"), "w"), indent=1)


if __name__ == "__main__":
    run()
