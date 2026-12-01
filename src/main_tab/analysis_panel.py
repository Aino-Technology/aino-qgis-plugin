import re
import time
from datetime import datetime
from html import escape

from qgis.PyQt import QtWidgets
from qgis.PyQt.QtCore import QRectF, Qt, QTimer
from qgis.PyQt.QtGui import QColor, QPainter, QPen, QTextDocument

from src.analysis.actions import ActionPanel, WrappingLabel, report_text
from src.analysis.presentation import (
    IMPORT_STATUS,
    QUALITY,
    diagnostic_text,
    present_analysis,
)

from .credits import CreditsNotice
from .theme import ACCENT, DANGER, FAINT, INK, MUTED, SUCCESS, LinkButton, set_role

CREDITS_PAUSE_ERROR = "Analysis is waiting for additional credits"

# Step status (as shown by presentation.STEP_STATUS) -> marker and colour.
_STEP_MARKS = {
    "Done": ("✓", SUCCESS),
    "In progress": ("●", ACCENT),
    "Waiting": ("○", FAINT),
    "Could not complete": ("✕", DANGER),
    "Cancelled": ("–", FAINT),
    "Paused": ("Ⅱ", ACCENT),
}


# Work that is still moving without the user: the spinner turns only here.
_RUNNING_PHASES = {"capturing", "synchronizing", "starting"}
_RUNNING_STATUSES = {"queued", "planning", "running"}
_RUNNING_IMPORTS = {"pending", "downloading", "importing", "streaming"}


def is_running(state, request_state, import_state):
    """True while Aino or the plugin is working and the user has nothing to do."""
    if (request_state or {}).get("phase") in _RUNNING_PHASES:
        return True
    state = state or {}
    latest = state.get("latest") or {}
    if latest.get("pending_action") or latest.get("error"):
        return False
    status = latest.get("status")
    if status in _RUNNING_STATUSES:
        return True
    if not status and (state.get("start_intent") or state.get("task_id")):
        return not state.get("last_rejection")
    return (import_state or {}).get("status") in _RUNNING_IMPORTS


_ROUTINE_IMPORT = {
    text for status, text in IMPORT_STATUS.items() if status != "failed"
}


def _split_outcome(message):
    """Keep warnings about the result in view; bookkeeping goes to Details."""
    visible, hidden = [], []
    for block in (message or "").split("\n\n"):
        if not block:
            continue
        routine = block == QUALITY["complete"] or block.startswith(
            ("Received layers:", "Imported layers:", "Layer import is not complete")
        )
        (hidden if routine else visible).append(block)
    return visible, hidden


def _split_notices(notices):
    """Import progress and style notes are details; failures and gaps are not."""
    visible, hidden = [], []
    for notice in notices or []:
        routine = notice in _ROUTINE_IMPORT or notice.startswith("Style: ")
        (hidden if routine else visible).append(notice)
    return visible, hidden


def render_steps(steps):
    """Steps as rich text; every title and error is escaped before it is shown."""
    rows = []
    for step in steps:
        status = step.get("status") if isinstance(step.get("status"), str) else ""
        mark, colour = _STEP_MARKS.get(status, ("·", FAINT))
        title_colour = INK if status != "Waiting" else MUTED
        title = step.get("title") if isinstance(step.get("title"), str) else ""
        error = step.get("error") if isinstance(step.get("error"), str) else ""
        row = (
            f'<span style="color:{colour};">{mark}</span>&nbsp;&nbsp;'
            f'<span style="color:{title_colour};">{escape(title)}</span>'
        )
        if error:
            row += (
                f'<br/><span style="color:{DANGER}; font-size:11px;">'
                f"&nbsp;&nbsp;&nbsp;&nbsp;{escape(error)}</span>"
            )
        rows.append(row)
    return (
        '<div style="line-height:150%;">' + "<br/>".join(rows) + "</div>"
        if rows
        else ""
    )


def _current_step(steps):
    """The step the server is working on now, if it says so."""
    for step in steps or []:
        if isinstance(step, dict) and step.get("status") == "in_progress":
            return step
    return None


def layers_summary(count):
    if count == 1:
        return "1 layer added to the map"
    if count:
        return f"{count} layers added to the map"
    return "No layers added to the map"


