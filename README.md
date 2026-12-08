# DreadFox Trader RPG

An autonomous trading avatar, the **Dread Fox**, run by Claude Code, with a 90s-RPG game layer: HP and mana bars,
XP and levels, an equipment inventory, elements per sector, and the Warden, a stern old owl who argues against
his raids. A desktop app shows it all and lets you talk to him.

> ⚠️ **Live trading software.** It places real orders on a real brokerage account, including on margin.
> Use at your own risk; nothing here is financial advice.

**→ Full manual, including what every setting does: [MANUAL.md](MANUAL.md)**
· Every setting with its current value: [docs/SETTINGS_INDEX.md](docs/SETTINGS_INDEX.md)

## Highlights
- **Two looks, chosen at first start**: the Dread Fox (fox outlaw and the Warden, an owl) or **Swifty** (a purple fox
  pilot with Overwatch). Same trading code and rules; Control → Look switches later.
- **Desktop app** (`python -m dreadfox.app`): Overview, Chat, Scanner, Battlefield (live Level 2 as bulls vs
  bears), Warden (with a chat to talk strategy ideas with the owl, who breeds and backtests them), Enchanted Items (every crowned strategy with an ON/OFF switch per ticker), Workshop,
  Inventory, Control — one resizable window; the same pages in the browser (`python -m dreadfox.web`).
- **Sector scanner** over a 63-ticker universe: dip + bounce, breakouts, trend pullbacks, support reversals,
  relative strength vs the S&P 500; the **War Council** funds sectors by strength.
- **Oath of the Iron Purse**: never sells below cost; trend-scaled ATR stops (**Hunter's Patience**) that let
  winners run; partial exits by ATR trailing stops.
- **Tide Harvest** (dividend capture), **Quick Strikes** (VWAP scalps measured for predictability),
  **Twilight Exit** for leveraged ETFs.
- **Wards**: Brink Ward margin-call guard, daily loss limit, exposure ceiling, kill switch; every order passes
  the broker guards.
- **Chat**: questions, orders, setting proposals with Apply/Reject, standing orders; phone alerts via ntfy.

## Install (new computer)
Ubuntu 24.04+ / Debian / Kali, one command. It only installs; the app's first start asks for the look and walks you through the logins (Robinhood, Claude, phone alerts):
```bash
curl -fsSL https://raw.githubusercontent.com/Dread-Fox/DreadFox-Trader-RPG/main/install.sh | bash
```

## Quick start (by hand)
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp local.example.json local.json && chmod 600 local.json      # account numbers, ntfy topics (never committed)
# ~/.config/rh_individual/credentials.env (chmod 600): RH_USERNAME, RH_PASSWORD[, RH_TOTP_SECRET]
.venv/bin/python -m rh_individual.broker login
cp deploy/systemd/* ~/.config/systemd/user/ && systemctl --user daemon-reload
systemctl --user enable --now dreadfox-watcher.service dreadfox-scheduler.timer
.venv/bin/python -m dreadfox.app
```
Details, every page of the app, and the settings reference are in the [manual](MANUAL.md).

## Not in the repo (by design)
`local.json`, credentials, the trade journal, memory database, runtime state and logs stay on the machine.

## Tests
```bash
.venv/bin/python -m pytest dreadfox/ -q
```
