#!/usr/bin/env bash
# DreadFox Trader: install or update everything on Ubuntu / Debian / Kali, in one run.
#
#   curl -fsSL https://raw.githubusercontent.com/Dread-Fox/DreadFox-Trader-RPG/main/install.sh | bash
#
# Installs system packages, the app in ~/Zenko_Agent (where the background services expect it), its Python
# environment, Robinhood login and account, phone alerts, Claude Code (the Fox's brain, on the user's own Claude
# subscription), the background services and a desktop launcher, then starts the app. Running it again updates
# the app and skips whatever is already set up. Trading starts PAUSED on a new install: press
# Control → Resume trading when ready. The Cloudflare tunnel (the owner's web address) is never installed.
set -euo pipefail

REPO_URL="https://github.com/Dread-Fox/DreadFox-Trader-RPG.git"
APP="$HOME/Zenko_Agent"
CRED_DIR="$HOME/.config/rh_individual"
CRED="$CRED_DIR/credentials.env"
UNITS="$HOME/.config/systemd/user"
TTY=/dev/tty                                   # prompts work under "curl | bash" too

say()  { printf '\n\033[1;35m==> %s\033[0m\n' "$*"; }
note() { printf '    %s\n' "$*"; }
warn() { printf '\033[1;33m    ! %s\033[0m\n' "$*"; }
ask()  { local v; read -r -p "    $1" v <"$TTY"; printf '%s' "$v"; }
yes()  { local v; read -r -p "    $1 [Y/n] " v <"$TTY"; [[ ! "$v" =~ ^[Nn] ]]; }

[ "$(id -u)" -eq 0 ] && { echo "Run this as your normal user, not root (it asks for sudo when needed)."; exit 1; }
[ -r "$TTY" ] || { echo "Run this from a terminal: it asks for your Robinhood login."; exit 1; }

