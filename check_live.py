#!/usr/bin/env python3
"""Read-only check of the real perps positions: market, side, the exchange's own leverage figures, and whether the bot or
Mel holds it. Prints no dollar amounts (the Actions log is public)."""
import json, os
import live_trader as lt

sign = lt.signer()
risk, err = lt.call("GET", "/margin/risk", sign)
if err: print("risk read failed:", err.get("status")); raise SystemExit
st = json.load(open(lt.STATE)) if os.path.exists(lt.STATE) else {}
bot = (st.get("ledger") or {}).get("bot_held", {})
print("account leverage (all positions / equity):", risk.get("account_leverage"))
for p in risk.get("positions", []):
    pos = float(p.get("position") or 0)
    if not pos: continue
    b = float(bot.get(p["market_ticker"], 0) or 0)
    who = "bot" if abs(b - pos) < 0.01 else ("manual" if abs(b) < 0.01 else "bot+manual")
    print(f"{p['market_ticker']}: {'long' if pos > 0 else 'short'} | margin type {p.get('subaccount_type')} | position leverage {p.get('position_leverage')} | holder {who}")

# last run's orders for markets where the bot's share differs from its target (codes only)
lg = json.load(open(lt.OUT)) if os.path.exists(lt.OUT) else {}
print("last live run:", lg.get("run_at"), "| close-only:", lg.get("close_only"), "| planned:", len(lg.get("plan", [])), "| sent:", len(lg.get("sent", [])))
for o in lg.get("plan", []):
    print("planned:", o.get("ticker"), o.get("side"), "closing" if o.get("closing") else "opening", "reduce_only" if o.get("reduce_only") else "")
for s in lg.get("sent", []):
    e = s.get("error") or {}
    d = e.get("detail") if isinstance(e.get("detail"), dict) else {}
    print("sent:", (s.get("order") or {}).get("ticker"), "ok" if not e else f"error {e.get('status')} {(d.get('error') or {}).get('code') if isinstance(d.get('error'), dict) else d.get('code')}")
for n in lg.get("notes", []):
    if "ETH" in n or "Ether" in n or "skipped" in n: print("note:", __import__("re").sub(r"\d+\.\d+", "#", n)[:200])
print("bot's own target exposure vs balance it sized on:", round((lg.get("target_notional_usd") or 0) / max(float(lg.get("budget_usd") or 0), 1e-9), 2), "x (cap", lt.MAX_GROSS_LEV, ")")
bal, _ = lt.call("GET", "/margin/balance", sign, "compute_available_balance=true")
eq = sum(lt.f(s.get("account_equity")) or 0 for s in (bal or {}).get("subaccount_balances", []) or []) or None
tot = sum(abs(lt.f(p.get("position_notional")) or 0) for p in risk.get("positions", []))
if eq: print("Kalshi notional / account equity:", round(tot / eq, 2), "| bot target notional / Kalshi notional:", round((lg.get("target_notional_usd") or 0) / tot, 2) if tot else None,
             "| bot sizing balance / account equity:", round(float(lg.get("budget_usd") or 0) / eq, 2))
for p in risk.get("positions", []):
    if lt.f(p.get("position")): print(" ", p["market_ticker"], "notional share of equity:", round(abs(lt.f(p.get("position_notional")) or 0) / eq, 2) if eq else None)
