"""Pipeline wave 10 (Claude, Dec 22; Mel: best strategy combining win rate and payoff): the quiet reversal buying the
reversal side at 50-75c, where the live version's bets earned most (+22c/bet, 84% won, seen after the fact).
Three filters, from the live rule's to none. Hold to settlement, taker fee + slip."""
import datetime as dt, importlib.util, os
import fifteen_rr3 as M

_s = importlib.util.spec_from_file_location("wave7", os.path.join(os.path.dirname(__file__), "wave7.py"))
_w7 = importlib.util.module_from_spec(_s); _s.loader.exec_module(_w7)


def versions(wins):
    asia = lambda w: dt.datetime.fromisoformat(w["end"]).hour < 8
    cfg = {"low volume, Asia hours, side 50-75c": (dict(sv_max=1.0, lo=0.50), asia),
           "low volume, any hour, side 50-75c": (dict(sv_max=1.0, lo=0.50), None),
           "any volume, any hour, side 50-75c": (dict(lo=0.50), None)}
    for name, (kw, f) in cfg.items():
        rows = []
        for w in wins:
            if f and not f(w): continue
            e = _w7.entry(w, **kw)
            if e: p, r = M.hold(w, *e); rows.append((w["end"], p, r))
        yield f"quiet reversal, {name}", rows
