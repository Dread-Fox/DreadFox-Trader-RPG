#!/usr/bin/env bash
# Start the Dread Fox web game (local service) if needed and open it in its own app window.
URL="http://127.0.0.1:8787/battle"
systemctl --user start dreadfox-web.service
for _ in $(seq 1 20); do                       # wait for the server (200 = up)
  code=$(curl -s -o /dev/null -w '%{http_code}' "$URL")
  [[ "$code" == "401" || "$code" == "200" ]] && break
  sleep 0.5
done
if command -v google-chrome >/dev/null; then
  exec google-chrome --app="$URL" --class=DreadFoxBattlefield
else
  exec xdg-open "$URL"
fi
