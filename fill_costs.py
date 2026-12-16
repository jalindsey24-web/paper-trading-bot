#!/usr/bin/env python3
"""Real 15-minute fill costs for the strategy pipeline (Mel, Dec 15: use the real trades in the tests).
Reads wallets/fifteen_live.json (decrypted only inside GitHub Actions) and writes fill_costs.json with per-contract figures only:
order fill rate, cents paid over the quoted ask, fee per contract. No balances or dollar totals (the repo is public).
Orders before Dec 15 did not record the quoted ask or the actual fill price, so they count only toward the fill rate;
for those the limit (ask + LIVE_SLIP_CENTS) is the most that could have been paid."""
import json, os
import fifteen as F

HERE = os.path.dirname(os.path.abspath(__file__))


def num(v):
    try: return float(v)
    except Exception: return None


def main():
    p = F.LIVE_STATE  # wallets/fifteen_live.json holds the real order log
    if not os.path.exists(p): print("no real 15-min records here (key not set?)"); return
    log = json.load(open(p)).get("log", [])
    sent = [r for r in log if not r.get("error")]
    filled = [r for r in sent if (r.get("filled") or 0) > 0]
    over, fees = [], []
    for r in filled:
        fi = r.get("fill_info") or {}; q = r.get("quoted_ask"); n = r["filled"]
        cost = num(fi.get("taker_fill_cost_dollars")) or (num(fi.get("taker_fill_cost")) or 0) / 100 or None
        fee = num(fi.get("taker_fees_dollars")) or (num(fi.get("taker_fees")) or 0) / 100 or None
        if q is not None and cost: over.append(cost / n - q)
        if fee: fees.append(fee / n)
    avg = lambda xs: round(sum(xs) / len(xs), 4) if xs else None
    out = {"orders": len(sent), "filled_orders": len(filled), "fill_rate": round(len(filled) / len(sent), 3) if sent else None,
           "contracts_asked": sum(r.get("asked") or 0 for r in sent), "contracts_filled": sum(r.get("filled") or 0 for r in sent),
           "measured_orders": len(over), "avg_paid_over_ask": avg(over), "avg_fee_per_contract": avg(fees),
           "slip_cap": F.LIVE_SLIP_CENTS / 100,
           "note": "avg_paid_over_ask is measured only on orders from Dec 15 on; older orders had a limit of ask + slip_cap"}
    json.dump(out, open(os.path.join(HERE, "fill_costs.json"), "w"), indent=1)
    print(out)


if __name__ == "__main__":
    main()
