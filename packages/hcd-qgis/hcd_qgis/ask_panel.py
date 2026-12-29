"""**Ask Claude** under every wizard step (decision 0019): the questions a planner has while
choosing, answered from what is on the page. It explains and advises; it changes nothing.
Step 9 has its own chat (``assistant_panel``), so this one hides there.

Each step keeps its own thread, so the user comes back to the answers of the step they are
on. The page is read on the GUI thread when the question is sent; only the network request
runs in a ``QgsTask``.
"""
from __future__ import annotations

import html
import os
import time
import traceback

from hcd_core.agent.ask import StepHelper, suggestions
from qgis.core import Qgis, QgsApplication, QgsTask
from qgis.PyQt.QtCore import QSettings, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QHBoxLayout,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QTextBrowser,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .assistant_panel import QuickReply, _log, error_hint, md_to_html
from .key_box import KeyBox
from .qgis_io import runs_dir
from .step_state import read_state

OPEN_KEY = "hcd/ui/ask_open"


class _AskTask(QgsTask):
    def __init__(self, panel, step: str, question: str, state: dict):
        super().__init__("HCD: answering a question", QgsTask.Flag.CanCancel)
        self.panel, self.helper = panel, panel.helper
        self.step, self.question, self.state = step, question, state
        self.answer, self.error = None, None

    def run(self) -> bool:  # worker thread: the network request only
        try:
            self.answer = self.helper.ask(self.step, self.question, self.state)
            return True
        except Exception as e:  # noqa: BLE001 — shown in the panel
            self.error = str(e)
            return False

    def finished(self, ok: bool) -> None:  # GUI thread — an exception here aborts QGIS
        try:
            self.panel._done(self)
        except Exception:  # noqa: BLE001
            _log(traceback.format_exc(), Qgis.MessageLevel.Critical)


