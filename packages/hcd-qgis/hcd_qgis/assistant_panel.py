"""The wizard's last page: **Design with AI** (decision 0014, phase 3).

A chat with Claude about the current study area and search results, plus a checklist of
the proposals it makes. Claude only *proposes*; the planner applies or rejects with the
buttons here. Built on ``agent_console.AssistantSession``, the same session the Python
console uses.

Threading: each message runs in a QgsTask (network + GeoPandas only). Progress events
arrive on the worker thread and cross to the GUI thread through a Qt signal; the reply
arrives on the GUI thread via the task's ``finished``.

Qt5/Qt6 portable (decision 0006): qgis.PyQt imports only, fully scoped enums.
"""
from __future__ import annotations

import html
import re
import traceback

from hcd_core.agent.tools import EDIT_TOOLS
from qgis.core import Qgis, QgsMessageLog
from qgis.PyQt.QtCore import QObject, Qt, pyqtSignal
from qgis.PyQt.QtGui import QFontDatabase
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .key_box import KeyBox

TAG = "HCD assistant"

#: what the progress line says while a tool runs
TOOL_LABELS = {
    "describe_study_area": "Reading the study area",
    "list_parks": "Looking at existing parks",
    "list_candidate_zones": "Looking at candidate zones",
    "find_features": "Finding places",
    "nearby_features": "Looking nearby",
    "get_parcels": "Reading parcels",
    "expansion_options": "Testing park expansions",
    "greenspace_status": "Adding up park area",
    "set_goal": "Setting the goal",
    "access_impact": "Measuring access for residents",
    "propose_park_expansion": "Drawing a park expansion",
    "propose_new_park": "Drawing a new park",
    "propose_zone_merge": "Merging zones",
    "revise_proposal": "Revising a proposal",
    "describe_shape": "Reading the shape",
    "edit_geometry": "Changing the shape",
    "undo_edit": "Taking the edit back",
    "preview_search_settings": "Trying other search settings",
    "proposal_steps": "Reading the GIS steps",
    "withdraw_proposal": "Withdrawing a proposal",
    "list_proposals": "Reviewing proposals",
    "ask_user": "Preparing a question",
    "submit_plan": "Preparing the plan",
}
EXAMPLES = (
    "Increase park area in this community by 10%. Recommend how.",
    "Which existing parks could grow, and by how much?",
    "Turn the best candidate zone into a park.",
    "Split the largest zone into two parks with a 3 m path between them.",
)
ACTION_LABELS = {"expand_park": "Expand", "new_park": "New park", "merge_zones": "Merge",
                 "search_settings": "Settings"}
SETTING_WORDS = {"threshold": ("suitability threshold", ""), "min_zone_ha": ("min. size", " ha"),
                 "road_setback_m": ("road setback", " m"),
                 "building_setback_m": ("building setback", " m"),
                 "min_width_m": ("min. width", " m")}


def settings_label(p) -> str:
    """'Settings: road setback 3 → 5 m'."""
    before = p.params.get("before", {})
    bits = []
    for k, v in p.params.get("changes", {}).items():
        word, unit = SETTING_WORDS.get(k, (k, ""))
        bits.append(f"{word} {before.get(k, 0):g} → {v:g}{unit}")
    head = p.name.split(":")[0] if p.name.startswith("Undo ") else "Settings"
    return f"{head}: " + ", ".join(bits)
STATUS_STYLE = {"pending": "#e65100", "applied": "#2e7d32", "withdrawn": "#999",
                "superseded": "#999"}


def _log(msg: str, level=Qgis.MessageLevel.Info) -> None:
    QgsMessageLog.logMessage(msg, TAG, level)


def error_hint(msg: str) -> tuple[str, bool]:
    """(what to do about a failed request, whether the API key was refused)."""
    low = msg.lower()
    if "authentication" in low or "401" in low or "api key" in low:
        return " The API key was refused: check it, or replace it below.", True
    if "connection" in low:
        return " Check the internet connection, then send again.", False
    if "rate" in low or "429" in low or "overloaded" in low or "529" in low:
        return " The API is busy; wait a moment and send again.", False
    return "", False


def md_to_html(text: str) -> str:
    """The small Markdown subset Claude uses here: paragraphs, '-'/'•'/'1.' lists,
    **bold**, `code`. Everything is escaped first."""
    out, items, para = [], [], []

    def inline(s: str) -> str:
        s = html.escape(s)
        s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
        s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
        return s

    def flush():
        if para:
            out.append("<p style='margin:0 0 6px 0'>" + "<br>".join(inline(x) for x in para)
                       + "</p>")
            para.clear()
        if items:
            out.append("<ul style='margin:0 0 6px 16px; -qt-list-indent:0'>" + "".join(
                f"<li>{inline(x)}</li>" for x in items) + "</ul>")
            items.clear()

    for raw in (text or "").splitlines():
        line = raw.rstrip()
        m = re.match(r"^\s*(?:[-•*]|\d+[.)])\s+(.*)$", line)
        if not line.strip():
            flush()
        elif m:
            if para:
                flush()
            items.append(m.group(1))
        elif line.lstrip().startswith("#"):
            flush()
            out.append(f"<p style='margin:4px 0'><b>{inline(line.lstrip('# '))}</b></p>")
        else:
            if items:
                flush()
            para.append(line.strip())
    flush()
    return "".join(out)


