#!/usr/bin/env python3
"""Learn from losing 15-minute bets (Mel, Dec 8 11:26: "After losing trades improve the strategy for each bot, learn from
what went wrong"). Every 3 closed 15-minute windows (45 min), for each 15-minute version, the last DAYS days of its paper bets (the same bets real money
copies) are grouped by what was going on when the bet was placed: coin, side, price, edge, minutes left, whether it went
with or against the last 15 minutes' move, and time of day (ET). A group becomes a "skip" rule only when it is clearly
behind the losses, checked so it isn't just bad luck:
  * found on the OLDER half of the days: the group lost money, 20+ bets
  * confirmed on the NEWER half: the group lost again (15+ bets) and skipping it would have helped
  * over all the days: the group's loss per bet has t <= -2
Rules are re-checked every day and dropped once they stop holding (rules last at most RULE_DAYS days). Writes
learned_rules.json (read by fifteen.py for paper and real bets) and learned_log.json (what was learned and changed).
PAPER research driving paper/real filters; not financial advice."""
import json, math, os, glob, re, datetime as dt

HERE = os.path.dirname(os.path.abspath(__file__))
DAYS, RULE_DAYS = 14, 14
RULES = os.path.join(HERE, "learned_rules.json"); LOG = os.path.join(HERE, "learned_log.json")


def _num(pat, text):
    m = re.search(pat, text or ""); return float(m.group(1)) if m else None


