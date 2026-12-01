import hashlib
from datetime import datetime
import json
import os
import tempfile

from qgis.core import QgsProject
from qgis.PyQt import QtGui, QtWidgets, uic
from qgis.PyQt.QtCore import Qt, QUrl, pyqtSignal
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import QMessageBox

from src.analysis.actions import report_text
from src.analysis.controller import AnalysisController
from src.analysis.polling import TERMINAL
from src.analysis.request_capture import RequestCapture
from src.analysis.request_controller import RequestController
from src.project_sync.controller import SyncController
from src.project_sync.layers import SnapshotCapture
from src.project_sync.styles import RenderReference
from src.results.controller import ResultController
from src import ADD_CREDITS_URL, APP_URL, BOOK_CALL_URL, HELP_CENTER_URL

from .analysis_panel import CREDITS_PAUSE_ERROR, AnalysisPanel
from .credits import CreditsNotice
from .history import HistoryList, aino_url
from src.analysis.presentation import present_step
from src.project_sync.recovery import project_identity
from .area_panel import AreaPanel, ManualAreaRequired
from .theme import STYLE, LinkButton, WrappedPlaceholder, muted_label, set_role
from .helpers import (
    analysis_limits_text,
    credits_exhausted,
    update_days_label,
    update_scroll_area,
)

_QT_POINTING_HAND_CURSOR = getattr(getattr(Qt, "CursorShape", Qt), "PointingHandCursor")
_QT_TOP_RIGHT_CORNER = getattr(getattr(Qt, "Corner", Qt), "TopRightCorner")

FORM_CLASS_main, _ = uic.loadUiType(
    os.path.join(os.path.dirname(__file__), "./ui_files/main.ui")
)