def proposal_detail(p, props) -> str:
    """One proposal in words, for the box under the list."""
    e = html.escape
    st_col = STATUS_STYLE.get(p.status, "#888")
    head = (f"<b>{e(p.proposal_id)}</b> · <span style='color:{st_col}'>{e(p.status)}</span>"
            f" · {e(settings_label(p) if p.action == 'search_settings' else p.name)}")
    lines = [head]
    if p.action == "search_settings":
        pv = p.preview or {}
        b, a = pv.get("before") or {}, pv.get("after") or pv.get("result") or {}
        if a:
            lines.append(f"Candidate zones: <b>{b.get('n_valid_zones', '?')} → "
                         f"{a.get('n_valid_zones', '?')}</b> valid, "
                         f"<b>{b.get('valid_zone_ha', '?')} → {a.get('valid_zone_ha', '?')} "
                         "ha</b>.")
        if p.status == "pending":
            lines.append("Applying re-runs the zone search with these settings (zone ids "
                         "change). <b>Undo</b> puts the earlier settings back.")
        elif p.status == "applied":
            lines.append("In force. <b>Undo</b> re-runs the search with the settings from "
                         "before.")
        elif p.status == "superseded" and p.superseded_by:
            lines.append(f"No longer in force: replaced by {e(p.superseded_by)}.")
        return "<br>".join(lines)
    if p.edit_steps:
        return "<br>".join([head, *_edit_lines(p, props)])
    lines.append(f"Adds <b>{p.area_ha:.3f} ha</b>. "
                 + ("Passes every check." if p.valid else
                    "<span style='color:#c62828'>Fails: " + e("; ".join(p.issues)) + "</span>"))
    if p.revises:
        r = e(p.revises)
        what = {"pending": f": applying it replaces {r}; rejecting it brings {r} back.",
                "applied": f": it replaced {r}. <b>Undo</b> puts it back to pending.",
                }.get(p.status, ".")
        lines.append(f"Revises <b>{r}</b>{what}")
    kids = [q.proposal_id for q in props.values() if q.revises == p.proposal_id
            and q.status in ("pending", "applied")]
    if kids:
        lines.append(f"Revised by <b>{e(', '.join(kids))}</b>.")
    if p.status == "superseded" and p.superseded_by:
        lines.append(f"Set aside for {e(p.superseded_by)}.")
    n_priv = sum(not x.get("public") for x in p.parcels)
    if p.parcels:
        lines.append(f"Uses {len(p.parcels)} parcel(s)"
                     + (f", {n_priv} privately owned (acquirable)" if n_priv else "") + ".")
    if p.rationale:
        lines.append(f"<i>{e(p.rationale)}</i>")
    return "<br>".join(lines)


def _edit_lines(p, props) -> list[str]:
    """What a shape edit did and what to know about it (decision 0020)."""
    e = html.escape
    out = [f"<b>{p.area_ha:.3f} ha</b>. {e(p.params['source'])}: "
           + e("; ".join(w for w, _, _ in p.edit_steps)) + "."]
    if p.concerns:
        out.append("<span style='color:#b85c00'>⚠ " + "<br>⚠ ".join(
            e(c[0].upper() + c[1:]) for c in p.concerns) + "</span>")
    else:
        out.append("Passes every rule.")
    mates = [i for i in p.params.get("group", []) if i != p.proposal_id]
    if p.status == "applied":
        out.append("In the design. <b>Undo</b> brings the earlier shape back"
                   + (f" (together with {e(', '.join(mates))})" if mates else "") + ".")
    elif p.status == "superseded" and p.superseded_by:
        out.append(f"Changed again: now {e(p.superseded_by)}.")
    elif p.status == "withdrawn":
        out.append("Undone.")
    return out


