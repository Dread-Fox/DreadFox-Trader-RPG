"""Private per-machine settings (account numbers, ntfy topics), kept out of git.

Values live in <repo>/local.json (gitignored); see local.example.json.
"""
import json
from functools import lru_cache
from pathlib import Path

LOCAL = Path(__file__).resolve().parent.parent / "local.json"


@lru_cache(maxsize=1)
def _load() -> dict:
    if not LOCAL.exists():
        raise RuntimeError(f"missing {LOCAL}: copy local.example.json to local.json and fill it in")
    return json.loads(LOCAL.read_text())


def get(key: str, default=None):
    return _load().get(key, default)
