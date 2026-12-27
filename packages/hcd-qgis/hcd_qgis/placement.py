"""Where the HCD panel sits in the QGIS window (decision 0019).

The panel used to open as an extra column on the right, which took its width out of the
map. It now joins the left column, as a tab beside QGIS's own panels (Layers, Browser),
with the tabs at the bottom: the user flips between QGIS's tools and HCD, and the right
column is no longer needed. The room that frees makes the panel wider than before while
the map stays at least as big.

QGIS starts with Browser *above* Layers, each half the column's height. A tab added to
one of them would get only that half, so the column is made into one stack of tabs first.
"""
from __future__ import annotations

from qgis.PyQt.QtCore import QSettings, Qt
from qgis.PyQt.QtWidgets import QDockWidget

AREA = Qt.DockWidgetArea.LeftDockWidgetArea
WIDTH_KEY = "hcd/ui/panel_width"
#: width the panel opens at, and the most of the QGIS window it may take
OPEN_WIDTH = 520
MAX_SHARE = 0.40


def column_docks(mw, skip=None) -> list[QDockWidget]:
    """The docked, open panels in HCD's column, Layers first. ``isHidden`` (not
    ``isVisible``): a panel behind another tab is open but not visible."""
    out = [d for d in mw.findChildren(QDockWidget)
           if d is not skip and not d.isHidden() and not d.isFloating()
           and mw.dockWidgetArea(d) == AREA]
    # Layers first: it is the panel people look for, so it becomes the stack's first tab
    return sorted(out, key=lambda d: (d.objectName() != "Layers", d.objectName()))


def opening_width(window_width: int, saved: int | None = None) -> int:
    """The user's own width from last time, else ``OPEN_WIDTH``; never more than
    ``MAX_SHARE`` of the window, so the map stays the largest thing on a small screen."""
    return max(360, min(int(saved or OPEN_WIDTH), int(window_width * MAX_SHARE)))


def place(iface, dock) -> int | None:
    """Add ``dock`` to the left column as a tab and bring it to the front. Returns the
    column's width before (None if the column was empty), for ``restore``."""
    mw = iface.mainWindow()
    others = column_docks(mw, skip=dock)
    before = others[0].width() if others else None
    for d in others[1:]:
        if d not in mw.tabifiedDockWidgets(others[0]):
            mw.tabifyDockWidget(others[0], d)
    iface.addDockWidget(AREA, dock)
    if others:
        mw.tabifyDockWidget(others[0], dock)
    _bring_forward(mw, dock)
    return before


def reopen(mw, dock) -> int | None:
    """Show a closed panel again where it was. Returns what ``place`` returns."""
    others = column_docks(mw, skip=dock)
    before = others[0].width() if others else None
    _bring_forward(mw, dock)
    return before


def restore(mw, dock, width: int | None) -> None:
    """After the panel is closed: Layers comes to the front, at the width the column had
    before HCD joined it."""
    docks = column_docks(mw, skip=dock)
    if docks and width:
        docks[0].raise_()
        set_width(mw, docks[0], width)


def _bring_forward(mw, dock) -> None:
    dock.show()
    dock.raise_()
    if not dock.isFloating():
        w = opening_width(mw.width(), saved_width())
        set_width(mw, dock, w)
        dock.setProperty("hcd_opened_width", w)


def saved_width() -> int | None:
    try:
        return int(QSettings().value(WIDTH_KEY)) or None
    except (TypeError, ValueError):
        return None


def set_width(mw, dock, width: int) -> None:
    mw.resizeDocks([dock], [int(width)], Qt.Orientation.Horizontal)


def remember_width(dock) -> None:
    """Keep the width the user dragged the panel to, for next time. The default is not
    saved, so a later release (or a bigger screen) can still change it."""
    opened = dock.property("hcd_opened_width")
    if opened and not dock.isFloating() and not dock.isHidden() \
            and abs(dock.width() - int(opened)) > 10:
        QSettings().setValue(WIDTH_KEY, int(dock.width()))
