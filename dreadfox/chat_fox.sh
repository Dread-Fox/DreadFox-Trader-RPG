#!/usr/bin/env bash
# Answer the user's chat messages: one headless Fox session per unanswered message.
# Started by dreadfox.chat send (the widget). Replies go to dreadfox/state/chat/history.jsonl.
set -uo pipefail
cd "$HOME/Zenko_Agent"
PY=.venv/bin/python
LOG="dreadfox/logs/chat-$(date +%F).log"
echo $$ > dreadfox/state/chat/busy
trap 'rm -f dreadfox/state/chat/busy' EXIT
R="mcp__claude_ai_Robinhood"
for _ in 1 2 3; do        # answer queued messages (up to 3 in a row)
  $PY -c 'import sys; from dreadfox import chat; sys.exit(0 if chat.awaiting_reply() else 1)' || break
  PROMPT="$($PY -c 'import json; l=json.load(open("local.json")); print(open("dreadfox/FOX_CHAT.md").read().replace("{TRADING_ACCOUNT}", l["trading_account"]))')

$($PY -m dreadfox.chat prompt)

- local time: $(date '+%F %H:%M %Z')"
  echo "=== $(date '+%F %T') chat ===" >> "$LOG"
  REPLY=$(timeout --kill-after=30 10m claude -p "$PROMPT" --output-format text \
    --allowedTools \
      "Bash(.venv/bin/python -m dreadfox.raid plan:*)" "Bash(.venv/bin/python -m dreadfox.raid council)" \
      "Bash(.venv/bin/python -m dreadfox.raid open-raids)" "Bash(.venv/bin/python -m dreadfox.raid record-open:*)" \
      "Bash(.venv/bin/python -m dreadfox.raid record-close:*)" \
      "Bash(.venv/bin/python -m dreadfox.memory:*)" "Bash(.venv/bin/python -m dreadfox.dividends)" \
      "Bash(.venv/bin/python -m dreadfox.game status)" "Bash(.venv/bin/python -m dreadfox.scanner board)" \
      "Bash(.venv/bin/python -m dreadfox.settings get:*)" "Bash(.venv/bin/python -m dreadfox.settings propose:*)" \
      "Bash(.venv/bin/python -m dreadfox.settings pending)" "Bash(.venv/bin/python -m dreadfox.settings standing:*)" \
      "Bash(.venv/bin/python -m dreadfox.settings standing-add:*)" "Bash(.venv/bin/python -m dreadfox.settings standing-remove:*)" \
      "Bash(.venv/bin/python -m rh_individual.broker:*)" \
      "Read" \
      "${R}__get_portfolio" "${R}__get_equity_positions" "${R}__get_equity_quotes" \
      "${R}__get_equity_historicals" "${R}__get_earnings_calendar" "${R}__get_equity_orders" \
      "${R}__get_equity_fundamentals" "${R}__get_equity_price_book" \
    --disallowedTools \
      "Edit" "Write" "${R}__place_equity_order" "${R}__place_option_order" "${R}__place_crypto_order" \
      "${R}__place_advanced_order" "${R}__cancel_equity_order" "${R}__exercise_option" \
    2>>"$LOG")
  STATUS=$?
  echo "$REPLY" >> "$LOG"; echo "--- exit $STATUS" >> "$LOG"
  if [ $STATUS -ne 0 ] || [ -z "$REPLY" ]; then
    $PY -c 'import sys; from dreadfox import chat; chat.append("system", "The Fox could not answer (exit '"$STATUS"'); see dreadfox/logs/chat-*.log")'
    break
  fi
  printf '%s' "$REPLY" | $PY -c 'import sys; from dreadfox import chat; chat.append("fox", sys.stdin.read().strip())'
done