# ---------- 1. system packages ----------
say "System packages (git, Python 3.11+, Tk for the desktop window)"
PKGS=(git curl python3 python3-venv python3-pip python3-tk)
missing=()
for p in "${PKGS[@]}"; do dpkg -s "$p" >/dev/null 2>&1 || missing+=("$p"); done
if [ ${#missing[@]} -gt 0 ]; then
  note "installing: ${missing[*]}"
  sudo apt-get update -qq && sudo apt-get install -y -qq "${missing[@]}"
else
  note "already installed"
fi
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' \
  || { echo "Python 3.11 or newer is needed (this system has $(python3 -V)). Ubuntu 24.04 or newer has it."; exit 1; }

# ---------- 2. the app ----------
say "The app in $APP"
if [ -d "$APP/.git" ]; then
  git -C "$APP" pull --ff-only && note "updated to the latest version"
  FRESH=0
else
  [ -e "$APP" ] && { echo "$APP exists but is not this app's folder; move it aside and run again."; exit 1; }
  git clone -q "$REPO_URL" "$APP" && note "downloaded"
  FRESH=1
fi
cd "$APP"

say "Python environment"
[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
note "ready"
PY="$APP/.venv/bin/python"

if [ "$FRESH" = 1 ]; then                     # nothing trades until the user presses Resume
  mkdir -p dreadfox && printf 'paused by the installer %s: press Control → Resume trading when ready\n' "$(date -Is)" > dreadfox/KILL
fi

# ---------- 3. Robinhood ----------
say "Robinhood login"
if [ -s "$CRED" ]; then
  note "saved login found ($CRED)"
else
  note "Saved only on this computer ($CRED, readable by you alone); never uploaded."
  RH_USER=$(ask "Robinhood email: ")
  read -r -s -p "    Robinhood password: " RH_PASS <"$TTY"; echo
  note "If you use an authenticator app for Robinhood, paste its setup key (the long code shown when"
  note "you added it) to log in without typing codes. Otherwise just press Enter."
  RH_TOTP=$(ask "Authenticator setup key (optional): ")
  mkdir -p "$CRED_DIR" && chmod 700 "$CRED_DIR"
  umask 077
  { printf 'RH_USERNAME=%s\nRH_PASSWORD=%s\n' "$RH_USER" "$RH_PASS"
    [ -n "$RH_TOTP" ] && printf 'RH_TOTP_SECRET=%s\n' "$RH_TOTP"; } > "$CRED"
  chmod 600 "$CRED"; umask 022
  unset RH_PASS
fi
note "Logging in. If Robinhood asks, approve the login in the Robinhood app or type the code it texts you."
until "$PY" -m rh_individual.broker login <"$TTY"; do
  warn "login failed"
  if yes "Re-enter the Robinhood email and password?"; then rm -f "$CRED"; exec bash "$APP/install.sh"; fi
  yes "Try again?" || { echo "Run ./install.sh again when ready."; exit 1; }
done

# ---------- 4. account and phone alerts (local.json) ----------
say "Trading account and phone alerts"
[ -f local.json ] || cp local.example.json local.json
chmod 600 local.json
PICK=$(cat <<'PYEOF'

import json, secrets
from pathlib import Path
import robin_stocks.robinhood as rh
from rh_individual import broker

p = Path("local.json")
cfg = json.loads(p.read_text())
acct = str(cfg.get("trading_account") or "")
if not acct or acct.startswith("YOUR_") or acct.startswith("from "):
    broker.login()
    accts = rh.load_account_profile(dataType="results") or []
    accts = [a for a in accts if a.get("account_number")]
    if not accts:
        raise SystemExit("    No Robinhood accounts found for this login.")
    for i, a in enumerate(accts, 1):
        kind = a.get("brokerage_account_type") or a.get("type") or "account"
        print(f"    {i}. {a['account_number']}  ({kind}, {a.get('type', '')})")
    pick = 0
    if len(accts) > 1:
        v = input(f"    Which account should the Fox trade? [1-{len(accts)}, default 1] ").strip()
        pick = int(v) - 1 if v.isdigit() and 1 <= int(v) <= len(accts) else 0
    cfg["trading_account"] = accts[pick]["account_number"]
    if str(cfg.get("mcp_account", "")).startswith("YOUR_"):
        cfg["mcp_account"] = cfg["trading_account"]
    print(f"    trading account: {cfg['trading_account']}")
else:
    print(f"    trading account: {cfg['trading_account']} (already set)")
if "<random>" in cfg.get("ntfy_topic", "<random>"):
    t = "dreadfox-" + secrets.token_hex(6)
    cfg["ntfy_topic"], cfg["ntfy_reply_topic"] = t, t + "-reply"
p.write_text(json.dumps(cfg, indent=2) + "\n")
print(f"    phone alerts topic: {cfg['ntfy_topic']}")
PYEOF
)
"$PY" -c "$PICK" <"$TTY"
NTFY=$("$PY" -c 'import json; print(json.load(open("local.json"))["ntfy_topic"])')

# ---------- 5. Claude Code (the Fox's brain) ----------
say "Claude Code (the Fox thinks with your own Claude subscription)"
export PATH="$HOME/.local/bin:$PATH"
if ! command -v claude >/dev/null 2>&1; then
  curl -fsSL https://claude.ai/install.sh | bash
fi
if claude auth status 2>/dev/null | grep -q '"loggedIn": *true'; then
  note "already signed in"
else
  note "A browser opens: sign in with your Claude account (Pro or Max). If no browser opens,"
  note "open the link it prints and paste the code back here."
  until claude auth login --claudeai <"$TTY"; do
    yes "Sign-in didn't finish. Try again?" || { warn "skipped: run 'claude auth login' later"; break; }
  done
fi

# ---------- 6. background services ----------
say "Background services (watcher, session scheduler, browser view, research, trailing stops)"
mkdir -p "$UNITS"
for f in deploy/systemd/*; do
  case "$(basename "$f")" in dreadfox-tunnel.service) continue ;; esac   # the owner's web address: never here
  cp "$f" "$UNITS/"
done
rm -f "$UNITS/dreadfox-tunnel.service"
systemctl --user daemon-reload
systemctl --user enable --now dreadfox-watcher.service dreadfox-web.service dreadfox-vtrail.service \
  dreadfox-scheduler.timer dreadfox-warden.timer >/dev/null
systemctl --user restart dreadfox-watcher.service dreadfox-web.service dreadfox-vtrail.service
loginctl enable-linger "$USER" >/dev/null 2>&1 || sudo loginctl enable-linger "$USER" >/dev/null 2>&1 || true
note "running; the browser view is at http://127.0.0.1:6090"

# ---------- 7. launcher ----------
say "App launcher"
mkdir -p "$HOME/.local/share/applications"
cat > "$HOME/.local/share/applications/dreadfox-trader.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=DreadFox Trader
Comment=Dread Fox / Swifty trading app
Exec=$PY -m dreadfox.app
Path=$APP
Icon=$APP/dreadfox/assets/icon.png
Terminal=false
Categories=Finance;Office;
EOF
note "added to the app menu as 'DreadFox Trader'"

# ---------- done ----------
say "Done"
cat <<EOF
    Still to do once, outside this computer:
      1. Claude connector: on claude.ai → Settings → Connectors, connect Robinhood
         (the Fox reads quotes and the account through it).
      2. Phone alerts: install the ntfy app and subscribe to the topic  $NTFY
    The app starts now. The first time, it asks you to choose a look: Dread Fox or Swifty
    (switch any time in Control → Look).
EOF
[ "$FRESH" = 1 ] && warn "Trading is PAUSED. Look around first, then press Control → Resume trading."
note "To update later, run this installer again (or: cd ~/Zenko_Agent && ./install.sh)."

if [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
  pgrep -f "dreadfox.app" >/dev/null || (cd "$APP" && setsid nohup "$PY" -m dreadfox.app >/dev/null 2>&1 &)
else
  note "No desktop here: start the app with  cd ~/Zenko_Agent && .venv/bin/python -m dreadfox.app"
fi