class AskPanel(QWidget):
    #: the panel wants more or less room (an answer arrived, it was folded…)
    resized = pyqtSignal()

    def __init__(self, dock, parent=None):
        super().__init__(parent)
        self.dock = dock
        self.helper: StepHelper | None = None
        self._task: _AskTask | None = None
        self._step: str | None = None
        self._threads: dict[str, list[str]] = {}
        self._asked: dict[str, set[str]] = {}          # not offered again
        self._waiting: tuple[str, str] | None = None   # a question asked before a key was set
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 4, 8, 4)
        v.setSpacing(4)

        head = QHBoxLayout()
        self.fold = QToolButton()
        self.fold.setText("Ask Claude about this step")
        self.fold.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.fold.setAutoRaise(True)
        self.fold.setCheckable(True)
        self.fold.setChecked(QSettings().value(OPEN_KEY, "true") in (True, "true"))
        self.fold.setStyleSheet("QToolButton{font-weight:bold; border:none}")
        self.fold.setToolTip("Explains the choices on this step. It changes nothing. Questions "
                             "go to Anthropic's Claude API with this step's settings and "
                             "results (parcel addresses, no owner names).")
        self.fold.toggled.connect(self._on_fold)
        head.addWidget(self.fold)
        head.addStretch(1)
        v.addLayout(head)

        self.body = QWidget()
        b = QVBoxLayout(self.body)
        b.setContentsMargins(0, 0, 0, 0)
        b.setSpacing(4)
        v.addWidget(self.body, 1)

        self.view = QTextBrowser()
        self.view.setOpenLinks(False)
        self.view.setMinimumHeight(110)
        # explicit colours: QGIS's dark theme would otherwise draw light text on white
        self.view.setStyleSheet("QTextBrowser{background:#fbfbfb; color:#1f1f1f; "
                                "border:1px solid #ddd; font-size:13px}")
        self.view.setVisible(False)
        b.addWidget(self.view, 1)

        self.quick = QWidget()
        self.quick_v = QVBoxLayout(self.quick)
        self.quick_v.setContentsMargins(0, 0, 0, 0)
        self.quick_v.setSpacing(3)
        b.addWidget(self.quick)

        self.key_box = KeyBox()
        self.key_box.saved.connect(self._on_key_saved)
        self.key_box.failed.connect(lambda: self._note(
            "Could not save the key (was the QGIS master password entered?).", "#c62828"))
        b.addWidget(self.key_box)

        self.busy_row = QWidget()
        br = QHBoxLayout(self.busy_row)
        br.setContentsMargins(0, 0, 0, 0)
        bar = QProgressBar()
        bar.setRange(0, 0)
        bar.setTextVisible(False)
        bar.setMaximumHeight(8)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.stop)
        br.addWidget(bar, 1)
        br.addWidget(self.stop_btn)
        self.busy_row.setVisible(False)
        b.addWidget(self.busy_row)

        row = QHBoxLayout()
        self.input = QLineEdit()
        self.input.setPlaceholderText("Ask anything about this step…")
        self.input.returnPressed.connect(self._send_input)
        self.ask_btn = QPushButton("Ask")
        self.ask_btn.clicked.connect(self._send_input)
        row.addWidget(self.input, 1)
        row.addWidget(self.ask_btn)
        b.addLayout(row)
        b.addStretch(0)     # spare height goes here, not into the question boxes
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self._on_fold(self.fold.isChecked(), save=False)

    # -------------------------------------------------------------- what is shown
    @property
    def busy(self) -> bool:
        return self._task is not None

    @property
    def has_answers(self) -> bool:
        return self.fold.isChecked() and bool(self._threads.get(self._step or ""))

    def _on_fold(self, on: bool, save: bool = True) -> None:
        self.fold.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
        self.body.setVisible(on)
        if save:
            QSettings().setValue(OPEN_KEY, "true" if on else "false")
        self.resized.emit()

    def show_step(self, key: str) -> None:
        """The wizard moved to ``key``: show that step's questions and answers."""
        self._step = key
        self._render()
        self.refresh_suggestions()

    def refresh_suggestions(self) -> None:
        """Rebuild the offered questions; on the results page they follow the selection."""
        while self.quick_v.count():
            it = self.quick_v.takeAt(0)
            if it.widget() is not None:
                it.widget().hide()          # gone now; deleted when Qt gets to it
                it.widget().deleteLater()
        step = self._step or ""
        answered = bool(self._threads.get(step))
        opts = [o for o in suggestions(step, self._selection_state())
                if o not in self._asked.get(step, ())]
        # after an answer, or in a short window, the text matters more than the menu
        for o in opts[:1 if answered or self._short() else 3]:
            q = QuickReply(o)
            q.setEnabled(not self.busy)
            q.chosen.connect(self.ask)
            self.quick_v.addWidget(q)
        self.quick.setVisible(bool(opts))
        if not answered:                    # with an answer up, keep the height the user set
            self.resized.emit()
            QTimer.singleShot(0, self._settle)  # Qt shows and measures new boxes a beat later

    def _settle(self) -> None:
        if not self.has_answers:
            self.resized.emit()

    def _short(self) -> bool:
        return 0 < self.dock.height() < 700

    def wanted_height(self) -> int:
        """As tall as the content, but never more than half of the panel."""
        self.layout().activate()
        # for this width: the plain size hint guesses how the questions wrap, too tall
        h = self.layout().totalHeightForWidth(max(self.width(), 200))
        if h < 0:
            h = self.sizeHint().height()
        if not self.fold.isChecked() or self.view.isHidden():
            return h
        doc = self.view.document()
        doc.setTextWidth(max(self.view.viewport().width(), 200))
        rest = h - self.view.sizeHint().height()
        room = int(self.dock.wizard.split.height() * 0.5) - rest
        return rest + max(min(int(doc.size().height()) + 14, room), self.view.minimumHeight())

    def _selection_state(self) -> dict:
        """Just enough state for ``suggestions``: it runs on every click on the map."""
        d = self.dock
        lyr = d._live(d.zones_layer)
        if self._step != "review" or lyr is None:
            return {}
        out: dict = {"results": True}
        if lyr.selectedFeatureCount() == 1:
            f = lyr.selectedFeatures()[0]
            out["selected_zone"] = {"id": f["zone_id"], "status": f["status"]}
        return out

    def _render(self) -> None:
        parts = self._threads.get(self._step or "", [])
        self.view.setHtml("".join(parts))
        self.view.setVisible(bool(parts))
        sb = self.view.verticalScrollBar()
        sb.setValue(sb.maximum())
        self.resized.emit()

    def _add(self, step: str, block: str) -> None:
        self._threads.setdefault(step, []).append(block)
        if step == self._step:
            self._render()

    def _note(self, text: str, color: str = "#666", step: str | None = None) -> None:
        self._add(step or self._step or "", f"<p style='color:{color}; margin:4px 0'>"
                                            f"{html.escape(text)}</p>")

    def forget(self, step: str) -> None:
        """The step's facts changed (a new search): its old answers no longer apply."""
        self._threads.pop(step, None)
        self._asked.pop(step, None)
        if self.helper is not None:
            self.helper.forget(step)
        if step == self._step:
            self._render()
            self.refresh_suggestions()

    # -------------------------------------------------------------------- asking
    def _send_input(self) -> None:
        text = self.input.text().strip()
        if text:
            self.ask(text)

    def _ensure_helper(self) -> bool:
        if self.helper is not None:
            return True
        from hcd_core import agent as agent_pkg

        from .assistant_key import api_key

        key, _source = api_key()
        if not key:
            self.key_box.setVisible(True)
            self.resized.emit()
            return False
        try:
            client = agent_pkg.make_client(key)
        except agent_pkg.AgentError as e:
            self._note(str(e), "#c62828")
            return False
        self.helper = StepHelper(client=client, log_path=os.path.join(
            runs_dir(), f"questions_{time.strftime('%Y%m%d_%H%M%S')}.jsonl"))
        self.key_box.setVisible(False)
        return True

    def ask(self, question: str) -> None:
        if self.busy or self._step is None:
            return
        step = self._step
        if not self._ensure_helper():
            self._waiting = (step, question)
            return
        self._waiting = None
        self._asked.setdefault(step, set()).add(question)
        self.input.clear()
        self._add(step, "<p style='margin:8px 0 2px 0; color:#1b5e20'><b>"
                        f"{html.escape(question)}</b></p>")
        self._task = _AskTask(self, step, question, read_state(self.dock, step))
        self._set_busy(True)
        QgsApplication.taskManager().addTask(self._task)

    def _on_key_saved(self) -> None:
        if self._waiting is not None and self._waiting[0] == self._step:
            self.ask(self._waiting[1])
        self.resized.emit()

    def _done(self, task: _AskTask) -> None:
        if task is not self._task:       # stopped, or the panel is gone
            return
        self._task = None
        self._set_busy(False)
        a = task.answer
        if a is None:
            msg = task.error or "no answer"
            hint, bad_key = error_hint(msg)
            if bad_key:
                self.helper = None
                self.key_box.setVisible(True)
            self._note(f"No answer: {msg}.{hint}", "#c62828", task.step)
        elif not a.text and not a.handoff:
            self._note("Claude returned no answer. Try asking again.", "#c77700", task.step)
        else:
            self.helper.remember(task.step, task.question, a.text)
            cut = " <i>(cut short — ask it to continue)</i>" if a.truncated else ""
            self._add(task.step, md_to_html(a.text) + cut)
        self.refresh_suggestions()
        if a is not None and a.handoff and task.step == self._step:
            why = self.dock.take_to_design(task.question)
            if why:
                self._note(why, "#c77700", task.step)

    def stop(self) -> None:
        t, self._task = self._task, None
        if t is not None:
            t.cancel()
            self._set_busy(False)
            self._note("Stopped.", step=t.step)
            self.refresh_suggestions()

    def _set_busy(self, on: bool) -> None:
        self.busy_row.setVisible(on)
        self.ask_btn.setEnabled(not on)
        for q in self.quick.findChildren(QuickReply):
            q.setEnabled(not on)
        self.resized.emit()

    def cleanup(self) -> None:
        t, self._task = self._task, None
        if t is not None:
            t.cancel()

    def transcript(self) -> str:
        """Plain text of this step's thread (used by tests)."""
        return self.view.toPlainText()