def features(b):
    """What was going on when the bet was placed. b needs symbol, pick, price, edge, analysis, opened_at."""
    f = {"coin": b["symbol"].split("-")[0], "side": b["pick"]}
    p = b["price"]; f["price"] = "under 30c" if p < 0.30 else "30-45c" if p < 0.45 else "45-55c" if p < 0.55 else "55-70c" if p < 0.70 else "70c+"
    e = b.get("edge") or 0; f["edge"] = "under 10c" if e < 0.10 else "10-15c" if e < 0.15 else "15-20c" if e < 0.20 else "20c+"
    left = _num(r"(\d+) min left", b.get("analysis"))
    if left is not None: f["minutes left"] = "10+" if left >= 10 else "6-9" if left >= 6 else "under 6"
    m15 = _num(r"15-min momentum ([+-]?[\d.]+)%", b.get("analysis"))
    if m15 is not None and m15 != 0:
        f["momentum"] = "with the 15-min move" if (m15 > 0) == (b["pick"] == "yes") else "against the 15-min move"
    h = (dt.datetime.fromisoformat(b["opened_at"]).astimezone(dt.timezone.utc).hour - 5) % 24
    f["time (ET)"] = ["12-6 AM", "6 AM-12 PM", "12-6 PM", "6 PM-12 AM"][h // 6]
    return f


def stats(xs):
    n = len(xs); mu = sum(xs) / n if n else 0
    sd = (sum((x - mu) ** 2 for x in xs) / (n - 1)) ** 0.5 if n > 1 else 0
    return n, mu, (mu / sd * math.sqrt(n) if sd else 0)


def review(key, bets, now):
    """Per-dollar return of each bet, split into older/newer halves; returns adopted rules and a summary of losses."""
    since = now - dt.timedelta(days=DAYS)
    bets = [b for b in bets if "pnl" in b and b.get("cost") and dt.datetime.fromisoformat(b["opened_at"]) >= since]
    if len(bets) < 60: return [], {"bets": len(bets), "note": "too few bets to learn from yet"}
    bets.sort(key=lambda b: b["opened_at"]); mid = bets[len(bets) // 2]["opened_at"]
    rows = [(features(b), b["pnl"] / b["cost"], b["opened_at"] >= mid) for b in bets]
    losses = [r for r in rows if r[1] < 0]
    summary = {"bets": len(rows), "lost": len(losses), "return_per_dollar": round(sum(r[1] for r in rows) / len(rows), 3), "worst_groups": []}
    rules, groups = [], {}
    for f, r, new in rows:
        for k, v in f.items(): groups.setdefault((k, v), []).append((r, new))
    for (k, v), g in groups.items():
        old = [r for r, nw in g if not nw]; nw_ = [r for r, nw in g if nw]
        n, mu, t = stats([r for r, _ in g])
        summary["worst_groups"].append({"what": f"{k}: {v}", "bets": n, "return_per_dollar": round(mu, 3), "t": round(t, 2)})
        if len(old) < 20 or len(nw_) < 15: continue
        if stats(old)[1] >= 0 or stats(nw_)[1] >= 0 or t > -2: continue
        rest_new = [r for f, r, nw in rows if nw and f.get(k) != v]; all_new = [r for f, r, nw in rows if nw]
        if not rest_new or stats(rest_new)[1] <= stats(all_new)[1]: continue
        rules.append({"feature": k, "value": v, "since": now.strftime("%Y-%m-%d"), "bets": n, "return_per_dollar": round(mu, 3), "t": round(t, 2)})
    summary["worst_groups"] = sorted(summary["worst_groups"], key=lambda x: x["t"])[:5]
    return rules, summary


def blocked(key, b):
    """Called by fifteen.py before a bet: the learned rule it would break, or None."""
    try: rules = json.load(open(RULES)).get("rules", {}).get(key, [])
    except Exception: return None
    f = features(b)
    for r in rules:
        if f.get(r["feature"]) == r["value"]: return f"{r['feature']}: {r['value']}"
    return None


SLOTS_ET = [(0, 0), (7, 30), (17, 0)]  # Mel, Dec 8 11:28: review losses at 12 AM, 7:30 AM and 5 PM ET


def current_slot(now):
    """Mel, Dec 8 11:49: review every 3 closed 15-minute windows (45 min), on the :00/:45/:30/:15 boundaries."""
    b = int(now.timestamp()) // 2700 * 2700
    return dt.datetime.fromtimestamp(b, dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC (every 3 windows)")


def current_slot_et(now):
    """(Old, Dec 8 11:28) The latest review time (ET) that has passed, e.g. '2026-12-08 07:30 ET'."""
    from zoneinfo import ZoneInfo
    et = now.astimezone(ZoneInfo("America/New_York"))
    for back in (0, 1):
        d = (et - dt.timedelta(days=back)).date()
        for h, m in reversed(SLOTS_ET):
            t = dt.datetime(d.year, d.month, d.day, h, m, tzinfo=ZoneInfo("America/New_York"))
            if t <= et: return t.strftime("%Y-%m-%d %H:%M ET")
    return ""


def export_dashboard(log, rules, summaries):
    """dashboard/loss_reviews.json (Mel, Dec 8 11:50: post reviews to the dashboard): one row per review run and change,
    newest first, plus the rules in force and each version's worst loss groups. Paper results only (no real amounts)."""
    rows = []
    for i, e in enumerate(reversed(log)):
        for j, c in enumerate(e.get("changes", [])):
            ver = c.split(":")[0] if c.startswith("fifteen") else "all"
            rows.append({"rid": f"{e['at']}-{j}", "at": e["at"], "version": ver, "change": c})
    cur = [{"rid": f"rule-{k}-{r['feature']}-{r['value']}", "version": k, "rule": f"skip {r['feature']} = {r['value']}", "since": r["since"],
            "bets": r["bets"], "return_per_dollar": r["return_per_dollar"], "t": r["t"]} for k, rs in rules.items() for r in rs]
    worst = [{"wid": f"{k}-{g['what']}", "version": k, "group": g["what"], "bets": g["bets"], "return_per_dollar": g["return_per_dollar"], "t": g["t"]}
             for k, sm in summaries.items() for g in (sm.get("worst_groups") or [])[:3]]
    os.makedirs(os.path.join(HERE, "dashboard"), exist_ok=True)
    json.dump({"rows": rows[:300], "rules": cur, "worst_groups": worst,
               "meta": [{"label": "How it works", "value": "Every 3 closed windows each 15-min version's last 14 days of bets are grouped by coin, side, price, edge, minutes left, momentum and time of day. A group is skipped only if it lost in both the older and newer half and t <= -2. Rules are re-checked every run."}]},
              open(os.path.join(HERE, "dashboard", "loss_reviews.json"), "w"), indent=1)


def main(force=False):
    now = dt.datetime.now(dt.timezone.utc)
    old = json.load(open(RULES)) if os.path.exists(RULES) else {"rules": {}}
    slot = current_slot(now)
    if not force and old.get("slot") == slot: print("learn_review: already ran for", slot); return
    log = json.load(open(LOG)) if os.path.exists(LOG) else []
    new_rules, summaries, changes = {}, {}, []
    for path in sorted(glob.glob(os.path.join(HERE, "wallets", "fifteen*.json"))):
        key = os.path.basename(path)[:-5]
        if key == "fifteen_live": continue
        rules, summ = review(key, json.load(open(path)).get("closed", []), now)
        prev = {(r["feature"], r["value"]): r for r in old.get("rules", {}).get(key, [])}
        keep = []
        for r in rules:
            p = prev.get((r["feature"], r["value"]))
            if p and (now - dt.datetime.fromisoformat(p["since"] + "T00:00:00+00:00")).days >= RULE_DAYS: r["since"] = p["since"]
            elif p: r["since"] = p["since"]
            else: changes.append(f"{key}: now skips bets where {r['feature']} is {r['value']} (lost {r['return_per_dollar']:+.0%} per $1 over {r['bets']} bets, held in both halves)")
            keep.append(r)
        for (k, v) in prev:
            if (k, v) not in {(r["feature"], r["value"]) for r in keep}: changes.append(f"{key}: dropped the rule skipping {k} = {v} (no longer holds)")
        new_rules[key] = keep; summaries[key] = summ
    json.dump({"date": now.strftime("%Y-%m-%d"), "slot": slot, "updated": now.strftime("%Y-%m-%d %H:%M UTC"), "rules": new_rules, "review": summaries}, open(RULES, "w"), indent=1)
    log.append({"at": now.strftime("%Y-%m-%d %H:%M UTC"), "changes": changes or ["no change: no loss pattern held up in both halves"]})
    json.dump(log[-90:], open(LOG, "w"), indent=1)
    export_dashboard(log[-90:], new_rules, summaries)
    print("learn_review:", changes or "no change")
    for k, s in summaries.items(): print(k, s.get("bets"), s.get("return_per_dollar"), [g["what"] for g in s.get("worst_groups", [])[:3]])


if __name__ == "__main__":
    import sys
    main(force="--force" in sys.argv)
