"""Tests run on their own config, never this install's: the blank defaults (dreadfox/defaults) plus a small set of
test tickers (dreadfox/testdata), written to a temporary folder before any test module loads (several read the
config at import time)."""
import json
import shutil
import tempfile
from pathlib import Path

import pytest

from dreadfox import game

_TEST = Path(tempfile.mkdtemp(prefix="dreadfox-test-"))
_DATA = Path(__file__).resolve().parent / "testdata"
_cfg = json.loads((game.DEFAULTS / "config.json").read_text())
_cfg["assets"] = json.loads((_DATA / "assets.json").read_text())
_cfg["starting_grounds"] = {"Defense": ["GD", "LHX"]}
(_TEST / "config.json").write_text(json.dumps(_cfg, indent=1))
shutil.copyfile(_DATA / "universe.csv", _TEST / "universe.csv")
game.CONFIG = _TEST / "config.json"
from dreadfox import classify, control_panel, memory  # noqa: E402  (after game.CONFIG: they read it on use)
control_panel.CONFIG = memory.CONFIG = game.CONFIG
classify.UNIVERSE = _TEST / "universe.csv"


@pytest.fixture(autouse=True)
def _no_targets(monkeypatch):
    """Tests run without a War Council (targets unknown: nothing held back) unless a test sets raid.targets."""
    from dreadfox import raid
    monkeypatch.setattr(raid, "targets", lambda: None)


@pytest.fixture(autouse=True)
def _no_bar_fetch(monkeypatch):
    """Tests never fetch bars from Robinhood: a ticker missing from the archive stays missing."""
    from dreadfox import bars
    monkeypatch.setattr(bars, "AUTO_FETCH", False)
