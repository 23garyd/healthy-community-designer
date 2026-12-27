"""The box that asks for a Claude API key, shared by *Ask Claude* (steps 1–8) and
*Design with AI* (step 9). Shown only when no key is found."""
from __future__ import annotations

from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)


class KeyBox(QGroupBox):
    #: the key was stored
    saved = pyqtSignal()
    #: it could not be stored (master password not entered)
    failed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__("Claude API key", parent)
        v = QVBoxLayout(self)
        note = QLabel(
            "No key found. Paste one from console.anthropic.com ▸ Settings ▸ API Keys. "
            "It is kept in QGIS's encrypted authentication database (you may be asked for "
            "the QGIS master password), or set ANTHROPIC_API_KEY in Settings ▸ Options ▸ "
            "System ▸ Environment.")
        note.setWordWrap(True)
        note.setTextFormat(Qt.TextFormat.PlainText)
        note.setStyleSheet("color:#888; font-size:12px")
        v.addWidget(note)
        row = QHBoxLayout()
        self.edit = QLineEdit()
        self.edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.edit.setPlaceholderText("sk-ant-…")
        self.button = QPushButton("Save key")
        self.button.clicked.connect(self.save)
        row.addWidget(self.edit, 1)
        row.addWidget(self.button)
        v.addLayout(row)
        self.setVisible(False)

    def save(self) -> None:
        from .assistant_key import save_key

        if not save_key(self.edit.text()):
            self.failed.emit()
            return
        self.edit.clear()
        self.setVisible(False)
        self.saved.emit()
