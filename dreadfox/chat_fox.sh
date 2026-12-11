#!/usr/bin/env bash
# Answer the user's chat messages: one headless Fox session per unanswered message.
# Started by dreadfox.chat send (the widget). Replies go to dreadfox/state/chat/history.jsonl.
set -uo pipefail
cd "$HOME/Zenko_Agent"
# claude lives in ~/.local/bin; the browser app's service starts at boot without it in PATH (exit 127).
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) export PATH="$HOME/.local/bin:$PATH" ;; esac
PY=.venv/bin/python
LOG="dreadfox/logs/chat-$(date +%F).log"
echo $$ > dreadfox/state/chat/busy
trap 'rm -f dreadfox/state/chat/busy' EXIT
R="mcp__claude_ai_Robinhood"
export DREADFOX_WORKSHOP_SOURCE=fox
BRAIN_ARGS=(); BRAIN_DESC="claude:default"; BRAIN_LOCAL=0
eval "$($PY -m dreadfox.brain shell chat 2>>"$LOG")"         # model / effort / provider (Control → Brain)
for _ in 1 2 3; do        # answer queued messages (up to 3 in a row)
  $PY -c 'import sys; from dreadfox import chat; sys.exit(0 if chat.awaiting_reply() else 1)' || break
  PROMPT="$($PY -c 'import json; l=json.load(open("local.json")); print(open("dreadfox/FOX_CHAT.md").read().replace("{TRADING_ACCOUNT}", l["trading_account"]))')

## Right now (live, from the game and the item library; trust these over older chat messages)
- Status: $($PY -m dreadfox.game status 2>/dev/null | head -3)
- Crowned champions (enchanted items; every other ticker runs on Fox Classic): $($PY -c 'from dreadfox import gadgets as g; d=g.load(); print("; ".join(f"{s}: {c["title"]} ({c["gid"]}, {d["assign"].get(g.key(c["gid"], s), {}).get("stage", "?")})" for s, c in g.champions().items()) or "none yet")' 2>/dev/null)
- Challengers waiting to be crowned: $($PY -c 'from dreadfox import gadgets as g; d=g.load(); print("; ".join(f"{a["symbol"]}: {g.title(a["gid"], d)} ({a["gid"]})" for a in g.challengers(d)) or "none")' 2>/dev/null)
- In your arsenal: $($PY -c 'from dreadfox import gadgets as g; d=g.load(); print("; ".join(f"{a["symbol"]}: {g.title(a["gid"], d)} ({a["gid"]})" for a in d["assign"].values() if a["stage"] in ("live","deployed")) or "none")' 2>/dev/null)

## Your enchanted items at work (automated: the item watcher places their orders)
$($PY -m dreadfox.items status 2>/dev/null || echo "- (could not read the item watcher's state)")

$($PY -m dreadfox.pairs status 2>>"$LOG")

$($PY -m dreadfox.chat prompt)
$($PY -m dreadfox.skills md --chat 2>>"$LOG")
$($PY -m dreadfox.facts md 2>>"$LOG")

