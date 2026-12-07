#!/usr/bin/env bash
# Shared helpers for the separate bots (Mel, Dec 7 2026: "multiple bots for different parts of this process").
# Each bot commits only its own files, and real-account files are only ever committed encrypted:
#   secure/live.enc     swing bot (perps account, orders, ledger)    list: secure_files.txt minus secure_fifteen.txt
#   secure/fifteen.enc  15-minute bot (real 15-minute bets)          list: secure_fifteen.txt
set -u
step() { echo "::group::$1"; shift; "$@" || echo "step failed: $*"; echo "::endgroup::"; }
CIPHER=(-aes-256-cbc -pbkdf2 -iter 200000)

unlock() {  # unlock <enc file> [only these files...]
  local enc=$1; shift
  [ -f "$enc" ] && [ -n "${LIVE_DATA_KEY:-}" ] || return 0
  if [ $# -eq 0 ]; then openssl enc -d "${CIPHER[@]}" -pass env:LIVE_DATA_KEY -in "$enc" | tar xzf -
  else
    rm -rf /tmp/unlock && mkdir -p /tmp/unlock
    openssl enc -d "${CIPHER[@]}" -pass env:LIVE_DATA_KEY -in "$enc" | tar xzf - -C /tmp/unlock
    for f in "$@"; do [ -f "/tmp/unlock/$f" ] && mkdir -p "$(dirname "$f")" && cp "/tmp/unlock/$f" "$f"; done
    rm -rf /tmp/unlock
  fi
}

lock() {  # lock <enc file> <file list...>
  local enc=$1; shift
  [ -n "${LIVE_DATA_KEY:-}" ] || { echo "LIVE_DATA_KEY is not set: real-account data is not saved"; return 0; }
  local files=""; for f in "$@"; do [ -f "$f" ] && files="$files $f"; done
  [ -n "$files" ] || return 0
  mkdir -p secure
  tar czf - $files | openssl enc "${CIPHER[@]}" -salt -pass env:LIVE_DATA_KEY -out "$enc"
}

swing_secure() { grep -vxF -f secure_fifteen.txt secure_files.txt; }

pull() { git pull -q --rebase -X theirs || { git rebase --abort 2>/dev/null; git reset -q --hard origin/main; }; }

push() {  # push <message> <paths...>
  local msg=$1; shift
  for f in "$@"; do [ -e "$f" ] && git add -A "$f"; done
  for f in $(cat secure_files.txt); do  # the repo is public: never commit a real-account file in plain text
    if git diff --cached --name-only | grep -qx "$f"; then echo "refusing to commit $f"; git reset -q "$f"; fi
  done
  git diff --cached --quiet || git commit -q -m "$msg"
  for i in 1 2 3 4 5; do
    git pull --rebase -X theirs -q && git push -q && return 0
    git rebase --abort 2>/dev/null || true
    sleep $((i * 3))
  done
}

issue() {  # issue <json list file> <title prefix> <footer>: open a GitHub issue (notifies the repo owner), then empty the list
  local f=$1 prefix=$2 foot=$3
  [ -s "$f" ] && [ "$(python -c "import json;print(len(json.load(open('$f'))))")" != "0" ] || return 0
  local body title
  body=$(python -c "import json;print('\n'.join('- '+a for a in json.load(open('$f'))))")$'\n\n'"$foot"
  title="$prefix $(date -u +'%Y-%m-%d %H:%M UTC'): $(python -c "import json;a=json.load(open('$f'));print(a[0][:80]+(' (+%d more)'%(len(a)-1) if len(a)>1 else ''))")"
  if gh api -X POST "repos/$GITHUB_REPOSITORY/issues" -f title="$title" -f body="$body" >/dev/null; then echo "issue opened"; echo "[]" > "$f"
  else echo "issue failed; kept for next time"; fi
}
