#!/usr/bin/env bash
# Remote mode: use the app from a browser through the Cloudflare tunnel (zenkoagent.dreadfoxtrader.com).
#   remote_mode.sh on      start the web copy of the app (a virtual screen + the browser viewer), also at boot
#   remote_mode.sh off     stop the web copy (and don't start it at boot)
#   remote_mode.sh status
# The web copy runs next to your desktop window (both read the same account files); while the desktop window is
# open, only it polls Robinhood.
# The tunnel itself (dreadfox-tunnel.service) stays on; Cloudflare Access + the VNC password protect the page.
set -u
cd "$HOME/Zenko_Agent"
UNITS="dreadfox-remote-vnc.service dreadfox-remote-web.service dreadfox-remote-app.service"
case "${1:-status}" in
  on)
    systemctl --user enable --now $UNITS 2>/dev/null      # on now, and at every boot
    sleep 4
    systemctl --user is-active $UNITS
    echo "Remote mode ON: open https://zenkoagent.dreadfoxtrader.com/vnc.html?autoconnect=1&resize=scale&reconnect=1&reconnect_delay=2000 (VNC password: ~/.config/dreadfox/vnc_password.txt)"
    ;;
  off)
    systemctl --user disable --now dreadfox-remote-app.service dreadfox-remote-web.service dreadfox-remote-vnc.service 2>/dev/null
    echo "Remote mode OFF: the web copy is stopped and won't start at boot (your desktop window is unaffected)"
    ;;
  status)
    for u in dreadfox-tunnel.service $UNITS; do printf '%-32s %s\n' "$u" "$(systemctl --user is-active $u)"; done
    ;;
  *) echo "usage: $0 on|off|status"; exit 2 ;;
esac
