import copy

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsProject,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.gui import QgsMapToolEmitPoint
from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.project_sync.area import capture_area
from src.project_sync.area_preview import AreaPreview

from .theme import LinkButton, muted_label, set_role

MODE_TITLES = [
    "From your request",
    "Current map view",
    "Selected polygons",
    "Point and radius",
]
CHIP_LABELS = ["From prompt", "Map view", "Selection", "Point"]
MODE_DESCRIPTIONS = [
    "Aino finds the place you name in the request.",
    "Pan the map, then press Use this view.",
    "Select polygons on the map; they set the boundary.",
    "Pick a point on the map and set a radius.",
]


class ManualAreaRequired(ValueError):
    GUIDANCE = {
        1: "Press Use this view to confirm the analysis area",
        2: "Choose a boundary layer and select polygon features",
        3: "Press Pick on map to choose a point and set its radius",
    }

    def __init__(self, mode):
        self.guidance = self.GUIDANCE[mode]
        super().__init__(self.guidance)


class PointCapture(QgsMapToolEmitPoint):
    cancelled = pyqtSignal()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()
            event.accept()
        else:
            super().keyPressEvent(event)


class AreaPanel(QWidget):
    """Keep explicit manual choices separate from optional vector input layers."""

    selection_changed = pyqtSignal()
    # Text describing the area Aino resolved for the current analysis ("" = none).
    resolved_area_changed = pyqtSignal(str)

    def __init__(self, canvas, project=None, parent=None):
        super().__init__(parent)
        self.canvas = canvas
        self.project = project if project is not None else QgsProject.instance()
        self.confirmed = {}
        self.resolved = None
        self.point_tool = None
        self.previous_tool = None
        self.preview = AreaPreview(canvas, self) if canvas is not None else None
        self._layer_signals = []
        self._area_handles = []
        self._area_cache = {}
        self._area_key = None
        self._area_generation = 0
        self.initially_empty = not bool(self.project.mapLayers())
        self.zoomed_result = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        # The combo box stays the single source of truth for the area mode; the
        # visible control is a row of small chips that drive it.
        self.mode = QComboBox(self)
        self.mode.addItems(MODE_TITLES)
        self.mode.hide()
        chips = QHBoxLayout()
        chips.setContentsMargins(0, 0, 0, 0)
        chips.setSpacing(4)
        self.chip_group = QButtonGroup(self)
        self.chip_group.setExclusive(True)
        for index, (text, tip) in enumerate(zip(CHIP_LABELS, MODE_DESCRIPTIONS)):
            chip = set_role(QPushButton(text, self), "chip")
            chip.setCheckable(True)
            chip.setToolTip(tip)
            chip.setAccessibleName("Analysis area: " + MODE_TITLES[index])
            self.chip_group.addButton(chip, index)
            chips.addWidget(chip)
        chips.addStretch()
        self.chip_group.idClicked.connect(self.mode.setCurrentIndex)
        layout.addLayout(chips)
        self.description = muted_label("", self)
        layout.addWidget(self.description)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.use_view = set_role(QPushButton("Use this view", self), "chip")
        self.use_view.clicked.connect(self.capture_view)
        row.addWidget(self.use_view)
        self.polygons = QComboBox(self)
        row.addWidget(self.polygons, 1)
        self.pick = set_role(QPushButton("Pick on map", self), "chip")
        self.pick.clicked.connect(self.pick_point)
        row.addWidget(self.pick)
        self.radius = QDoubleSpinBox(self)
        self.radius.setRange(0.01, 10000000)
        self.radius.setValue(1000)
        self.radius.setSuffix(" m")
        self.radius.setToolTip("Radius around the point")
        row.addWidget(self.radius)
        row.addStretch()
        layout.addLayout(row)
        self.polygon_count = muted_label("", self)
        layout.addWidget(self.polygon_count)
        status = QHBoxLayout()
        status.setContentsMargins(0, 0, 0, 0)
        status.setSpacing(8)
        self.message = muted_label("", self)
        status.addWidget(self.message, 1)
        self.show_area = LinkButton("Show on map", self)
        self.show_area.clicked.connect(self._show_area)
        status.addWidget(self.show_area, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(status)
        # Kept for compatibility; an empty project needs no extra hint here.
        self.empty_hint = QLabel(self)
        self.empty_hint.hide()
        self.layers_toggle = LinkButton("", self)
        self.layers_toggle.setCheckable(True)
        self.layers_toggle.setToolTip(
            "Send whole vector layers from this project, with their current edits and styles"
        )
        self.layers_toggle.toggled.connect(self._layers_toggled)
        layout.addWidget(self.layers_toggle)
        self.inputs = QListWidget(self)
        self.inputs.setMaximumHeight(120)
        self.inputs.hide()
        layout.addWidget(self.inputs)
        self.inputs.itemChanged.connect(lambda *_: self._update_layers_toggle())
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.polygons.currentIndexChanged.connect(self._polygon_changed)
        self.radius.valueChanged.connect(self._radius_changed)
        self.inputs.itemChanged.connect(lambda *_: self.selection_changed.emit())
        if self.preview:
            self.destroyed.connect(self.preview.close)
        self.project.layersAdded.connect(self.refresh_layers)
        self.project.layerTreeRoot().addedChildren.connect(self.refresh_layers)
        self.project.layersRemoved.connect(self.refresh_layers)
        self.project.cleared.connect(self.reset)
        self.project.readProject.connect(self._project_loaded)
        if canvas is not None:
            canvas.destinationCrsChanged.connect(self._crs_changed)
            self.preview.failed.connect(self.message.setText)
        self.refresh_layers()
        self._mode_changed()

    def selected_input_ids(self):
        return [
            self.inputs.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self.inputs.count())
            if self.inputs.item(i).checkState() == Qt.CheckState.Checked
        ]

    def selection(self):
        index = self.mode.currentIndex()
        if index == 0:
            return None
        area = self.confirmed.get(index)
        if not area:
            raise ManualAreaRequired(index)
        return copy.deepcopy(area)

    def set_resolved_area(self, area):
        self.resolved = copy.deepcopy(area)
        self.resolved_area_changed.emit(self.resolved_text())
        if self.mode.currentIndex() == 0:
            self._display()

    def resolved_text(self):
        """One line about the area Aino resolved; shown with the analysis, not here."""
        area = self.resolved
        if not area:
            return ""
        return (
            "Area: "
            + (area["label"] if area.get("label") else "from your request")
            + (
                " · Place coverage (provider extent)"
                if area.get("boundary_source") == "viewport"
                else ""
            )
            + (f" · {area['radius_m']:g} m radius" if area.get("radius_m") else "")
        )

    def _display(self):
        index = self.mode.currentIndex()
        area = self.resolved if index == 0 else self.confirmed.get(index)
        if self.preview:
            self.preview.set_area(area)
        # The resolved area belongs to the analysis card, not to the next request.
        self.show_area.setVisible(bool(area) and index != 0)
        if index and area:
            self.message.setText(
                "Using the selected area"
                + (f" · {area['radius_m']:g} m around your point" if index == 3 else "")
            )
        elif index == 0:
            self.message.clear()

    def _mode_changed(self, *args):
        self.cancel_capture()
        index = self.mode.currentIndex()
        chip = self.chip_group.button(index)
        if chip is not None and not chip.isChecked():
            chip.setChecked(True)
        self.description.setText(MODE_DESCRIPTIONS[index] if index else "")
        self.description.setVisible(bool(index))
        self.use_view.setVisible(index == 1)
        self.polygons.setVisible(index == 2)
        self.polygon_count.setVisible(index == 2)
        self.pick.setVisible(index == 3)
        self.radius.setVisible(index == 3)
        self.message.clear()
        if index == 2:
            self._polygon_changed()
        self._display()
        self.selection_changed.emit()

    def _accept(self, index, area):
        self.confirmed[index] = copy.deepcopy(area)
        self._display()
        self.selection_changed.emit()

    def capture_view(self):
        try:
            self._accept(1, capture_area("extent", self.canvas, []))
        except (ValueError, RuntimeError) as error:
            self.message.setText(str(error))

    def refresh_layers(self, *args):
        checked = set(self.selected_input_ids())
        selected = self.polygons.currentData()
        for layer, signal in self._layer_signals:
            if sip.isdeleted(layer):
                continue
            try:
                signal.disconnect(self._polygon_changed)
            except (TypeError, RuntimeError):
                pass
        self._layer_signals.clear()
        self.inputs.blockSignals(True)
        self.polygons.blockSignals(True)
        self.inputs.clear()
        self.polygons.clear()
        for layer in self.project.layerTreeRoot().layerOrder():
            if not isinstance(layer, QgsVectorLayer) or not layer.isSpatial():
                continue
            item = QListWidgetItem(layer.name())
            item.setData(Qt.ItemDataRole.UserRole, layer.id())
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked
                if layer.id() in checked
                else Qt.CheckState.Unchecked
            )
            self.inputs.addItem(item)
            if layer.geometryType() == QgsWkbTypes.GeometryType.PolygonGeometry:
                self.polygons.addItem(layer.name(), layer.id())
                for signal in (
                    layer.selectionChanged,
                    layer.geometryChanged,
                    layer.crsChanged,
                ):
                    signal.connect(self._polygon_changed)
                    self._layer_signals.append((layer, signal))
        index = self.polygons.findData(selected)
        if index >= 0:
            self.polygons.setCurrentIndex(index)
        self.inputs.blockSignals(False)
        self.polygons.blockSignals(False)
        self._update_layers_toggle()
        self._polygon_changed()

    def _update_layers_toggle(self):
        total = self.inputs.count()
        chosen = len(self.selected_input_ids())
        if not total:
            self.layers_toggle.setChecked(False)
            self.layers_toggle.setEnabled(False)
            return
        self.layers_toggle.setEnabled(True)
        arrow = "▾" if self.layers_toggle.isChecked() else "▸"
        self.layers_toggle.setText(
            f"{arrow} Include map layers"
            + (f" · {chosen} of {total} selected" if chosen else f" ({total})")
        )

    def _layers_toggled(self, checked):
        self.inputs.setVisible(checked)
        self._update_layers_toggle()

    def _polygon_changed(self, *args):
        layer = self.project.mapLayer(self.polygons.currentData() or "")
        self.polygon_count.setText(
            f"{layer.selectedFeatureCount()} polygons selected"
            if layer
            else "No polygon layer available"
        )
        self.polygon_count.setVisible(self.mode.currentIndex() == 2)
        if self.mode.currentIndex() != 2:
            return
        try:
            self._accept(
                2, capture_area("polygon", self.canvas, [layer] if layer else [])
            )
        except (ValueError, RuntimeError) as error:
            self.confirmed.pop(2, None)
            self._display()
            self.message.setText(str(error))
            self.selection_changed.emit()

    def pick_point(self):
        if self.canvas is None:
            self.message.setText("Open a QGIS map canvas to pick a point")
            return
        self.cancel_capture()
        self.previous_tool = self.canvas.mapTool()
        self.point_tool = PointCapture(self.canvas)
        self.point_tool.canvasClicked.connect(self._point_picked)
        self.point_tool.cancelled.connect(self.cancel_capture)
        self.canvas.setMapTool(self.point_tool)
        self.canvas.setFocus()
        self.message.setText(
            "Click the map to choose a point. Escape keeps your previous area."
        )

    def _point_picked(self, point, button):
        if button != Qt.MouseButton.LeftButton:
            return
        try:
            area = capture_area(
                "radius", self.canvas, [], (point.x(), point.y()), self.radius.value()
            )
            self._accept(3, area)
        except (ValueError, RuntimeError) as error:
            self.message.setText(str(error))
        finally:
            self.cancel_capture()

    def _radius_changed(self, *args):
        area = self.confirmed.get(3)
        if not area or self.canvas is None:
            return
        try:
            self._accept(
                3,
                capture_area(
                    "radius",
                    self.canvas,
                    [],
                    area["center"],
                    self.radius.value(),
                    center_crs=QgsCoordinateReferenceSystem("EPSG:4326"),
                ),
            )
        except (ValueError, RuntimeError) as error:
            self.message.setText(str(error))

    def cancel_capture(self):
        if self.point_tool is None:
            return
        tool = self.point_tool
        self.point_tool = None
        if self.canvas.mapTool() == tool:
            self.canvas.unsetMapTool(tool)
            if self.previous_tool is not None:
                self.canvas.setMapTool(self.previous_tool)
        self.previous_tool = None
        tool.deleteLater()

    def _crs_changed(self):
        if self.point_tool is not None:
            self.cancel_capture()
            self.message.setText(
                "Point capture cancelled because the map CRS changed. The previous area is retained."
            )

    def set_preview_visible(self, visible):
        if not visible:
            self.cancel_capture()
        if self.preview:
            self.preview.set_visible(visible)

    def _show_area(self):
        if self.preview:
            self.preview.show_area()

    def reset(self):
        self.cancel_capture()
        self._area_generation += 1
        for handle in self._area_handles:
            self.destroyed.disconnect(handle.abort)
            handle.abort()
        self._area_handles.clear()
        self._area_key = None
        self._area_cache.clear()
        self.initially_empty = not bool(self.project.mapLayers())
        self.zoomed_result = False
        self.confirmed.clear()
        self.resolved = None
        self.mode.setCurrentIndex(0)
        self._display()

    def _project_loaded(self, *args):
        self.refresh_layers()
        self.initially_empty = not bool(self.project.mapLayers())

    def update_analysis(self, api, state, identity):
        latest = state.get("latest") or {}
        task = state.get("task_id")
        revision = latest.get("area_revision", 0)
        key = (identity, api.session.account_id, task, revision)
        if key == self._area_key:
            return
        self._area_key = key
        self._area_generation += 1
        generation = self._area_generation
        for handle in self._area_handles:
            self.destroyed.disconnect(handle.abort)
            handle.abort()
        self._area_handles.clear()
        self.set_resolved_area(None)
        if not task or not revision:
            return
        if key in self._area_cache:
            self.set_resolved_area(self._area_cache[key])
            return

        def finished(response):
            if handle in self._area_handles:
                self.destroyed.disconnect(handle.abort)
                self._area_handles.remove(handle)
            if generation != self._area_generation or api.session.account_id != key[1]:
                return
            from src.project_sync.recovery import project_identity

            if project_identity(self.project, create=False) != identity:
                return
            data = response.data
            if not response.ok or not isinstance(data, dict):
                self._area_key = None
                self.message.setText(
                    "Could not load the analysis area. " + response.message
                )
                return
            if data.get("task_id") != task or data.get("revision") != revision:
                self._area_key = None
                return
            self._area_cache[key] = copy.deepcopy(data.get("area"))
            self.set_resolved_area(data.get("area"))

        handle = api.send(
            "GET", f"/integrations/qgis/analyses/{task}/area", None, finished
        )
        self._area_handles.append(handle)
        self.destroyed.connect(handle.abort)

    def results_imported(self, layer_ids):
        if not self.initially_empty or self.zoomed_result or self.canvas is None:
            return
        from qgis.core import (
            Qgis,
            QgsCoordinateTransform,
            QgsPointXY,
            QgsRectangle,
            QgsUnitTypes,
        )

        bounds = None
        for layer_id in layer_ids:
            layer = self.project.mapLayer(layer_id)
            if layer is None or layer.featureCount() == 0:
                continue
            extent = layer.extent()
            if not extent.isFinite():
                continue
            transform = QgsCoordinateTransform(
                layer.crs(),
                self.canvas.mapSettings().destinationCrs(),
                self.canvas.mapSettings().transformContext(),
            )
            if extent.isEmpty():
                points = [
                    transform.transform(
                        QgsPointXY(
                            extent.xMinimum() + extent.width() * index / 32,
                            extent.yMinimum() + extent.height() * index / 32,
                        )
                    )
                    for index in range(33)
                ]
                transformed = QgsRectangle(
                    min(point.x() for point in points),
                    min(point.y() for point in points),
                    max(point.x() for point in points),
                    max(point.y() for point in points),
                )
            else:
                transformed = transform.transformBoundingBox(extent)
            if not transformed.isFinite():
                continue
            bounds = (
                QgsRectangle(transformed)
                if bounds is None
                else QgsRectangle(
                    min(bounds.xMinimum(), transformed.xMinimum()),
                    min(bounds.yMinimum(), transformed.yMinimum()),
                    max(bounds.xMaximum(), transformed.xMaximum()),
                    max(bounds.yMaximum(), transformed.yMaximum()),
                )
            )
        if bounds is not None:
            crs = self.canvas.mapSettings().destinationCrs()
            minimum = (
                0.002
                if crs.isGeographic()
                else 200
                * QgsUnitTypes.fromUnitToUnitFactor(
                    Qgis.DistanceUnit.Meters, crs.mapUnits()
                )
            )
            width = max(bounds.width(), minimum)
            height = max(bounds.height(), minimum)
            bounds = QgsRectangle.fromCenterAndSize(bounds.center(), width, height)
            bounds.scale(1.1)
            self.canvas.setExtent(bounds)
            self.canvas.refresh()
            self.zoomed_result = True

    def close(self):
        self.cancel_capture()
        for handle in self._area_handles:
            self.destroyed.disconnect(handle.abort)
            handle.abort()
        self._area_handles.clear()
        if self.preview:
            self.preview.close()
        return super().close()
