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
