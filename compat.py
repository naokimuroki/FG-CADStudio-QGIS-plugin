# -*- coding: utf-8 -*-
"""
FG CAD Studio - QGIS バージョン差の吸収（3.28〜3.44 / 新しい列挙型と旧名の両対応）

新しい QGIS では QgsPalLayerSettings.OverPoint のような旧来の名前が別の列挙型を指すようになったため、
Qgis.* のスコープ付き列挙型を優先し、無ければ旧名を使う。
"""
from qgis.core import (Qgis, QgsPalLayerSettings, QgsSymbolLayer, QgsUnitTypes, QgsWkbTypes, QgsFeatureRequest,
                       QgsMapLayerProxyModel, QgsCoordinateTransform, QgsSnappingConfig, QgsTolerance,
                       QgsVectorFileWriter, QgsLayoutItemShape, QgsMapLayerElevationProperties)


def pick(*getters):
    for g in getters:
        try:
            v = g()
            if v is not None:
                return v
        except (AttributeError, TypeError):
            continue
    return None


# ラベル
LP_OVERPOINT = pick(lambda: Qgis.LabelPlacement.OverPoint, lambda: QgsPalLayerSettings.OverPoint)
LP_LINE = pick(lambda: Qgis.LabelPlacement.Line, lambda: QgsPalLayerSettings.Line)
PAL_SIZE = pick(lambda: QgsPalLayerSettings.Property.Size, lambda: QgsPalLayerSettings.Size)
PAL_COLOR = pick(lambda: QgsPalLayerSettings.Property.Color, lambda: QgsPalLayerSettings.Color)
PAL_ROTATION = pick(lambda: QgsPalLayerSettings.Property.LabelRotation, lambda: QgsPalLayerSettings.LabelRotation)
PAL_FAMILY = pick(lambda: QgsPalLayerSettings.Property.Family, lambda: QgsPalLayerSettings.Family)
PAL_BOLD = pick(lambda: QgsPalLayerSettings.Property.Bold, lambda: QgsPalLayerSettings.Bold)
PAL_ITALIC = pick(lambda: QgsPalLayerSettings.Property.Italic, lambda: QgsPalLayerSettings.Italic)
PAL_UNDERLINE = pick(lambda: QgsPalLayerSettings.Property.Underline, lambda: QgsPalLayerSettings.Underline)
PAL_OFFSETQUAD = pick(lambda: QgsPalLayerSettings.Property.OffsetQuad, lambda: QgsPalLayerSettings.OffsetQuad)
OVERLAP_ALLOW = pick(lambda: Qgis.LabelOverlapHandling.AllowOverlapIfRequired)

# シンボルのデータ定義プロパティ
SL_STROKE_COLOR = pick(lambda: QgsSymbolLayer.Property.StrokeColor, lambda: QgsSymbolLayer.PropertyStrokeColor)
SL_STROKE_WIDTH = pick(lambda: QgsSymbolLayer.Property.StrokeWidth, lambda: QgsSymbolLayer.PropertyStrokeWidth)
SL_FILL_COLOR = pick(lambda: QgsSymbolLayer.Property.FillColor, lambda: QgsSymbolLayer.PropertyFillColor)
SL_SIZE = pick(lambda: QgsSymbolLayer.Property.Size, lambda: QgsSymbolLayer.PropertySize)
SL_NAME = pick(lambda: QgsSymbolLayer.Property.Name, lambda: QgsSymbolLayer.PropertyName)
ELEV_EXTRUSION = pick(lambda: QgsMapLayerElevationProperties.Property.ExtrusionHeight,
                      lambda: QgsMapLayerElevationProperties.ExtrusionHeight)
SL_LINE_ANGLE = pick(lambda: QgsSymbolLayer.Property.LineAngle, lambda: QgsSymbolLayer.PropertyLineAngle)
SL_LINE_DISTANCE = pick(lambda: QgsSymbolLayer.Property.LineDistance, lambda: QgsSymbolLayer.PropertyLineDistance)

# 単位
RU_MM = pick(lambda: Qgis.RenderUnit.Millimeters, lambda: QgsUnitTypes.RenderMillimeters)
RU_MAP = pick(lambda: Qgis.RenderUnit.MapUnits, lambda: QgsUnitTypes.RenderMapUnits)
RU_POINTS = pick(lambda: Qgis.RenderUnit.Points, lambda: QgsUnitTypes.RenderPoints)
LU_MM = pick(lambda: Qgis.LayoutUnit.Millimeters, lambda: QgsUnitTypes.LayoutMillimeters)

