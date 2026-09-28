"""hcd_hello dock widget. Qt5/Qt6-portable: qgis.PyQt imports + fully-scoped enums only."""
from __future__ import annotations

from qgis.core import QgsProject, QgsVectorLayer
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (QDockWidget, QPlainTextEdit, QPushButton, QVBoxLayout,
                                 QWidget)

try:  # Qt6 / QGIS 4: QAction moved to QtGui
    from qgis.PyQt.QtGui import QAction
except ImportError:  # Qt5 / QGIS 3
    from qgis.PyQt.QtWidgets import QAction

from . import env_check


class HcdHelloDock(QDockWidget):
    def __init__(self, iface, parent=None):
        super().__init__("HCD Hello", parent)
        self.iface = iface
        self.setObjectName("HcdHelloDock")

        body = QWidget(self)
        lay = QVBoxLayout(body)
        self.btn_layer = QPushButton("Describe active layer", body)
        self.btn_env = QPushButton("Run env check", body)
        self.out = QPlainTextEdit(body)
        self.out.setReadOnly(True)
        self.out.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        for w in (self.btn_layer, self.btn_env, self.out):
            lay.addWidget(w)
        self.setWidget(body)

        self.btn_layer.clicked.connect(self.describe_layer)
        self.btn_env.clicked.connect(self.run_env_check)

    def describe_layer(self):
        lyr = self.iface.activeLayer()
        if lyr is None:
            self.out.setPlainText("No active layer. Select one in the Layers panel.")
            return
        crs = lyr.crs()
        n = lyr.featureCount() if isinstance(lyr, QgsVectorLayer) else "n/a (not vector)"
        self.out.setPlainText("\n".join([
            f"name      : {lyr.name()}",
            f"CRS       : {crs.authid()}  {crs.description()}",
            f"provider  : {lyr.providerType()}",
            f"source    : {lyr.source()}",
            f"features  : {n}",
            f"project   : {QgsProject.instance().fileName() or '(unsaved)'}",
        ]))

    def run_env_check(self):
        self.out.setPlainText("running…")
        rep = env_check.run(write=True)
        self.out.setPlainText(rep["text"])


class HcdHelloPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.dock = None
        self.action = None

    def initGui(self):  # noqa: N802
        self.action = QAction("HCD Hello", self.iface.mainWindow())
        self.action.setCheckable(True)
        self.action.triggered.connect(self.toggle)
        self.iface.addPluginToMenu("&HCD", self.action)
        self.iface.addToolBarIcon(self.action)

    def toggle(self, checked):
        if self.dock is None:
            self.dock = HcdHelloDock(self.iface, self.iface.mainWindow())
            self.iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)
            self.dock.visibilityChanged.connect(self.action.setChecked)
        self.dock.setVisible(checked)

    def unload(self):
        if self.dock is not None:
            self.iface.removeDockWidget(self.dock)
            self.dock.deleteLater()
            self.dock = None
        if self.action is not None:
            self.iface.removePluginMenu("&HCD", self.action)
            self.iface.removeToolBarIcon(self.action)
            self.action = None
