#!/usr/bin/env python3
"""15-minute tests of Vibe-Trading's order-flow and open-interest ideas (Mel, Dec 24 2026: "just pull ideas"). Same real Kalshi
prices, fees, slippage and pass rule as fifteen_pipeline.py; the t bar counts these versions on top of every version ever registered.
  flow   share of Binance perpetual volume from buyers crossing the spread, last 5 minutes, as a z-score of the previous day
  vpin   how one-sided that flow was minute by minute over the last hour, against the previous day
  oi     open interest change over 15 minutes (5-minute snapshots, read at least 2 minutes old)
Contract 25-75c, first qualifying minute 2-12, hold to settlement. "Live rule" = the quiet Asia-hours reversal trading real money.
Needs data/rr3_windows.json.gz (branch data15) and data/vibe (vibe_data.py). Writes vibe_fifteen.json. RESEARCH ONLY."""
import datetime as dt, json, math, os
import numpy as np, pandas as pd
import fifteen_pipeline as Q, fifteen_rr3 as M

HERE = os.path.dirname(os.path.abspath(__file__)); D = os.path.join(HERE, "data", "vibe")


def signals(k):
    z = np.load(f"{D}/m1_{k}.npz"); t = z["t"].astype(int); n = t[-1] - t[0] + 1; v, b = np.zeros(n), np.zeros(n); i = t - t[0]
    v[i] = z["v"]; b[i] = z["v"].astype(float) * np.nan_to_num(z["b"], nan=.5); v, b = pd.Series(v), pd.Series(b)
    f = (b.rolling(5).sum() / v.rolling(5).sum()) - .5; flow = (f - f.rolling(1440).mean()) / f.rolling(1440).std()
    one = (2 * b - v).abs().rolling(60).sum() / v.rolling(60).sum(); vpin = (one - one.rolling(1440).mean()) / one.rolling(1440).std()
    q = np.load(f"{D}/oi_{k}.npz"); return dict(t0=t[0], flow=flow.to_numpy(), vpin=vpin.to_numpy(), ot=q["t"].astype(int), oi=q["oi"].astype(float))


def versions(wins):
    S = {k + "-USD": signals(k) for k in ("BTC", "ETH", "SOL")}
    for w in wins:
        s = S[w["sym"]]; start = int(dt.datetime.fromisoformat(w["end"]).timestamp() // 60) - 15
        for mm, L in w["looks"].items():
            j = start + mm - 1 - s["t0"]                          # last finished 1-minute bar
            if not 0 <= j < len(s["flow"]): continue
            L["flow"], L["vpin"] = s["flow"][j], s["vpin"][j]; a = np.searchsorted(s["ot"], start + mm - 2, side="right") - 1
            if a >= 3 and start + mm - 2 - s["ot"][a] <= 6 and s["ot"][a] - s["ot"][a - 3] == 15: L["doi"] = s["oi"][a] / s["oi"][a - 3] - 1

    def run(pick):
        rows = []
        for w in wins:
            asia = dt.datetime.fromisoformat(w["end"]).hour < 8
            for mm in range(2, 13):
                L = w["looks"].get(mm)
                if not L or not L.get("sig") or L.get("m15") is None or L.get("vr") is None or L.get("sv") is None or not np.isfinite(L.get("flow", np.nan)) or not np.isfinite(L.get("vpin", np.nan)): continue
                z = L["m15"] / (L["sig"] * math.sqrt(15)); d = pick(L, z, asia)   # +1 buys yes, -1 buys no
                if not d: continue
                s = "yes" if d > 0 else "no"; a = M.asks(L)[s]
                if .25 <= a <= .75: p, r = M.hold(w, s, a); rows.append((w["end"], p, r)); break
        return rows
    sg = lambda x: 1 if x > 0 else -1
    quiet = lambda L, z: abs(z) >= 1.5 and L["vr"] <= .9
    live = lambda L, z, a: quiet(L, z) and a and L["sv"] < 1
    yield "strong 5-min buying or selling, follow", run(lambda L, z, a: sg(L["flow"]) if abs(L["flow"]) >= 2 else 0)
    yield "strong 5-min buying or selling, fade", run(lambda L, z, a: -sg(L["flow"]) if abs(L["flow"]) >= 2 else 0)
    yield "price moved 1+ but flow goes the other way, fade the move", run(lambda L, z, a: -sg(z) if abs(z) >= 1 and L["flow"] * sg(z) <= -1 else 0)
    yield "quiet reversal, flow has turned against the move", run(lambda L, z, a: -sg(z) if quiet(L, z) and L["flow"] * sg(z) < 0 else 0)
    yield "quiet reversal, flow still pushing the move", run(lambda L, z, a: -sg(z) if quiet(L, z) and L["flow"] * sg(z) >= 1 else 0)
    yield "live rule, flow has turned against the move", run(lambda L, z, a: -sg(z) if live(L, z, a) and L["flow"] * sg(z) < 0 else 0)
    yield "live rule, flow still pushing the move", run(lambda L, z, a: -sg(z) if live(L, z, a) and L["flow"] * sg(z) >= 1 else 0)
    yield "one-sided hour (informed trading), follow the 15-min move", run(lambda L, z, a: sg(z) if abs(z) >= 1.5 and L["vpin"] >= 1.5 else 0)
    yield "balanced hour, fade the 15-min move", run(lambda L, z, a: -sg(z) if abs(z) >= 1.5 and L["vpin"] <= -.5 else 0)
    yield "liquidation move: open interest down 0.3%+, fade", run(lambda L, z, a: -sg(z) if abs(z) >= 1.5 and L.get("doi", 0) <= -.003 else 0)
    yield "new-money move: open interest up 0.3%+, follow", run(lambda L, z, a: sg(z) if abs(z) >= 1.5 and L.get("doi", 0) >= .003 else 0)
    yield "quiet reversal, open interest falling", run(lambda L, z, a: -sg(z) if quiet(L, z) and L.get("doi", 0) <= -.0005 else 0)
    yield "live rule, open interest falling", run(lambda L, z, a: -sg(z) if live(L, z, a) and L.get("doi", 0) < 0 else 0)
    yield "live rule as it is (reference, same windows)", run(lambda L, z, a: -sg(z) if live(L, z, a) else 0)


def main():
    wins = M.cached(); Q.real_costs(); ends = sorted(w["end"] for w in wins); cut = ends[2 * len(ends) // 3]; R = dict(versions(wins))
    N = len(json.load(open(Q.REG))["versions"]) + len(R) - 1; bar = round(max(2.5, Q.zq(1 - .05 / N)), 2); out = []
    for k, rows in R.items():
        a, b = Q.st([p for e, p, _ in rows if e < cut]), Q.st([p for e, p, _ in rows if e >= cut])
        ok = a["n"] >= 150 and (a["t"] or 0) >= bar and b["n"] >= 50 and (b["t"] or 0) >= 1.65
        out.append(dict(name=k, first=a, last=b, passed=bool(ok and "reference" not in k))); print(f"{k:62s} first {a}  last {b}  {'PASS' if out[-1]['passed'] else ''}")
    json.dump(dict(generated=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), windows=len(wins), period=[ends[0], ends[-1]], holdout_from=cut, t_bar=bar, versions_ever=N, tests=out), open(os.path.join(HERE, "vibe_fifteen.json"), "w"), indent=1)
    print("bar", bar)


if __name__ == "__main__": main()
