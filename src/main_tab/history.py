"""Finished analyses kept as collapsed cards under the current one."""

from datetime import datetime

from qgis.PyQt import QtWidgets
from qgis.PyQt.QtCore import Qt, QUrl, pyqtSignal

from src.analysis.actions import WrappingLabel

from .theme import DANGER, FAINT, SUCCESS, LinkButton, set_role

MAX_CARDS = 20

# Record keys are fixed here; none of them may be a name the recovery journal
# treats as a secret (token, location, upload_url, ...).
FIELDS = (
    "task_id",
    "prompt",
    "status",
    "headline",
    "summary",
    "steps",
    "report",
    "area",
    "notes",
    "project_url",
    "finished_at",
)

_MARKS = {
    "completed": ("✓", SUCCESS),
    "failed": ("✕", DANGER),
    "cancelled": ("–", FAINT),
}


def aino_url(value):
    """A QUrl for an HTTPS address on aino.world, or None."""
    url = QUrl(value or "")
    host = url.host().lower()
    if (
        url.isValid()
        and url.scheme() == "https"
        and not url.userInfo()
        and url.port() in (-1, 443)
        and (host == "aino.world" or host.endswith(".aino.world"))
    ):
        return url
    return None


def clean_record(value):
    """Keep only known string fields, so a damaged journal cannot inject anything."""
    if not isinstance(value, dict):
        return None
    record = {key: value.get(key) for key in FIELDS}
    record = {key: item for key, item in record.items() if isinstance(item, str)}
    return record if record.get("task_id") else None


def _when(stamp):
    try:
        moment = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return ""
    return moment.strftime("%d %b %H:%M").lstrip("0")


class HistoryCard(QtWidgets.QFrame):
    """One past analysis: a two-line summary; everything else under Details."""

    open_url = pyqtSignal(QUrl)

    def __init__(self, record, parent=None):
        super().__init__(parent)
        from .analysis_panel import FitBrowser, render_steps  # avoid an import cycle

        self.record = record
        set_role(self, "card")
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(4)

        header = QtWidgets.QHBoxLayout()
        header.setSpacing(8)
        mark, colour = _MARKS.get(record.get("status"), ("·", FAINT))
        icon = QtWidgets.QLabel(mark, self)
        icon.setStyleSheet(f"color: {colour}; font-weight: 700;")
        header.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        prompt = " ".join((record.get("prompt") or record.get("headline") or "").split())
        title = WrappingLabel(prompt or "Analysis", self)
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setWordWrap(True)
        title.setStyleSheet("font-weight: 600;")
        header.addWidget(title, 1)
        layout.addLayout(header)

        meta = [
            record.get("summary") or record.get("headline") or "",
            _when(record.get("finished_at")),
        ]
        subtitle = WrappingLabel(" · ".join(part for part in meta if part), self)
        subtitle.setTextFormat(Qt.TextFormat.PlainText)
        subtitle.setWordWrap(True)
        set_role(subtitle, "muted")
        layout.addWidget(subtitle)

        footer = QtWidgets.QHBoxLayout()
        footer.setContentsMargins(0, 2, 0, 0)
        footer.setSpacing(14)
        url = aino_url(record.get("project_url"))
        if url is not None:
            open_link = LinkButton("Open in Aino ↗", self)
            open_link.clicked.connect(lambda: self.open_url.emit(url))
            footer.addWidget(open_link)
        footer.addStretch()
        self.details_button = LinkButton("Details ▸", self)
        self.details_button.setCheckable(True)
        footer.addWidget(self.details_button)
        layout.addLayout(footer)

        self.details_box = QtWidgets.QWidget(self)
        details = QtWidgets.QVBoxLayout(self.details_box)
        details.setContentsMargins(0, 4, 0, 0)
        details.setSpacing(6)
        if record.get("steps"):
            # Stored as plain "status<TAB>title" lines; escaped when rendered.
            rows = []
            for line in record["steps"].splitlines():
                status, _, title = line.partition("\t")
                rows.append({"status": status, "title": title, "error": ""})
            steps = WrappingLabel(render_steps(rows), self.details_box)
            steps.setTextFormat(Qt.TextFormat.RichText)
            steps.setWordWrap(True)
            details.addWidget(steps)
        if record.get("report"):
            report = FitBrowser(self.details_box)
            report.setPlainText(record["report"])
            details.addWidget(report)
        for key in ("area", "notes"):
            if record.get(key):
                label = WrappingLabel(record[key], self.details_box)
                label.setTextFormat(Qt.TextFormat.PlainText)
                label.setWordWrap(True)
                set_role(label, "muted")
                details.addWidget(label)
        layout.addWidget(self.details_box)
        self.details_box.hide()
        self.details_button.toggled.connect(self._toggle)

    def _toggle(self, shown):
        self.details_box.setVisible(shown)
        self.details_button.setText("Details ▾" if shown else "Details ▸")


class HistoryList(QtWidgets.QWidget):
    """'Previous analyses', newest first."""

    open_url = pyqtSignal(QUrl)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.records = []
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(8)
        self.title = QtWidgets.QLabel("Previous analyses", self)
        set_role(self.title, "muted")
        layout.addWidget(self.title)
        self.cards = QtWidgets.QVBoxLayout()
        self.cards.setSpacing(8)
        layout.addLayout(self.cards)
        self.hide()

    def set_records(self, records):
        cleaned = [clean_record(record) for record in records or []]
        self.records = [record for record in cleaned if record][:MAX_CARDS]
        while self.cards.count():
            item = self.cards.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for record in self.records:
            card = HistoryCard(record, self)
            card.open_url.connect(self.open_url)
            self.cards.addWidget(card)
        self.setVisible(bool(self.records))

    def add(self, record):
        record = clean_record(record)
        if record is None:
            return self.records
        records = [record] + [
            item for item in self.records if item.get("task_id") != record["task_id"]
        ]
        self.set_records(records)
        return self.records

