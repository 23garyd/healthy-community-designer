"""Plugin entry: toolbar/menu action toggling the HCD dock, and the first-run setup."""
from __future__ import annotations

import os

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon

try:  # Qt6 (QGIS 4) moved QAction to QtGui
    from qgis.PyQt.QtGui import QAction
except ImportError:  # Qt5 (QGIS 3.x)
    from qgis.PyQt.QtWidgets import QAction

MENU = "&Healthy Community Designer"


class HcdPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.action = None
        self.setup_action = None
        self.dock = None
        self._column_before = None   # width of QGIS's own column before HCD joined it

    def initGui(self):
        icon = QIcon(os.path.join(os.path.dirname(__file__), "icon.svg"))
        self.action = QAction(icon, "Healthy Community Designer", self.iface.mainWindow())
        self.action.setCheckable(True)
        self.action.toggled.connect(self._toggle)
        self.iface.addToolBarIcon(self.action)
        self.iface.addPluginToMenu(MENU, self.action)
        self.setup_action = QAction("Set up Python packages…", self.iface.mainWindow())
        self.setup_action.triggered.connect(self.show_setup)
        self.iface.addPluginToMenu(MENU, self.setup_action)

    # ── first-run setup (decision 0018) ─────────────────────────────────────────────
    def show_setup(self, _checked=False, statuses=None):
        from .setup_dialog import SetupDialog

        dlg = SetupDialog(self.iface.mainWindow(), statuses)
        dlg.exec()
        return dlg

    def _ready(self) -> bool:
        """True when the panel can open. Otherwise shows the setup window, which installs
        what's missing; returns True only if that left everything usable right now."""
        from qgis.PyQt.QtWidgets import QApplication

        from . import deps
        from .setup_dialog import skipped_optional

        # the first import of the stack in a QGIS session can take ~30 s on Windows while
        # Defender scans it (decision 0017): show that something is happening
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            st = deps.check()
        finally:
            QApplication.restoreOverrideCursor()
        p = deps.plan(st)
        if deps.ready(st) and (p.empty or skipped_optional()):
            return True
        dlg = self.show_setup(statuses=st)
        return dlg.result_ready and not dlg.restart_needed

    def _toggle(self, on: bool):
        if self.action is None:  # late signal after unload — ignore
            return
        if self.dock is None:
            if not on:
                return
            if not self._ready():
                self.action.blockSignals(True)
                self.action.setChecked(False)
                self.action.blockSignals(False)
                return
            try:
                from .dock import HcdDock
            except Exception as e:
                from qgis.core import Qgis

                self.iface.messageBar().pushMessage(
                    "HCD", f"Could not start: {e}. Plugins ▸ Healthy Community Designer ▸ "
                           "Set up Python packages… shows what is missing.",
                    level=Qgis.MessageLevel.Critical, duration=15)
                self.action.setChecked(False)
                raise
            from . import placement

            self.dock = HcdDock(self.iface, self.iface.mainWindow())
            self._column_before = placement.place(self.iface, self.dock)
            self.dock.visibilityChanged.connect(self._on_dock_visibility)
            self._sync_action()
            return
        if on:
            self._open_panel()
        else:
            self.dock.hide()

    # ── the panel is a tab beside Layers and Browser (decision 0019) ─────────────────
    def _open_panel(self) -> None:
        """Show the panel; if it is open behind another tab, bring it to the front."""
        from . import placement

        if self.dock.isHidden():
            self._column_before = placement.reopen(self.iface.mainWindow(), self.dock)
        else:
            self.dock.raise_()
        self._sync_action()

    def _on_dock_visibility(self, visible: bool) -> None:
        """Qt says "not visible" both when the panel is closed and when another tab is in
        front of it. Only the first is a close: the second must leave the panel open, or
        clicking the Layers tab would make HCD disappear."""
        if self.dock is None:
            return
        if not visible and self.dock.isHidden():
            self._restore_column()
        self._sync_action(visible)

    def _restore_column(self) -> None:
        """The panel was closed: QGIS's own column gets its earlier width back."""
        from . import placement

        before, self._column_before = self._column_before, None
        placement.restore(self.iface.mainWindow(), self.dock, before)

    def _sync_action(self, on: bool | None = None) -> None:
        """The toolbar button is down while the panel is in front, without the button's
        own signal opening or closing anything."""
        self.action.blockSignals(True)
        self.action.setChecked(not self.dock.isHidden() if on is None else bool(on))
        self.action.blockSignals(False)

    def unload(self):
        # Cut the dock <-> action wiring first: otherwise the dock's "hidden" signal during
        # deletion re-toggles the action and a ghost dock is rebuilt mid-reload.
        if self.action is not None:
            try:
                self.action.toggled.disconnect(self._toggle)
            except (TypeError, RuntimeError):
                pass
        if self.dock is not None:
            try:
                self.dock.visibilityChanged.disconnect()
            except (TypeError, RuntimeError):
                pass
            from . import placement

            placement.remember_width(self.dock)
            self.dock.cleanup()
            self.iface.removeDockWidget(self.dock)
            self._restore_column()
            self.dock.deleteLater()
            self.dock = None
        if self.setup_action is not None:
            self.iface.removePluginMenu(MENU, self.setup_action)
            self.setup_action = None
        if self.action is not None:
            self.iface.removePluginMenu(MENU, self.action)
            self.iface.removeToolBarIcon(self.action)
            self.action = None
        # Plugin Reloader only re-imports modules named after the plugin (hcd_qgis.*).
        # Drop hcd_core too, so edits to the engine are picked up on reload as well.
        import sys

        for name in [m for m in sys.modules if m == "hcd_core" or m.startswith("hcd_core.")]:
            del sys.modules[name]
