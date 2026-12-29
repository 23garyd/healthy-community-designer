"""A table whose columns always fill its width."""
from __future__ import annotations

from qgis.PyQt.QtWidgets import QHeaderView, QTableWidget


class FitTable(QTableWidget):
    """Each column gets the width its text needs, and the room left over is shared out:
    equally, or all to the last column when that one (a sentence) is shown. Qt's own modes
    do one or the other: *ResizeToContents* leaves the table half empty in a wide panel,
    *Stretch* cuts text off in a narrow one."""

    def __init__(self, rows: int, cols: int, parent=None):
        super().__init__(rows, cols, parent)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.horizontalHeader().setMinimumSectionSize(24)

    def fit(self) -> None:
        last = self.columnCount() - 1
        cols = [c for c in range(last) if not self.isColumnHidden(c)]
        if not cols:
            return
        need = {c: max(self.sizeHintForColumn(c), self.horizontalHeader().sectionSizeHint(c))
                for c in cols}
        room = self.viewport().width() - sum(need.values())
        if not self.isColumnHidden(last):
            self.setColumnWidth(last, max(room, 80))
            room = 0
        extra, odd = divmod(max(room, 0), len(cols))
        for k, c in enumerate(cols):
            self.setColumnWidth(c, need[c] + extra + (1 if k < odd else 0))

    def resizeEvent(self, e):       # also when the scroll bar appears
        super().resizeEvent(e)
        self.fit()
