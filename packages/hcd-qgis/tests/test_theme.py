"""The step numbers and the question buttons must be readable in a light and a dark QGIS."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
pytest.importorskip("qgis.core")

from qgis.PyQt.QtGui import QColor, QPalette
from qgis.PyQt.QtWidgets import QToolButton, QVBoxLayout, QWidget
from qgis.testing import start_app

start_app()

LIGHT, DARK = ("#efefef", "#000000"), ("#1e1e1e", "#e6e6e6")


def _lum(c: QColor) -> float:
    def f(x):
        return x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(c.redF()) + 0.7152 * f(c.greenF()) + 0.0722 * f(c.blueF())


def _contrast(a: float, b: float) -> float:
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def _drawn(make, window: str, text: str) -> tuple[float, float]:
    """(contrast of the text on its button, luminance of the button's fill)."""
    host = QWidget()
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(window))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText,
                 QPalette.ColorRole.Text):
        pal.setColor(role, QColor(text))
    host.setPalette(pal)
    host.setAutoFillBackground(True)
    w = make(host)
    QVBoxLayout(host).addWidget(w)
    host.resize(300, 60)
    img = host.grab().toImage()
    k = img.width() / host.width()          # a high-resolution screen
    r = w.geometry()
    lums = [_lum(img.pixelColor(int(x * k), int(y * k)))
            for x in range(r.left() + 9, r.right() - 8)
            for y in range(r.top() + 5, r.bottom() - 4)]
    fill = max(set(lums), key=lums.count)
    return max(_contrast(v, fill) for v in lums), fill


def _question(host):
    from hcd_qgis.assistant_panel import QuickReply

    return QuickReply("Which zone should I look at first?", host)


def _step(done: bool, on: bool):
    def make(host):
        from hcd_qgis.wizard import CHIP

        b = QToolButton(host)
        b.setText("88")
        b.setCheckable(True)
        b.setChecked(on)
        b.setProperty("done", "true" if done else "false")
        b.setStyleSheet(CHIP)
        return b
    return make


@pytest.mark.parametrize("make", [_question, _step(True, False), _step(False, True)],
                         ids=["question", "done step", "this step"])
def test_readable_in_light_and_dark(make):
    for window, text in (LIGHT, DARK):
        contrast, _ = _drawn(make, window, text)
        assert contrast >= 4.5, (window, contrast)


@pytest.mark.parametrize("make", [_question, _step(True, False)], ids=["question", "done step"])
def test_fill_follows_the_theme(make):
    assert _drawn(make, *LIGHT)[1] > 0.4        # a light button on a light panel
    assert _drawn(make, *DARK)[1] < 0.1         # and a dark one on a dark panel
