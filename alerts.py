"""Alerts for a change in market structure or trend (the owner, Dec 6 2026: "If there's a break of structure or a change in
trend notice that please"). Uses completed daily bars only, so a move that reverses before the daily close doesn't alert.

Watches, per asset: the trend rule's direction (long / short / none, from the strategy's own five votes), the market structure
(HH/HL bullish, LH/LL bearish, mixed) and the latest break of structure (up / down). Any change versus the last run is appended
to alerts.json and written to alerts_new.json, which the workflow turns into a GitHub issue (GitHub notifies the repo owner).
"""
import json, os, datetime as dt
import core, market_structure

HERE = os.path.dirname(os.path.abspath(__file__))
STATE, LOG, NEW = (os.path.join(HERE, f) for f in ("alerts_state.json", "alerts.json", "alerts_new.json"))


def check(rows_by, today):
    from strategies import Trend
    old = json.load(open(STATE)) if os.path.exists(STATE) else {}
    log = json.load(open(LOG)) if os.path.exists(LOG) else []
    state, new = {}, []
    for sym, rows in rows_by.items():
        if sym in core.DROPPED: continue
        done = rows[:-1] if rows and str(rows[-1][0]) >= str(today) else rows  # completed daily bars only
        if len(done) < 210: continue
        c = core.context(sym, done, today)
        g = Trend()._signal(c) or {}
        ms, _ = market_structure.read(done, c["atr"], core.fmt)
        cur = {"trend": g.get("side") or "none", "structure": ms.get("structure", "unknown"), "bos": ms.get("last_bos", "none"),
               "close": round(c["price"], 4), "as_of": str(c["as_of"])}
        if sym.endswith("-USD"):  # bottom/top zones (information only)
            import onchain
            z, _ = onchain.reading(sym, c["price"], c["sma200"])
            if "mayer" in z: cur["mayer_zone"] = "bottom" if z["mayer"] < 0.65 else "top" if z["mayer"] > 2.4 else "normal"
            if "mvrv" in z: cur["mvrv_zone"] = "bottom" if z["mvrv"] < 1 else "top" if z["mvrv"] > 3.5 else "normal"
        state[sym] = cur
        prev = old.get(sym)
        if not prev: continue
        name = core.NAMES.get(sym, sym)
        if prev.get("bos") != cur["bos"] and cur["bos"] != "none":
            new.append(f"{name}: break of structure {'UP (bullish)' if cur['bos'] == 'up' else 'DOWN (bearish)'} on the {cur['as_of']} daily close at {core.fmt(c['price'])}.")
        if prev.get("structure") != cur["structure"]:
            new.append(f"{name}: market structure changed from {prev.get('structure')} to {cur['structure']} ({cur['as_of']} close).")
        for k, label in (("mayer_zone", "Mayer multiple (price / 200-day)"), ("mvrv_zone", "MVRV")):
            if k in cur and k in prev and prev[k] != cur[k]:
                new.append(f"{name}: {label} moved from the {prev[k]} zone to the {cur[k]} zone ({cur['as_of']} close). Information only.")
        if prev.get("trend") != cur["trend"]:
            new.append(f"{name}: trend signal changed from {prev.get('trend')} to {cur['trend']} ({cur['as_of']} close, {core.fmt(c['price'])}).")
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    log = ([{"at": stamp, "alert": a} for a in new] + log)[:200]
    json.dump(state, open(STATE, "w"), indent=1)
    json.dump(log, open(LOG, "w"), indent=1)
    pending = json.load(open(NEW)) if os.path.exists(NEW) else []  # alerts not yet sent (e.g. GitHub was unreachable)
    json.dump(pending + new, open(NEW, "w"), indent=1)
    return new
