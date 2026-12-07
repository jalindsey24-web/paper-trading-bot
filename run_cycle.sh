#!/usr/bin/env bash
# One full bot cycle: unlock real-account data, run every step, lock it again, commit and push.
# Called in a loop by .github/workflows/paper-trade.yml. A failing step is logged and the cycle goes on.
set -u
step() { echo "::group::$1"; shift; "$@" || echo "step failed: $*"; echo "::endgroup::"; }

# Unlock once per job: after that the plain files on this runner are newer than the last encrypted copy
# (the constant 15-minute watcher updates them between pushes), so unlocking again would roll them back.
if [ -f secure/live.enc ] && [ -n "${LIVE_DATA_KEY:-}" ] && [ ! -f /tmp/live_unlocked ]; then
  openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -pass env:LIVE_DATA_KEY -in secure/live.enc | tar xzf - && touch /tmp/live_unlocked
fi

if [ "${FIFTEEN_FAST:-}" = "1" ]; then
  # constant watch of the 15-minute markets (Mel, Dec 7: "Run it constantly so it can find an edge any time"):
  # look, bet if there is an edge, commit on this runner only; the next 3-minute pass encrypts and pushes
  python fifteen.py || echo "15-minute look failed"
  git add fifteen.json wallets/fifteen.json 2>/dev/null
  git diff --cached --quiet || git commit -q -m "15-minute look $(date -u +'%H:%M:%S UTC')"
  exit 0
fi

if [ "${FIFTEEN_ONLY:-}" = "1" ]; then
  # quick pass between full cycles (Mel, Dec 7: check the 15-minute markets every 3 minutes)
  step "15-minute markets" python fifteen.py
else
step "News" python news.py
step "Kalshi account (read-only)" python kalshi_account.py
step "Daily-chart strategies" python bot.py --live
# alerts (break of structure / structure / trend changes on daily closes) -> a GitHub issue, which notifies the repo owner
if [ -s alerts_new.json ] && [ "$(python -c 'import json;print(len(json.load(open("alerts_new.json"))))')" != "0" ]; then
  body=$(python -c 'import json;print("\n".join("- "+a for a in json.load(open("alerts_new.json")))+"\n\nFrom the trading bot (daily closes). Not financial advice.")')
  title="Market alert $(date -u +'%Y-%m-%d %H:%M UTC'): $(python -c 'import json;a=json.load(open("alerts_new.json"));print(a[0][:80]+(" (+%d more)"%(len(a)-1) if len(a)>1 else ""))')"
  if gh api -X POST "repos/$GITHUB_REPOSITORY/issues" -f title="$title" -f body="$body" >/dev/null; then echo "alert issue opened"; echo "[]" > alerts_new.json
  else echo "alert issue failed; kept for the next cycle"; fi
fi
step "Day-trade rules (paper)" python daytrade.py
step "15-minute markets" python fifteen.py
step "Kalshi DEMO mirror" python demo_trader.py
step "REAL Kalshi account (hard cap; only if enabled)" python live_trader.py

last=$(python -c "import json;print(json.load(open('backtest.json'))['generated'][:10])" 2>/dev/null || echo none)
missing=$(python -c "import json,strategies;have={s['key'] for s in json.load(open('backtest.json'))['strategies']};print(int(any(s.key not in have for s in strategies.ALL)))" 2>/dev/null || echo 1)
if [ "$last" != "$(date -u +%Y-%m-%d)" ] || [ "${FORCE_BACKTEST:-}" = "1" ] || [ "$missing" = "1" ]; then
  step "Backtest" python backtest.py
  step "15m backtest" python fifteen.py --backtest
  step "15m Kalshi backtest" python fifteen.py --kalshi-backtest
  step "Day-trade backtest" python daytrade.py --backtest
fi
step "Learn" python learn.py
step "Patterns" python patterns.py
step "Dashboard export" python export_dashboard.py
step "Passed tests export" python export_passed.py
fi

# Real-money tab of the dashboard: one bundle, encrypted with DASHBOARD_PASSWORD (else LIVE_DATA_KEY), unlocked in the
# browser by whoever knows that password. Only the encrypted text is committed.
DPW="${DASHBOARD_PASSWORD:-${LIVE_DATA_KEY:-}}"
if [ -n "$DPW" ]; then
  python - <<'PY' > /tmp/live_bundle.json
import json, os, datetime
out = {"generated": datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")}
for n in ["live", "live_positions", "live_fills", "live_bets", "account", "kalshi_positions"]:
    p = f"dashboard/{n}.json"
    if os.path.exists(p):
        d = json.load(open(p)); out[n] = d.get("rows", d) if isinstance(d, dict) else d
print(json.dumps(out, separators=(",", ":")))
PY
  enc=$(DPW="$DPW" openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -md sha256 -salt -pass env:DPW -in /tmp/live_bundle.json | base64 -w0)
  rm -f /tmp/live_bundle.json
  printf '{"rows":[{"id":"bundle","cipher":"aes-256-cbc pbkdf2-sha256","iter":200000,"generated":"%s","data":"%s"}]}\n' "$(date -u +'%Y-%m-%d %H:%M UTC')" "$enc" > dashboard/live_locked.json
fi

if [ -n "${LIVE_DATA_KEY:-}" ]; then
  mkdir -p secure
  files=$(for f in $(cat secure_files.txt); do [ -f "$f" ] && echo "$f"; done)
  tar czf - $files | openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt -pass env:LIVE_DATA_KEY -out secure/live.enc
else
  echo "LIVE_DATA_KEY is not set: real-account data is not saved this cycle"
fi

git add -A data wallets dashboard report.json backtest.json
if [ -d secure ]; then git add -A secure; fi
for f in demo_trades.json demo_state.json fifteen.json fifteen_backtest.json fifteen_params.json fifteen_kalshi_backtest.json learned.json journal.json patterns.json daytrade.json daytrade_backtest.json news.json kalshi_perp_markets.json alerts.json alerts_state.json alerts_new.json onchain.json intraday.json active.json manage.json fear_greed.json; do
  if [ -f "$f" ]; then git add "$f"; fi
done
# safety net: the repo is public, so never commit a real-account file in plain text
for f in $(cat secure_files.txt); do
  if git diff --cached --name-only | grep -qx "$f"; then echo "refusing to commit $f"; git reset -q "$f"; fi
done
git diff --cached --quiet || git commit -q -m "Paper trade run $(date -u +'%Y-%m-%d %H:%M UTC')"
for i in 1 2 3 4 5; do
  git pull --rebase -X theirs -q && git push -q && break
  git rebase --abort 2>/dev/null || true
  sleep $((i * 5))
done
