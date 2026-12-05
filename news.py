#!/usr/bin/env python3
"""Market-moving events and headlines, from free official sources. PAPER-SAFE: it only informs ratings.

Events (dates from federalreserve.gov and bls.gov, Dec 2026; the Fed says dates are tentative until confirmed):
  FOMC rate decision 2:00 PM ET, CPI 8:30 AM ET, jobs report (Employment Situation) 8:30 AM ET, EIA oil inventories
  Wednesdays 10:30 AM ET (oil only). Jobs-report dates after Dec 2026 are the usual first Friday and are approximate.
How ratings use them:
  * Swing trades: strength -10 when a high-impact event (FOMC, CPI, jobs) is within the next 24 hours.
  * 15-minute bets: none from 15 minutes before to 45 minutes after a high-impact release.
Headlines: Google News RSS per asset, shown on the dashboard for context only (not scored).
"""
import json, os, datetime as dt, urllib.request, urllib.parse, xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "news.json")
ETZ = ZoneInfo("America/New_York")
FOMC = ["2026-12-09", "2027-01-27", "2027-03-17", "2027-04-28", "2027-06-09", "2027-07-28", "2027-09-15", "2027-10-27", "2027-11-17"]
CPI = ["2026-12-10", "2027-01-13", "2027-02-11", "2027-03-10", "2027-04-13", "2027-05-12", "2027-06-10", "2027-07-14", "2027-08-11",
       "2027-09-14", "2027-10-14", "2027-11-10", "2027-12-10"]
JOBS = ["2026-12-04"]
TOPICS = {"BTC-USD": "bitcoin price", "ETH-USD": "ethereum price", "SOL-USD": "solana crypto", "GC=F": "gold price",
          "SI=F": "silver price", "HG=F": "copper price", "CL=F": "oil price OPEC", "macro": "Federal Reserve inflation"}


def first_fridays(start, months=13):
    out, d = [], dt.date(start.year, start.month, 1)
    for _ in range(months):
        f = d + dt.timedelta(days=(4 - d.weekday()) % 7)
        out.append(f.isoformat())
        d = (d.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    return out


def events(now=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    ev = []
    def add(day, hh, mm, name, impact, assets, approx=False):
        t = dt.datetime.fromisoformat(day).replace(hour=hh, minute=mm, tzinfo=ETZ).astimezone(dt.timezone.utc)
        ev.append({"time": t.isoformat(), "name": name, "impact": impact, "assets": assets, "approximate": approx})
    for d in FOMC: add(d, 14, 0, "Fed rate decision (FOMC)", "high", "all")
    for d in CPI: add(d, 8, 30, "CPI inflation report", "high", "all")
    for d in JOBS: add(d, 8, 30, "Jobs report", "high", "all")
    for d in first_fridays(dt.date(2027, 1, 1)): add(d, 8, 30, "Jobs report (date approximate)", "high", "all", True)
    day = now.date()
    for i in range(15):
        x = day + dt.timedelta(days=i)
        if x.weekday() == 2: add(x.isoformat(), 10, 30, "EIA oil inventories", "medium", "CL=F")
    return sorted(ev, key=lambda e: e["time"])


def upcoming(now=None, hours=24 * 14):
    now = now or dt.datetime.now(dt.timezone.utc)
    return [e for e in events(now) if now - dt.timedelta(hours=2) <= dt.datetime.fromisoformat(e["time"]) <= now + dt.timedelta(hours=hours)]


def high_impact_within(now, before_h, after_h=0):
    """The high-impact events from after_h hours ago to before_h hours ahead."""
    return [e for e in events(now) if e["impact"] == "high" and
            now - dt.timedelta(hours=after_h) <= dt.datetime.fromisoformat(e["time"]) <= now + dt.timedelta(hours=before_h)]


def headlines(q, n=5):
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode({"q": q + " when:2d", "hl": "en-US", "gl": "US", "ceid": "US:en"})
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=15) as r:
        root = ET.fromstring(r.read())
    out = []
    for it in root.iter("item"):
        src = it.find("source")
        out.append({"title": (it.findtext("title") or "").strip(), "link": it.findtext("link"), "published": it.findtext("pubDate"),
                    "source": src.text if src is not None else None})
        if len(out) >= n: break
    return out


def main():
    now = dt.datetime.now(dt.timezone.utc)
    res = {"generated": now.strftime("%Y-%m-%d %H:%M UTC"), "events": upcoming(now), "headlines": {}, "errors": []}
    for sym, q in TOPICS.items():
        try:
            res["headlines"][sym] = headlines(q)
        except Exception as e:
            res["errors"].append(f"{sym}: {type(e).__name__}")
    json.dump(res, open(OUT, "w"), indent=1)
    print(f"news: {len(res['events'])} upcoming events, {sum(len(v) for v in res['headlines'].values())} headlines, {len(res['errors'])} errors")


if __name__ == "__main__":
    main()
