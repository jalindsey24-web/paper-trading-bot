"""Read-only check (Mel, Dec 22: combo bets when BTC, ETH and SOL all lean the same way): can Kalshi's 15-min crypto
markets go into a combo (multivariate event collection), and what do real combo markets cost? GET requests only:
no quote requests, no orders. Output combo_check.json."""
import json, datetime as dt
import fifteen as F

out = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "collections": [], "errors": []}
cols, cursor = [], ""
for _ in range(30):
    try: r = F.get("/multivariate_event_collections?limit=200" + (f"&cursor={cursor}" if cursor else ""))
    except Exception as e: out["errors"].append(f"collections: {e}"); break
    cols += r.get("multivariate_contracts") or r.get("multivariate_event_collections") or r.get("collections") or []
    cursor = r.get("cursor") or ""
    if not cursor: break
out["collections_total"] = len(cols)
for c in cols:
    txt = json.dumps(c)
    if any(k in txt for k in ("KXBTC15M", "KXETH15M", "KXSOL15M", "15M")):
        out["collections"].append({k: c.get(k) for k in ("collection_ticker", "title", "series_ticker", "associated_events", "associated_event_tickers", "open_date", "close_date", "size_min", "size_max") if k in c} or c)
for c in out["collections"][:10]:
    t = c.get("collection_ticker")
    if not t: continue
    try:
        r = F.get(f"/markets?mve_collection_ticker={t}&limit=100&status=open")
        c["open_markets"] = [{k: m.get(k) for k in ("ticker", "title", "yes_ask_dollars", "yes_bid_dollars", "last_price_dollars", "volume", "volume_fp")} for m in r.get("markets", [])[:30]]
    except Exception as e: c["markets_error"] = str(e)
out["sample_collection_keys"] = sorted(cols[0].keys()) if cols else []
out["sample_collection_titles"] = [c.get("title") for c in cols[:40]]
json.dump(out, open("combo_check.json", "w"), indent=1)
print(json.dumps(out)[:3000])
