"""Quiet-market measure for the ORIGINAL model (Mel, Dec 15 12:25: "Would volume be a better measure of quiet markets?").
Current live rule: real bets only when the typical 1-min move (sig) is at least 0.10%. Compared here: Coinbase spot volume
(last 60 min vs the day's median, sv), Kalshi contract volume traded so far in the window, and mixes of volume and
volatility. Entry approximates the original model: first minute 2-12 with a 5c+ edge from phi(distance / (sig*sqrt(left)))
(the live model adds small momentum/RSI tilts and the learned nudge, left out here). Held to settlement, taker fee + slip."""
import math
import fifteen as F
import fifteen_rr3 as M

phi = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))


def entry(w):
    for mm in range(2, 13):
        L = w["looks"].get(mm)
        if not L: continue
        pu = phi(L["d"] / (L["sig"] * math.sqrt(15 - mm))); A = M.asks(L)
        best = max(("yes", "no"), key=lambda s: (pu if s == "yes" else 1 - pu) - A[s] - F.fee(A[s]))
        a = A[best]; e = (pu if best == "yes" else 1 - pu) - a - F.fee(a)
        if e >= 0.05 and 0.02 <= a <= 0.98:
            kv_sum = sum(w["looks"][k]["kv"] for k in w["looks"] if k <= mm)
            return mm, L, best, a, kv_sum
    return None


def versions(wins):
    picks = [(w, entry(w)) for w in wins]; picks = [(w, e) for w, e in picks if e]
    # Kalshi volume cut points from the earliest third only (no peeking)
    early = sorted(e[4] for w, e in picks[:len(picks) // 3]) or [0]
    kv_mid, kv_top = early[len(early) // 2], early[2 * len(early) // 3]
    rules = {
        "original, no filter": lambda L, kv: True,
        "original, CURRENT busy rule (typical 1-min move >= 0.10%)": lambda L, kv: L["sig"] >= 0.001,
        "original, spot volume >= 1.0x day median": lambda L, kv: (L.get("sv") or 0) >= 1.0,
        "original, spot volume >= 1.3x day median": lambda L, kv: (L.get("sv") or 0) >= 1.3,
        "original, spot volume < 0.8x day median (quiet only)": lambda L, kv: L.get("sv") is not None and L["sv"] < 0.8,
        "original, Kalshi window volume top half": lambda L, kv: kv >= kv_mid,
        "original, Kalshi window volume top third": lambda L, kv: kv >= kv_top,
        "original, busy move AND spot volume >= 1.0x": lambda L, kv: L["sig"] >= 0.001 and (L.get("sv") or 0) >= 1.0,
        "original, busy move OR spot volume >= 1.3x": lambda L, kv: L["sig"] >= 0.001 or (L.get("sv") or 0) >= 1.3,
        "original, busy move AND Kalshi volume top half": lambda L, kv: L["sig"] >= 0.001 and kv >= kv_mid,
    }
    for name, f in rules.items():
        rows = []
        for w, (mm, L, s, a, kv) in picks:
            if f(L, kv):
                p, r = M.hold(w, s, a); rows.append((w["end"], p, r))
        yield name, rows
