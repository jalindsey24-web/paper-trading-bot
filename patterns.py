#!/usr/bin/env python3
"""Classic chart patterns, found on daily bars, with their own measured track record. PAPER ONLY.

Patterns (each confirmed only when price closes through the trigger level):
  double_top / double_bottom    two swing highs (lows) within 0.75 ATR, at least 8 bars apart; trigger: close through the low (high) between them
  head_shoulders / inverse_hs   three swing highs (lows), the middle one at least 0.5 ATR beyond both shoulders, shoulders within 1.5 ATR;
                                trigger: close through the lower (higher) of the two troughs (peaks) between them
  bull_flag / bear_flag         a 10-day move of 3+ ATR, then 5 to 10 quiet days (range under 2 ATR); trigger: close beyond that range
  triangle_up / triangle_down   20 days of lower highs and higher lows; trigger: close above the falling highs (below the rising lows)
Swing points need 4 bars on each side, and only bars up to the confirmation day are used, so nothing peeks ahead.

Track record: a pattern "works" if, within 10 days after confirmation, price moves 1.5 ATR in the expected direction before
it moves 1 ATR against it. Hit rates are pooled across assets (too few per asset) and measured walk-forward: a pattern seen
on a given day is rated only on the cases that had already finished by then.

  python patterns.py   # full history: writes patterns.json (stats per pattern and asset) for the dashboard
"""
import json, os, bisect

HERE = os.path.dirname(os.path.abspath(__file__))
K, HORIZON, WIN_ATR, LOSE_ATR = 4, 10, 1.5, 1.0
BASE = LOSE_ATR / (LOSE_ATR + WIN_ATR)  # 40%: how often a coin-flip market hits +1.5 ATR before -1 ATR
LONG = {"double_bottom", "inverse_hs", "bull_flag", "triangle_up"}
LABEL = {"double_top": "double top", "double_bottom": "double bottom", "head_shoulders": "head and shoulders",
         "inverse_hs": "inverse head and shoulders", "bull_flag": "bull flag", "bear_flag": "bear flag",
         "triangle_up": "triangle breakout up", "triangle_down": "triangle breakout down"}


def _atrs(rows, n=14):
    out, trs = [], []
    for i in range(len(rows)):
        tr = rows[i][1] - rows[i][2] if i == 0 else max(rows[i][1] - rows[i][2], abs(rows[i][1] - rows[i - 1][3]), abs(rows[i][2] - rows[i - 1][3]))
        trs.append(tr); out.append(sum(trs[-n:]) / len(trs[-n:]))
    return out


def detect(rows):
    """All confirmed patterns: list of (index, name). Uses only rows[:index+1] for each."""
    a = _atrs(rows)
    n = len(rows)
    hi = [i for i in range(K, n - K) if rows[i][1] == max(r[1] for r in rows[i - K:i + K + 1])]
    lo = [i for i in range(K, n - K) if rows[i][2] == min(r[2] for r in rows[i - K:i + K + 1])]
    found, last = [], {}

    def add(t, name):
        if t - last.get(name, -99) > 10: found.append((t, name)); last[name] = t

    for t in range(60, n):
        c, at_ = rows[t][3], a[t]
        prev = rows[t - 1][3]
        H = [i for i in hi if i + K <= t and i >= t - 60]
        L = [i for i in lo if i + K <= t and i >= t - 60]
        # double top / bottom
        if len(H) >= 2:
            i1, i2 = H[-2], H[-1]
            if i2 - i1 >= 8 and abs(rows[i1][1] - rows[i2][1]) <= 0.75 * at_:
                trough = min(r[2] for r in rows[i1:i2 + 1])
                if c < trough <= prev and max(rows[i1][1], rows[i2][1]) - trough >= 2 * at_: add(t, "double_top")
        if len(L) >= 2:
            i1, i2 = L[-2], L[-1]
            if i2 - i1 >= 8 and abs(rows[i1][2] - rows[i2][2]) <= 0.75 * at_:
                peak = max(r[1] for r in rows[i1:i2 + 1])
                if c > peak >= prev and peak - min(rows[i1][2], rows[i2][2]) >= 2 * at_: add(t, "double_bottom")
        # head and shoulders
        if len(H) >= 3:
            s1, h, s2 = H[-3], H[-2], H[-1]
            if rows[h][1] - max(rows[s1][1], rows[s2][1]) >= 0.5 * at_ and abs(rows[s1][1] - rows[s2][1]) <= 1.5 * at_:
                neck = min(min(r[2] for r in rows[s1:h + 1]), min(r[2] for r in rows[h:s2 + 1]))
                if c < neck <= prev: add(t, "head_shoulders")
        if len(L) >= 3:
            s1, h, s2 = L[-3], L[-2], L[-1]
            if min(rows[s1][2], rows[s2][2]) - rows[h][2] >= 0.5 * at_ and abs(rows[s1][2] - rows[s2][2]) <= 1.5 * at_:
                neck = max(max(r[1] for r in rows[s1:h + 1]), max(r[1] for r in rows[h:s2 + 1]))
                if c > neck >= prev: add(t, "inverse_hs")
        # flags: pole then tight range, then breakout
        for q in range(5, 11):
            box = rows[t - q:t]
            pole_end, pole_start = t - q - 1, t - q - 11
            if pole_start < 0: continue
            move = rows[pole_end][3] - rows[pole_start][3]
            top, bot = max(r[1] for r in box), min(r[2] for r in box)
            if top - bot > 2 * at_: continue
            if move >= 3 * at_ and c > top >= prev: add(t, "bull_flag"); break
            if move <= -3 * at_ and c < bot <= prev: add(t, "bear_flag"); break
        # triangle: falling highs and rising lows over the last 20 bars
        hs = [i for i in H if i >= t - 25]; ls = [i for i in L if i >= t - 25]
        if len(hs) >= 2 and len(ls) >= 2 and rows[hs[-1]][1] < rows[hs[-2]][1] and rows[ls[-1]][2] > rows[ls[-2]][2]:
            if c > rows[hs[-1]][1] >= prev: add(t, "triangle_up")
            elif c < rows[ls[-1]][2] <= prev: add(t, "triangle_down")
    return found, a