class Spinner(QtWidgets.QWidget):
    """A small rotating arc in the accent colour; idle until started."""

    def __init__(self, parent=None, size=14):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.setAccessibleName("Working")
        self._angle = 0
        self._spinning = False
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self.hide()

    def set_spinning(self, spinning):
        self._spinning = bool(spinning)
        self.setVisible(self._spinning)
        self._sync_timer()

    def _sync_timer(self):
        # Never animate while hidden (dock closed, panel collapsed, other tab).
        if self._spinning and self.isVisible():
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._timer.stop()

    def _tick(self):
        self._angle = (self._angle + 6) % 360
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = 2.0
        rect = QRectF(self.rect()).adjusted(width, width, -width, -width)
        track = QPen(QColor(ACCENT))
        track.setWidthF(width)
        track_colour = QColor(ACCENT)
        track_colour.setAlpha(45)
        track.setColor(track_colour)
        painter.setPen(track)
        painter.drawEllipse(rect)
        arc = QPen(QColor(ACCENT))
        arc.setWidthF(width)
        arc.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(arc)
        # Qt angles are in 1/16 degree, counter-clockwise; negate to turn clockwise.
        painter.drawArc(rect, int(-self._angle * 16), int(100 * 16))
        painter.end()


class FitBrowser(QtWidgets.QTextBrowser):
    """Report box that grows with its text up to a cap, then scrolls."""

    MAX_HEIGHT = 260

    _IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
    _LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setOpenExternalLinks(False)
        self.setOpenLinks(False)
        self.document().contentsChanged.connect(self._fit)

    def setPlainText(self, text):
        """Show the server's report as Markdown: bold, lists and headings render.

        Raw HTML is switched off and images are reduced to their alt text, so a
        report cannot load files or remote content into QGIS; links do not open.
        """
        # Links would look clickable but stay inert here, so keep only their text.
        text = self._LINK.sub(r"\1", self._IMAGE.sub(r"\1", text or ""))
        features = getattr(QTextDocument, "MarkdownFeature", QTextDocument)
        if not text or not hasattr(self, "setMarkdown"):
            super().setPlainText(text)
            return
        try:
            self.document().setMarkdown(
                text, features.MarkdownDialectGitHub | features.MarkdownNoHTML
            )
        except (AttributeError, TypeError):
            super().setPlainText(text)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        document = self.document()
        document.setTextWidth(max(1, self.viewport().width()))
        height = int(document.size().height()) + 2 * self.frameWidth() + 14
        self.setFixedHeight(max(36, min(height, self.MAX_HEIGHT)))


