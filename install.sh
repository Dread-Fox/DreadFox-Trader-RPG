#!/usr/bin/env bash
# DreadFox Trader: install (or update) on Ubuntu / Debian / Kali. It only installs: no logins, no questions.
#
#   curl -fsSL https://raw.githubusercontent.com/Dread-Fox/DreadFox-Trader-RPG/main/install.sh | bash
#
# Puts the app in ~/Zenko_Agent (where its background services expect it) with its Python environment, installs
# Claude Code (the Fox's brain), sets up the background services (never the owner's Cloudflare tunnel), adds a
# desktop shortcut and an app-menu entry, and opens the app. Everything you log in to (Robinhood, Claude, phone
# alerts) is done in the app the first time it opens: it shows a "Get connected" checklist. Trading on a new install
# starts paused until you press Resume in Control. Run this again any time to update.
set -euo pipefail

REPO_URL="https://github.com/Dread-Fox/DreadFox-Trader-RPG.git"
APP="$HOME/Zenko_Agent"
UNITS="$HOME/.config/systemd/user"

say()  { printf '\n\033[1;35m==> %s\033[0m\n' "$*"; }
note() { printf '    %s\n' "$*"; }

[ "$(id -u)" -eq 0 ] && { echo "Run this as your normal user, not root (it asks for sudo when needed)."; exit 1; }

say "System packages"
PKGS=(git curl python3 python3-venv python3-pip python3-tk)
missing=()
for p in "${PKGS[@]}"; do dpkg -s "$p" >/dev/null 2>&1 || missing+=("$p"); done
if [ ${#missing[@]} -gt 0 ]; then
  note "installing: ${missing[*]} (your password may be asked for)"
  sudo apt-get update -qq && sudo apt-get install -y -qq "${missing[@]}"
else
  note "already installed"
fi
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' \
  || { echo "Python 3.11 or newer is needed (this system has $(python3 -V)); Ubuntu 24.04 or newer has it."; exit 1; }

say "The app"
if [ -d "$APP/.git" ]; then
  git -C "$APP" pull -q --ff-only && note "updated to the latest version"
  FRESH=0
else
  [ -e "$APP" ] && { echo "$APP exists but isn't this app; move it aside and run again."; exit 1; }
  git clone -q "$REPO_URL" "$APP" && note "downloaded to $APP"
  FRESH=1
fi
cd "$APP"
[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
PY="$APP/.venv/bin/python"
"$PY" -c 'from dreadfox import game, first_setup; game.ensure_files(); first_setup.ensure_local()'   # blank settings, tickers and skills of its own; private settings file, alert topic
if [ "$FRESH" = 1 ]; then                       # nothing trades until the user presses Resume
  printf 'paused by the installer %s: press Control → Resume trading when ready\n' "$(date -Is)" > dreadfox/KILL
fi
note "ready"

say "Claude Code (the Fox's brain; you sign in from the app)"
export PATH="$HOME/.local/bin:$PATH"
if command -v claude >/dev/null 2>&1; then note "already installed"; else curl -fsSL https://claude.ai/install.sh | bash; fi

say "Background services"
mkdir -p "$UNITS"
for f in deploy/systemd/*; do
  [ "$(basename "$f")" = dreadfox-tunnel.service ] && continue        # the owner's web address: never here
  cp "$f" "$UNITS/"
done
systemctl --user daemon-reload
systemctl --user enable --now dreadfox-web.service >/dev/null 2>&1 || true
systemctl --user restart dreadfox-web.service >/dev/null 2>&1 || true
if systemctl --user is-enabled --quiet dreadfox-watcher.service 2>/dev/null; then   # already set up: pick up the update
  systemctl --user restart dreadfox-watcher.service dreadfox-vtrail.service dreadfox-scheduler.timer >/dev/null 2>&1 || true
fi
loginctl enable-linger "$USER" >/dev/null 2>&1 || sudo loginctl enable-linger "$USER" >/dev/null 2>&1 || true
note "installed; the trading services start once you log in to Robinhood in the app"
note "the browser version is at http://127.0.0.1:6090"

say "Shortcuts"
ENTRY="[Desktop Entry]
Type=Application
Name=DreadFox Trader
Comment=Dread Fox / Swifty trading app
Exec=$PY -m dreadfox.app
Path=$APP
Icon=$APP/dreadfox/assets/icon.png
Terminal=false
Categories=Finance;Office;"
mkdir -p "$HOME/.local/share/applications"
printf '%s\n' "$ENTRY" > "$HOME/.local/share/applications/dreadfox-trader.desktop"
DESK=$(xdg-user-dir DESKTOP 2>/dev/null || true); DESK=${DESK:-$HOME/Desktop}
mkdir -p "$DESK"
printf '%s\n' "$ENTRY" > "$DESK/DreadFox-Trader.desktop"
chmod +x "$DESK/DreadFox-Trader.desktop"
gio set "$DESK/DreadFox-Trader.desktop" metadata::trusted true 2>/dev/null || true   # GNOME: allow launching
mkdir -p "$HOME/.config/autostart"                     # the app opens by itself when you log in
printf '%s\nX-GNOME-Autostart-enabled=true\n' "$ENTRY" > "$HOME/.config/autostart/dreadfox-trader.desktop"
note "desktop shortcut, app menu entry and start at login: 'DreadFox Trader'"

say "Done"
note "The app opens now. The first time, it asks you to choose a look (Dread Fox or Swifty), then shows"
note "a 'Get connected' checklist: log in to Robinhood, sign in to Claude, subscribe to your phone alerts."
[ "$FRESH" = 1 ] && note "Trading starts PAUSED: press Control → Resume trading when you're ready."
note "To update later, run this installer again."
if [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
  pgrep -f "dreadfox\.app" >/dev/null || (setsid nohup "$PY" -m dreadfox.app >/dev/null 2>&1 < /dev/null &)
else
  note "Open it from the desktop shortcut."
fi
