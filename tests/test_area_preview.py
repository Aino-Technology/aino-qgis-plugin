import pytest
from qgis.core import QgsCoordinateReferenceSystem, QgsProject, QgsRectangle
from qgis.gui import QgsMapCanvas
from qgis.PyQt import sip


def test_overlay_reprojects_without_changing_project_layers(qgis_app):
    from src.project_sync.area import capture_area
    from src.project_sync.area_preview import AreaPreview

    canvas = QgsMapCanvas()
    canvas.resize(800, 600)
    canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
    canvas.setExtent(QgsRectangle(9, 69, 11, 71))
    before = set(QgsProject.instance().mapLayers())
    preview = AreaPreview(canvas)
    area = capture_area("radius", canvas, [], center=(10, 70), radius_m=1000)
    try:
        preview.set_area(area)
        assert preview.marker.isVisible() and preview.band.isVisible()
        canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
        assert preview.marker.center().x() == pytest.approx(1113194.9, abs=1)
        assert set(QgsProject.instance().mapLayers()) == before
        preview.set_visible(False)
        assert not preview.band.isVisible()
        preview.set_visible(True)
        assert preview.band.isVisible()
        preview.close()
        preview.close()
    finally:
        sip.delete(canvas)
