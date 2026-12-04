"""The first-run setup window (decision 0018): says what's missing in plain words and
installs it with one button. Opens by itself when the panel can't start yet, and any
time from Plugins ▸ Healthy Community Designer ▸ Set up Python packages…"""
from __future__ import annotations

import html
import os
import platform
import sys
import tempfile
import threading

from qgis.core import QgsSettings
from qgis.PyQt.QtCore import QProcess, Qt, QTimer
from qgis.PyQt.QtGui import QGuiApplication
from qgis.PyQt.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from . import deps

QGIS_DOWNLOAD = "https://qgis.org/download/"
SKIP_KEY = "hcd/setup/skip_optional"   # "Not now" for packages only one feature needs


def qgis_proxy() -> str:
    """The proxy set in QGIS ▸ Settings ▸ Options ▸ Network, as a URL ('' if none)."""
    s = QgsSettings()
    if str(s.value("proxy/proxyEnabled", "false")).lower() not in ("true", "1"):
        return ""
    if str(s.value("proxy/proxyType", "")) in ("DefaultProxy", "NoProxy"):
        return ""  # system proxy: pip reads it from the environment itself
    host = str(s.value("proxy/proxyHost", "") or "")
    if not host:
        return ""
    port = str(s.value("proxy/proxyPort", "") or "")
    user = str(s.value("proxy/proxyUser", "") or "")
    pw = str(s.value("proxy/proxyPassword", "") or "")
    auth = f"{user}:{pw}@" if user else ""
    scheme = "socks5" if "Socks" in str(s.value("proxy/proxyType", "")) else "http"
    return f"{scheme}://{auth}{host}{':' + port if port else ''}"


def skipped_optional() -> bool:
    return str(QgsSettings().value(SKIP_KEY, "")) == deps.PYVER


SMART_APP_CONTROL = (
    "<b>Windows is blocking part of QGIS</b> ({names}). This is <b>Smart App Control</b> "
    "(or, on a computer your organization manages, an IT policy), and installing again "
    "won't help. Open <b>Windows Security ▸ App &amp; browser control ▸ Smart App Control "
    "settings</b>, choose <b>Off</b>, and <b>restart the computer</b>. If the setting says "
    "it is managed by your organization, ask your IT department to allow QGIS.")


def _friendly_failure(log: str) -> str:
    if deps.files_in_use(log):
        return ("Windows has these files open in QGIS, so they can't be replaced now. Quit "
                "QGIS, open it again, and press <b>Install</b> before opening the panel.")
    low = log.lower()
    if any(k in low for k in ("connectionerror", "max retries", "temporary failure in name",
                              "getaddrinfo", "proxyerror", "network is unreachable",
                              "ssl: certificate", "certificate verify failed",
                              "(from versions: none)")):  # not one version of pandas: offline
        return ("Could not reach the Python package index (pypi.org). Check the internet "
                "connection; on a campus or office network a proxy may be needed — set it "
                "in Settings ▸ Options ▸ Network, then try again.")
    if "no matching distribution" in low or "could not find a version" in low:
        return ("A package has no ready-made download for this computer "
                f"({sys.platform}, {platform.machine()}, Python {deps.PYVER}). "
                "Use Copy report and send it to the HCD team.")
    if "permission denied" in low:
        return ("Windows or macOS refused to write the package folder. Close other QGIS "
                "windows and try again; if security software blocks it, send the report.")
    return "Installing failed. Use Copy report and send it to the HCD team."


