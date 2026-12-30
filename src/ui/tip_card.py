"""The tip jar (owner, 27 Dec 2026): a small card in the window's corner, asked for rarely and only after the app has
helped with something. It never blocks anything, never shows at startup or while music plays, and the two answers
"Leave a tip" and "Don't ask again" both stop it for good. The app never handles money: the buttons open the owner's
PayPal page in the browser. Help > Support SlowDreamer shows the same card at any time."""
from datetime import date, timedelta

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

LINK = "https://paypal.me/paulmcevoyguitars"
AMOUNTS = (5, 10, 20)
DAYS_OF_USE = 5  # days something was played before the first time
LATER_DAYS = 60  # after "Maybe later", or a card left unanswered
WORDS = ("SlowDreamer is free, and made by one guitar maker. "
         "If it's helping your playing, you can leave a tip.")


def link(amount=None):
    return f"{LINK}/{amount}USD" if amount else LINK


class Tips:
    """When to ask, kept in the settings: tips/days, tips/last_day, tips/not_before, tips/done."""

    def __init__(self, settings, today=date.today):
        self.settings = settings
        self.today = today
        self._counted = None

    def used(self):
        """Something is playing: today counts as a day of use, once."""
        today = self.today().isoformat()
        if self._counted == today:
            return
        self._counted = today
        if self.settings.value("tips/last_day", "", type=str) != today:
            self.settings.setValue("tips/last_day", today)
            self.settings.setValue("tips/days", self.settings.value("tips/days", 0, type=int) + 1)

    def due(self):
        if self.settings.value("tips/done", False, type=bool):
            return False
        if self.settings.value("tips/days", 0, type=int) < DAYS_OF_USE:
            return False
        return self.today().isoformat() >= self.settings.value("tips/not_before", "", type=str)

    def later(self):
        self.settings.setValue("tips/not_before", (self.today() + timedelta(days=LATER_DAYS)).isoformat())

    def stop(self):
        self.settings.setValue("tips/done", True)


class CornerCard(QFrame):
    """A small card in the bottom right corner of the window, held in the window's ``_tip_card``: one at a time."""

    def __init__(self, window):
        super().__init__(window)
        self.setObjectName("tipCard")
        self.setStyleSheet("#tipCard { background: #2b2d33; border: 1px solid #5a5e69; border-radius: 8px; }"
                           "#tipCard QLabel { color: #f0f0f0; }")

    def _button(self, text, action, tip):
        button = QPushButton(text)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # Space and the other keys still play the music
        button.setToolTip(tip)
        button.clicked.connect(action)
        return button

    def place(self):
        """The bottom right corner, just above the status bar."""
        window = self.parentWidget()
        self.adjustSize()
        bar = window.statusBar()
        floor = bar.y() if bar.isVisible() else window.height()
        self.move(max(0, window.width() - self.width() - 16), max(0, floor - self.height() - 12))

    def _away(self):
        window = self.parentWidget()
        if getattr(window, "_tip_card", None) is self:
            window._tip_card = None
        self.hide()
        self.deleteLater()


class TipCard(CornerCard):
    """``asked``: opened from the Help menu, so it only needs a Close button."""

    def __init__(self, window, tips, asked=False):
        super().__init__(window)
        self.tips = tips
        self.asked = asked
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        self.words = QLabel(WORDS)
        self.words.setWordWrap(True)
        self.words.setFixedWidth(330)
        layout.addWidget(self.words)
        amounts = QHBoxLayout()
        self.amounts = []
        for amount in AMOUNTS:
            button = self._button(f"${amount}", lambda _=False, a=amount: self._tip(a),
                                  f"Opens PayPal in your browser with ${amount} filled in")
            self.amounts.append(button)
            amounts.addWidget(button)
        layout.addLayout(amounts)
        row = QHBoxLayout()
        self.tip = self._button("Leave a tip", lambda: self._tip(), "Opens PayPal in your browser: choose any amount")
        row.addWidget(self.tip)
        row.addStretch()
        if asked:
            self.later = self.never = None
            self.close_button = self._button("Close", self._away, "")
            row.addWidget(self.close_button)
        else:
            self.later = self._button("Maybe later", self._later, "Asks again in about two months")
            self.never = self._button("Don't ask again", self._never, "Help > Support SlowDreamer is always there")
            row.addWidget(self.later)
            row.addWidget(self.never)
        layout.addLayout(row)
        self.place()

    def _tip(self, amount=None):
        QDesktopServices.openUrl(QUrl(link(amount)))
        self.tips.stop()
        self._away()

    def _later(self):
        self.tips.later()
        self._away()

    def _never(self):
        self.tips.stop()
        self._away()
