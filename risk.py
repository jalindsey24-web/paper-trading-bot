#!/usr/bin/env python3
"""Risk and leverage calculator. Sizing help only: it never places orders. Not financial advice.

  python risk.py --balance 5000 --entry 1420 --stop 1320 --risk 1 --leverage 3 --mm 0.5 --side long

The stop and the risk % decide the position size. Leverage only decides how much margin that position ties up,
and how close liquidation sits. The tool flags any leverage whose liquidation price is at or inside the stop.
"""
import argparse, json, os


# Max leverage Kalshi listed for its perpetuals (kalshi.com/perpetuals/learn/leverage-trading-crypto, Dec 2026).
# These change without notice; None means not listed there.
KALSHI_MAX_LEVERAGE = {"BTC-USD": 6.3, "ETH-USD": 4.8, "SOL-USD": 3.0, "GC=F": 15.2, "SI=F": None, "HG=F": None, "CL=F": None}


FALLBACK_MAX_LEVERAGE = 3.0   # for markets where Kalshi lists no max
FULL_LEVERAGE_AT = 90         # strength above this gets the full max (the owner's rule)
MAINT_MARGIN = 0.005


def auto_leverage(strength, entry, stop, symbol=None, cap=None):
    """Leverage from a trade's strength: 1x at 50 or below, rising in a straight line to the max at 90, and the max above 90.
    The max is Kalshi's listed max for the market (or `cap` if given and lower). It is then cut, if needed, so
    liquidation sits at least 1.5x the stop distance away: past that point the stop would never get a chance to work."""
    top = KALSHI_MAX_LEVERAGE.get(symbol) or FALLBACK_MAX_LEVERAGE
    if cap: top = min(top, cap)
    want = 1.0 + min(1.0, max(0.0, strength - 50) / (FULL_LEVERAGE_AT - 50)) * (top - 1.0)
    stop_frac = abs(entry - stop) / entry if entry else 0
    safe = 1 / (1.5 * stop_frac + MAINT_MARGIN) if stop_frac > 0 else top
    lev = max(1.0, min(want, safe))
    why = f"strength {strength} suggests {want:.1f}x of a {top:.1f}x max"
    if lev < want - 1e-9:
        why += f", cut to {lev:.1f}x so liquidation stays well past the stop"
    return round(lev, 2), why, 1 / lev - MAINT_MARGIN


def kelly(win_rate, payoff):
    """Kelly fraction of equity to risk per trade, from win rate and average win / average loss."""
    return max(0.0, win_rate - (1 - win_rate) / payoff) if payoff > 0 else 0.0


def size_trade(balance, entry, stop, risk_pct=1.0, leverage=1.0, maint_margin_pct=0.5, side=None, max_leverage=None):
    side = side or ("long" if stop < entry else "short")
    risk_usd = balance * risk_pct / 100
    per_unit = abs(entry - stop)
    qty = risk_usd / per_unit
    notional = qty * entry
    margin = notional / leverage
    # isolated-margin liquidation estimate: position is closed when losses eat the margin down to maintenance
    mm = maint_margin_pct / 100
    move = (1 / leverage) - mm
    liq = entry * (1 - move) if side == "long" else entry * (1 + move)
    liq_beyond_stop = (liq < stop) if side == "long" else (liq > stop)
    # lowest leverage at which the margin fits in the balance, and highest that keeps liquidation 1.5x the stop distance away
    stop_frac = per_unit / entry
    min_lev = max(1.0, notional / balance)
    safe_lev = 1 / (1.5 * stop_frac + mm) if 1.5 * stop_frac + mm > 0 else None
    if max_leverage: safe_lev = min(safe_lev, max_leverage) if safe_lev else max_leverage
    warnings = []
    if not liq_beyond_stop: warnings.append("Liquidation would hit before your stop: lower the leverage or widen the margin.")
    if margin > balance: warnings.append("Margin needed is more than the balance: raise leverage or cut size.")
    if max_leverage and leverage > max_leverage: warnings.append(f"Above the venue's max leverage for this asset ({max_leverage}x).")
    if risk_pct > 2: warnings.append("Risking more than 2% per trade: a 10-trade losing streak would cost over 18%.")
    return {"side": side, "risk_usd": risk_usd, "qty": qty, "notional": notional, "effective_leverage": notional / balance,
            "margin": margin, "liquidation_price": liq, "liq_beyond_stop": liq_beyond_stop,
            "suggested_leverage_min": min_lev, "suggested_leverage_max": safe_lev, "warnings": warnings}


def backtest_kelly(path=os.path.join(os.path.dirname(os.path.abspath(__file__)), "backtest.json")):
    if not os.path.exists(path): return []
    out = []
    for s in json.load(open(path))["strategies"]:
        m = s["metrics"]
        if m.get("win_rate") and m.get("avg_win") and m.get("avg_loss"):
            k = kelly(m["win_rate"], m["avg_win"] / -m["avg_loss"])
            out.append({"strategy": s["name"], "win_rate": m["win_rate"], "payoff": m["avg_win"] / -m["avg_loss"],
                        "kelly_pct": k * 100, "quarter_kelly_pct": k * 25})
    return out


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--balance", type=float, required=True); a.add_argument("--entry", type=float, required=True)
    a.add_argument("--stop", type=float, required=True); a.add_argument("--risk", type=float, default=1.0)
    a.add_argument("--leverage", type=float, default=1.0); a.add_argument("--mm", type=float, default=0.5, help="maintenance margin %%")
    a.add_argument("--max-leverage", type=float); a.add_argument("--side", choices=["long", "short"])
    x = a.parse_args()
    r = size_trade(x.balance, x.entry, x.stop, x.risk, x.leverage, x.mm, x.side, x.max_leverage)
    for k, v in r.items(): print(f"{k:>24}: {v:,.4f}" if isinstance(v, float) else f"{k:>24}: {v}")
    for k in backtest_kelly(): print(f"{k['strategy']}: Kelly {k['kelly_pct']:.1f}% per trade, quarter Kelly {k['quarter_kelly_pct']:.1f}%")
