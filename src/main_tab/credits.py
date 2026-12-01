"""The out-of-credits block: a plain statement, one way to pay, one way to recheck."""

from qgis.PyQt import QtWidgets
from qgis.PyQt.QtCore import Qt, pyqtSignal

from .theme import set_role

# Why the user sees the block -> (title, explanation).
REASONS = {
    "empty": (
        "You're out of credits",
        "Top up your balance to run analyses. Your request stays here.",
    ),
    "start_rejected": (
        "Not enough credits to start",
        "Top up your balance, then press Run analysis again.",
    ),
    "action_rejected": (
        "Not enough credits to continue",
        "Top up your balance, then submit your answer again.",
    ),
    "paused": (
        "Out of credits",
        "Top up your balance. The analysis continues on its own once credits arrive.",
    ),
}


class CreditsNotice(QtWidgets.QFrame):
    """Shown instead of a silent failure whenever credits block the user."""

    top_up = pyqtSignal()
    refresh = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        set_role(self, "alert")
        self.reason = None
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(6)
        self.title = QtWidgets.QLabel(self)
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setWordWrap(True)
        set_role(self.title, "alert-title")
        layout.addWidget(self.title)
        self.text = QtWidgets.QLabel(self)
        self.text.setTextFormat(Qt.TextFormat.PlainText)
        self.text.setWordWrap(True)
        set_role(self.text, "alert-text")
        layout.addWidget(self.text)
        self.top_up_button = QtWidgets.QPushButton("Top up credits ↗", self)
        self.top_up_button.setToolTip("Opens the Aino payment page in your browser")
        set_role(self.top_up_button, "primary")
        self.top_up_button.clicked.connect(self.top_up)
        layout.addSpacing(4)
        layout.addWidget(self.top_up_button)
        self.refresh_button = QtWidgets.QPushButton("Already topped up? Refresh balance", self)
        self.refresh_button.setFlat(True)
        set_role(self.refresh_button, "link")
        self.refresh_button.clicked.connect(self._refresh_clicked)
        layout.addWidget(self.refresh_button, 0, Qt.AlignmentFlag.AlignHCenter)
        self.hide()

    def show_reason(self, reason):
        """Show the block for a REASONS key, or hide it for None."""
        self.reason = reason if reason in REASONS else None
        if self.reason is None:
            self.hide()
            return
        title, text = REASONS[self.reason]
        self.title.setText(title)
        self.text.setText(text)
        self.show()

    def _refresh_clicked(self):
        self.refresh_button.setEnabled(False)
        self.refresh_button.setText("Checking balance…")
        self.refresh.emit()

    def refresh_finished(self):
        self.refresh_button.setEnabled(True)
        self.refresh_button.setText("Already topped up? Refresh balance")