# ジオメトリ
GT_POINT = pick(lambda: Qgis.GeometryType.Point, lambda: QgsWkbTypes.PointGeometry)
GT_LINE = pick(lambda: Qgis.GeometryType.Line, lambda: QgsWkbTypes.LineGeometry)
GT_POLY = pick(lambda: Qgis.GeometryType.Polygon, lambda: QgsWkbTypes.PolygonGeometry)
WKB_POINT = pick(lambda: Qgis.WkbType.Point, lambda: QgsWkbTypes.Point)
WKB_POINTZ = pick(lambda: Qgis.WkbType.PointZ, lambda: QgsWkbTypes.PointZ)
WKB_LINE = pick(lambda: Qgis.WkbType.LineString, lambda: QgsWkbTypes.LineString)
WKB_LINEZ = pick(lambda: Qgis.WkbType.LineStringZ, lambda: QgsWkbTypes.LineStringZ)
WKB_POLY = pick(lambda: Qgis.WkbType.Polygon, lambda: QgsWkbTypes.Polygon)
WKB_POLYZ = pick(lambda: Qgis.WkbType.PolygonZ, lambda: QgsWkbTypes.PolygonZ)

# その他
FR_NOGEOM = pick(lambda: Qgis.FeatureRequestFlag.NoGeometry, lambda: QgsFeatureRequest.NoGeometry)
LF_POINT = pick(lambda: Qgis.LayerFilter.PointLayer, lambda: QgsMapLayerProxyModel.PointLayer)
LF_LINE = pick(lambda: Qgis.LayerFilter.LineLayer, lambda: QgsMapLayerProxyModel.LineLayer)
LF_POLY = pick(lambda: Qgis.LayerFilter.PolygonLayer, lambda: QgsMapLayerProxyModel.PolygonLayer)
LF_RASTER = pick(lambda: Qgis.LayerFilter.RasterLayer, lambda: QgsMapLayerProxyModel.RasterLayer)
TR_REVERSE = pick(lambda: Qgis.TransformDirection.Reverse, lambda: QgsCoordinateTransform.ReverseTransform)
SNAP_ALL_LAYERS = pick(lambda: Qgis.SnappingMode.AllLayers, lambda: QgsSnappingConfig.AllLayers)
TOL_PIXELS = pick(lambda: QgsTolerance.UnitType.Pixels, lambda: QgsTolerance.Pixels)
VFW_OVERWRITE_LAYER = pick(lambda: QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer,
                           lambda: QgsVectorFileWriter.CreateOrOverwriteLayer)
VFW_OVERWRITE_FILE = pick(lambda: QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteFile,
                          lambda: QgsVectorFileWriter.CreateOrOverwriteFile)
VFW_NOERROR = pick(lambda: QgsVectorFileWriter.WriterError.NoError, lambda: QgsVectorFileWriter.NoError)
SHAPE_ELLIPSE = pick(lambda: QgsLayoutItemShape.Shape.Ellipse, lambda: QgsLayoutItemShape.Ellipse)
SHAPE_TRIANGLE = pick(lambda: QgsLayoutItemShape.Shape.Triangle, lambda: QgsLayoutItemShape.Triangle)
MSG_INFO = pick(lambda: Qgis.MessageLevel.Info, lambda: Qgis.Info)
MSG_WARNING = pick(lambda: Qgis.MessageLevel.Warning, lambda: Qgis.Warning)
MSG_SUCCESS = pick(lambda: Qgis.MessageLevel.Success, lambda: Qgis.Success)


def layer_filters(*names):
    """'point','line','polygon','raster' の組合せ → QgsMapLayerComboBox.setFilters 用"""
    m = {"point": LF_POINT, "line": LF_LINE, "polygon": LF_POLY, "raster": LF_RASTER}
    v = None
    for n in names:
        v = m[n] if v is None else (v | m[n])
    return v

from qgis.PyQt.QtCore import Qt  # noqa: E402
ITEM_AUTO_TRISTATE = pick(lambda: Qt.ItemFlag.ItemIsAutoTristate, lambda: Qt.ItemIsAutoTristate)
