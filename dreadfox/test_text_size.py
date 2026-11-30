"""The app's text-size setting is independent of the zoom and always lands in a sane range."""
from dreadfox import app


def test_clamp_text_scale():
    assert app.clamp_text_scale(1.0) == 1.0
    assert app.clamp_text_scale(1.25) == 1.25
    assert app.clamp_text_scale(0.1) == app.TEXT_MIN
    assert app.clamp_text_scale(99) == app.TEXT_MAX
    assert app.clamp_text_scale("junk") == 1.0
    assert app.clamp_text_scale(None) == 1.0
    assert app.clamp_text_scale(1.0 + app.TEXT_STEP) == 1.1
