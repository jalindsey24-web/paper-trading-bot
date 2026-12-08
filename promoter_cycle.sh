#!/usr/bin/env bash
# Promoter bot: moves strategies between paper and real money on their running paper record (promoter.py).
source bot_common.sh
step "Promoter" python promoter.py
step "Learn from losses" python learn_review.py
issue promoter_changes.json "Real-money change" "Decided on the running paper wallets (promoter.py). The backtest gate, \$100 cap and risk limits still apply. Not financial advice."
push "Promoter $(date -u +'%Y-%m-%d %H:%M UTC')" promoter.json promoter_changes.json learned_rules.json learned_log.json
