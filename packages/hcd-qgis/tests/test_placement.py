"""The panel is a tab beside Layers and Browser (decision 0019): a real QMainWindow laid
out the way QGIS starts, and the plugin's own open/close logic."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("qgis.core")
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "packages" / "hcd-qgis"))

from qgis.testing import start_app

APP = start_app()

from qgis.core import QgsApplication
from qgis.PyQt.QtCore import QSettings, Qt
from qgis.PyQt.QtWidgets import QAction, QDockWidget, QMainWindow, QTextEdit

LEFT = Qt.DockWidgetArea.LeftDockWidgetArea


def _pump():
    for _ in range(20):
        QgsApplication.processEvents()


class Iface:
    def __init__(self):
        self.mw = QMainWindow()
        self.mw.setCentralWidget(QTextEdit())
        self.mw.resize(1600, 900)
        for name in ("Browser", "Layers"):       # stacked, as QGIS starts
            d = QDockWidget(name)
            d.setObjectName(name)
            d.setWidget(QTextEdit())
            self.mw.addDockWidget(LEFT, d)
        self.mw.show()
        self.mw.resizeDocks([self.dock("Layers")], [290], Qt.Orientation.Horizontal)
        _pump()

    def mainWindow(self):
        return self.mw

    def dock(self, name):
        return self.mw.findChild(QDockWidget, name)

    def addDockWidget(self, area, dock):
        self.mw.addDockWidget(area, dock)


@pytest.fixture
def plugin():
    from hcd_qgis import placement
    from hcd_qgis.plugin import HcdPlugin

    QSettings().remove(placement.WIDTH_KEY)
    iface = Iface()
    p = HcdPlugin(iface)
    p.action = QAction("HCD", iface.mw)
    p.action.setCheckable(True)
    p.action.toggled.connect(p._toggle)
    p.dock = QDockWidget("Healthy Community Designer", iface.mw)
    p.dock.setObjectName("HcdDock")
    p.dock.setWidget(QTextEdit())
    p._column_before = placement.place(iface, p.dock)
    p.dock.visibilityChanged.connect(p._on_dock_visibility)
    p._sync_action()
    _pump()
    yield p
    iface.mw.close()


def test_opens_in_front_as_one_stack_of_tabs(plugin):
    mw, d = plugin.iface.mw, plugin.dock
    assert {x.objectName() for x in mw.tabifiedDockWidgets(d)} == {"Layers", "Browser"}
    assert mw.dockWidgetArea(d) == LEFT and not d.visibleRegion().isEmpty()
    assert d.height() > 800                       # the whole column, not half of it
    assert abs(d.width() - 520) < 12 and plugin.action.isChecked()


def test_clicking_another_tab_does_not_close_the_panel(plugin):
    plugin.iface.dock("Layers").raise_()
    _pump()
    assert not plugin.dock.isHidden()             # was: the whole panel disappeared
    assert not plugin.action.isChecked()          # the button says it is not in front
    plugin.action.trigger()                       # … and brings it back
    _pump()
    assert not plugin.dock.visibleRegion().isEmpty() and plugin.action.isChecked()


def test_closing_gives_the_column_its_width_back(plugin):
    for close in (plugin.action.trigger, plugin.dock.close):
        close()
        _pump()
        assert plugin.dock.isHidden() and not plugin.action.isChecked()
        assert abs(plugin.iface.dock("Layers").width() - 290) < 12
        plugin.action.trigger()
        _pump()
        assert abs(plugin.dock.width() - 520) < 12 and plugin.action.isChecked()


def test_width_rules():
    from hcd_qgis.placement import opening_width

    assert opening_width(1600) == 520
    assert opening_width(1200) == 480             # at most 40% of the window
    assert opening_width(2000, saved=640) == 640  # what the user dragged it to
    assert opening_width(700) == 360              # never too narrow to use


def test_only_a_width_the_user_chose_is_remembered(plugin):
    from hcd_qgis import placement

    placement.remember_width(plugin.dock)
    assert placement.saved_width() is None
    placement.set_width(plugin.iface.mw, plugin.dock, 640)
    _pump()
    placement.remember_width(plugin.dock)
    assert abs(placement.saved_width() - 640) < 12
    QSettings().remove(placement.WIDTH_KEY)
