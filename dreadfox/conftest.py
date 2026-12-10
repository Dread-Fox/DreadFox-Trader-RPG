import pytest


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
