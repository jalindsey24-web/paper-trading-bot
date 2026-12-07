"""Crypto Fear & Greed index (alternative.me, free, daily since Feb 2018), cached in fear_greed.json.
Used by the Solana "Fear & Greed with the crowd" strategy (passed research.py; Mel added it Dec 7 2026)."""
import json, os, time, datetime as dt, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "fear_greed.json")
_mem = None


def history():
    """{date: value}. Refreshes the cache at most every 3 hours; after a failure waits 3 hours before trying again."""
    global _mem
    if _mem is not None: return _mem
    c = json.load(open(CACHE)) if os.path.exists(CACHE) else {"fetched": 0, "tried": 0, "data": {}}
    if time.time() - max(c.get("fetched", 0), c.get("tried", 0)) > 3 * 3600 and os.environ.get("NO_FETCH") != "1":
        c["tried"] = time.time()
        try:
            req = urllib.request.Request("https://api.alternative.me/fng/?limit=0&format=json", headers={"User-Agent": "paper-trading-bot/1.0"})
            with urllib.request.urlopen(req, timeout=20) as r: d = json.loads(r.read().decode())["data"]
            c["data"] = {dt.datetime.fromtimestamp(int(x["timestamp"]), dt.timezone.utc).date().isoformat(): int(x["value"]) for x in d}
            c["fetched"] = time.time()
        except Exception as e:
            print(f"fear & greed fetch failed: {type(e).__name__}")
        try: json.dump(c, open(CACHE, "w"))
        except OSError: pass
    _mem = {dt.date.fromisoformat(k): v for k, v in c.get("data", {}).items()}
    return _mem


def on(day, max_age=2):
    """The value known on `day` (that day's reading, or the latest within max_age days)."""
    h = history()
    if isinstance(day, dt.datetime): day = day.date()
    if isinstance(day, str): day = dt.date.fromisoformat(day[:10])
    for k in range(max_age + 1):
        v = h.get(day - dt.timedelta(days=k))
        if v is not None: return v
    return None
