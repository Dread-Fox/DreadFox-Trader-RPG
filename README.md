# DreadFox Trader RPG

An autonomous trading avatar, the **Dread Fox**, run by Claude Code, with a 90s-RPG game layer:
HP and mana bars, levels, XP, an equipment inventory, and a desktop widget.

> ⚠️ Live trading software. It can place real orders on a brokerage account. Use at your own risk.

## Layout
| Path | What |
|---|---|
| `dreadfox/game.py` | Journal → character sheet: HP (account value vs. peak), mana (buying power vs. peak), XP, levels, health, limits |
| `dreadfox/signals.py` | Strategy math: dip + bounce entry, −3% stop from average cost, +6% goal → trailing stop, time stop |
| `dreadfox/raid.py` | Ingest connector data → deterministic plan → record actions |
| `dreadfox/memory.py` | Time-aware, self-revising memory (episodes, news, patterns, lessons, doctrine) with forgetting and a per-run budget |
| `dreadfox/watcher.py` | Cheap polling that wakes the Fox on price, P&L, stop, goal, fill and news triggers |
| `dreadfox/schedule_today.py` | Plans each day's sessions from the real market calendar (holidays, half days) |
| `dreadfox/run_fox.sh` + `FOX_RUN.md` | One headless Claude Code run with a narrow tool allowlist |
| `dreadfox/widget.py`, `control_panel.py` | Desktop widget, control panel (all settings), inventory screen |
| `dreadfox/assets/` | Character sheet, sprites, animations (`make_sprites.py` rebuilds them) |
| `rh_individual/broker.py` | Guarded order placement via robin_stocks (kill switch, allowlist, size caps, sell scope) |
| `deploy/systemd/` | User units: watcher, morning scheduler, per-session runner |

Market data for decisions comes from the Robinhood MCP connector (in Claude Code); robin_stocks is used for
orders and for cheap polling.

## Setup
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp local.example.json local.json && chmod 600 local.json   # account numbers, ntfy topics (never committed)
# Robinhood login for robin_stocks: ~/.config/rh_individual/credentials.env (chmod 600), then:
.venv/bin/python -m rh_individual.broker login
cp deploy/systemd/* ~/.config/systemd/user/ && systemctl --user daemon-reload
systemctl --user enable --now dreadfox-watcher.service dreadfox-scheduler.timer
.venv/bin/python -m dreadfox.widget
```

## Not in the repo (by design)
`local.json`, credentials, the trade journal, memory database, runtime state, logs and screenshots stay on the machine.

## Tests
```bash
.venv/bin/python -m pytest dreadfox/ -q
```
