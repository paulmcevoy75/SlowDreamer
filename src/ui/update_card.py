"""The small "a newer version is available" note (owner, 30 Dec 2026), in the same corner and the same place in the window
(``_tip_card``) as the tip card, so the two never show together. It only opens the download page in the browser."""
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout

from src.core.updates import PAGE
from src.ui.tip_card import CornerCard


class UpdateCard(CornerCard):
    asked = False  # goes away when the music starts, like a tip card that wasn't asked for

    def __init__(self, window, version):
        super().__init__(window)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        self.words = QLabel(f"SlowDreamer {version} is available. It's free, and your projects are kept.")
        self.words.setWordWrap(True)
        self.words.setFixedWidth(330)
        layout.addWidget(self.words)
        row = QHBoxLayout()
        self.get = self._button("Open the download page", self._open, "Opens GitHub in your browser. Nothing is downloaded by itself")
        self.later = self._button("Not now", self._away, "Says so again in a week. Settings > Behaviors turns this off")
        row.addWidget(self.get)
        row.addStretch()
        row.addWidget(self.later)
        layout.addLayout(row)
        self.place()

    def _open(self):
        QDesktopServices.openUrl(QUrl(PAGE))
        self._away()
