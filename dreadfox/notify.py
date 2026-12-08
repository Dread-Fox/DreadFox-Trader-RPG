"""Phone alerts through the user's own ntfy topic (config notifications + local.json ntfy_topic),
always mirrored into the chat log. Never raises: an alert must not break the watcher.

  python -m dreadfox.notify "title" "message"      send a test alert
"""
import sys
import urllib.request

from dreadfox import game

_PRIO = {"low": "2", "default": "3", "high": "4", "urgent": "5"}


def send(title: str, message: str, priority: str = "default", tags: str = "fox") -> bool:
    from dreadfox import chat
    try:
        chat.append("fox", f"⚠ {title}: {message}" if priority in ("high", "urgent") else f"{title}: {message}",
                    note=True)
    except Exception:
        pass
    from dreadfox import skin
    title, message = skin.t(title), skin.t(message)     # the phone speaks the chosen skin's words
    n = game.cfg().get("notifications", {})
    if n.get("channel") != "ntfy":
        return False
    try:
        from rh_individual.local_settings import get as local
        topic = local("ntfy_topic")
        if not topic:
            return False
        url = f"{n.get('ntfy_server', 'https://ntfy.sh').rstrip('/')}/{topic}"
        req = urllib.request.Request(url, data=message.encode(), method="POST",
                                     headers={"Title": title.encode("ascii", "replace").decode(),
                                              "Priority": _PRIO.get(priority, "3"), "Tags": tags})
        urllib.request.urlopen(req, timeout=10).read()
        return True
    except Exception as e:
        print(f"notify: ntfy failed: {type(e).__name__}: {e}", file=sys.stderr)
        return False


if __name__ == "__main__":
    print(send(sys.argv[1] if len(sys.argv) > 1 else "Dread Fox", sys.argv[2] if len(sys.argv) > 2 else "test alert"))