class QuickReply(QLabel):
    """A suggested prompt or an answer option: wraps to the panel width (a QPushButton
    would not, and would force the whole dock wider), sends its text when clicked."""
    chosen = pyqtSignal(str)

    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        self.value = text
        self.setText(html.escape(text))
        self.setWordWrap(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet(
            "QLabel{padding:3px 8px; border:1px solid #90caf9; border-radius:9px; "
            "background:#f3f8fd; color:#0d47a1}"
            "QLabel:hover{background:#e3f2fd}"
            "QLabel:disabled{color:#aaa; border-color:#ddd; background:#fafafa}")

    def mouseReleaseEvent(self, e):
        if self.isEnabled() and e.button() == Qt.MouseButton.LeftButton:
            self.chosen.emit(self.value)
        super().mouseReleaseEvent(e)

    def click(self) -> None:
        if self.isEnabled():
            self.chosen.emit(self.value)


class _Bridge(QObject):
    """Carries worker-thread progress events to the GUI thread (queued connection)."""
    event = pyqtSignal(str, object)


class AssistantPanel(QWidget):
    def __init__(self, dock, parent=None):
        super().__init__(parent)
        self.dock = dock
        self.session = None
        self._signature = None
        self._keep = None                 # the session a new conversation carries on from
        self._told: str | None = None     # the selection Claude was last told about
        self._bridge = _Bridge()
        self._bridge.event.connect(self._on_event)
        self._build()

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 4, 8, 8)
        intro = QLabel("Tell Claude what to change, in plain words. It <b>reshapes</b> zones "
                       "and parks right away (you can Undo), and <b>proposes</b> new parks "
                       "and plans for you to apply.")
        intro.setWordWrap(True)
        intro.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(intro)

        # --- API key (shown only when no key is found)
        self.key_box = KeyBox()
        self.key_box.saved.connect(
            lambda: self.reset("Key saved in the QGIS authentication database."))
        self.key_box.failed.connect(lambda: self._note(
            "Could not save the key (was the QGIS master password entered?).", "#c62828"))
        v.addWidget(self.key_box)

        # --- status
        self.status_lbl = self._small("", "palette(text)")
        v.addWidget(self.status_lbl)

        # --- conversation
        self.chat = QTextBrowser()
        self.chat.setOpenLinks(False)
        self.chat.setMinimumHeight(230)
        # explicit colours: QGIS's dark theme would otherwise draw light text on white
        self.chat.setStyleSheet("QTextBrowser{background:#fbfbfb; color:#1f1f1f; "
                                "border:1px solid #ddd}")
        v.addWidget(self.chat, 2)

        # --- quick replies: example prompts, or the options of Claude's question
        self.quick = QWidget()
        self.quick_v = QVBoxLayout(self.quick)
        self.quick_v.setContentsMargins(0, 0, 0, 0)
        self.quick_v.setSpacing(3)
        v.addWidget(self.quick)

        # --- progress
        prow = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setMaximumHeight(8)
        self.progress.setTextVisible(False)
        self.progress_lbl = self._small("", "#185fa5")
        prow.addWidget(self.progress_lbl, 1)
        prow.addWidget(self.progress)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setToolTip("Stop waiting for this reply")
        self.stop_btn.clicked.connect(self._stop)
        prow.addWidget(self.stop_btn)
        self.progress_row = QWidget()
        self.progress_row.setLayout(prow)
        prow.setContentsMargins(0, 0, 0, 0)
        self.progress_row.setVisible(False)
        v.addWidget(self.progress_row)

        # --- input
        irow = QHBoxLayout()
        self.input = QLineEdit()
        self.input.setPlaceholderText("e.g. Pull the Fitch St side of Z04 in 8 m")
        self.input.returnPressed.connect(self._send_input)
        self.send_btn = QPushButton("Send")
        self.send_btn.setStyleSheet("QPushButton{background:#2e7d32; color:white; "
                                    "font-weight:bold; padding:4px 12px}"
                                    "QPushButton:disabled{background:#c8c8c8}")
        self.send_btn.clicked.connect(self._send_input)
        irow.addWidget(self.input, 1)
        irow.addWidget(self.send_btn)
        v.addLayout(irow)

        # --- proposals
        g = QGroupBox("Proposals")
        gv = QVBoxLayout(g)
        gv.addWidget(self._small("Tick proposals, then <b>Apply</b>. Applied ones and "
                                 "shape edits are in the <b>HCD design</b> layer; your study "
                                 "data is never changed. Click a row to see it on the map; double-click it "
                                 "for its QGIS script.", "#5c9bd6"))
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["", "ID", "What", "ha", "Checks"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        for i in (0, 1, 3, 4):
            hh.setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.setMinimumHeight(120)
        self.table.setMinimumWidth(0)
        self.table.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.itemSelectionChanged.connect(self._zoom_to_selected)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.table.itemSelectionChanged.connect(self._show_detail)
        self.table.cellDoubleClicked.connect(lambda *_: self._show_script())
        gv.addWidget(self.table)
        # what the selected proposal is, in words (revision links, settings before/after)
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.TextFormat.RichText)
        self.detail.setStyleSheet("QLabel{font-size:12px; padding:4px 6px; "
                                  "border:1px solid palette(mid); border-radius:3px}")
        self.detail.setVisible(False)
        gv.addWidget(self.detail)
        brow = QHBoxLayout()
        self.apply_btn = QPushButton("Apply")
        self.apply_btn.setToolTip("Apply the ticked proposals")
        self.apply_btn.clicked.connect(self._apply_checked)
        self.reject_btn = QPushButton("Reject")
        self.reject_btn.setToolTip("Reject the ticked proposals (or a selected one that "
                                   "fails the checks)")
        self.reject_btn.clicked.connect(self._reject_checked)
        self.undo_btn = QPushButton("Undo")
        self.undo_btn.setToolTip("Undo the selected applied proposal or shape edit: anything "
                                 "it replaced comes back")
        self.undo_btn.clicked.connect(self._undo_selected)
        self.script_btn = QPushButton("Script…")
        self.script_btn.setToolTip("Show a proposal as a QGIS Processing script: the steps in "
                                   "plain words, and the code to run, copy or save")
        self.script_btn.clicked.connect(self._show_script)
        self.show_done = QCheckBox("Show all")
        self.show_done.setToolTip("Also list applied, rejected and replaced proposals")
        self.show_done.setChecked(True)
        self.show_done.toggled.connect(self._fill_table)
        brow.addWidget(self.apply_btn)
        brow.addWidget(self.reject_btn)
        brow.addWidget(self.undo_btn)
        brow.addStretch(1)
        gv.addLayout(brow)
        brow2 = QHBoxLayout()
        brow2.addWidget(self.show_done)
        brow2.addStretch(1)
        brow2.addWidget(self.script_btn)
        gv.addLayout(brow2)
        v.addWidget(g, 1)

        # --- footer
        frow = QHBoxLayout()
        self.new_btn = QPushButton("New conversation")
        self.new_btn.clicked.connect(lambda: self.reset(
            "Started a new conversation. The design stays as it is.", keep_design=True))
        self.save_btn = QPushButton("Save design…")
        self.save_btn.setToolTip("Write the applied proposals to a GeoPackage, plus a QGIS "
                                 "script that rebuilds them, and the session log")
        self.save_btn.clicked.connect(self._save_design)
        frow.addWidget(self.new_btn)
        frow.addStretch(1)
        frow.addWidget(self.save_btn)
        v.addLayout(frow)
        self.usage_lbl = self._small("")
        v.addWidget(self.usage_lbl)
        v.addWidget(self._small(
            "Requests go to Anthropic's Claude API and include summaries of this study area "
            "(parks, zones, parcel addresses and owners)."))
        self._set_quick(EXAMPLES, examples=True)
        self._update_buttons()

    @staticmethod
    def _small(text: str = "", color: str = "#888") -> QLabel:
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        lbl.setTextFormat(Qt.TextFormat.RichText)
        lbl.setStyleSheet(f"color:{color}; font-size:12px")
        return lbl

    # ------------------------------------------------------------- lifecycle
    def _current_signature(self):
        ctx = self.dock.ctx
        z = self.dock._live(self.dock.zones_layer) if hasattr(self.dock, "_live") else \
            self.dock.zones_layer
        return (id(ctx), getattr(ctx, "study_area_key", None), z.id() if z is not None else None)

    def on_enter(self) -> None:
        """Wizard page shown: make sure the session matches the dock's current state."""
        if self.dock.ctx is None:
            self.status_lbl.setText("Load a city first (step 1).")
            self._update_buttons()
            return
        sig = self._current_signature()
        if self.session is not None and sig != self._signature:
            self.reset("The study area or the search results changed, so this is a new "
                       "conversation.")
        elif self.session is None:
            self._ensure_session()
        self._refresh_status()
        self._update_buttons()
        if self.session is not None and not self.session.busy:
            self.input.setFocus()

    def _ensure_session(self) -> bool:
        if self.session is not None:
            return True
        from hcd_core.agent import AgentError

        from .agent_console import AssistantSession
        from .assistant_key import api_key
        from .dock import DEV_FEATURES

        if not getattr(self.dock.ctx, "is_community", True) and not DEV_FEATURES:
            # held back in v0.1 (decision 0016): city-wide dry runs take ~30 s
            self._note("Design with AI works on a community, not the whole city. Go back "
                       "to step 2 (Study area), choose <b>A community</b>, and search again.",
                       "#c77700")
            return False
        key, source = api_key()
        if not key:
            self.key_box.setVisible(True)
            self._note("Add a Claude API key above to start.")
            return False
        try:
            self.session = AssistantSession(
                self.dock, api_key=key, quiet=True, on_reply=self._on_reply,
                on_error=self._on_error, keep=self._keep,
                on_event=lambda k, d: self._bridge.event.emit(k, d))
            if self._keep is not None:
                self._keep = None
                self.session._refresh_layers()
        except (AgentError, RuntimeError) as e:
            self._note(f"Could not start the assistant: {html.escape(str(e))}", "#c62828")
            return False
        except Exception:  # noqa: BLE001
            _log(traceback.format_exc(), Qgis.MessageLevel.Critical)
            self._note("Could not start the assistant (see Log Messages ▸ HCD assistant).",
                       "#c62828")
            return False
        self.key_box.setVisible(False)
        self._signature = self._current_signature()
        ws = self.session.ws
        nz = 0 if ws.zones is None else int(ws.zones["valid"].astype(bool).sum())
        hint = "" if ws.zones is not None else (
            " No zone search yet, so there are no candidate zones; run a search (step 7) "
            "for those.")
        self._note(f"Ready on <b>{html.escape(ws.area.label)}</b>: {len(ws.parks)} parks, "
                   f"{nz} valid candidate zones. Key from the {source}.{hint}")
        return True

    def reset(self, why: str = "", keep_design: bool = False) -> None:
        """A new conversation. ``keep_design``: what is applied stays in the design and
        Claude is told about it; suggestions not applied are dropped."""
        old = self.session
        if old is not None:
            old.cancel()
        # only while the study area, the results and the rules are still the same
        self._keep = old if (keep_design and old is not None
                             and self._signature == self._current_signature()
                             and old.ws.params == self.dock.params()) else None
        if self._keep is not None:
            for p in list(old.ws.proposals.values()):
                if p.status == "pending":
                    old.ws.withdraw(p.proposal_id)
        if self._keep is None and hasattr(self.dock, "show_edited_zones"):
            self.dock.show_edited_zones({})       # the search's zones are drawn again
        self._told = None
        self.session = None
        self._signature = None
        self.chat.clear()
        self.table.setRowCount(0)
        self._busy(False)
        self._set_quick(EXAMPLES, examples=True)
        if why:
            self._note(why)
        if self.dock.ctx is not None:
            self._ensure_session()
        self._fill_table()
        self._refresh_status()
        self._update_buttons()

    def cleanup(self) -> None:
        if self.session is not None:
            self.session.cancel()
        try:
            self._bridge.event.disconnect(self._on_event)
        except (TypeError, RuntimeError):
            pass

    # --------------------------------------------------------------- talking
    def _send_input(self) -> None:
        text = self.input.text().strip()
        if text:
            self.send(text)

    def send(self, text: str) -> None:
        if not self._ensure_session() or self.session.busy:
            return
        self.input.clear()
        self._bubble("You", html.escape(text), "#e3f2fd")
        self._set_quick(())
        sel = self._selected_shape()
        if sel and sel != self._told:
            self.session.agent.tell(f"Selected on the map: {sel}")
            self._told = sel
        self.session.ask(text)            # starts the task, so the session is now busy
        self._busy(True, "Thinking…")

    def _on_reply(self, r) -> None:
        self._busy(False)
        body = md_to_html(r.text) or "<i>(no reply)</i>"
        n_tools = len(r.tool_calls)
        meta = f"{r.seconds:g} s · {n_tools} tool call{'s' if n_tools != 1 else ''}"
        errs = [t for t in r.tool_calls if not t["ok"]]
        if errs:
            meta += f" · {len(errs)} corrected"
        self._bubble("Claude", body, "#ffffff", meta)
        if r.plan:
            n = len(r.plan["proposal_ids"])
            ids = ", ".join(r.plan["proposal_ids"])
            self._note(f"<b>Plan ready:</b> {html.escape(ids)} {'is' if n == 1 else 'are'} "
                       "ticked below. "
                       "Review them, then press <b>Apply</b>.", "#2e7d32")
        if r.stop_reason == "max_tool_rounds":
            self._note("Claude stopped after many steps. Say “continue” to let it finish.",
                       "#c77700")
        if r.question:
            self._set_quick(r.question.get("options") or ())
        else:
            self._set_quick(())
            if r.edits:
                self._offer_undo(r.edits[-1])
        ids = (r.plan or {}).get("proposal_ids", r.new_proposals)
        self._fill_table(plan_ids=ids, focus=(r.edits or r.new_proposals or ids or [None])[-1])
        self._refresh_status()
        self._update_buttons()
        if not r.question:
            self.input.setFocus()

    def _on_error(self, msg: str) -> None:
        self._busy(False)
        hint, bad_key = error_hint(msg)
        if bad_key:
            self.key_box.setVisible(True)
        if self.session is not None:      # an edit made before the failure is in the design
            self.session._refresh_layers()
            self._fill_table()
            self._refresh_status()
        self._note(f"<b>Request failed:</b> {html.escape(msg)}.{hint}", "#c62828")
        self._update_buttons()

    def _on_event(self, kind: str, data) -> None:  # GUI thread (queued from the worker)
        if kind == "tool_start" and self.session is not None and self.session.busy:
            self.progress_lbl.setText(TOOL_LABELS.get(data.get("name"), "Working") + "…")
            # the tool itself runs on this thread next and may take a moment (a settings
            # dry run): paint the label now, or it would only show afterwards
            self.progress_row.repaint()
        elif (kind == "tool_end" and data.get("ok") and data.get("name") in EDIT_TOOLS
              and self.session is not None and self.session.busy):
            # the shape changes on the map now, not when the reply has been written
            self.session._refresh_layers()
            if data.get("new"):
                self._show_change(data["new"])
        elif (kind == "request" and self.session is not None and self.session.busy
              and data.get("n", 1) > 1):
            self.progress_lbl.setText("Thinking…")

    def _show_change(self, ids) -> None:
        """Move the map only if the changed shape is out of view or too small to see."""
        from qgis.core import (
            QgsCoordinateReferenceSystem,
            QgsCoordinateTransform,
            QgsProject,
            QgsRectangle,
        )

        ws, canvas = self.session.ws, self.dock.iface.mapCanvas()
        gs = [ws.proposals[i].geometry for i in ids]
        old = self.session.shape_before(ws.proposals[ids[0]])
        b = [g.bounds for g in [*gs, old] if g is not None and not g.is_empty]
        if not b:
            return
        r = QgsRectangle(min(x[0] for x in b), min(x[1] for x in b), max(x[2] for x in b),
                         max(x[3] for x in b))
        try:
            r = QgsCoordinateTransform(
                QgsCoordinateReferenceSystem(str(ws.crs)),
                canvas.mapSettings().destinationCrs(),
                QgsProject.instance()).transformBoundingBox(r)
            view = canvas.extent()
            if view.contains(r) and max(r.width(), r.height()) > 0.12 * view.height():
                return
            r.scale(2.2)
            canvas.setExtent(r)
            canvas.refresh()
        except Exception as e:  # noqa: BLE001 — moving the map is a convenience
            _log(f"zoom failed: {e!r}", Qgis.MessageLevel.Warning)

    def _selected_shape(self) -> str | None:
        """What "this" means: the selected row here, else the zone selected on the map."""
        pid = self._selected_pid()
        p = self.session.ws.proposals.get(pid) if pid else None
        if p is not None and p.status in ("pending", "applied") and p.geometry is not None:
            return pid
        lyr = self.dock._live(self.dock.zones_layer) if hasattr(self.dock, "_live") else None
        if lyr is not None and lyr.selectedFeatureCount() == 1:
            return str(lyr.selectedFeatures()[0]["zone_id"])
        return None

    def _stop(self) -> None:
        # The request keeps running on the worker and would still change this session,
        # so stopping means a fresh conversation (applied proposals stay on the map).
        self.reset("Stopped. This is a new conversation; the design stays as it is.",
                   keep_design=True)

    # ------------------------------------------------------------- proposals
    def _fill_table(self, *_, plan_ids=None, focus=None) -> None:
        """``focus``: a proposal id to select afterwards (else the selection is kept)."""
        if self.session is None:
            self.table.setRowCount(0)
            self._show_detail()
            return
        if focus is None:
            focus = self._selected_pid()
        keep = set(self._checked_ids()) if plan_ids is None else set(plan_ids)
        props = [p for p in self.session.ws.proposals.values()
                 if p.status == "pending" or self.show_done.isChecked()]
        self.table.setRowCount(len(props))
        for r, p in enumerate(props):
            chk = QTableWidgetItem()
            settings = p.action == "search_settings"
            if p.status == "pending" and p.valid and (p.geometry is not None or settings):
                chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
                             | Qt.ItemFlag.ItemIsSelectable)
                chk.setCheckState(Qt.CheckState.Checked if p.proposal_id in keep
                                  else Qt.CheckState.Unchecked)
            else:
                # the validation gate is a hard block (SOW R4): failing proposals can be
                # inspected and rejected, never applied
                chk.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                if p.status == "pending":
                    chk.setToolTip("Fails the checks, so it can't be applied")
            chk.setData(Qt.ItemDataRole.UserRole, p.proposal_id)
            self.table.setItem(r, 0, chk)
            idi = QTableWidgetItem(p.proposal_id)
            idi.setForeground(_color(STATUS_STYLE.get(p.status, "#444")))
            idi.setToolTip(p.status)
            self.table.setItem(r, 1, idi)
            label = ACTION_LABELS.get(p.action, p.action)
            if settings:
                what = settings_label(p)
            elif p.edit_steps or p.name.lower().startswith(("expand", "new park", "merged")):
                what = p.name
            else:
                what = f"{label}: {p.name}"
            if p.revises:
                what = f"↳ {p.revises}: {what}"
            if p.edit_steps:
                what += {"applied": "", "withdrawn": " (undone)"}.get(
                    p.status, f" (now {p.superseded_by})")
            elif p.status != "pending":
                what += f" ({p.status}" + (f" by {p.superseded_by}" if p.status == "superseded"
                                           and p.superseded_by else "") + ")"
            wi = QTableWidgetItem(what)
            tip = [p.rationale] if p.rationale else []
            if p.revises and not p.edit_steps:
                tip.append(f"replaces {p.revises} when applied")
            if settings:
                tip.append("Applying re-runs the zone search with these settings; candidate "
                           "zones and their ids change.")
            tip += p.notes
            n_priv = sum(not x.get("public") for x in p.parcels)
            if n_priv:
                tip.append(f"uses {n_priv} private parcel(s)")
            wi.setToolTip("\n".join(tip))
            self.table.setItem(r, 2, wi)
            if settings:
                pv = p.preview or {}
                b, a = pv.get("before") or {}, pv.get("after") or pv.get("result") or {}
                self.table.setItem(r, 3, QTableWidgetItem("—"))
                ci = QTableWidgetItem(f"{b.get('n_valid_zones', '?')} → "
                                      f"{a.get('n_valid_zones', '?')} zones" if a else
                                      "not previewed")
                ci.setToolTip(f"valid candidate zones: {b.get('valid_zone_ha', '?')} → "
                              f"{a.get('valid_zone_ha', '?')} ha" if a else
                              "applying re-runs the search")
                self.table.setItem(r, 4, ci)
                continue
            self.table.setItem(r, 3, QTableWidgetItem(f"{p.area_ha:.2f}"))
            mark = "⚠ " if p.edit_steps else "✗ "       # an edit is done all the same
            ci = QTableWidgetItem("✓" if p.valid else mark + (p.issues[0].split(" (")[0]
                                                              if p.issues else "fails"))
            ci.setForeground(_color("#2e7d32" if p.valid else
                                    "#b85c00" if p.edit_steps else "#c62828"))
            ci.setToolTip("\n".join(p.concerns or p.issues) or "passes every rule")
            self.table.setItem(r, 4, ci)
        if focus is not None:
            self._select(focus)
        self._update_buttons()
        self._show_detail()

    def _checked_ids(self) -> list[str]:
        out = []
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            if it is not None and it.checkState() == Qt.CheckState.Checked:
                out.append(it.data(Qt.ItemDataRole.UserRole))
        return out

    def _apply_checked(self) -> None:
        ids = self._checked_ids()
        if not ids or self.session is None or self.session.busy:
            return
        props = self.session.ws.proposals
        ids = [i for i in ids if props[i].valid]
        settings = [i for i in ids if props[i].action == "search_settings"]
        if len(settings) > 1:
            self._note("Tick one settings proposal at a time: each one re-runs the search.",
                       "#c77700")
            return
        if settings:   # before apply: a search that cannot start reports back at once
            self._busy(True, "Re-running the zone search with the new settings…")
        done = self.session.apply(*ids, on_settings_done=self._settings_done)
        if done or not settings:
            self._note(f"You applied {', '.join(done)}." if done else "Nothing was applied.",
                       "#2e7d32")
        self._fill_table(plan_ids=())
        self._refresh_status()

    def _settings_done(self, ok: bool, msg: str) -> None:
        self._busy(False)
        if ok:
            # the zones layer is new, but this is still the same conversation
            self._signature = self._current_signature()
        self._note(html.escape(msg) + (" Claude will be told when you send your next "
                                       "message." if ok else ""),
                   "#2e7d32" if ok else "#c62828")
        self._fill_table(plan_ids=())
        self._refresh_status()

    def _select(self, pid: str) -> None:
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            if it is not None and it.data(Qt.ItemDataRole.UserRole) == pid:
                self.table.blockSignals(True)
                self.table.selectRow(r)
                self.table.blockSignals(False)
                self.table.scrollToItem(it)
                return

    def _script_target(self) -> str | None:
        """The proposal Script… opens: the selected one, else the newest with land."""
        if self.session is None:
            return None
        props = self.session.ws.proposals
        pid = self._selected_pid()
        if pid is not None:
            return pid if props.get(pid) is not None and props[pid].geometry is not None \
                else None
        live = [p for p in props.values() if p.geometry is not None
                and p.status in ("pending", "applied")]
        return live[-1].proposal_id if live else None

    def _show_detail(self) -> None:
        pid = self._selected_pid()
        p = self.session.ws.proposals.get(pid) if (pid and self.session) else None
        if p is None:
            self.detail.setVisible(False)
            return
        self.detail.setText(proposal_detail(p, self.session.ws.proposals))
        self.detail.setVisible(True)

    def _offer_undo(self, pid: str) -> None:
        b = QuickReply("↩ Undo this change")
        b.chosen.connect(lambda *_: self._undo(pid))
        self.quick_v.addWidget(b)
        self.quick.setVisible(True)

    def _undo_selected(self) -> None:
        self._undo(self._selected_pid())

    def _undo(self, pid: str | None) -> None:
        if pid is None or self.session is None or self.session.busy:
            return
        p = self.session.ws.proposals[pid]
        if p.status != "applied":
            return
        if p.action == "search_settings":
            self._busy(True, "Re-running the zone search with the earlier settings…")
        before = {k: q.status for k, q in self.session.ws.proposals.items()}
        try:
            done = self.session.undo(pid, on_settings_done=self._settings_done)
        except Exception as e:  # noqa: BLE001
            self._busy(False)
            _log(traceback.format_exc(), Qgis.MessageLevel.Critical)
            self._note(f"Could not undo {pid}: {html.escape(str(e))}", "#c62828")
            return
        if p.action != "search_settings":
            back = [k for k, q in self.session.ws.proposals.items()
                    if before.get(k) == "superseded" and q.status in ("pending", "applied")]
            if p.edit_steps:
                self._note(f"You undid the change ({', '.join(done)}): "
                           f"{(back or [p.params['source']])[0]} has its earlier shape again.",
                           "#c77700")
                self._set_quick(())
                self._fill_table(plan_ids=(), focus=(back or [None])[0])
                self._refresh_status()
                return
            self._note(f"You undid {', '.join(done)}: it is pending again"
                       + (f", and {', '.join(back)} is back on the map" if back else "")
                       + ".", "#c77700")
            self._fill_table(plan_ids=(), focus=pid)
            self._refresh_status()

    def _selected_pid(self) -> str | None:
        rows = sorted({i.row() for i in self.table.selectedItems()})
        if not rows or self.session is None:
            return None
        it = self.table.item(rows[0], 0)
        return it.data(Qt.ItemDataRole.UserRole) if it is not None else None

    def _show_script(self) -> None:
        pid = self._script_target()
        if pid is None:
            self._note("No proposal with land to show as a script yet.", "#c77700")
            return
        p = self.session.ws.proposals.get(pid)
        if p is None or p.geometry is None:
            self._note(f"{pid} has no land, so there is no script.", "#c77700")
            return
        try:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            check = self.session.check_script(pid)
        except Exception as e:  # noqa: BLE001
            _log(traceback.format_exc(), Qgis.MessageLevel.Critical)
            self._note(f"Could not build the script for {pid}: <code>"
                       f"{html.escape(type(e).__name__ + ': ' + str(e))[:300]}</code> (full "
                       "trace: View ▸ Panels ▸ Log Messages ▸ HCD assistant).", "#c62828")
            return
        finally:
            QApplication.restoreOverrideCursor()
        self._script_dialog = ScriptDialog(self, pid, check, p)
        self._script_dialog.show()

    def _reject_checked(self) -> None:
        ids = self._checked_ids() or self._selected_failing()
        if not ids or self.session is None or self.session.busy:
            return
        props = self.session.ws.proposals
        before = {k: q.status for k, q in props.items()}
        self.session.reject(*ids)
        back = [k for k, q in props.items()
                if before[k] == "superseded" and q.status == "pending"]
        self._note(f"You rejected {', '.join(ids)}."
                   + (f" {', '.join(back)}, which it would have replaced, is pending again."
                      if back else ""), "#c77700")
        self._fill_table(plan_ids=(), focus=(back or [None])[0])
        self._refresh_status()

    def _selected_failing(self) -> list[str]:
        """Failing proposals have no tick box; Reject acts on the selected rows instead."""
        out = []
        for r in sorted({i.row() for i in self.table.selectedItems()}):
            pid = self.table.item(r, 0).data(Qt.ItemDataRole.UserRole)
            p = self.session.ws.proposals.get(pid)
            if p is not None and p.status == "pending" and not p.valid:
                out.append(pid)
        return out

    def _zoom_to_selected(self) -> None:
        if self.session is None:
            return
        rows = {i.row() for i in self.table.selectedItems()}
        if not rows:
            return
        pid = self.table.item(min(rows), 0).data(Qt.ItemDataRole.UserRole)
        p = self.session.ws.proposals.get(pid)
        if p is None or p.geometry is None:
            return
        lyr = self.session.design_layer if p.status == "applied" else self.session.pending_layer
        ids = [f.id() for f in lyr.getFeatures() if f["proposal_id"] == pid]
        if not ids:
            return
        lyr.selectByIds(ids)
        try:
            self.dock.iface.mapCanvas().zoomToSelected(lyr)
            self.dock.iface.mapCanvas().zoomScale(
                max(self.dock.iface.mapCanvas().scale() * 1.6, 2500))
        except Exception as e:  # noqa: BLE001 — zooming is a convenience
            _log(f"zoom failed: {e!r}", Qgis.MessageLevel.Warning)

    def _save_design(self) -> None:
        if self.session is None:
            return
        if not any(p.status == "applied" for p in self.session.ws.proposals.values()):
            self._note("Nothing applied yet: apply proposals first, then save.", "#c77700")
            return
        try:
            path = self.session.save()
        except Exception:  # noqa: BLE001
            _log(traceback.format_exc(), Qgis.MessageLevel.Critical)
            self._note("Could not save the design (see Log Messages ▸ HCD assistant).",
                       "#c62828")
            return
        self._note(f"Saved <code>{html.escape(path)}</code>. Beside it: <code>_qgis.py</code>, "
                   "a QGIS Processing script that rebuilds the applied proposals from "
                   "<code>_inputs.gpkg</code>, and the session log at "
                   f"<code>{html.escape(self.session.log_path)}</code>.", "#2e7d32")
        self.dock.iface.messageBar().pushMessage(TAG, f"Design saved to {path}",
                                                 level=Qgis.MessageLevel.Success, duration=6)

    # ---------------------------------------------------------------- helpers
    def _busy(self, on: bool, label: str = "") -> None:
        self.progress_row.setVisible(on)
        self.progress_lbl.setText(label)
        w = getattr(self.dock, "wizard", None)
        if w is not None:
            w.busy = on          # no switching study area mid-reply
            w.refresh()
        self._update_buttons()

    def _update_buttons(self) -> None:
        ready = self.session is not None
        busy = ready and self.session.busy
        self.send_btn.setEnabled(ready and not busy)
        self.input.setEnabled(ready and not busy)
        any_pending = ready and any(p.status == "pending"
                                    for p in self.session.ws.proposals.values())
        self.apply_btn.setEnabled(any_pending and not busy)
        self.reject_btn.setEnabled(any_pending and not busy)
        pid = self._selected_pid() if ready else None
        sel = self.session.ws.proposals.get(pid) if pid else None
        target = self._script_target() if ready else None
        self.script_btn.setEnabled(target is not None and not busy)
        self.script_btn.setText(f"Script ({target})…" if target else "Script…")
        self.undo_btn.setEnabled(sel is not None and sel.status == "applied" and not busy)
        self.save_btn.setEnabled(ready and not busy)
        self.new_btn.setEnabled(ready or self.dock.ctx is not None)
        for b in self.quick.findChildren(QuickReply):
            b.setEnabled(ready and not busy)

    def _refresh_status(self) -> None:
        if self.session is None:
            self.usage_lbl.setText("")
            return
        s = self.session.ws.status()
        line = (f"Parks <b>{s['baseline_park_ha']:.2f} ha</b> · applied "
                f"<b style='color:#2e7d32'>+{s['applied_added_ha']:.2f} ha</b> "
                f"({s['pct_change_applied'] or 0:g}%) · pending "
                f"<span style='color:#e65100'>+{s['pending_added_ha']:.2f} ha</span>")
        g = s.get("goal")
        if g:
            done = s["applied_added_ha"] >= g["target_added_ha"]
            line += (f" · goal +{g['target_added_ha']:.2f} ha "
                     + ("<b style='color:#2e7d32'>met</b>" if done else "not met yet"))
        self.status_lbl.setText(line)
        a = self.session.agent
        u = a.usage
        if a.n_requests:
            n_in = (u["input_tokens"] + u["cache_read_input_tokens"]
                    + u["cache_creation_input_tokens"])
            self.usage_lbl.setText(
                f"{a.n_requests} API requests · {n_in:,} input tokens "
                f"({u['cache_read_input_tokens']:,} cached) · {u['output_tokens']:,} output")

    def _set_quick(self, options, examples: bool = False) -> None:
        while self.quick_v.count():
            it = self.quick_v.takeAt(0)
            if it.widget() is not None:
                it.widget().deleteLater()
        if not options:
            self.quick.setVisible(False)
            return
        if examples:
            self.quick_v.addWidget(self._small("Try:"))
        for o in options:
            b = QuickReply(o)
            b.chosen.connect(self.send)
            self.quick_v.addWidget(b)
        self.quick.setVisible(True)
        self._update_buttons()

    def _bubble(self, who: str, body_html: str, bg: str, meta: str = "") -> None:
        meta_html = f"<div style='color:#999; font-size:11px'>{html.escape(meta)}</div>" \
            if meta else ""
        self.chat.append(
            f"<table width='100%' cellspacing='0' cellpadding='6' style='margin:2px 0'>"
            f"<tr><td style='background:{bg}; border:1px solid #e0e0e0'>"
            f"<div style='font-size:11px; color:#777'><b>{html.escape(who)}</b></div>"
            f"{body_html}{meta_html}</td></tr></table>")
        self._scroll_down()

    def _note(self, html_text: str, color: str = "#666") -> None:
        self.chat.append(f"<div style='color:{color}; font-size:12px; margin:2px 0'>"
                         f"{html_text}</div>")
        self._scroll_down()

    def _scroll_down(self) -> None:
        sb = self.chat.verticalScrollBar()
        sb.setValue(sb.maximum())

    def transcript(self) -> str:
        """Plain text of the conversation (used by tests)."""
        return self.chat.toPlainText()