- local time: $(date '+%F %H:%M %Z')"
  PROMPT="$PROMPT$($PY -m dreadfox.toolbox md chat $BRAIN_LOCAL 2>>"$LOG")"   # every command chat may run
  [ "$BRAIN_LOCAL" = 1 ] && PROMPT="$PROMPT$($PY -m dreadfox.brain local-note)"
  PROMPT="$PROMPT$($PY -m dreadfox.skin note fox 2>>"$LOG")"   # the chosen look (Swifty): who you are, its words
  echo "=== $(date '+%F %T') chat brain=$BRAIN_DESC ===" >> "$LOG"
  chat_once() {
    timeout --kill-after=30 10m claude -p "${BRAIN_ARGS[@]}" --output-format text <<<"$PROMPT" \
    --allowedTools \
      "Bash(.venv/bin/python -m dreadfox.raid plan:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.raid plan:*)" "Bash(.venv/bin/python -m dreadfox.raid council)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.raid council)" \
      "Bash(.venv/bin/python -m dreadfox.news show:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.news show:*)" \
      "Bash(.venv/bin/python -m dreadfox.raid open-raids)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.raid open-raids)" "Bash(.venv/bin/python -m dreadfox.raid record-open:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.raid record-open:*)" \
      "Bash(.venv/bin/python -m dreadfox.raid record-close:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.raid record-close:*)" \
      "Bash(.venv/bin/python -m dreadfox.memory:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.memory:*)" "Bash(.venv/bin/python -m dreadfox.dividends)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.dividends)" \
      "Bash(.venv/bin/python -m dreadfox.game status)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.game status)" "Bash(.venv/bin/python -m dreadfox.scanner board)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.scanner board)" \
      "Bash(.venv/bin/python -m dreadfox.spells)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.spells)" "Bash(.venv/bin/python -m dreadfox.spells suggestions)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.spells suggestions)" "Bash(.venv/bin/python -m dreadfox.spells suggest:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.spells suggest:*)" "Bash(.venv/bin/python -m dreadfox.skills list)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.skills list)" "Bash(.venv/bin/python -m dreadfox.skills show:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.skills show:*)" "Bash(.venv/bin/python -m dreadfox.skills create:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.skills create:*)" "Bash(.venv/bin/python -m dreadfox.skills edit:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.skills edit:*)" "Bash(.venv/bin/python -m dreadfox.skills switch:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.skills switch:*)" "Bash(.venv/bin/python -m dreadfox.spells switch:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.spells switch:*)" "Bash(.venv/bin/python -m dreadfox.spells set:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.spells set:*)" "Bash(.venv/bin/python -m dreadfox.spells script-test:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.spells script-test:*)" "Bash(.venv/bin/python -m dreadfox.spells secrets)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.spells secrets)" "Bash(.venv/bin/python -m dreadfox.facts)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.facts)" "Bash(.venv/bin/python -m dreadfox.facts:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.facts:*)" "WebSearch" "WebFetch" "Bash(.venv/bin/python -m dreadfox.spells preview:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.spells preview:*)" "Bash(.venv/bin/python -m dreadfox.spells create:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.spells create:*)" "Bash(.venv/bin/python -m dreadfox.spells edit:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.spells edit:*)" "Bash(.venv/bin/python -m dreadfox.skills propose:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.skills propose:*)" "Bash(.venv/bin/python -m dreadfox.skills revise:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.skills revise:*)" "Bash(.venv/bin/python -m dreadfox.settings get:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.settings get:*)" "Bash(.venv/bin/python -m dreadfox.settings propose:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.settings propose:*)" \
      "Bash(.venv/bin/python -m dreadfox.settings set:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.settings set:*)" "Bash(.venv/bin/python -m dreadfox.settings changes)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.settings changes)" \
      "Bash(.venv/bin/python -m dreadfox.universe add:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.universe add:*)" "Bash(.venv/bin/python -m dreadfox.universe sector:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.universe sector:*)" "Bash(.venv/bin/python -m dreadfox.universe sectors)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.universe sectors)" "Bash(.venv/bin/python -m dreadfox.items list:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.items list:*)" "Bash(.venv/bin/python -m dreadfox.pairs:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.pairs:*)" "Bash(.venv/bin/python -m dreadfox.items status)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.items status)" "Bash(.venv/bin/python -m dreadfox.items champions)" "Bash(.venv/bin/python -m dreadfox.items catalog)" "Bash(.venv/bin/python -m dreadfox.items retest)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.items retest)" "Bash(.venv/bin/python -m dreadfox.items targets)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.items targets)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.items catalog)" "Bash(.venv/bin/python -m dreadfox.balance:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.balance:*)" "Bash(.venv/bin/python -m dreadfox.items deploy:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.items deploy:*)" "Bash(.venv/bin/python -m dreadfox.items recall:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.items recall:*)" "Bash(.venv/bin/python -m dreadfox.items retire:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.items retire:*)" "Bash(.venv/bin/python -m dreadfox.items use:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.items use:*)" "Bash(.venv/bin/python -m dreadfox.items show:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.items show:*)" "Bash(.venv/bin/python -m dreadfox.items takeover:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.items takeover:*)" "Bash(.venv/bin/python -m dreadfox.items release:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.items release:*)" "Bash(.venv/bin/python -m dreadfox.items proven)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.items champions)" \
      "Bash(.venv/bin/python -m dreadfox.workshop blocks)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.workshop blocks)" "Bash(.venv/bin/python -m dreadfox.workshop families)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.workshop families)" "Bash(.venv/bin/python -m dreadfox.workshop chart:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.workshop chart:*)" "Bash(.venv/bin/python -m dreadfox.workshop identity:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.workshop identity:*)" "Bash(.venv/bin/python -m dreadfox.workshop test:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.workshop test:*)" "Bash(.venv/bin/python -m dreadfox.workshop craft:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.workshop craft:*)" "Bash(.venv/bin/python -m dreadfox.workshop crown:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.workshop crown:*)" "Bash(.venv/bin/python -m dreadfox.items crown:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.items crown:*)" \
      "Bash(.venv/bin/python -m dreadfox.workshop blueprints:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.workshop blueprints:*)" "Bash(.venv/bin/python -m dreadfox.workshop blueprint:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.workshop blueprint:*)" \
      "Bash(.venv/bin/python -m dreadfox.settings pending)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.settings pending)" "Bash(.venv/bin/python -m dreadfox.settings standing:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.settings standing:*)" \
      "Bash(.venv/bin/python -m dreadfox.settings standing-add:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.settings standing-add:*)" "Bash(.venv/bin/python -m dreadfox.settings standing-remove:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m dreadfox.settings standing-remove:*)" \
      "Bash(.venv/bin/python -m rh_individual.broker:*)" "Bash($HOME/Zenko_Agent/.venv/bin/python -m rh_individual.broker:*)" \
      "Read(./**)" \
      "${R}__get_portfolio" "${R}__get_equity_positions" "${R}__get_equity_quotes" \
      "${R}__get_equity_historicals" "${R}__get_earnings_calendar" "${R}__get_equity_orders" \
      "${R}__get_equity_fundamentals" "${R}__get_equity_price_book" \
    --disallowedTools \
      "Edit" "Write" "${R}__place_equity_order" "${R}__place_option_order" "${R}__place_crypto_order" \
      "${R}__place_advanced_order" "${R}__cancel_equity_order" "${R}__exercise_option"
  }
  REPLY=$(chat_once 2>>"$LOG")
  STATUS=$?
  if { [ $STATUS -ne 0 ] || [ -z "$REPLY" ]; } && printf '%s' "$REPLY" | $PY -m dreadfox.brain claude-failed chat - >> "$LOG" 2>&1; then
    eval "$($PY -m dreadfox.brain shell chat 2>>"$LOG")"        # Claude unavailable: once more on the local backup
    [ "$BRAIN_LOCAL" = 1 ] && PROMPT="$PROMPT$($PY -m dreadfox.brain local-note)"
    echo "=== retry on the local backup: brain=$BRAIN_DESC ===" >> "$LOG"
    REPLY=$(chat_once 2>>"$LOG")
    STATUS=$?
  fi
  echo "$REPLY" >> "$LOG"; echo "--- exit $STATUS" >> "$LOG"
  if [ $STATUS -ne 0 ] || [ -z "$REPLY" ]; then
    $PY -c 'import sys; from dreadfox import chat; chat.append("system", "The Fox could not answer (exit '"$STATUS"'); see dreadfox/logs/chat-*.log")'
    break
  fi
  printf '%s' "$REPLY" | $PY -c 'import sys; from dreadfox import chat; chat.append("fox", sys.stdin.read().strip())'
done
