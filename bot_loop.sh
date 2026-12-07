#!/usr/bin/env bash
# Runs one bot for about 5 h 45 min, then starts the next run of the same workflow itself so there is no gap
# (the schedule is only a backup). Usage: bot_loop.sh swing|fifteen|alerts|promoter <workflow file>
# The workflow runs a copy of this file from /tmp, so a git pull that changes it can't break the running loop.
set -u
bot=$1; wf=$2
git config user.name "paper-trade-bot"; git config user.email "paper-trade-bot@users.noreply.github.com"
end=$(( $(date +%s) + 345*60 )); n=0; last=0; last_push=$(date +%s)
pull() { git pull -q --rebase -X theirs || { git rebase --abort 2>/dev/null; git reset -q --hard origin/main; }; }
while [ "$(date +%s)" -lt "$end" ]; do
  now=$(date +%s)
  case "$bot" in
    swing)
      if [ $(( now - last )) -ge 300 ]; then
        n=$((n+1)); last=$now; echo "=== swing cycle $n at $(date -u +%H:%M) UTC ==="
        pull; pip install -q -r requirements.txt
        FORCE_BACKTEST=$([ "$n" = 1 ] && echo "${FIRST_FORCE:-}") bash run_cycle.sh || echo "cycle $n failed"
      fi; sleep 15;;
    fifteen)
      # a look about every 15 seconds; Kalshi allows 20 reads a second and a look makes about 8
      bash fifteen_cycle.sh look
      if [ $(( now - last_push )) -ge 120 ]; then last_push=$now; bash fifteen_cycle.sh push; fi  # push commits first, then pulls
      sleep 9;;
    alerts)
      if [ $(( now - last )) -ge 300 ]; then last=$now; echo "=== alerts at $(date -u +%H:%M) UTC ==="; pull; bash alerts_cycle.sh; fi; sleep 15;;
    promoter)
      if [ $(( now - last )) -ge 1800 ]; then last=$now; echo "=== promoter at $(date -u +%H:%M) UTC ==="; pull; bash promoter_cycle.sh; fi; sleep 30;;
  esac
done
[ "$bot" = "fifteen" ] && bash fifteen_cycle.sh push
gh api -X POST "repos/$GITHUB_REPOSITORY/actions/workflows/$wf/dispatches" -f ref=main -f "inputs[handoff]=1" && echo "handed over to a new run"