class AccountEmailLabel(QtWidgets.QLabel):
    """One line; a long address is elided and shown in full on hover."""

    def setText(self, text):
        self._full = text
        self._elide()

    def _elide(self):
        metrics = self.fontMetrics()
        QtWidgets.QLabel.setText(
            self,
            metrics.elidedText(
                getattr(self, "_full", ""),
                Qt.TextElideMode.ElideMiddle,
                max(40, self.width()),
            ),
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()


class OsmParserDialogMain(QtWidgets.QTabWidget, FORM_CLASS_main):
    inputs_prepared = pyqtSignal(dict, list)
    snapshot_ready = pyqtSignal(dict)
    analysis_results_ready = pyqtSignal(dict)

    def __init__(self, parent=None, osm_parser=None):
        super(OsmParserDialogMain, self).__init__(parent)
        self.project_id = None
        self.main_ui = osm_parser
        self.api_client = osm_parser.api_client
        self.session = osm_parser.session
        handles = []
        self._handles = handles
        self._shutdown = False
        self.destroyed.connect(lambda: [handle.abort() for handle in handles])
        self.session.account_changed.connect(self._account_changed)
        self.first_step = True
        self.setupUi(self)
        self.setup_account_controls()
        self._setup_inputs()
        self._setup_sync()
        self._setup_analysis()
        self._setup_request()

        self.go_button.clicked.connect(self.start_osm_thread)
        self.prompt_field.textChanged.connect(self._prompt_changed)
        self.upload_button.clicked.connect(self.upload_process)
        self.currentChanged.connect(lambda _: update_scroll_area(self))
        self.limits_response = None
        self._limit_errors = {}
        self._awaiting_credits = False
        self.subscriptions_response = None
        self.trial_label.setVisible(False)
        self.trial_label.setText("Trial subscription")
        self._setup_request_layout()
        self.prompts_label.setWordWrap(True)
        self.prompts_label.setTextFormat(Qt.TextFormat.PlainText)
        self.prompts_label.setText("Aino checks credits and limits on submission.")

    def _setup_request_layout(self):
        """One screen: prompt, area chips, Run analysis, then progress."""
        layout = QtWidgets.QVBoxLayout(self.main_tab)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(10)
        # The old title and helper text are replaced by one call to action.
        for widget in (self.label, self.label_3):
            widget.hide()
        self.hero_title = muted_label(
            "GIS analysis in plain words", self.main_tab, "title"
        )
        self.hero_text = muted_label(
            "Describe what you need \u2014 Aino finds the data, runs the spatial "
            "analysis and adds the results to your map as editable layers.",
            self.main_tab,
        )
        hero = QtWidgets.QVBoxLayout()
        hero.setContentsMargins(0, 2, 0, 2)
        hero.setSpacing(4)
        hero.addWidget(self.hero_title)
        hero.addWidget(self.hero_text)
        layout.addLayout(hero)
        self.prompt_field.setStyleSheet("")
        # Wraps in a narrow dock; Qt's own placeholder is cut off after one line.
        self.prompt_placeholder = WrappedPlaceholder(
            self.prompt_field,
            "Ask Aino about a place, e.g. \u201cparks in Berlin\u201d or "
            "\u201cbest sites for a caf\u00e9 within 1 km of Sagrada Fam\u00edlia\u201d",
        )
        self.prompt_field.setAcceptRichText(False)
        self.prompt_field.setMinimumHeight(92)
        self.prompt_field.setMaximumHeight(120)
        self.prompt_field.setTabChangesFocus(True)
        layout.addWidget(self.prompt_field)
        self.area_panel.setParent(self.main_tab)
        layout.addWidget(self.area_panel)
        self.area_panel.show()
        self.go_button.setStyleSheet("")
        self.go_button.setPalette(QtWidgets.QApplication.palette())
        self.go_button.setText("Run analysis")
        self.go_button.setToolTip("Run analysis (Ctrl+Enter)")
        set_role(self.go_button, "primary")
        layout.addWidget(self.go_button)
        # With no credits, this block takes the place of Run analysis.
        self.credits_notice = CreditsNotice(self.main_tab)
        self.credits_notice.top_up.connect(self._open_add_credits)
        self.credits_notice.refresh.connect(self.get_current_limits)
        layout.addWidget(self.credits_notice)
        for keys in ("Ctrl+Return", "Ctrl+Enter"):
            # QShortcut moved from QtWidgets (Qt 5) to QtGui (Qt 6).
            shortcut_class = getattr(QtGui, "QShortcut", None) or QtWidgets.QShortcut
            shortcut = shortcut_class(QtGui.QKeySequence(keys), self.prompt_field)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(self.go_button.click)
        # Request validation messages ("Enter an analysis request first.").
        set_role(self.request_status_label, "error")
        self.request_status_label.setStyleSheet("")
        self.request_status_label.setWordWrap(True)
        self.request_status_label.clear()
        self.request_status_label.hide()
        layout.addWidget(self.request_status_label)
        # Account limits: one quiet line under the button.
        account = QtWidgets.QHBoxLayout()
        account.setContentsMargins(0, 0, 0, 0)
        account.setSpacing(10)
        for label in (self.trial_label, self.prompts_label):
            label.setWordWrap(True)
            label.setMinimumWidth(0)
            label.setStyleSheet("")
            label.setTextFormat(Qt.TextFormat.PlainText)
            set_role(label, "muted")
            label.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Preferred,
                QtWidgets.QSizePolicy.Policy.Preferred,
            )
        # Kept for compatibility; the credits block is the visible way to pay.
        self.request_add_credits = LinkButton("Add credits \u2197", self.main_tab, "accent-link")
        self.request_add_credits.setEnabled(False)
        self.request_add_credits.clicked.connect(self._open_add_credits)
        account.addWidget(self.trial_label)
        account.addWidget(self.prompts_label, 1)
        layout.addLayout(account)
        self.analysis_panel.setParent(self.main_tab)
        layout.addWidget(self.analysis_panel)
        # Earlier analyses of this project stay as collapsed cards, newest first.
        self.history = HistoryList(self.main_tab)
        self.history.open_url.connect(QDesktopServices.openUrl)
        layout.addWidget(self.history)
        self._load_history()
        self.area_panel.resolved_area_changed.connect(self._show_resolved_area)
        self.analysis_panel.show_area.clicked.connect(self._show_analysis_area)
        self._show_resolved_area(self.area_panel.resolved_text())
        layout.addStretch()
        # "Save the QGIS project…" is about the project, not the analysis.
        save_notice = self.analysis_panel.save_notice
        save_notice.setParent(self.main_tab)
        layout.addWidget(save_notice)
        # Quiet resource links pinned to the bottom of the panel.
        divider = QtWidgets.QFrame(self.main_tab)
        set_role(divider, "divider")
        layout.addWidget(divider)
        links = QtWidgets.QHBoxLayout()
        links.setContentsMargins(0, 0, 0, 0)
        links.setSpacing(16)
        self.analysis_link.setParent(self.main_tab)
        self.help_link = QtWidgets.QPushButton("Help center \u2197", self.main_tab)
        self.help_link.setToolTip("Guides and examples in the Aino docs")
        self.help_link.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(HELP_CENTER_URL))
        )
        self.book_call_link = QtWidgets.QPushButton("Book a call \u2197", self.main_tab)
        self.book_call_link.setToolTip("Book a demo call with the Aino team")
        self.book_call_link.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(BOOK_CALL_URL))
        )
        for button in (self.analysis_link, self.help_link, self.book_call_link):
            set_role(button, "accent-link" if button is self.analysis_link else "link")
            button.setFlat(True)
            links.addWidget(button)
        links.addStretch()
        layout.addLayout(links)
        # Everything now lives on the first page; drop the other tabs.
        for page in (self.inputs_tab, self.analysis_panel):
            index = self.indexOf(page)
            if index >= 0:
                self.removeTab(index)
        self.analysis_panel.show()
        self.tabBar().hide()
        self.setDocumentMode(True)
        self.setStyleSheet(STYLE)
        self._update_screen()
        self._update_credits()

    def _history_scope(self):
        identity = project_identity(QgsProject.instance(), create=False)
        account = self.session.account_id
        return (identity, account) if identity and account else (None, None)

    def _load_history(self):
        if not hasattr(self, "history"):
            return
        identity, account = self._history_scope()
        records = []
        if identity:
            try:
                saved = self.sync_controller.journal.load(identity, account) or {}
                records = saved.get("history") or []
            except (ValueError, OSError):
                records = []
        self.history.set_records(records if isinstance(records, list) else [])

    def _finished_record(self):
        """The current analysis as a history card, once it has ended."""
        analysis = self.analysis_controller.state or {}
        latest = analysis.get("latest") or {}
        task = analysis.get("task_id")
        if not isinstance(task, str) or latest.get("status") not in TERMINAL:
            return None
        steps = [
            present_step(step) for step in latest.get("steps", []) if isinstance(step, dict)
        ]
        results = analysis.get("results") or {}
        summary = latest.get("summary")
        panel = self.analysis_panel
        url = aino_url(self.analysis_url)
        return {
            "task_id": task,
            "prompt": str(self.request_controller.state.get("prompt") or ""),
            "status": latest["status"],
            "headline": panel.stage.text(),
            "summary": panel.summary.text(),
            "steps": "\n".join(
                f"{step['status']}\t{step['title']}"
                for step in steps
                if isinstance(step["title"], str)
            ),
            "report": report_text(results.get("report"))
            or (summary if isinstance(summary, str) else ""),
            "area": self.area_panel.resolved_text(),
            "notes": "\n".join(
                text for text in (panel.outcome.text(), panel.outcome_details.text()) if text
            ),
            "project_url": url.toString() if url is not None else "",
            "finished_at": datetime.now().isoformat(timespec="minutes"),
        }

    def _archive(self, record):
        records = self.history.add(record)
        identity, account = self._history_scope()
        if identity:
            try:
                self.sync_controller.journal.update_sections(
                    identity, account, history=records
                )
            except (ValueError, OSError):
                pass  # the card still shows for this session
        self.analysis_panel.report.setPlainText("")
        self.analysis_panel.set_area("")

    def _show_resolved_area(self, text):
        self.analysis_panel.set_area(text)

    def _show_analysis_area(self):
        # Show the analysis area without touching the area chosen for the next request.
        preview = self.area_panel.preview
        if preview is None or not self.area_panel.resolved:
            return
        if self.area_panel.mode.currentIndex() != 0:
            preview.set_area(self.area_panel.resolved)
        preview.show_area()

    def _update_screen(self, active=None):
        """Hide set-up controls while an analysis runs; show progress once one exists."""
        if not hasattr(self, "request_controller"):
            return
        analysis = self.analysis_controller.state or {}
        request = self.request_controller.state or {}
        self._update_open_link()
        if active is None:
            active = not self.go_button.isEnabled()
        self.area_panel.setVisible(not active)
        started = bool(
            request.get("phase")
            or analysis.get("task_id")
            or analysis.get("start_intent")
            or analysis.get("results") is not None
        )
        self.analysis_panel.setVisible(
            started or self.analysis_panel.notice.isVisibleTo(self.analysis_panel)
        )

    def _setup_inputs(self):
        self._capture = None
        self._capture_directory = None
        self._capture_connections = []
        self._capture_generation = 0
        self.prepared_inputs = None
        map_canvas = getattr(getattr(self.main_ui, "iface", None), "mapCanvas", None)
        canvas = map_canvas() if callable(map_canvas) else None
        self.area_panel = AreaPanel(canvas, QgsProject.instance(), self)
        for widget in (
            self.area_label,
            self.area_mode,
            self.center_button,
            self.radius_input,
            self.center_label,
            self.inputs_label,
            self.input_layers,
        ):
            widget.hide()
        self.inputs_layout.insertWidget(0, self.area_panel)
        self.area_mode = self.area_panel.mode
        self.radius_input = self.area_panel.radius
        self.input_layers = self.area_panel.inputs
        self.input_layers.itemChanged.connect(self._save_draft_inputs)
        self.area_panel.selection_changed.connect(self._discard_capture)
        self.preview_inputs_button.clicked.connect(lambda: self.prepare_inputs())
        self.cancel_capture_button.clicked.connect(self._discard_capture)

    def _refresh_input_layers(self, *args):
        self._discard_capture()
        self.area_panel.refresh_layers()

    def selected_input_ids(self):
        return self.area_panel.selected_input_ids()

    def _restore_map_tool(self):
        self.area_panel.cancel_capture()

    def _watch_capture(self, signal):
        signal.connect(self._discard_capture)
        self._capture_connections.append(signal)

    def _discard_capture(self, *args):
        self._capture_generation += 1
        for signal in self._capture_connections:
            try:
                signal.disconnect(self._discard_capture)
            except (TypeError, RuntimeError):
                pass
        self._capture_connections.clear()
        if self._capture is not None:
            self._capture.cancel()
            for stream in self._capture.streams:
                stream.close(remove=True)
            self._capture.deleteLater()
            self._capture = None
        if self._capture_directory is not None:
            self._capture_directory.cleanup()
            self._capture_directory = None
        self.prepared_inputs = None
        if hasattr(self, "sync_inputs_button"):
            self.sync_inputs_button.setEnabled(False)
        self.preview_inputs_button.setEnabled(True)
        self.cancel_capture_button.setEnabled(False)
        self.capture_status.setText(
            "Select optional vector layers. Run analysis prepares them automatically."
        )

    def prepare_inputs(self, directory=None):
        self._discard_capture()
        try:
            canvas = self.main_ui.iface.mapCanvas()
            project = QgsProject.instance()
            ids = self.selected_input_ids()
            layers = [project.mapLayer(layer_id) for layer_id in ids]
            area = self.area_panel.selection() or {}
            reference = RenderReference(canvas.mapSettings())
            if directory is None:
                previews = self.sync_controller.journal.directory / "previews"
                previews.mkdir(parents=True, exist_ok=True)
                self._capture_directory = tempfile.TemporaryDirectory(
                    prefix="aino-inputs-", dir=previews
                )
                directory = self._capture_directory.name
            job = SnapshotCapture(
                project, ids, directory, reference=reference, parent=self
            )
            self._capture = job
            generation = self._capture_generation
            job.finished.connect(
                lambda outputs: self._inputs_finished(generation, area, outputs)
            )
            job.failed.connect(self._inputs_failed)
            job.progress.connect(
                lambda count: self.capture_status.setText(
                    f"Preparing {count} features…"
                )
            )
            for layer in layers:
                for name in [
                    "dataChanged",
                    "repaintRequested",
                    "rendererChanged",
                    "styleChanged",
                    "selectionChanged",
                    "nameChanged",
                    "crsChanged",
                ]:
                    self._watch_capture(getattr(layer, name))
            self._watch_capture(canvas.extentsChanged)
            self._watch_capture(canvas.destinationCrsChanged)
            self._watch_capture(project.layerTreeRoot().visibilityChanged)
            self._watch_capture(project.layerTreeRoot().layerOrderChanged)
            self.preview_inputs_button.setEnabled(False)
            self.cancel_capture_button.setEnabled(True)
            self.capture_status.setText("Preparing input files…")
            job.start()
            return job
        except Exception as error:
            self._inputs_failed(str(error))
            return None

    def _inputs_finished(self, generation, area, outputs):
        if generation != self._capture_generation:
            return
        self.prepared_inputs = (area, outputs)
        warnings = [
            f"{output['name']}: {warning}"
            for output in outputs
            for warning in output["warnings"]
        ]
        message = f"Ready: {len(outputs)} layers, {sum(output['feature_count'] for output in outputs)} features."
        if warnings:
            message += " Style simplifications: " + "; ".join(warnings)
        self.capture_status.setText(message)
        self.capture_status.setToolTip(message)
        self.preview_inputs_button.setEnabled(True)
        self.cancel_capture_button.setEnabled(False)
        if hasattr(self, "sync_inputs_button"):
            self.sync_inputs_button.setEnabled(True)
            self.sync_inputs_button.setText(
                "Continue with style simplifications and sync"
                if warnings
                else "Sync prepared inputs"
            )
        self.inputs_prepared.emit(area, outputs)

    def _inputs_failed(self, message):
        self._discard_capture()
        self.capture_status.setText(f"Cannot prepare inputs: {message}")

    def _setup_sync(self):
        self.sync_controller = SyncController(
            self.api_client,
            journal=getattr(self.main_ui, "recovery_journal", None),
            parent=self,
        )
        self.sync_inputs_button = QtWidgets.QPushButton("Sync prepared inputs", self)
        self.sync_inputs_button.setEnabled(False)
        self.resume_sync_button = QtWidgets.QPushButton("Resume synchronization", self)
        self.relink_button = LinkButton("Retry existing link", self)
        self.detach_button = LinkButton("Start a new Aino project link", self)
        self.detach_button.setToolTip(
            "Detach this QGIS project from its Aino project; the next run creates a new one"
        )
        self.sync_notice = muted_label("", self)
        self.sync_status = muted_label("", self)
        for widget in (self.sync_inputs_button, self.resume_sync_button):
            self.inputs_layout.addWidget(widget)
        self.sync_inputs_button.clicked.connect(self._sync_prepared)
        self.resume_sync_button.clicked.connect(self._resume_sync)
        self.relink_button.clicked.connect(
            lambda: self.sync_controller.retry_link(QgsProject.instance())
        )
        self.detach_button.clicked.connect(self._detach_sync)
        self.sync_controller.status.connect(self.sync_status.setText)
        self.sync_controller.notice.connect(self._sync_notice)
        self.sync_controller.failed.connect(self._sync_failed)
        self.sync_controller.relink_required.connect(self._sync_relink)
        self.sync_controller.ready.connect(self._sync_ready)
        self.relink_button.hide()
        self.removeTab(self.indexOf(self.upload_tab))
        QgsProject.instance().cleared.connect(self._project_sync_cleared)
        QgsProject.instance().readProject.connect(self._resume_sync)
        self.session.authenticated.connect(self._resume_sync)

    def _sync_prepared(self):
        if self.prepared_inputs is None:
            return
        area, outputs = self.prepared_inputs
        try:
            self.sync_controller.prepare(
                QgsProject.instance(), outputs, None, context={"area": area}
            )
            self.sync_inputs_button.setEnabled(False)
            self._discard_capture()
        except (ValueError, OSError) as error:
            self._sync_failed(str(error))

    def _resume_sync(self):
        if not self.session.account_id or not hasattr(self, "request_controller"):
            return
        try:
            self.request_controller.restore()
        except (ValueError, OSError) as error:
            self._sync_failed(str(error))
        finally:
            self._restore_draft_inputs()
            self._load_history()

    def _draft_input_key(self):
        account = self.session.account_id
        return (
            "draft_inputs/account_" + hashlib.sha256(account.encode()).hexdigest()
            if account
            else None
        )

    def _save_draft_inputs(self, *args):
        key = self._draft_input_key()
        if key:
            QgsProject.instance().writeEntry(
                "aino", key, json.dumps(self.selected_input_ids())
            )

    def _restore_draft_inputs(self, accepted_fallback=True):
        key = self._draft_input_key()
        value, exists = (
            QgsProject.instance().readEntry("aino", key, "") if key else ("", False)
        )
        try:
            selected = (
                json.loads(value)
                if exists
                else self.request_controller.state.get("layer_ids", [])
                if key and accepted_fallback
                else []
            )
        except (ValueError, TypeError):
            selected = []
        if not isinstance(selected, list):
            selected = []
        self.input_layers.blockSignals(True)
        for index in range(self.input_layers.count()):
            item = self.input_layers.item(index)
            item.setCheckState(
                Qt.CheckState.Checked
                if item.data(Qt.ItemDataRole.UserRole) in selected
                else Qt.CheckState.Unchecked
            )
        self.input_layers.blockSignals(False)
        if exists and selected != self.selected_input_ids():
            self._save_draft_inputs()

    def _sync_notice(self, message):
        self.sync_notice.setText(
            "Save the QGIS project to keep its Aino link."
            if message.startswith("Save the QGIS project")
            else "The saved Aino link needs attention."
            if message
            else ""
        )
        # The save hint is shown once, at the bottom of the panel, not again in Details.
        self.sync_notice.setVisible(
            bool(message) and not message.startswith("Save the QGIS project")
        )
        if hasattr(self, "analysis_panel"):
            self.analysis_panel.save_notice.setText(self.sync_notice.text())
            self.analysis_panel.save_notice.setVisible(bool(message))
            self.analysis_panel.set_diagnostic(
                {
                    "code": "project_link_unsaved"
                    if message.startswith("Save the QGIS project")
                    else "project_link_invalid"
                }
                if message
                else {}
            )

    def _sync_failed(self, message):
        self.sync_status.setText(message)

    def _sync_relink(self, message):
        self.sync_status.setText(
            message + " Restore access and retry, or explicitly create a new link."
        )
        self.relink_button.show()
        self.detach_button.show()
        self.analysis_panel.setVisible(True)
        self.analysis_panel.details_button.setChecked(True)

    def _detach_sync(self):
        answer = QMessageBox.question(
            self,
            "Create a separate Aino project?",
            "The next synchronization will create a new Aino link. Existing analysis and recovery records will remain with the previous link.",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.request_controller.pause()
            self.sync_controller.detach(QgsProject.instance())
            self.analysis_controller.bind(QgsProject.instance())
            self.project_id = None
            self.project_link_text.clear()
            self.relink_button.hide()
            self._discard_capture()
            self.request_controller.restore()
            self.sync_status.setText(
                "Detached. Run analysis to create a new Aino project link."
            )

    def _sync_ready(self, snapshot):
        self.project_id = snapshot["project_id"]
        self.project_link_text.setText(
            self.sync_controller.state["binding"]["project_url"]
        )
        self.sync_status.setText("Layers uploaded to Aino.")
        self._update_open_link()
        self.snapshot_ready.emit(snapshot)

    def _project_sync_cleared(self):
        if hasattr(self, "request_controller"):
            self.request_controller.pause()
        self.sync_controller.pause()
        if hasattr(self, "analysis_controller"):
            self.analysis_controller.bind(QgsProject.instance())
        self.sync_controller.state = None
        self.area_panel.reset()
        self.project_id = None
        self.project_link_text.clear()
        self.sync_status.clear()
        self._resume_sync()

    def upload_process(self):
        self.prompt_field.setFocus()

    def _setup_analysis(self):
        self.analysis_controller = AnalysisController(
            self.api_client,
            journal=self.sync_controller.journal,
            project=QgsProject.instance(),
            parent=self,
        )
        self.result_controller = ResultController(
            self.api_client,
            journal=self.sync_controller.journal,
            project=QgsProject.instance(),
            parent=self,
        )
        self.analysis_panel = AnalysisPanel(self)
        self.analysis_tab = self.analysis_panel
        layout = self.analysis_panel.layout()
        self.analysis_stage = self.analysis_panel.stage
        self.analysis_steps = self.analysis_panel.steps
        self.analysis_status = self.analysis_panel.notice
        self.analysis_rejection = self.analysis_panel.rejection
        self.analysis_actions = self.analysis_panel.actions
        self.analysis_report = self.analysis_panel.report
        # Always available: opens the linked Aino project, or the web app before linking.
        self.analysis_link = QtWidgets.QPushButton("Open in Aino \u2197", self)
        self.analysis_resume = LinkButton("Resume", self)
        self.analysis_resume.setToolTip("Resume or retry the saved request")
        self.results_retry = LinkButton("Retry import", self)
        self.results_retry.setToolTip(
            "Import the saved results again; the analysis does not run again"
        )
        self.results_retry.setEnabled(False)
        self.analysis_cancel = LinkButton("Cancel", self)
        self.analysis_cancel.setToolTip("Cancel this analysis on the server")
        self.analysis_url = None
        for widget in (
            self.analysis_resume,
            self.results_retry,
            self.analysis_cancel,
        ):
            self.analysis_panel.add_footer_action(widget)
        for widget in (
            self.sync_status,
            self.sync_notice,
            self.relink_button,
            self.detach_button,
        ):
            self.analysis_panel.add_detail_widget(widget)
        self.analysis_controller.changed.connect(self._analysis_changed)
        self.analysis_controller.status.connect(self.analysis_panel.set_notice)
        self.analysis_controller.diagnostic.connect(self.analysis_panel.set_diagnostic)
        self.analysis_controller.results_ready.connect(self._analysis_results)
        self.analysis_actions.submitted.connect(self._submit_analysis_action)
        self.analysis_resume.clicked.connect(self._resume_analysis)
        self.results_retry.clicked.connect(self._retry_results)
        self.result_controller.changed.connect(self.analysis_panel.set_import_state)
        self.result_controller.failed.connect(
            lambda message: self.results_retry.setEnabled(True)
        )
        self.result_controller.completed.connect(
            lambda ids: self.results_retry.setEnabled(False)
        )
        self.result_controller.layers_imported.connect(self.area_panel.results_imported)
        self.analysis_cancel.clicked.connect(self._cancel_analysis)
        self.analysis_link.clicked.connect(self._open_analysis)
        self.analysis_panel.credits.top_up.connect(self._open_add_credits)
        self.analysis_panel.credits.refresh.connect(self.get_current_limits)
        self._credits_empty = False
        self._seen_credit_rejection = None
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.applicationStateChanged.connect(self._application_state_changed)

    def _open_add_credits(self):
        # Credits are bought in the browser; the balance is re-read when QGIS is active again.
        self._awaiting_credits = True
        QDesktopServices.openUrl(QUrl(ADD_CREDITS_URL))

    def _update_credits(self):
        """Say plainly when credits block the user, and offer the payment page."""
        if not hasattr(self, "credits_notice"):
            return
        state = self.analysis_controller.state or {}
        rejection = state.get("last_rejection") or {}
        latest = state.get("latest") or {}
        reason = None
        if rejection.get("error_code") == "insufficient_credits":
            reason = (
                "start_rejected"
                if rejection.get("operation") == "start"
                else "action_rejected"
            )
        elif latest.get("error") == CREDITS_PAUSE_ERROR:
            reason = "paused"
        self.analysis_panel.credits.show_reason(reason)
        # On the main screen only when the card is not already saying it.
        main_reason = "empty" if self._credits_empty and reason is None else None
        self.credits_notice.show_reason(main_reason)
        self.go_button.setVisible(main_reason is None)

    def _application_state_changed(self, state):
        if (
            self._awaiting_credits
            and state == Qt.ApplicationState.ApplicationActive
            and self.session.account_id
            and not self._shutdown
        ):
            self.get_current_limits()

    def _resume_analysis(self):
        if not self.session.account_id:
            return
        try:
            self.request_controller.retry()
        except (ValueError, OSError) as error:
            self.analysis_panel.set_error(str(error))

    def _analysis_changed(self, state):
        if not state or state.get("results") is None:
            self.result_controller.pause()
            self.results_retry.setEnabled(False)
        self.area_panel.update_analysis(
            self.api_client, state, self.analysis_controller.identity
        )
        rejection = state.get("last_rejection") or {}
        out_of_credits = rejection.get("error_code") == "insufficient_credits"
        if out_of_credits:
            text = ""  # the credits block explains it and links to payment
            key = repr(sorted(rejection.items()))
            if key != self._seen_credit_rejection:
                # The balance just proved empty; re-read it once per rejection.
                self._seen_credit_rejection = key
                self.get_current_limits()
        elif rejection:
            text = "Last submission rejected. " + (
                "Correct the request and press Run analysis."
                if rejection.get("operation") == "start"
                else "Review your answer and retry, or cancel."
            )
        else:
            text = ""
        self.analysis_rejection.setText(text)
        self.analysis_panel.set_state(state)
        self.analysis_rejection.setVisible(bool(text))
        self._update_credits()
        self.analysis_url = state.get("project_url")
        self._update_open_link()

        if hasattr(self, "request_controller"):
            self._request_changed(self.request_controller.state)

    def _show_report(self, report, summary=None):
        if summary == self.analysis_panel.explanation.text():
            summary = None
        text = report_text(report) or (
            "Preview\n" + summary
            if isinstance(summary, str) and summary
            else "No narrative was returned. Open the analysis in Aino for available details."
        )
        if text == self.analysis_panel.explanation.text():
            text = ""
        self.analysis_report.setPlainText(text)
        self.analysis_report.setVisible(bool(text))

    def _analysis_results(self, manifest):
        self.analysis_panel.set_state(self.analysis_controller.state)
        self._show_report(
            manifest.get("report"),
            (self.analysis_controller.state.get("latest") or {}).get("summary"),
        )
        self.analysis_results_ready.emit(manifest)
        self._retry_results()

    def _retry_results(self):
        state = self.analysis_controller.state
        manifest = state.get("results")
        if manifest is None:
            return
        try:
            project_id = (state.get("start_intent") or {}).get("project_id") or (
                state.get("latest") or {}
            ).get("project_id")
            self.results_retry.setEnabled(False)
            self.result_controller.start(
                manifest,
                project_id,
                RenderReference(self.main_ui.iface.mapCanvas().mapSettings())
                if manifest["layers"]
                else None,
            )
        except (ValueError, OSError):
            self.analysis_panel.set_import_state(
                {"status": "failed", "diagnostic": {"code": "import_failed"}}
            )
            self.results_retry.setEnabled(True)

    def _submit_analysis_action(self, action):
        try:
            self.analysis_controller.submit_action(action)
        except (ValueError, OSError) as error:
            self.analysis_panel.set_error(str(error))

    def _cancel_analysis(self):
        if (
            QMessageBox.question(
                self,
                "Cancel analysis?",
                "Cancel this analysis on the server? Closing the window keeps it running.",
            )
            == QMessageBox.StandardButton.Yes
        ):
            try:
                self.request_controller.cancel()
            except (ValueError, OSError) as error:
                self.analysis_panel.set_error(str(error))

    def _project_url(self):
        """The linked Aino project, only on an aino.world HTTPS address.

        The URL comes from the API response; limiting it to Aino's own domain keeps
        a bad or tampered response from sending the user to another site.
        """
        for value in (self.analysis_url, self.project_link_text.text()):
            url = aino_url(value)
            if url is not None:
                return url
        return None

    def _update_open_link(self):
        linked = self._project_url() is not None
        self.analysis_link.setToolTip(
            "Open this project with its layers and results in the Aino web app"
            if linked
            else "Open the Aino web app; run an analysis to link this QGIS project"
        )

    def _open_analysis(self):
        QDesktopServices.openUrl(self._project_url() or QUrl(APP_URL))

    def _prompt_changed(self):
        if self.request_status_label.text():
            self.request_status_label.clear()
            self.request_status_label.hide()

    def start_osm_thread(self):
        prompt = self.prompt_field.toPlainText()
        if not prompt.strip():
            self.request_status_label.setText("Enter an analysis request first.")
            self.request_status_label.show()
            self.prompt_field.setFocus()
            return
        self.send_osm_request(prompt)

    def _setup_request(self):
        self.request_controller = RequestController(
            QgsProject.instance(),
            self.session,
            self.sync_controller.journal,
            self.sync_controller,
            self.analysis_controller,
            self._capture_request,
            self,
        )
        self.request_controller.changed.connect(self._request_changed)
        self.request_controller.failed.connect(self.analysis_panel.set_error)
        self.preview_inputs_button.hide()
        self.cancel_capture_button.hide()
        self.sync_inputs_button.hide()
        self.resume_sync_button.hide()
        self._resume_sync()
        self._request_changed(self.request_controller.state)

    def _capture_request(self, area, layer_ids, finished, failed):
        return RequestCapture(
            QgsProject.instance(),
            self.main_ui.iface.mapCanvas(),
            self.sync_controller.journal.directory / "captures",
            layer_ids,
            finished,
            failed,
            self.request_controller,
        )

    def _request_changed(self, state):
        analysis = self.analysis_controller.state
        latest = analysis.get("latest") or {}
        results = analysis.get("results")
        active = self.request_controller.busy or (
            bool(analysis.get("start_intent") or analysis.get("task_id"))
            and latest.get("status") not in TERMINAL
        )
        self.go_button.setEnabled(not active and not analysis.get("action_intent"))
        paused = latest.get("error") == CREDITS_PAUSE_ERROR
        self.go_button.setText(
            "Analysis paused" if active and paused
            else "Analysis running\u2026" if active
            else "Run analysis"
        )
        self.analysis_cancel.setEnabled(
            active
            and not state.get("cancel_requested")
            and not analysis.get("action_intent")
        )
        self.analysis_resume.setEnabled(
            active
            or bool(state.get("error"))
            or self.sync_controller.busy
            or bool(
                analysis.get("task_id")
                and latest.get("results_ready")
                and (results is None or results.get("final", True) is False)
            )
        )
        self.analysis_panel.set_request_state(state)
        self.analysis_panel.set_prompt(state.get("prompt") if isinstance(state.get("prompt"), str) else "")
        self._update_screen(active)

    def send_osm_request(self, prompt):
        if not self.session.access_token:
            self.analysis_panel.set_notice(
                "Sign in, then press Run analysis to send your request."
            )
            self._update_screen()
            self.session.require_login()
            return
        try:
            ids = self.selected_input_ids()
            area = self.area_panel.selection()
            previous = self._finished_record()
            self.request_controller.start(prompt, area, ids)
            if previous is not None:
                self._archive(previous)
        except ManualAreaRequired as error:
            self.area_panel.message.setText(error.guidance)
            self.request_status_label.setText(error.guidance)
            self.request_status_label.show()
        except (ValueError, OSError, KeyError) as error:
            self.analysis_panel.set_error(str(error))
            self._update_screen()

    def _send(self, method, path, payload, callback):
        self._handles[:] = [handle for handle in self._handles if handle.pending]
        handle = self.api_client.send(method, path, payload, callback)
        self._handles.append(handle)
        return handle

    def process_result(self, response, request_type):
        if not response.ok or not isinstance(response.data, dict):
            self._limit_errors[request_type] = (
                response.message
                if not response.ok
                else "Invalid account information response"
            )
            self.update_interface_with_restrictions_finish()
            return
        self._limit_errors.pop(request_type, None)
        if request_type == "subscription":
            self.subscriptions_response = response.data
        elif request_type == "limits":
            self.limits_response = response.data
        self.update_interface_with_restrictions_finish()

    def get_current_subscription(self):
        return self._send(
            "GET",
            "/user/current_subscription",
            None,
            lambda response: self.process_result(response, "subscription"),
        )

    def get_current_limits(self):
        return self._send(
            "GET",
            "/user/limits",
            None,
            lambda response: self.process_result(response, "limits"),
        )

    def update_interface_with_restrictions_finish(self):
        subscription = (self.subscriptions_response or {}).get(
            "current_subscription"
        ) or {}
        if not isinstance(subscription, dict):
            subscription = {}
        self.trial_label.setVisible(
            subscription.get("subscription_plan_code") == "trial"
        )
        self.trial_label.setText("Trial subscription")
        if subscription.get("subscription_plan_code") != "free" and subscription.get(
            "expiration_date"
        ):
            try:
                update_days_label(self, {"current_subscription": subscription})
                self.trial_label.setVisible(
                    subscription.get("subscription_plan_code") == "trial"
                    or self.trial_label.text() != "Trial subscription"
                )
            except (KeyError, TypeError, ValueError):
                pass
        self.prompt_field.setReadOnly(False)
        if self._limit_errors:
            message = "; ".join(self._limit_errors.values())
            self.prompts_label.setText(message)
            self.prompts_label.setToolTip(message)
            set_role(self.prompts_label, "error")
        else:
            self.prompts_label.setText(analysis_limits_text(self.limits_response))
            set_role(self.prompts_label, "muted")
            self.prompts_label.setToolTip("")
        # Some accounts start with no credits at all, so say so before the first GO rather
        # than after a request stops.
        empty = credits_exhausted(self.limits_response)
        if empty:
            self.prompts_label.setText("0 credits left")
        else:
            self._awaiting_credits = False
        self._credits_empty = empty
        self.credits_notice.refresh_finished()
        self.analysis_panel.credits.refresh_finished()
        self._update_credits()

    def update_interface_with_restrictions_start(self):
        for handle in self._handles:
            handle.abort()
        self._handles.clear()
        self.subscriptions_response = None
        self.limits_response = None
        self._limit_errors.clear()
        self.get_current_subscription()
        self.get_current_limits()

    def _account_changed(self, previous, current):
        self.area_panel.reset()
        self._restore_draft_inputs(accepted_fallback=False)
        self.main_ui.user_email = None
        self.set_account_email(None)
        self._discard_capture()
        self._restore_map_tool()
        self.project_id = None
        self.project_link_text.clear()
        self.sync_status.clear()
        self.sync_notice.clear()
        self.relink_button.hide()
        self.limits_response = None
        self._limit_errors = {}
        self._awaiting_credits = False
        self._credits_empty = False
        self._seen_credit_rejection = None
        self.credits_notice.show_reason(None)
        self.go_button.setVisible(True)
        if hasattr(self, "history"):
            self.history.set_records([])
        self.subscriptions_response = None
        self.prompts_label.clear()
        self.upload_button.setEnabled(True)

    def showEvent(self, event):
        super().showEvent(event)
        self.area_panel.set_preview_visible(True)

    def suspend_map_interaction(self):
        self.area_panel.set_preview_visible(False)
        self._restore_map_tool()

    def shutdown_map_interaction(self):
        self.area_panel.close()

    def shutdown(self):
        if self._shutdown:
            return
        self._shutdown = True
        self.request_controller.close()
        self.result_controller.close()
        self.analysis_controller.close()
        self.sync_controller.close()
        self.shutdown_map_interaction()
        self._discard_capture()
        for handle in self._handles:
            handle.abort()
        self._handles.clear()
        for signal, slot in (
            (self.session.account_changed, self._account_changed),
            (self.session.authenticated, self._resume_sync),
            (QgsProject.instance().cleared, self._project_sync_cleared),
            (QgsProject.instance().readProject, self._resume_sync),
        ):
            signal.disconnect(slot)

    def hideEvent(self, event):
        self.suspend_map_interaction()
        super().hideEvent(event)

    def closeEvent(self, event):
        self.area_panel.set_preview_visible(False)
        self._discard_capture()
        self._restore_map_tool()
        for handle in self._handles:
            handle.abort()
        self._handles.clear()
        super().closeEvent(event)

    def setup_account_controls(self):
        """Add the signed-in account and sign-out action to the tab bar."""
        self.account_widget = QtWidgets.QWidget(self)
        self.account_widget.setObjectName("account_widget")
        account_layout = QtWidgets.QHBoxLayout(self.account_widget)
        account_layout.setContentsMargins(14, 6, 14, 6)
        account_layout.setSpacing(8)

        self.account_email_label = AccountEmailLabel("Signed in")
        self.account_email_label.setTextFormat(Qt.TextFormat.PlainText)
        self.account_email_label.setObjectName("account_email_label")
        self.account_email_label.setMinimumWidth(0)
        self.account_email_label.setWordWrap(False)

        self.sign_out_button = QtWidgets.QPushButton("Sign out")
        self.sign_out_button.setObjectName("sign_out_button")
        self.sign_out_button.setCursor(_QT_POINTING_HAND_CURSOR)
        self.sign_out_button.setToolTip("Sign out of this Aino account")
        self.sign_out_button.clicked.connect(self.sign_out)

        account_layout.addWidget(self.account_email_label, 1)
        account_layout.addWidget(self.sign_out_button)
        self.account_widget.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Fixed
        )
        self.account_widget.setStyleSheet(
            "QWidget#account_widget { background: #FFFFFF; border-bottom: 1px solid #E6E6E6; }"
            "QLabel { color: #636363; font-size: 11px; }"
            "QPushButton { color: #636363; background: transparent; border: none; "
            "padding: 2px 0px; font-size: 11px; }"
            "QPushButton:hover, QPushButton:focus { color: #292929; text-decoration: underline; }"
        )
        self.account_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCornerWidget(self.account_widget, _QT_TOP_RIGHT_CORNER)
        self.set_account_email(None)

    def set_account_email(self, email):
        """Show the signed-in email and keep the full value available on hover."""
        signed_in = bool(self.session.access_token)
        account_email = (email or "").strip() if signed_in else ""
        account_email = account_email or ("Signed in" if signed_in else "Not signed in")
        self.sign_out_button.setText("Sign out" if signed_in else "Sign in")
        self.account_email_label.setText(account_email)
        self.account_email_label.setToolTip(account_email)
        self.account_email_label.setAccessibleName(account_email)

    def sign_out(self):
        if not self.session.access_token:
            self.main_ui.run()
            return
        container = getattr(self.main_ui, "dock", None)
        if container is None:
            container = self
        container.hide()
        self.main_ui.user_email = None
        self.session.clear()
        self.set_account_email(None)
        self.main_ui.run()
