import pytest


@pytest.fixture(autouse=True)
def _no_targets(monkeypatch):
    """Tests run without a War Council (targets unknown: nothing held back) unless a test sets raid.targets."""
    from dreadfox import raid
    monkeypatch.setattr(raid, "targets", lambda: None)
