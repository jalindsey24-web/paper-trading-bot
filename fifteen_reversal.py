#!/usr/bin/env python3
"""How often 15-minute markets reverse: crypto vs metals (Mel, Dec 8 10:04: "Are reversals also common on metals 15 min
markets?"). Uses only Kalshi's own settled 15-minute markets of the last DAYS days and the bid/ask it quoted each minute,
so every series is measured the same way:
  * favourite flips: the side Kalshi favoured (mid over 50c) at minute 5 / minute 10 ends up losing
  * odds-move follow-through: if the YES mid moved 10c+ between minute 2 and minute 7, how often the window settles the way
    it moved, and what buying WITH the move vs AGAINST it at minute 7 (at the ask, taker fee in) earned per contract
Per contract in cents. PAPER research."""
import json, math, os, time, datetime as dt
from concurrent.futures import ThreadPoolExecutor
import fifteen as F

DAYS = int(os.environ.get("STUDY_DAYS", "14"))
SERIES = {"BTC": "KXBTC15M", "ETH": "KXETH15M", "SOL": "KXSOL15M", "gold": "KXGOLD15M", "silver": "KXSILVER15M",
          "copper": "KXCOPPER15M", "platinum": "KXPLATINUM15M", "palladium": "KXPALLADIUM15M"}


def stats(xs):
    n = len(xs); mu = sum(xs) / n if n else 0
    sd = (sum((x - mu) ** 2 for x in xs) / (n - 1)) ** 0.5 if n > 1 else 0
    return {"n": n, "avg": round(mu * 100, 2), "t": round(mu / sd * math.sqrt(n), 2) if sd else None}


def quotes(series, m):
    end = dt.datetime.fromisoformat(m["close_time"].replace("Z", "+00:00")); start = end - dt.timedelta(minutes=15)
    for k in range(3):
        try:
            cs = F.get(f"/series/{series}/markets/{m['ticker']}/candlesticks?start_ts={int(start.timestamp())}&end_ts={int(end.timestamp())}&period_interval=1").get("candlesticks", [])
            break
        except Exception: time.sleep(1 + k); cs = []
    by = {x.get("end_period_ts"): x for x in cs}; q = {}
    for mm in (2, 5, 7, 10):
        c = by.get(int((start + dt.timedelta(minutes=mm)).timestamp()))
        if not c: continue
        ya = F.f((c.get("yes_ask") or {}).get("close_dollars")); yb = F.f((c.get("yes_bid") or {}).get("close_dollars"))
        if ya is None or yb is None or ya <= 0 or ya - yb > 0.15: continue
        q[mm] = (ya, yb)
    return m["result"], q


def run():
    now = dt.datetime.now(dt.timezone.utc); out = {}
    for name, series in SERIES.items():
        markets, cursor = [], ""
        while True:
            try: r = F.get(f"/markets?series_ticker={series}&status=settled&limit=1000" + (f"&cursor={cursor}" if cursor else ""))
            except Exception as e: print(name, e); break
            markets += r.get("markets", []); cursor = r.get("cursor") or ""
            oldest = min((m.get("close_time") or "9") for m in r.get("markets", [])) if r.get("markets") else ""
            if not cursor or oldest < (now - dt.timedelta(days=DAYS)).isoformat(): break
        markets = [m for m in markets if m.get("result") in ("yes", "no") and (m.get("close_time") or "") >= (now - dt.timedelta(days=DAYS)).isoformat()]
        with ThreadPoolExecutor(4) as ex: rows = list(ex.map(lambda m: quotes(series, m), markets))
        o = {"windows": len(rows)}
        for mm in (5, 10):
            fav = [(res, q[mm]) for res, q in rows if mm in q and abs((q[mm][0] + q[mm][1]) / 2 - 0.5) >= 0.05]
            flips = [1 for res, (a, b) in fav if ((a + b) / 2 > 0.5) != (res == "yes")]
            o[f"favourite at minute {mm} lost"] = round(len(flips) / len(fav), 3) if fav else None
            o[f"favourite at minute {mm} avg price"] = round(sum(max((a + b) / 2, 1 - (a + b) / 2) for _, (a, b) in fav) / len(fav), 3) if fav else None
        follow, fade, cont = [], [], []
        for res, q in rows:
            if 2 not in q or 7 not in q: continue
            d = (q[7][0] + q[7][1]) / 2 - (q[2][0] + q[2][1]) / 2
            if abs(d) < 0.10: continue
            up = d > 0; cont.append(1 if (res == "yes") == up else 0)
            ws, ls = ("yes", "no") if up else ("no", "yes")
            ask = {"yes": q[7][0], "no": 1 - q[7][1]}
            for side, lst in ((ws, follow), (ls, fade)):
                a = ask[side]
                if 0.02 <= a <= 0.98: lst.append((1.0 if res == side else 0.0) - a - F.fee(a))
        o["odds moved 10c+ (min 2->7): settled that way"] = round(sum(cont) / len(cont), 3) if cont else None
        o["buy WITH the move at minute 7"] = stats(follow); o["buy AGAINST the move at minute 7"] = stats(fade)
        out[name] = o; print(name, o)
    json.dump({"generated": now.strftime("%Y-%m-%d %H:%M UTC"), "days": DAYS, "by_market": out},
              open(os.path.join(F.HERE, "fifteen_reversal.json"), "w"), indent=1)


if __name__ == "__main__":
    run()