class ScriptDialog(QDialog):
    """A proposal as a QGIS Processing script (decisions 0015, 0016). Two tabs: the steps
    in plain words, and the Python. **Run in QGIS** adds the result to the group
    *HCD scripts* and says whether QGIS drew the same shape as HCD; **Save as…** writes
    the script with a copy of its input data beside it, so it also runs on its own."""

    def __init__(self, panel, pid: str, check: dict, proposal=None):
        super().__init__(panel)
        self.panel, self.pid, self.text = panel, pid, check["script"]
        self.inputs = check["inputs"]
        name = proposal.name if proposal is not None else ""
        self.setWindowTitle(f"QGIS script · {pid} {name}".strip())
        self.resize(780, 660)
        v = QVBoxLayout(self)
        outline = check.get("outline") or {}
        head = QLabel(
            f"<b>{html.escape(pid)} · {html.escape(name)}</b> "
            f"({check['hcd_ha']:.3f} ha)<br>{html.escape(outline.get('headline', ''))}")
        head.setWordWrap(True)
        head.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(head)
        ok = check["matches"]
        chk = QLabel(
            "<span style='color:#2e7d32'><b>✓ Checked</b></span> — "
            + (f"these {check['n_steps']} standard Processing steps redraw"
               if check['n_steps'] != 1 else "this standard Processing step redraws")
            + f" exactly what HCD drew ({check['difference_m2']:.1f} m² apart)." if ok else
            f"<span style='color:#c62828'><b>Check failed</b></span> — the steps give "
            f"{check['script_ha']:.3f} ha but HCD drew {check['hcd_ha']:.3f} ha "
            f"({check['difference_m2']:.0f} m² apart). Please report this.")
        chk.setWordWrap(True)
        chk.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(chk)

        tabs = QTabWidget()
        steps = QTextBrowser()
        rows = "".join(
            f"<tr><td style='color:#888; padding-right:6px' valign='top'>{st['n']}.</td>"
            f"<td>{html.escape(st['text'])} <span style='color:#888'>· "
            f"<code>{html.escape(st['alg'])}</code></span></td></tr>"
            for st in outline.get("steps", []))
        steps.setHtml(f"<table cellspacing='0' cellpadding='2'>{rows}</table>")
        tabs.addTab(steps, f"Steps ({len(outline.get('steps', []))})")
        self.view = QPlainTextEdit(self.text)
        self.view.setReadOnly(True)
        self.view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.view.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        tabs.addTab(self.view, "Python script")
        v.addWidget(tabs, 1)

        how = QLabel(
            "<b>Run in QGIS</b> runs these steps with QGIS's own Processing tools and adds the "
            "result (dashed magenta) to the layer group <b>HCD scripts</b>, so you can compare "
            "it with the proposal. <b>Save as…</b> writes the script and a copy of its input "
            "data side by side; open the .py in <i>Plugins ▸ Python Console ▸ Show Editor</i> "
            "and press Run to redraw it without HCD.")
        how.setWordWrap(True)
        how.setTextFormat(Qt.TextFormat.RichText)
        how.setStyleSheet("color:#888; font-size:12px")
        v.addWidget(how)
        self.result_lbl = QLabel("")
        self.result_lbl.setWordWrap(True)
        self.result_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.result_lbl.setVisible(False)
        v.addWidget(self.result_lbl)

        row = QHBoxLayout()
        self.run_btn = QPushButton("Run in QGIS")
        self.run_btn.setDefault(True)
        self.run_btn.setStyleSheet("QPushButton{background:#2e7d32; color:white; "
                                   "font-weight:bold; padding:4px 12px}")
        self.run_btn.clicked.connect(self._run)
        row.addWidget(self.run_btn)
        for label, slot in (("Save as…", self._save), ("Copy", self._copy)):
            b = QPushButton(label)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        v.addLayout(row)

    def _say(self, html_text: str) -> None:
        self.result_lbl.setText(html_text)
        self.result_lbl.setVisible(True)

    def _copy(self) -> None:
        QApplication.clipboard().setText(self.text)
        self._say("Copied the script to the clipboard. It reads its input data from "
                  f"<code>{html.escape(self.inputs)}</code>.")

    def _save(self) -> None:
        import os
        import shutil

        from .qgis_io import runs_dir

        path, _ = QFileDialog.getSaveFileName(
            self, "Save script", os.path.join(runs_dir(), f"hcd_{self.pid}.py"),
            "Python (*.py)")
        if not path:
            return
        if not path.endswith(".py"):
            path += ".py"
        try:
            inputs = path[:-3] + "_inputs.gpkg"
            shutil.copyfile(self.inputs, inputs)
            text = self.text.replace(f"INPUTS = {self.inputs!r}", f"INPUTS = {inputs!r}")
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        except OSError as e:
            self._say(f"<span style='color:#c62828'>Could not save: {html.escape(str(e))}"
                      "</span>")
            return
        self._say(f"Saved <code>{html.escape(path)}</code> and its data "
                  f"<code>{html.escape(os.path.basename(inputs))}</code> beside it.")
        self.panel._note(f"Saved the script for {self.pid}: <code>{html.escape(path)}</code>.")

    def _run(self) -> None:
        try:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            out = self.panel.session.run_script(self.text, pid=self.pid)
        except Exception as e:  # noqa: BLE001
            _log(traceback.format_exc(), Qgis.MessageLevel.Critical)
            self._say("<span style='color:#c62828'><b>The script failed in QGIS:</b> "
                      f"{html.escape(type(e).__name__ + ': ' + str(e))[:400]}</span><br>"
                      "Full trace: View ▸ Panels ▸ Log Messages ▸ HCD assistant.")
            return
        finally:
            QApplication.restoreOverrideCursor()
        lyr = out.get("layer")
        if lyr is None:
            self._say("<span style='color:#c62828'>The script ran but added no layer.</span>")
            return
        try:
            canvas = self.panel.dock.iface.mapCanvas()
            ext = lyr.extent()
            ext.grow(max(ext.width(), ext.height()) * 0.6 + 20)
            canvas.setExtent(ext)
            canvas.refresh()
        except Exception as e:  # noqa: BLE001 — zooming is a convenience
            _log(f"zoom failed: {e!r}", Qgis.MessageLevel.Warning)
        if "matches" not in out:
            msg = f"Ran: see the layer <b>{html.escape(lyr.name())}</b>."
        elif out["matches"]:
            msg = (f"<span style='color:#2e7d32'><b>✓ QGIS drew {out['script_ha']:.3f} ha</b>"
                   f"</span>, the same shape as HCD's proposal ({out['difference_m2']:.1f} m² "
                   f"apart). Layer: <b>{html.escape(lyr.name())}</b> in <i>HCD scripts</i>.")
        else:
            msg = (f"<span style='color:#c62828'><b>QGIS drew {out['script_ha']:.3f} ha, HCD "
                   f"{out['hcd_ha']:.3f} ha</b> ({out['difference_m2']:.0f} m² apart).</span> "
                   "Please report this.")
        self._say(msg)
        self.panel._note(f"Ran the script for {self.pid} in QGIS: " + msg)


def _color(hexstr: str):
    from qgis.PyQt.QtGui import QBrush, QColor

    return QBrush(QColor(hexstr))
