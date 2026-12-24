#!/usr/bin/env bash
# Swing bot: one full cycle of the daily-chart strategies, paper and real. Called every 5 minutes by bot_loop.sh swing.
# The 15-minute markets, the alerts and the promoter run as their own bots (Mel, Dec 7 2026). A failing step is logged
# and the cycle goes on.
source bot_common.sh

# unlock once per job: the plain files on this runner are newer than the encrypted copy after that
if [ ! -f /tmp/live_unlocked ]; then unlock secure/live.enc && touch /tmp/live_unlocked; fi
# the 15-minute bot's real bets, read-only here (for the dashboard's real-money tab)
if [ -f secure/fifteen.enc ]; then unlock secure/fifteen.enc $(cat secure_fifteen.txt); fi

step "News" python news.py
step "Kalshi account (read-only)" python kalshi_account.py
step "Daily-chart strategies" env SEPARATE_ALERTS=1 python bot.py --live
step "Day-trade rules (paper)" python daytrade.py
step "Kalshi DEMO mirror" python demo_trader.py
step "REAL Kalshi account (hard cap; only if enabled and promoted)" python live_trader.py

last=$(python -c "import json;print(json.load(open('backtest.json'))['generated'][:10])" 2>/dev/null || echo none)
missing=$(python -c "import json,strategies;have={s['key'] for s in json.load(open('backtest.json'))['strategies']};print(int(any(s.key not in have for s in strategies.ALL)))" 2>/dev/null || echo 1)
if [ "$last" != "$(date -u +%Y-%m-%d)" ] || [ "${FORCE_BACKTEST:-}" = "1" ] || [ "$missing" = "1" ]; then
  step "Backtest" python backtest.py
  step "Swing loss review" python swing_review.py
  step "Day-trade explorer (new ideas)" python explore_day.py
  step "15m backtest" python fifteen.py --backtest
  step "15m Kalshi backtest" python fifteen.py --kalshi-backtest
  step "Day-trade backtest" python daytrade.py --backtest
fi
step "Day-trade explorer (paper)" python explore_day.py --live
step "4-hour breakout (paper only, not seen by the promoter)" python breakout4h.py
step "Strong vs weak coins (paper only, not seen by the promoter)" python coinrank.py
step "Learn" python learn.py
step "Patterns" python patterns.py
step "Dashboard export" python export_dashboard.py
step "Passed tests export" python export_passed.py

# Real-money tab of the dashboard: one bundle, encrypted with DASHBOARD_PASSWORD (else LIVE_DATA_KEY), unlocked in the
# browser by whoever knows that password. Only the encrypted text is committed.
DPW="${DASHBOARD_PASSWORD:-${LIVE_DATA_KEY:-}}"
if [ -n "$DPW" ]; then
  python - <<'PY' > /tmp/live_bundle.json
import json, os, datetime
out = {"generated": datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")}
for n in ["live", "live_positions", "live_fills", "live_bets", "live_strats", "account", "kalshi_positions"]:
    p = f"dashboard/{n}.json"
    if os.path.exists(p):
        d = json.load(open(p)); out[n] = d.get("rows", d) if isinstance(d, dict) else d
print(json.dumps(out, separators=(",", ":")))
PY
  enc=$(DPW="$DPW" openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -md sha256 -salt -pass env:DPW -in /tmp/live_bundle.json | base64 -w0)
  rm -f /tmp/live_bundle.json
  printf '{"rows":[{"id":"bundle","cipher":"aes-256-cbc pbkdf2-sha256","iter":200000,"generated":"%s","data":"%s"}]}\n' "$(date -u +'%Y-%m-%d %H:%M UTC')" "$enc" > dashboard/live_locked.json
fi

lock secure/live.enc $(swing_secure)
push "Paper trade run $(date -u +'%Y-%m-%d %H:%M UTC')" data dashboard report.json backtest.json secure/live.enc \
  wallets/trend_lev.json wallets/quick.json wallets/tsmom.json wallets/fast9.json wallets/daytrade.json wallets/retired \
  demo_trades.json demo_state.json fifteen_backtest.json fifteen_params.json fifteen_kalshi_backtest.json learned.json journal.json \
  patterns.json daytrade.json daytrade_backtest.json news.json kalshi_perp_markets.json onchain.json active.json manage.json fear_greed.json \
  passed_tests.json backtest_trades.json learned_swing.json learned_swing_log.json explore_registry.json explore_passed.json wallets/explore.json wallets/breakout4h.json wallets/coinrank.json