class SetupDialog(QDialog):
    """``result_ready`` after exec(): the panel can open now (no restart needed)."""

    def __init__(self, parent=None, statuses=None):
        super().__init__(parent)
        self.setWindowTitle("Healthy Community Designer — setup")
        self.setMinimumWidth(560)
        self.statuses = statuses if statuses is not None else deps.check()
        self.result_ready = False
        self.restart_needed = False
        self._log: list[str] = []
        self._steps: list[dict] = []
        self._proc: QProcess | None = None
        self._thread: threading.Thread | None = None
        self._thread_rc: int | None = None
        self._thread_buf: list[str] = []
        self._tmp: list[str] = []
        self._runner: deps.Runner | None = None

        lay = QVBoxLayout(self)
        self.title = QLabel()
        self.title.setWordWrap(True)
        self.title.setTextFormat(Qt.TextFormat.RichText)
        self.title.setOpenExternalLinks(True)
        lay.addWidget(self.title)
        self.items = QLabel()
        self.items.setTextFormat(Qt.TextFormat.RichText)
        self.items.setWordWrap(False)  # short rows; wrapped rich text under-reports height
        lay.addWidget(self.items)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.status)
        self.log_view = QPlainTextEdit(readOnly=True)
        self.log_view.setMinimumHeight(160)
        self.log_view.setVisible(False)
        lay.addWidget(self.log_view)

        row = QHBoxLayout()
        self.details_btn = QPushButton("Show details")
        self.details_btn.clicked.connect(self._toggle_details)
        self.copy_btn = QPushButton("Copy report")
        self.copy_btn.setToolTip("Copies what HCD found about this QGIS, to paste in an "
                                 "email or chat")
        self.copy_btn.clicked.connect(self._copy_report)
        row.addWidget(self.details_btn)
        row.addWidget(self.copy_btn)
        row.addStretch(1)
        self.later_btn = QPushButton("Not now")
        self.later_btn.clicked.connect(self._later)
        self.install_btn = QPushButton("Install")
        self.install_btn.setDefault(True)
        self.install_btn.clicked.connect(self.start)
        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self.reject)
        for b in (self.later_btn, self.install_btn, self.close_btn):
            row.addWidget(b)
        lay.addLayout(row)
        self._show_state()
        hint = self.sizeHint()  # explicit: adjustSize() would cap it at 2/3 of the screen
        self.resize(max(560, hint.width()), hint.height())

    # ── presentation ────────────────────────────────────────────────────────────────
    def _show_state(self) -> None:
        st = self.statuses
        p = deps.plan(st)
        rows = []
        for s in st:
            mark = ("<span style='color:#2e7d32'>✓</span>" if s.ok else
                    "<span style='color:#888'>…</span>" if s.state == "waiting" else
                    "<span style='color:#c62828'>✗</span>" if not s.req.optional else
                    "<span style='color:#ef6c00'>○</span>")
            note = f" <span style='color:#888'>— for {s.req.purpose}</span>" if not s.ok else ""
            rows.append(f"{mark} {html.escape(s.line())}{note}")
        self.items.setText("<br>".join(rows))
        self.items.setMinimumHeight(self.items.sizeHint().height())
        core_ok = deps.ready(st)
        self.later_btn.setVisible(core_ok and not p.empty)
        self.install_btn.setVisible(not p.empty and not p.blocked and not p.windows
                                    and deps.python_ok())
        if p.windows:
            self.title.setText(SMART_APP_CONTROL.format(
                names=html.escape(", ".join(s.req.dist for s in p.windows))))
        elif not deps.python_ok() or p.blocked:
            self.title.setText(
                "<b>This QGIS can't run Healthy Community Designer.</b><br>"
                f"It uses Python {deps.PYVER}"
                + ("" if deps.python_ok() else " (3.12 or later is needed)")
                + (", and is missing " + ", ".join(s.req.dist for s in p.blocked)
                   if p.blocked else "")
                + f". Install <b>QGIS 3.44 LTR</b> from <a href='{QGIS_DOWNLOAD}'>qgis.org"
                  "</a> (Long Term Release), then open this plugin again.")
        elif p.empty:
            self.title.setText("<b>Everything Healthy Community Designer needs is "
                               "installed.</b>")
        elif core_ok:
            self.title.setText(
                "<b>One more package for Design with AI.</b><br>The map tools are ready. "
                "Install adds what the assistant needs (about a minute, needs internet).")
        else:
            n = len(p.deps) + len(p.override)
            self.title.setText(
                f"<b>Healthy Community Designer needs {n} Python package"
                f"{'s' if n != 1 else ''} this QGIS doesn't have.</b><br>Press Install — "
                "it downloads them into QGIS's own folder for this user (nothing else on "
                "the computer changes). Takes a minute or two and needs internet.")

    def _say(self, text: str, color: str = "#555") -> None:
        self.status.setText(f"<span style='color:{color}'>{text}</span>")

    def _append(self, text: str) -> None:
        self._log.append(text)
        self.log_view.appendPlainText(text.rstrip("\n"))

    def _toggle_details(self) -> None:
        v = not self.log_view.isVisible()
        self.log_view.setVisible(v)
        self.details_btn.setText("Hide details" if v else "Show details")

    def _copy_report(self) -> None:
        extra = {"runner": self._runner.describe() if self._runner else None,
                 "log_tail": "".join(self._log)[-4000:] or None}
        QGuiApplication.clipboard().setText(deps.report(self.statuses, extra))
        self._say("Report copied — paste it into an email or chat.")

    def _later(self) -> None:
        QgsSettings().setValue(SKIP_KEY, deps.PYVER)
        self.result_ready = deps.ready(self.statuses)
        self.accept()

    # ── installing ──────────────────────────────────────────────────────────────────
    def start(self) -> None:
        self.install_btn.setEnabled(False)
        self.later_btn.setEnabled(False)
        self.close_btn.setEnabled(False)
        self._say("Looking for pip…")
        QGuiApplication.processEvents()
        self._runner = deps.find_runner()
        if self._runner is None:
            self._append("No usable pip: not in QGIS's Python, and no other Python 3 found.")
            self._fail("This QGIS has no package installer (pip). Use Copy report and send "
                       "it to the HCD team.")
            return
        self._append(f"Using {self._runner.describe()}\n")
        p = deps.plan(self.statuses)
        f = deps.folders()
        self._proxy = qgis_proxy()
        self._steps = []
        # broken/old ones first: a missing package may depend on them
        if p.override:
            self._steps.append({"target": f.override, "specs": p.override, "prune": True})
        if p.deps:
            self._steps.append({"target": f.deps, "specs": p.deps, "prune": False})
        self._restart = p.needs_restart
        broken = {deps.spec_name(x) for x in p.override}
        # a replaced package's exact-pinned partners (pydantic → pydantic-core) move with it
        free = broken | deps.pinned_requirements(broken)
        for s in self._steps:
            os.makedirs(s["target"], exist_ok=True)
            s["skip"] = {deps.spec_name(x) for x in s["specs"]}
            s["free"] = s["skip"] | free
            s["attempt"] = 0
        self._next_step()

    def _constraints(self, s: dict) -> str:
        """Pin pip to what QGIS will actually load: its bundled packages, except broken ones,
        and whatever the override step put in front of them."""
        s["bundled"] = deps.bundled_versions(skip=s["free"])
        pins = dict(s["bundled"])
        ov = deps.folders().override
        if s["target"] != ov:
            pins.update({n: v for n, v in deps.installed_versions(ov).items()
                         if n not in s["skip"]})
        fd, path = tempfile.mkstemp(prefix="hcd-constraints-", suffix=".txt")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(deps.constraints_text(pins))
        self._tmp.append(path)
        return path

    def _next_step(self) -> None:
        if not self._steps:
            self._finish()
            return
        s = self._steps[0]
        # attempt 0: reuse the versions QGIS already has; attempt 1: let pip choose
        cons = self._constraints(s) if s["attempt"] == 0 else ""
        args = deps.pip_args(self._runner, s["target"], s["specs"], constraints=cons,
                             proxy=self._proxy)
        where = "QGIS's own folder" if not s["prune"] else "QGIS's own folder (fixes)"
        self._say(f"Installing {', '.join(deps.spec_name(x) for x in s['specs'])} into "
                  f"{where}…")
        self._append(f"\n$ pip {' '.join(args)}\n")
        if self._runner.kind == "inprocess":
            self._thread_rc, self._thread_buf = None, []
            self._thread = threading.Thread(target=self._thread_main, args=(args,),
                                            daemon=True)
            self._thread.start()
            self._timer = QTimer(self)
            self._timer.timeout.connect(self._poll_thread)
            self._timer.start(150)
        else:
            self._proc = QProcess(self)
            self._proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
            from qgis.PyQt.QtCore import QProcessEnvironment

            env = QProcessEnvironment()
            for k, v in deps.child_env(self._proxy).items():
                env.insert(k, v)
            self._proc.setProcessEnvironment(env)
            self._proc.readyReadStandardOutput.connect(self._read_proc)
            self._proc.finished.connect(self._proc_done)
            self._proc.errorOccurred.connect(self._proc_error)
            cmd = deps.command(self._runner, args)
            self._proc.start(cmd[0], cmd[1:])

    def _thread_main(self, args) -> None:
        try:
            self._thread_rc = deps.run_pip_inprocess(args, self._thread_buf.append)
        except Exception as e:  # noqa: BLE001
            self._thread_buf.append(f"{type(e).__name__}: {e}\n")
            self._thread_rc = 1

    def _poll_thread(self) -> None:
        while self._thread_buf:
            self._append(self._thread_buf.pop(0))
        if self._thread_rc is not None and not self._thread.is_alive():
            self._timer.stop()
            self._step_done(self._thread_rc)

    def _read_proc(self) -> None:
        data = bytes(self._proc.readAllStandardOutput()).decode("utf-8", "replace")
        self._append(data)

    def _proc_error(self, err) -> None:
        if err == QProcess.ProcessError.FailedToStart:
            self._append(f"Could not start {self._runner.python}\n")
            self._step_done(1)

    def _proc_done(self, code, _status=None) -> None:
        self._read_proc()
        self._step_done(int(code))

    def _step_done(self, rc: int) -> None:
        s = self._steps[0]
        if rc != 0 and s["attempt"] == 0:
            s["attempt"] = 1
            self._append("\n(retrying without matching QGIS's own package versions)\n")
            self._next_step()
            return
        if rc != 0:
            self._fail(_friendly_failure("".join(self._log)))
            return
        if s["prune"]:
            gone = deps.prune(s["target"], s["skip"], deps.bundled_versions(skip=s["skip"]))
            if gone:
                self._append(f"\nkept QGIS's own copies of: {', '.join(sorted(gone))}\n")
        self._steps.pop(0)
        self._next_step()

    def _finish(self) -> None:
        self._cleanup()
        deps.add_paths()
        # forget half-loaded copies of what failed before, then look again
        tops = {s.req.module.split(".")[0] for s in self.statuses if not s.ok}
        for name in [m for m in sys.modules if m.split(".")[0] in tops]:
            del sys.modules[name]
        self.statuses = deps.check()
        self._show_state()
        self.close_btn.setEnabled(True)
        self.close_btn.setText("Close")
        if self._restart:
            self.restart_needed = True
            self._say("<b>Installed. Quit QGIS and open it again</b> to finish — a package "
                      "QGIS had already loaded was replaced.", "#2e7d32")
        elif deps.ready(self.statuses):
            self.result_ready = True
            missing = [s.req.dist for s in self.statuses if not s.ok]
            self._say("<b>Done.</b> " + ("Everything is ready." if not missing
                      else f"Still missing (optional): {', '.join(missing)}."), "#2e7d32")
            self.close_btn.setText("Open the panel")
            self.close_btn.clicked.disconnect()
            self.close_btn.clicked.connect(self.accept)
        else:
            self.restart_needed = True
            self._say("Installed. If the panel still doesn't open, quit QGIS and open it "
                      "again; if it still fails, use Copy report.", "#ef6c00")

    def _fail(self, msg: str) -> None:
        self._cleanup()
        self.log_view.setVisible(True)
        self.details_btn.setText("Hide details")
        self._say(msg, "#c62828")
        self.install_btn.setEnabled(True)
        self.install_btn.setText("Try again")
        self.close_btn.setEnabled(True)
        self.later_btn.setEnabled(True)

    def _cleanup(self) -> None:
        for p in self._tmp:
            try:
                os.remove(p)
            except OSError:
                pass
        self._tmp = []

    def reject(self) -> None:
        if (self._proc and self._proc.state() != QProcess.ProcessState.NotRunning) or (
                self._thread and self._thread.is_alive()):
            return
        super().reject()