def outcome(rows, a, t, name):
    """1 if it worked, 0 if not, None if not enough days yet. Also returns the index when it was decided."""
    up = name in LONG
    e, at_ = rows[t][3], a[t]
    for j in range(t + 1, min(t + 1 + HORIZON, len(rows))):
        h, l = rows[j][1], rows[j][2]
        fav, adv = ((h - e), (e - l)) if up else ((e - l), (h - e))
        if adv >= LOSE_ATR * at_: return 0, j
        if fav >= WIN_ATR * at_: return 1, j
    if t + HORIZON < len(rows): return 0, t + HORIZON
    return None, None


class Book:
    """Walk-forward pattern record across assets. prepare() once, then lookup(sym, date)."""
    def __init__(self, rows_by):
        self.events, self.by_sym = [], {}
        for sym, rows in rows_by.items():
            found, a = detect(rows)
            ev = []
            for t, name in found:
                o, done = outcome(rows, a, t, name)
                ev.append({"sym": sym, "date": str(rows[t][0]), "name": name, "ok": o,
                           "decided": str(rows[done][0]) if done is not None else None})
            self.by_sym[sym] = ev
            self.events += ev
        self.decided = sorted((e["decided"], e["name"], e["ok"]) for e in self.events if e["decided"])
        self.keys = [d for d, _, _ in self.decided]

    def record(self, name, before):
        i = bisect.bisect_left(self.keys, before)
        hits = [ok for _, n, ok in self.decided[:i] if n == name]
        return len(hits), (sum(hits) / len(hits) if hits else None)

    def lookup(self, sym, date, within=3):
        """The most recent pattern on sym confirmed within `within` bars' worth of days before date, with its record so far."""
        d = str(date)
        best = None
        for e in self.by_sym.get(sym, []):
            if e["date"] <= d and (best is None or e["date"] > best["date"]): best = e
        if not best: return None
        import datetime as dt
        if (dt.date.fromisoformat(d[:10]) - dt.date.fromisoformat(best["date"][:10])).days > within + 2: return None
        n, hit = self.record(best["name"], d)
        return {"name": best["name"], "label": LABEL[best["name"]], "side": "long" if best["name"] in LONG else "short",
                "date": best["date"], "n": n, "hit_rate": hit}


BOOK = None


def prepare(rows_by):
    global BOOK
    BOOK = Book(rows_by)
    return BOOK


def main():
    import core
    rows_by = {}
    for sym, *_ in core.UNIVERSE:
        try:
            r = core.load_csv(sym)
        except Exception:
            continue
        if r: rows_by[sym] = r
    b = Book(rows_by)
    stats = {}
    for e in b.events:
        if e["ok"] is None: continue
        s = stats.setdefault(e["name"], {"pattern": LABEL[e["name"]], "direction": "up" if e["name"] in LONG else "down", "n": 0, "worked": 0, "by_asset": {}})
        s["n"] += 1; s["worked"] += e["ok"]
        ba = s["by_asset"].setdefault(core.NAMES.get(e["sym"], e["sym"]), [0, 0]); ba[0] += 1; ba[1] += e["ok"]
    for s in stats.values():
        s["hit_rate"] = round(s["worked"] / s["n"], 3) if s["n"] else None
        s["vs_chance_pts"] = round((s["hit_rate"] - BASE) * 100, 1) if s["n"] else None
    recent = sorted((e for e in b.events), key=lambda e: e["date"], reverse=True)[:40]
    json.dump({"chance_rate": BASE, "rule": f"works = {WIN_ATR} ATR in the expected direction within {HORIZON} days before {LOSE_ATR} ATR against",
               "stats": stats, "recent": recent}, open(os.path.join(HERE, "patterns.json"), "w"), indent=1)
    for s in sorted(stats.values(), key=lambda s: -s["n"]): print(f"{s['pattern']:<28} n={s['n']:<4} worked {s['hit_rate']:.0%} (chance {BASE:.0%})")


if __name__ == "__main__":
    main()
