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


INTRA = os.path.join(HERE, "intraday.json")
INTRA_SYMS = ["BTC-USD", "ETH-USD", "SOL-USD"]


def intraday():
    """Same-day alerts for crypto (Mel, Dec 7 2026: a 10% Bitcoin day went unnoticed because alerts waited for the daily
    close). Every run: Coinbase hourly candles -> Supertrend (10, 3) on 1h and 4h, break of structure on 4h, and the
    24-hour move. Alerts on a 4h Supertrend flip, a new 4h break of structure, and a 24-hour move of 7% or more.
    Writes intraday.json (also shown in the chart read). Information only: no trades come from these alerts."""
    import active, mtf
    old = json.load(open(INTRA)) if os.path.exists(INTRA) else {}
    out, new = {"updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}, []
    for sym in INTRA_SYMS:
        try: h1 = active.coinbase_1h(sym, days=25)
        except Exception as e: print(f"intraday {sym}: {e}"); continue
        if len(h1) < 200: continue
        h4 = mtf.resample(h1 + [h1[-1]], 240)
        st1, st4 = active.st_series(h1)[-1], active.st_series(h4)[-1]
        rows4 = [(b[0], b[2], b[3], b[4]) for b in h4]
        a4 = core.atr(rows4)
        ms, _ = market_structure.read(rows4, a4, core.fmt)
        price = h1[-1][4]; mv24 = price / h1[-25][4] - 1
        # liquidity zones for day trades (Mel, Dec 7): prior day high/low, 4h and 1h pools (equal highs/lows or swing points), 4h gaps
        rows1 = [(b[0], b[2], b[3], b[4]) for b in h1[-250:]]
        ms1, _ = market_structure.read(rows1, core.atr(rows1), core.fmt)
        d1 = mtf.resample(h1 + [h1[-1]], 1440)
        pdh, pdl = (d1[-1][2], d1[-1][3]) if d1 else (None, None)
        zones = {"prior_day_high": pdh, "prior_day_low": pdl,
                 "liq_above_4h": ms.get("liquidity_above"), "liq_below_4h": ms.get("liquidity_below"),
                 "liq_above_1h": ms1.get("liquidity_above"), "liq_below_1h": ms1.get("liquidity_below"),
                 "fvg_above_4h": ms.get("fvg_above"), "fvg_below_4h": ms.get("fvg_below")}
        F = lambda v: core.fmt(v, price)
        parts = []
        if pdh: parts.append(f"prior day high {F(pdh)} / low {F(pdl)}")
        if zones["liq_above_1h"] or zones["liq_above_4h"]:
            parts.append("buy-side liquidity above at " + " and ".join(F(v) for v in sorted({x for x in (zones["liq_above_1h"], zones["liq_above_4h"]) if x})) )
        if zones["liq_below_1h"] or zones["liq_below_4h"]:
            parts.append("sell-side liquidity below at " + " and ".join(F(v) for v in sorted({x for x in (zones["liq_below_1h"], zones["liq_below_4h"]) if x}, reverse=True)))
        if zones["fvg_above_4h"]: parts.append(f"4h gap above {F(zones['fvg_above_4h'][0])}-{F(zones['fvg_above_4h'][1])}")
        if zones["fvg_below_4h"]: parts.append(f"4h gap below {F(zones['fvg_below_4h'][0])}-{F(zones['fvg_below_4h'][1])}")
        liq_txt = ("Liquidity zones: " + "; ".join(parts) + ".") if parts else ""
        cur = {"price": price, "st_1h": "up" if st1 > 0 else "down", "st_4h": "up" if st4 > 0 else "down",
               "bos_4h": ms.get("last_bos", "none"), "bos_4h_txt": ms.get("last_bos_txt"), "move_24h": round(mv24, 4),
               "zones": zones, "liq_txt": liq_txt,
               "as_of": str(h1[-1][0])[:16] + " UTC", "big_move_day": (old.get(sym) or {}).get("big_move_day")}
        name, prev = core.NAMES.get(sym, sym), old.get(sym)
        if prev:
            if prev.get("st_4h") != cur["st_4h"]:
                new.append(f"{name}: 4-hour Supertrend flipped {cur['st_4h'].upper()} at {core.fmt(price)} ({cur['as_of']}). Information only.")
            if prev.get("bos_4h") != cur["bos_4h"] and cur["bos_4h"] != "none":
                new.append(f"{name}: 4-hour break of structure {'UP (bullish)' if cur['bos_4h'] == 'up' else 'DOWN (bearish)'} at {core.fmt(price)} ({cur['as_of']}).")
        day = cur["as_of"][:10]
        if abs(mv24) >= 0.07 and cur["big_move_day"] != day:
            new.append(f"{name}: {mv24:+.1%} in the last 24 hours, now {core.fmt(price)}. 1h Supertrend {cur['st_1h']}, 4h {cur['st_4h']}.")
            cur["big_move_day"] = day
        out[sym] = cur
    json.dump(out, open(INTRA, "w"), indent=1)
    if new:
        stamp = out["updated"]
        log = json.load(open(LOG)) if os.path.exists(LOG) else []
        json.dump(([{"at": stamp, "alert": a} for a in new] + log)[:200], open(LOG, "w"), indent=1)
        pending = json.load(open(NEW)) if os.path.exists(NEW) else []
        json.dump(pending + new, open(NEW, "w"), indent=1)
    return new


if __name__ == "__main__":
    # the alerts bot (Mel, Dec 7: separate bots for each part): same-day crypto alerts every run, and the daily-close
    # alerts from the price files the swing bot saves in data/. Information only: no trades come from here.
    for a in intraday(): print("ALERT:", a)
    today = dt.date.today()
    rows_by = {}
    for sym, _n, _k, _s in core.UNIVERSE:
        try: rows_by[sym] = core.load_csv(sym)
        except Exception as e: print(f"{sym}: {type(e).__name__}")
    for a in check({k: v for k, v in rows_by.items() if v}, today): print("ALERT:", a)
