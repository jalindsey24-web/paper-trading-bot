#!/usr/bin/env bash
# Alerts bot: same-day crypto alerts and daily-close alerts -> a GitHub issue (notifies the repo owner). No trades.
source bot_common.sh
step "Alerts" python alerts.py
issue alerts_new.json "Market alert" "From the trading bot. Not financial advice."
push "Alerts $(date -u +'%Y-%m-%d %H:%M UTC')" intraday.json alerts.json alerts_state.json alerts_new.json
