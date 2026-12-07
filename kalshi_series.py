#!/usr/bin/env python3
"""List Kalshi series that look like short-window (15-minute / hourly) markets on metals and crypto, from the public API."""
import json, os
import fifteen as F
out = []
for cat in ("Commodities", "Crypto", "Financials", "Economics"):
    try: ss = F.get(f"/series?category={cat}").get("series", [])
    except Exception as e: print(cat, e); continue
    for s in ss:
        t = (s.get("ticker", "") + " " + (s.get("title") or "")).lower()
        if any(k in t for k in ("gold", "silver", "copper", "platinum", "15m", "15 min", "hourly", "xau", "xag")):
            out.append({"ticker": s.get("ticker"), "title": s.get("title"), "frequency": s.get("frequency"), "category": cat})
for s in out:
    try: n = len(F.get(f"/markets?series_ticker={s['ticker']}&status=open&limit=50").get("markets", []))
    except Exception: n = None
    s["open_markets"] = n
    print(s)
json.dump(out, open(os.path.join(F.HERE, "kalshi_series.json"), "w"), indent=1)
