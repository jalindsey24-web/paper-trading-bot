#!/usr/bin/env bash
# 15-minute bot (Mel, Dec 7 2026: "Run it constantly so it can find an edge any time"). Called by bot_loop.sh fifteen:
#   fifteen_cycle.sh look   one look at BTC/ETH/SOL 15-minute markets (paper bet, and real bet if promoted)
#   fifteen_cycle.sh push   encrypt the real-bet files, commit, pull the other bots' changes and push
source bot_common.sh
if [ ! -f /tmp/fifteen_unlocked ]; then
  if [ -f secure/fifteen.enc ]; then unlock secure/fifteen.enc
  else unlock secure/live.enc $(cat secure_fifteen.txt); fi  # first run: take them over from the swing bot's file
  touch /tmp/fifteen_unlocked
fi
if [ "${1:-look}" = "look" ]; then
  python fifteen.py > /tmp/fifteen_out.log 2>&1 || echo "15-minute look failed"
  grep -E "^15m:" /tmp/fifteen_out.log | grep -v "real tries 0, filled 0, skipped 0" || true  # files are committed by "push" every 2 minutes
else
  python learn_review.py > /tmp/learn_review.log 2>&1 || echo "loss review failed"  # runs itself once every 3 closed windows
  lock secure/fifteen.enc $(cat secure_fifteen.txt)
  push "15-minute bot $(date -u +'%Y-%m-%d %H:%M UTC')" secure/fifteen.enc fifteen.json fifteen_learner.json wallets/fifteen.json wallets/fifteen_peak.json wallets/fifteen_m7.json wallets/fifteen_e10.json wallets/fifteen_mid.json wallets/fifteen_kronos.json wallets/fifteen_fade.json wallets/fifteen_e15.json wallets/fifteen_o5.json wallets/fifteen_fadeq.json wallets/fifteen_fadeqa.json wallets/fifteen_fadeqv.json wallets/fifteen_combo.json wallets/fifteen_book.json learned_rules.json learned_log.json dashboard/loss_reviews.json data/fifteen_l2
fi