class AnalysisPanel(QtWidgets.QFrame):
    """Progress of the current analysis, shown under the Run analysis button."""

    def __init__(self, parent=None):
        super().__init__(parent)
        set_role(self, "card")
        layout = QtWidgets.QVBoxLayout(self)
        layout.setSizeConstraint(QtWidgets.QLayout.SizeConstraint.SetMinimumSize)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        self.state = {}
        self.request_state = {}
        self.import_state = {}
        self.diagnostic = ""
        # Reading order: status, what happens now, the answer, then the fine print.
        header = QtWidgets.QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        self.spinner = Spinner(self)
        self.stage = WrappingLabel("Ready", self)
        self.stage.setTextFormat(Qt.TextFormat.PlainText)
        self.stage.setWordWrap(True)
        set_role(self.stage, "headline")
        header.addWidget(self.spinner, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self.stage, 1)
        # "1:24 · step 2 of 3" while the analysis runs.
        self.progress_label = QtWidgets.QLabel("", self)
        set_role(self.progress_label, "muted")
        self.progress_label.hide()
        header.addWidget(self.progress_label, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(header)
        self._clock = QTimer(self)
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._update_progress)
        self._first_seen = {}
        # Collapsed view: what was asked and what came of it, in two quiet lines.
        self.prompt_label = self._label("", "muted")
        self.summary = self._label("", "muted")
        self.notice = self._label("")
        self.rejection = self._label("", "error")
        # Credits block for a paused or rejected analysis; the dock fills it in.
        self.credits = CreditsNotice(self)
        layout.addWidget(self.credits)
        self.add_credits = self.credits.top_up_button
        self.steps = self._label("")
        self.steps.setTextFormat(Qt.TextFormat.RichText)
        self.explanation = self._label("", "muted")
        self.actions = ActionPanel(self)
        layout.addWidget(self.actions)
        self.report = FitBrowser(self)
        layout.addWidget(self.report)
        # Area of this analysis, resolved by Aino from the request.
        area_row = QtWidgets.QHBoxLayout()
        area_row.setContentsMargins(0, 0, 0, 0)
        area_row.setSpacing(8)
        self.area_label = WrappingLabel("", self)
        self.area_label.setTextFormat(Qt.TextFormat.PlainText)
        self.area_label.setWordWrap(True)
        set_role(self.area_label, "muted")
        self.area_label.hide()
        self.show_area = LinkButton("Show on map", self)
        self.show_area.setEnabled(False)
        area_row.addWidget(self.area_label, 1)
        area_row.addWidget(self.show_area, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(area_row)
        # Only what needs attention stays in view; the rest goes under Details.
        self.outcome = self._label("", "muted")
        self.import_notice = self._label("", "muted")
        # Project-level hint; the dock moves it out of this card.
        self.save_notice = self._label("", "muted")
        # Secondary actions live in one row of text links at the bottom.
        self.footer = QtWidgets.QHBoxLayout()
        self.footer.setContentsMargins(0, 4, 0, 0)
        self.footer.setSpacing(14)
        layout.addLayout(self.footer)
        self.details_button = LinkButton("Details ▸", self)
        self.details_button.setCheckable(True)
        self.details_button.toggled.connect(
            lambda shown: self.details_button.setText(
                "Details ▾" if shown else "Details ▸"
            )
        )
        self.footer.addStretch()
        self.footer.addWidget(self.details_button)
        self.details_box = QtWidgets.QWidget(self)
        self.details_layout = QtWidgets.QVBoxLayout(self.details_box)
        self.details_layout.setContentsMargins(0, 0, 0, 0)
        self.details_layout.setSpacing(4)
        layout.addWidget(self.details_box)
        self.outcome_details = WrappingLabel("", self.details_box)
        self.outcome_details.setTextFormat(Qt.TextFormat.PlainText)
        self.outcome_details.setWordWrap(True)
        set_role(self.outcome_details, "muted")
        self.details_layout.addWidget(self.outcome_details)
        self.details = WrappingLabel("", self.details_box)
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.details.setWordWrap(True)
        set_role(self.details, "muted")
        self.details.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.details_layout.addWidget(self.details)
        # The full answer, its area and finished steps belong under Details too.
        self.details_steps = WrappingLabel("", self.details_box)
        self.details_steps.setTextFormat(Qt.TextFormat.RichText)
        self.details_steps.setWordWrap(True)
        self.details_layout.insertWidget(0, self.details_steps)
        layout.removeWidget(self.report)
        self.details_layout.insertWidget(1, self.report)
        layout.removeItem(area_row)
        self.details_layout.insertLayout(2, area_row)
        self.details_box.setVisible(False)
        self.details_button.toggled.connect(self.details_box.setVisible)
        self.set_state({})

    def _headline(self, default):
        """The most specific true status: paused, the running step, or the import stage."""
        phase = (self.request_state or {}).get("phase")
        if phase in {"capturing", "synchronizing", "recapture", "starting"}:
            return default
        latest = self.state.get("latest") or {}
        if latest.get("error") == CREDITS_PAUSE_ERROR:
            return "Analysis paused"
        status = latest.get("status")
        if status == "running" and latest.get("phase") != "resolving_area":
            step = _current_step(latest.get("steps"))
            if step is not None:
                title = step.get("title")
                if isinstance(title, str) and title.strip():
                    return " ".join(title.split()) + "\u2026"
        if status == "completed":
            stage = self.import_state.get("status")
            if stage in {"pending", "downloading"}:
                return "Downloading results\u2026"
            if stage in {"importing", "streaming"}:
                return "Adding layers to the map\u2026"
        return default

    def _started_at(self):
        """When this run began: saved with the request, else first seen here."""
        value = (self.request_state or {}).get("started_at")
        try:
            moment = datetime.fromisoformat(value)
            if moment.tzinfo is not None:
                return moment.timestamp()
        except (TypeError, ValueError):
            pass
        key = (self.request_state or {}).get("intent_id") or self.state.get("task_id")
        return self._first_seen.setdefault(key, time.time())

    def _update_progress(self):
        if not getattr(self, "_running", False):
            self.progress_label.hide()
            return
        seconds = max(0, int(time.time() - self._started_at()))
        hours, rest = divmod(seconds, 3600)
        minutes, seconds = divmod(rest, 60)
        parts = [
            f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"
        ]
        latest = self.state.get("latest") or {}
        steps = [step for step in latest.get("steps") or [] if isinstance(step, dict)]
        if latest.get("status") == "running" and len(steps) > 1:
            current = _current_step(steps)
            index = steps.index(current) + 1 if current is not None else min(
                len(steps), 1 + sum(step.get("status") == "completed" for step in steps)
            )
            parts.append(f"step {index} of {len(steps)}")
        self.progress_label.setText(" \u00b7 ".join(parts))
        self.progress_label.show()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._clock.stop()

    def showEvent(self, event):
        super().showEvent(event)
        if getattr(self, "_running", False):
            self._update_progress()
            self._clock.start()

    def set_prompt(self, text):
        text = " ".join((text or "").split())
        self.prompt_label.setText(f"\u201c{text}\u201d" if text else "")

    def set_area(self, text):
        """Show the analysis area line; empty text hides it with Show on map."""
        self.area_label.setText(text)
        self.area_label.setVisible(bool(text))
        self.show_area.setEnabled(bool(text))

    def add_footer_action(self, button):
        """Place a secondary action in the footer, before Details."""
        self.footer.insertWidget(self.footer.count() - 2, button)

    def add_detail_widget(self, widget):
        self.details_layout.addWidget(widget)

    def _label(self, text, role=None):
        label = WrappingLabel(text, self)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        if role:
            set_role(label, role)
        self.layout().addWidget(label)
        label.setVisible(bool(text))
        return label

    def set_state(self, state):
        if state.get("task_id") != self.state.get("task_id") or not state:
            self.diagnostic = ""
            self.import_state = {}
        self.state = state
        if not state or state.get("results") is None:
            self.import_state = {}
        self._render()
        latest = state.get("latest") or {}
        pending = latest.get("pending_action") or None
        explanation = pending.get("text", "") if pending else ""
        explanation = explanation if isinstance(explanation, str) else ""
        self.explanation.setText(explanation)
        self.explanation.setVisible(bool(explanation))
        error = latest.get("error")
        if error == CREDITS_PAUSE_ERROR:
            self.set_notice("")  # the credits block says it, with a way to pay
        elif error:
            self.set_notice("Analysis needs attention. Open Details for more.")
        else:
            self.set_notice("")
        self.actions.set_action(pending, bool(state.get("action_intent")))
        self.actions.setVisible(bool(pending))
        report = report_text((state.get("results") or {}).get("report"))
        summary = latest.get("summary")
        text = report or (summary if isinstance(summary, str) else "")
        self.report.setPlainText(text if text != explanation else "")
        self.report.setVisible(bool(self.report.toPlainText()))

    def set_error(self, message):
        self.set_diagnostic({"code": "request_failed"})
        self.set_notice("Request needs attention. Open Details, then retry.")

    def set_notice(self, message):
        self.notice.setText(message)
        self.notice.setVisible(bool(message))

    def set_diagnostic(self, message):
        self.diagnostic = diagnostic_text(message)
        self._render()

    def set_import_state(self, state):
        if (
            state.get("task_id")
            and self.state.get("task_id")
            and state["task_id"] != self.state["task_id"]
        ):
            return
        self.import_state = state
        self._render()

    def set_request_state(self, state):
        self.request_state = state
        self._render()

    def _render(self):
        shown = present_analysis(self.state, self.request_state, self.import_state)
        self.stage.setText(self._headline(shown["headline"]))
        phase = (self.request_state or {}).get("phase")
        prepared = phase in {"capturing", "synchronizing", "recapture"}
        running = is_running(
            {} if prepared else self.state,
            self.request_state,
            {} if prepared else self.import_state,
        )
        self.spinner.set_spinning(running)
        self._running = running
        self._update_progress()
        if running and self.isVisible():
            self._clock.start()
        else:
            self._clock.stop()
        html = render_steps(shown["steps"])
        self._render_rest(shown, html)

    def _render_rest(self, shown, html):
        # A new request is being prepared: the previous analysis is no longer shown.
        preparing = (self.request_state or {}).get("phase") in {
            "capturing",
            "synchronizing",
            "recapture",
            "starting",
        }
        latest = {} if preparing else self.state.get("latest") or {}
        finished = latest.get("status") in {"completed", "failed", "cancelled"}
        # While it runs, steps show progress; once it ends they are history.
        self.steps.setText("" if finished else html)
        self.details_steps.setText(html if finished else "")
        imported = [] if preparing else self.import_state.get("imported_names") or []
        self.summary.setText(
            layers_summary(len(imported))
            if latest.get("status") == "completed"
            and (imported or self.import_state.get("status") == "complete")
            else ""
        )
        visible, hidden = _split_outcome(shown["outcome_message"])
        notices, quiet = _split_notices(shown["notices"])
        self.outcome.setText("\n".join(visible))
        self.import_notice.setText("\n".join(notices))
        self.outcome_details.setText("\n".join(hidden + quiet))
        details = [shown["details"], self.diagnostic] + [
            step["details"] for step in shown["steps"]
        ]
        details.append(diagnostic_text(self.import_state.get("diagnostic")))
        self.details.setText("\n".join(value for value in details if value))
