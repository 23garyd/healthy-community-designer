"""A step-by-step container for the dock: one page per step, Back / Next, a step bar.

Not a ``QWizard``: that is a modal dialog, and every step here needs the map to stay
live (clicking tracts, previewing a threshold, editing zones). This is a plain widget
that sits inside the dock.

The wizard knows nothing about greenspace. Each page supplies
  * ``ready()``  → ``True``, or a short sentence saying what is still needed
                   (shown under the page, and Next stays disabled);
  * ``on_next()`` (optional) → commit the page; return ``False`` to stay on it;
  * ``on_enter()`` (optional) → refresh the page when it is shown.

Qt5/Qt6 portable (decision 0006): qgis.PyQt imports only, fully scoped enums.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)


@dataclass
class WizardPage:
    key: str
    title: str
    widget: QWidget
    ready: Callable[[], bool | str] | None = None
    on_next: Callable[[], bool] | None = None
    on_enter: Callable[[], None] | None = None

    def check(self) -> bool | str:
        if self.ready is None:
            return True
        try:
            return self.ready()
        except Exception as e:  # noqa: BLE001 — a broken check must not lock the wizard
            return str(e)


# Colours that suit a light and a dark QGIS: fills are see-through tints of what is behind
# them, and no text colour is set, so the theme's own is used. (Not ``palette(window-text)``:
# Qt reads that once, and it stays wrong after a switch of theme.) Only text on the solid
# green has a fixed colour.
#: the numbers at the top: solid = this step, tinted = done, outline = not reached yet
CHIP = ("QToolButton{border:1px solid rgba(128,128,128,150); border-radius:13px; "
        "min-width:24px; min-height:24px; font-size:13px; background:transparent}"
        "QToolButton[done='true']{background:rgba(67,160,71,70); "
        "border-color:rgba(67,160,71,190)}"
        "QToolButton[done='true']:hover{background:rgba(67,160,71,120)}"
        "QToolButton:disabled{color:rgba(128,128,128,210); background:transparent; "
        "border-color:rgba(128,128,128,90)}"
        "QToolButton:checked{background:#2e7d32; color:white; border-color:#2e7d32;"
        "font-weight:bold}")
#: the main button of a page: Next, Search, Send
GREEN_BUTTON = ("QPushButton{background:#2e7d32; color:white; font-weight:bold; border:none; "
                "border-radius:4px; padding:%s}"
                "QPushButton:hover{background:#388e3c}"
                "QPushButton:pressed{background:#1b5e20}"
                "QPushButton:disabled{background:rgba(128,128,128,60); "
                "color:rgba(128,128,128,210)}")


class Wizard(QWidget):
    #: index of the page now shown
    pageChanged = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pages: list[WizardPage] = []
        self.busy = False   # True while background work runs: navigation is locked
        self._furthest = 0  # furthest page reached; the step bar can jump back up to it
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)

        self._chips_row = QHBoxLayout()
        self._chips_row.setSpacing(4)
        self._chips: list[QToolButton] = []
        bar = QWidget()
        bar.setLayout(self._chips_row)
        self._chips_row.setContentsMargins(8, 8, 8, 0)
        v.addWidget(bar)

        self.title_lbl = QLabel()
        self.title_lbl.setIndent(0)       # in line with the text under it
        self.title_lbl.setStyleSheet("font-size:18px; font-weight:bold; padding:2px 8px")
        v.addWidget(self.title_lbl)

        # the page, and under it an optional panel shared by all steps (``set_helper``);
        # the user can drag the line between them
        self.split = QSplitter(Qt.Orientation.Vertical)
        self.split.setChildrenCollapsible(False)
        self.stack = QStackedWidget()
        self.stack.setMinimumHeight(120)
        self.split.addWidget(self.stack)
        self.split.setStretchFactor(0, 1)
        self.helper: QWidget | None = None
        v.addWidget(self.split, 1)

        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setStyleSheet("color:#ddd")
        v.addWidget(line)
        self.hint = QLabel()
        self.hint.setIndent(0)
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color:#c77700; font-size:12px; padding:0 8px")
        v.addWidget(self.hint)
        nav = QHBoxLayout()
        nav.setContentsMargins(8, 2, 8, 8)
        self.back_btn = QPushButton("‹ Back")
        self.next_btn = QPushButton("Next ›")
        self.next_btn.setDefault(True)
        self.next_btn.setStyleSheet(GREEN_BUTTON % "5px 14px")
        self.back_btn.clicked.connect(self.back)
        self.next_btn.clicked.connect(self.next)
        nav.addWidget(self.back_btn)
        nav.addStretch(1)
        nav.addWidget(self.next_btn)
        v.addLayout(nav)

    # ------------------------------------------------------------------ building
    def add_page(self, page: WizardPage) -> None:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(page.widget)
        self.stack.addWidget(scroll)
        self.pages.append(page)
        chip = QToolButton()
        chip.setText(str(len(self.pages)))
        chip.setToolTip(page.title)
        chip.setCheckable(True)
        chip.setStyleSheet(CHIP)
        chip.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        i = len(self.pages) - 1
        chip.clicked.connect(lambda _=False, i=i: self.go(i))
        self._chips.append(chip)
        self._chips_row.addWidget(chip)
        if len(self.pages) == 1:
            self._show(0)

    def finish(self) -> None:
        """Call once every page is added."""
        self._chips_row.addStretch(1)
        self._show(self.index)

    def set_helper(self, widget: QWidget) -> None:
        """A panel shown under the page on every step (Ask Claude, decision 0019)."""
        self.helper = widget
        self.split.addWidget(widget)
        self.split.setStretchFactor(1, 0)

    def set_helper_height(self, h: int) -> None:
        total = self.split.height()
        if self.helper is not None and total > 0:
            h = min(h, max(total - 120, 60))
            self.split.setSizes([total - h, h])

    # ------------------------------------------------------------------ state
    @property
    def index(self) -> int:
        return self.stack.currentIndex()

    @property
    def current(self) -> WizardPage:
        return self.pages[self.index]

    def index_of(self, key: str) -> int:
        return next(i for i, p in enumerate(self.pages) if p.key == key)

    def refresh(self) -> None:
        """Re-evaluate the current page's readiness. Call after anything that can change
        it (a city loaded, a box ticked…)."""
        if not self.pages:
            return
        i = self.index
        ok = self.current.check()
        last = i == len(self.pages) - 1
        self.next_btn.setVisible(not last)
        self.next_btn.setEnabled(ok is True and not self.busy)
        self.hint.setText("" if ok is True else str(ok))
        self.hint.setVisible(ok is not True)
        self.back_btn.setEnabled(i > 0 and not self.busy)
        for k, chip in enumerate(self._chips):
            chip.setChecked(k == i)
            chip.setEnabled(k <= self._furthest and not self.busy)
            chip.setProperty("done", "true" if k <= self._furthest and k != i else "false")
            chip.style().unpolish(chip)
            chip.style().polish(chip)

    # ------------------------------------------------------------------ navigation
    def _show(self, i: int) -> None:
        self.stack.setCurrentIndex(i)
        p = self.pages[i]
        self.title_lbl.setText(p.title)
        if p.on_enter is not None:
            p.on_enter()
        self.refresh()
        self.pageChanged.emit(i)

    def go(self, i: int) -> None:
        """Jump to page ``i`` — any page already reached. Going forward past the current
        page commits it first (its ``on_next``), exactly as Next would."""
        if self.busy or not 0 <= i < len(self.pages) or i == self.index:
            self.refresh()
            return
        if i > self.index:
            while self.index < i:
                if not self._advance():
                    return
            return
        self._show(i)

    def _advance(self) -> bool:
        p = self.current
        if p.check() is not True:
            self.refresh()
            return False
        if p.on_next is not None and not p.on_next():
            self.refresh()
            return False
        nxt = self.index + 1
        self._furthest = max(self._furthest, nxt)
        self._show(nxt)
        return True

    def next(self) -> None:
        if self.index < len(self.pages) - 1:
            self._advance()

    def back(self) -> None:
        if self.index > 0 and not self.busy:
            self._show(self.index - 1)

    def go_to(self, key: str) -> None:
        """Programmatic jump (e.g. to Results when a search finishes), past the gate."""
        i = self.index_of(key)
        self._furthest = max(self._furthest, i)
        self._show(i)

    def reset_progress(self, upto: int) -> None:
        """Forget progress beyond page ``upto`` (e.g. a new city was loaded)."""
        self._furthest = min(self._furthest, max(upto, self.index))
        self.refresh()


def section(title: str | None = None) -> tuple[QWidget, QVBoxLayout]:
    """A plain page body with an optional one-line explanation at the top."""
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(8, 4, 8, 8)
    if title:
        lbl = QLabel(title)
        lbl.setWordWrap(True)
        lbl.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(lbl)
    return w, v
