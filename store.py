# -*- coding: utf-8 -*-
"""
FG CAD Studio - CADレイヤ（GeoPackage）の作成・スタイル・編集・元に戻す
"""
import json
import os

from qgis.PyQt.QtCore import QVariant, Qt
from qgis.PyQt.QtGui import QColor, QFont
from qgis.core import (Qgis, QgsProject, QgsVectorLayer, QgsFields, QgsField, QgsWkbTypes,
                       QgsVectorFileWriter, QgsCoordinateTransformContext, QgsFeature,
                       QgsGeometry, QgsPoint, QgsPointXY, QgsLineString, QgsCoordinateReferenceSystem,
                       QgsCategorizedSymbolRenderer, QgsRendererCategory, QgsLineSymbol,
                       QgsSimpleLineSymbolLayer, QgsProperty, QgsSymbolLayer, QgsMarkerSymbol,
                       QgsSingleSymbolRenderer, QgsPalLayerSettings, QgsTextFormat,
                       QgsVectorLayerSimpleLabeling, QgsPropertyCollection, QgsUnitTypes,
                       QgsFeatureRequest, QgsLayerTreeGroup)

from .core.cadmodel import SXF_LINETYPES, SXF_LINETYPE_JA, LINETYPE_PITCH
from . import compat as CP

SECTION_CRS_WKT = ('ENGCRS["FG CAD 断面",EDATUM["section"],CS[Cartesian,2],'
                   'AXIS["chainage (E)",east],AXIS["elevation (N)",north],LENGTHUNIT["metre",1]]')

LINE_FIELDS = [("cad_layer", QVariant.String), ("color", QVariant.String), ("linetype", QVariant.String),
               ("width", QVariant.Double), ("kind", QVariant.String), ("params", QVariant.String),
               ("note", QVariant.String), ("grp", QVariant.String), ("src", QVariant.String)]
POINT_FIELDS = [("cad_layer", QVariant.String), ("color", QVariant.String), ("marker", QVariant.Int),
                ("size", QVariant.Double), ("note", QVariant.String), ("grp", QVariant.String),
                ("src", QVariant.String)]
TEXT_FIELDS = [("cad_layer", QVariant.String), ("color", QVariant.String), ("text", QVariant.String),
               ("height", QVariant.Double), ("angle", QVariant.Double), ("anchor", QVariant.Int),
               ("font", QVariant.String), ("note", QVariant.String), ("grp", QVariant.String),
               ("src", QVariant.String), ("bold", QVariant.Int), ("italic", QVariant.Int),
               ("underline", QVariant.Int)]
KINDS = {"line": ("線", LINE_FIELDS, CP.WKB_LINE),
         "point": ("点", POINT_FIELDS, CP.WKB_POINT),
         "text": ("文字", TEXT_FIELDS, CP.WKB_POINT),
         "line3d": ("3D線", LINE_FIELDS, CP.WKB_LINEZ),
         "point3d": ("3D点", POINT_FIELDS, CP.WKB_POINTZ),
         "fill": ("面", LINE_FIELDS, CP.WKB_POLY),     # 塗りつぶし・ハッチ着色の面（kind: solid / hatch）
         "poly3d": ("3D面", LINE_FIELDS + [("z_bottom", QVariant.Double), ("z_top", QVariant.Double),
                                          ("ext_h", QVariant.Double)], CP.WKB_POLYZ)}
# 3D面：断面図の面を、断面線に沿った細い短冊（下端の標高 z_bottom、高さ ext_h だけ押し出し）の集まりで表す。
# QGIS の標高断面図・3D マップビューで、面として色付きで見える
KINDS_2D = ("line", "point", "text", "fill")       # 取り込み・断面図のデータ単位

# CADの文字基準位置(1左下…9右上) → QGISラベルの象限（0=左上…8=右下, 点に対するラベルの位置）
ANCHOR_QUAD = {1: 2, 2: 1, 3: 0, 4: 5, 5: 4, 6: 3, 7: 8, 8: 7, 9: 6}


def section_crs():
    return QgsCoordinateReferenceSystem(SECTION_CRS_WKT)


def default_gpkg_path():
    home = QgsProject.instance().homePath()
    if home:
        return os.path.join(home, "fg_cad.gpkg")
    return os.path.join(os.path.expanduser("~"), "fg_cad.gpkg")


def _make_fields(spec):
    f = QgsFields()
    for n, t in spec:
        f.append(QgsField(n, t))
    return f


def gpkg_tables(path):
    """GPKG 内のテーブル名（GDAL の共有接続を開かずに sqlite で確認）"""
    if not os.path.exists(path):
        return set()
    import sqlite3
    try:
        con = sqlite3.connect(path)
        try:
            return set(r[0] for r in con.execute("SELECT table_name FROM gpkg_contents"))
        finally:
            con.close()
    except Exception:
        return set()


def ensure_tables(path, tables):
    """[(table, spec, wkb, crs)] のうち無いものを作成（レイヤを開く前にまとめて作る）"""
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    have = gpkg_tables(path)
    for table, spec, wkb, crs in tables:
        if table in have:
            continue
        _create_table(path, table, spec, wkb, crs)
        have.add(table)


def ensure_gpkg_layer(path, table, spec, wkb, crs):
    """GPKG にテーブルが無ければ作成し、QgsVectorLayer を返す"""
    ensure_tables(path, [(table, spec, wkb, crs)])
    uri = "%s|layername=%s" % (path, table)
    lyr = QgsVectorLayer(uri, table, "ogr")
    if not lyr.isValid():
        raise IOError("レイヤを開けません: %s" % uri)
    return lyr


def _create_table(path, table, spec, wkb, crs):
    opts = QgsVectorFileWriter.SaveVectorOptions()
    opts.driverName = "GPKG"
    opts.layerName = table
    opts.actionOnExistingFile = (CP.VFW_OVERWRITE_LAYER if os.path.exists(path)
                                 else CP.VFW_OVERWRITE_FILE)
    w = QgsVectorFileWriter.create(path, _make_fields(spec), wkb, crs, QgsCoordinateTransformContext(), opts)
    if w.hasError() != CP.VFW_NOERROR:
        raise IOError("GeoPackage を作成できません: %s" % w.errorMessage())
    del w


# ---------------------------------------------------------------- 座標系の変換
def convert_features(lyr, target):
    """lyr の全地物を target の座標系に変換 → ([(ジオメトリ, 属性)], 変換した件数, そのままの件数)。
    地物の位置が「target の座標として読むと target の範囲内」で「元の座標系として読むと範囲外」なら、
    座標系の違いに気づかず target の座標のまま保存された地物と見なし、座標を変えない"""
    import math
    from qgis.core import QgsCoordinateTransform, QgsCoordinateReferenceSystem, QgsRectangle
    from .ctx import xform_feature
    prj = QgsProject.instance()
    src = lyr.crs()
    wgs = QgsCoordinateReferenceSystem("EPSG:4326")
    tr = QgsCoordinateTransform(src, target, prj)
    t84 = QgsCoordinateTransform(target, wgs, prj)
    s84 = QgsCoordinateTransform(src, wgs, prj)
    area = target.bounds()
    if area is None or area.isEmpty():
        area = QgsRectangle(-180, -90, 180, 90)
    area = QgsRectangle(area.xMinimum() - 1, area.yMinimum() - 1, area.xMaximum() + 1, area.yMaximum() + 1)

    def inside(xf, p):
        try:
            q = xf.transform(p)
        except Exception:
            return False
        return math.isfinite(q.x()) and math.isfinite(q.y()) and area.contains(q)

    names = lyr.fields().names()
    out, n_tr, n_keep = [], 0, 0
    for ft in lyr.getFeatures():
        attrs = dict(zip(names, ft.attributes()))
        attrs.pop("fid", None)
        g = ft.geometry()
        if g is None or g.isEmpty():
            out.append((QgsGeometry(g), attrs))
            continue
        bb = g.boundingBox()
        c = QgsPointXY(bb.center())
        if inside(t84, c) and not inside(s84, c):
            out.append((QgsGeometry(g), attrs))
            n_keep += 1
            continue
        try:
            g2 = QgsGeometry(g)
            if g2.transform(tr) != 0:
                raise ValueError
            # 円弧の中心・半径、文字の高さ・角度は、地物の付近での変換（相似に近いアフィン）で追従させる
            sz = max(bb.width(), bb.height()) * 0.5
            if sz <= 0:
                sz = 1e-5 if src.isGeographic() else 1.0
            p0 = tr.transform(c)
            px = tr.transform(QgsPointXY(c.x() + sz, c.y()))
            py = tr.transform(QgsPointXY(c.x(), c.y() + sz))
            a, d = (px.x() - p0.x()) / sz, (px.y() - p0.y()) / sz
            b, e = (py.x() - p0.x()) / sz, (py.y() - p0.y()) / sz
            cc, ff = p0.x() - a * c.x() - b * c.y(), p0.y() - d * c.x() - e * c.y()
            _g, _a, na = xform_feature(lyr, ft, (a, b, cc, d, e, ff))
            attrs.update(na)
            out.append((g2, attrs))
            n_tr += 1
        except Exception:
            out.append((QgsGeometry(g), attrs))
            n_keep += 1
    return out, n_tr, n_keep


# ---------------------------------------------------------------- スタイル
STYLE_VER = "6"          # 表示のしかたを変えたら上げる（読み込み時に作り直す）
# 白（CAD の色番号7 などの「前景色」）は、白い地図の上では見えないので黒で表示する（データは白のまま）
COLOR_EXPR = ("CASE WHEN lower(coalesce(\"color\", '#000000')) IN ('#ffffff', '#fefefe', '#fffffe', '#feffff') "
              "THEN '#000000' ELSE coalesce(\"color\", '#000000') END")
def style_line_layer(lyr):
    cats = []
    for i, (name, pitch) in enumerate(SXF_LINETYPES):
        sym = QgsLineSymbol()
        sl = sym.symbolLayer(0)
        if pitch:
            sl.setUseCustomDashPattern(True)
            sl.setCustomDashVector([float(v) for v in pitch])
            sl.setCustomDashPatternUnit(CP.RU_MM)
        sl.setDataDefinedProperty(CP.SL_STROKE_COLOR,
                                  QgsProperty.fromExpression(COLOR_EXPR))
        sl.setDataDefinedProperty(CP.SL_STROKE_WIDTH,
                                  QgsProperty.fromExpression('coalesce("width", 0.25)'))
        cats.append(QgsRendererCategory(name, sym, SXF_LINETYPE_JA[i]))
    sym = QgsLineSymbol()
    sym.symbolLayer(0).setDataDefinedProperty(CP.SL_STROKE_COLOR,
                                              QgsProperty.fromExpression(COLOR_EXPR))
    sym.symbolLayer(0).setDataDefinedProperty(CP.SL_STROKE_WIDTH,
                                              QgsProperty.fromExpression('coalesce("width", 0.25)'))
    cats.append(QgsRendererCategory(None, sym, "その他"))
    r = QgsCategorizedSymbolRenderer("linetype", cats)
    lyr.setRenderer(r)


def style_point_layer(lyr):
    sym = QgsMarkerSymbol.createSimple({"name": "cross2", "size": "2.5", "color": "#000000"})
    sl = sym.symbolLayer(0)
    sl.setDataDefinedProperty(CP.SL_STROKE_COLOR,
                              QgsProperty.fromExpression(COLOR_EXPR))
    sl.setDataDefinedProperty(CP.SL_FILL_COLOR,
                              QgsProperty.fromExpression(COLOR_EXPR))
    sl.setDataDefinedProperty(CP.SL_SIZE, QgsProperty.fromExpression('coalesce("size", 2.5)'))
    sl.setDataDefinedProperty(CP.SL_NAME, QgsProperty.fromExpression(
        "CASE WHEN \"marker\" = 2 THEN 'circle' WHEN \"marker\" = 3 THEN 'cross' WHEN \"marker\" = 4 THEN 'square' "
        "WHEN \"marker\" = 5 THEN 'triangle' WHEN \"marker\" = 6 THEN 'cross2' ELSE 'cross2' END"))
    lyr.setRenderer(QgsSingleSymbolRenderer(sym))


def style_text_layer(lyr):
    # 文字の位置の印は描かない（CAD と同じく文字だけを見せる）。選択したときだけ選択色の点になる
    sym = QgsMarkerSymbol.createSimple({"name": "circle", "size": "0.8", "color": "255,0,0,0",
                                        "outline_style": "no"})
    lyr.setRenderer(QgsSingleSymbolRenderer(sym))
    pal = QgsPalLayerSettings()
    pal.fieldName = "text"
    pal.placement = CP.LP_OVERPOINT
    fmt = QgsTextFormat()
    from .textstyle import display_font
    fmt.setFont(QFont(display_font()))      # この OS にあるフォント（無いフォント名だと開くたびに警告が出る）
    fmt.setSizeUnit(CP.RU_MAP)
    fmt.setSize(2.0)
    fmt.setColor(QColor("#000000"))
    pal.setFormat(fmt)
    props = pal.dataDefinedProperties()
    props.setProperty(CP.PAL_SIZE, QgsProperty.fromExpression('coalesce("height", 2)'))
    props.setProperty(CP.PAL_COLOR, QgsProperty.fromExpression(COLOR_EXPR))
    props.setProperty(CP.PAL_ROTATION, QgsProperty.fromExpression('-coalesce("angle", 0)'))
    # フォント名（属性 font。CAD に書き出すときの名前）は画面の表示には使わない（OS に無いことが多いため）
    # 太字・斜体・下線（属性 bold / italic / underline が 1 のとき）
    for prop, fld in ((CP.PAL_BOLD, "bold"), (CP.PAL_ITALIC, "italic"), (CP.PAL_UNDERLINE, "underline")):
        if prop is not None:
            props.setProperty(prop, QgsProperty.fromExpression('coalesce("%s", 0) = 1' % fld))
    props.setProperty(CP.PAL_OFFSETQUAD, QgsProperty.fromExpression(
        "CASE " + " ".join("WHEN \"anchor\" = %d THEN %d" % (k, v) for k, v in ANCHOR_QUAD.items())
        + " ELSE 2 END"))
    pal.setDataDefinedProperties(props)
    try:
        pal.placementSettings().setAllowDegradedPlacement(True)
    except Exception:
        pass
    pal.displayAll = True
    try:
        pal.placementSettings().setOverlapHandling(CP.OVERLAP_ALLOW if CP.OVERLAP_ALLOW is not None else 2)
    except Exception:
        pass
    lyr.setLabeling(QgsVectorLayerSimpleLabeling(pal))
    lyr.setLabelsEnabled(True)


# 面：塗りつぶし（solid）は塗りつぶし（params の alpha で透過）、ハッチ着色（hatch）は平行線（params の angle・dist）
FILL_PARAM = "map_get(json_to_map(coalesce(\"params\", '{}')), '%s')"
FILL_COLOR_EXPR = ("color_rgba(color_part(coalesce(\"color\", '#808080'), 'red'), "
                   "color_part(coalesce(\"color\", '#808080'), 'green'), "
                   "color_part(coalesce(\"color\", '#808080'), 'blue'), "
                   "coalesce(to_int(%s), 140))" % (FILL_PARAM % "alpha"))


def style_fill_layer(lyr):
    from qgis.core import (QgsFillSymbol, QgsRuleBasedRenderer, QgsLinePatternFillSymbolLayer,
                           QgsSimpleFillSymbolLayer)
    root = QgsRuleBasedRenderer.Rule(None)
    solid = QgsFillSymbol()
    sl = QgsSimpleFillSymbolLayer()
    sl.setStrokeStyle(Qt.NoPen)
    sl.setDataDefinedProperty(CP.SL_FILL_COLOR, QgsProperty.fromExpression(FILL_COLOR_EXPR))
    solid.changeSymbolLayer(0, sl)
    root.appendChild(QgsRuleBasedRenderer.Rule(solid, 0, 0, "\"kind\" = 'solid'", "塗りつぶし"))
    hatch = QgsFillSymbol()
    lp = QgsLinePatternFillSymbolLayer()
    lp.setDistanceUnit(CP.RU_MAP)
    lp.setDataDefinedProperty(CP.SL_LINE_ANGLE, QgsProperty.fromExpression("coalesce(to_real(%s), 45)" % (FILL_PARAM % "angle")))
    lp.setDataDefinedProperty(CP.SL_LINE_DISTANCE, QgsProperty.fromExpression("coalesce(to_real(%s), 1)" % (FILL_PARAM % "dist")))
    sub = lp.subSymbol()
    sub.symbolLayer(0).setDataDefinedProperty(CP.SL_STROKE_COLOR, QgsProperty.fromExpression(COLOR_EXPR))
    sub.symbolLayer(0).setDataDefinedProperty(CP.SL_STROKE_WIDTH, QgsProperty.fromExpression('coalesce("width", 0.18)'))
    hatch.changeSymbolLayer(0, lp)
    root.appendChild(QgsRuleBasedRenderer.Rule(hatch, 0, 0, "\"kind\" <> 'solid' OR \"kind\" IS NULL", "ハッチ着色"))
    lyr.setRenderer(QgsRuleBasedRenderer(root))


def style_poly3d_layer(lyr):
    """3D面：地図（真上から）では断面線に沿った細い短冊なので、同じ色の線で縁取って見えるようにする"""
    from qgis.core import QgsFillSymbol, QgsSimpleFillSymbolLayer
    sym = QgsFillSymbol()
    sl = QgsSimpleFillSymbolLayer()
    sl.setDataDefinedProperty(CP.SL_FILL_COLOR, QgsProperty.fromExpression(FILL_COLOR_EXPR))
    sl.setDataDefinedProperty(CP.SL_STROKE_COLOR, QgsProperty.fromExpression(FILL_COLOR_EXPR))
    sl.setStrokeWidth(0.6)
    sym.changeSymbolLayer(0, sl)
    lyr.setRenderer(QgsSingleSymbolRenderer(sym))


STYLERS = {"poly3d": style_poly3d_layer, "fill": style_fill_layer, "line": style_line_layer, "line3d": style_line_layer, "point": style_point_layer,
           "point3d": style_point_layer, "text": style_text_layer}


def set_3d_renderer(lyr):
    """3D線・3D点・3D面を QGIS の「3D マップビュー」で見られるようにする（色ごとの規則で、地物の色のまま）。
    Z はそのまま標高（絶対）。3D面は下端 Z から ext_h だけ押し出した細い短冊なので、断面に沿った色付きの壁に見える"""
    try:
        from qgis._3d import (QgsRuleBased3DRenderer, QgsPolygon3DSymbol, QgsLine3DSymbol, QgsPoint3DSymbol,
                              QgsPhongMaterialSettings, QgsSimpleLineMaterialSettings)
    except Exception:
        return False                       # 3D の部品が無い QGIS では何もしない
    kind = lyr.customProperty("fgcad/kind") or ""
    if kind not in ("poly3d", "line3d", "point3d"):
        from qgis.core import QgsWkbTypes
        t = QgsWkbTypes.displayString(lyr.wkbType())
        kind = "poly3d" if (lyr.fields().indexOf("ext_h") >= 0 or "Polygon" in t) else ("line3d" if "Line" in t else "point3d")
    absolute = CP.pick(lambda: Qgis.AltitudeClamping.Absolute, lambda: 0)
    colors = set()
    ci = lyr.fields().indexOf("color")
    if ci >= 0:
        for c in lyr.uniqueValues(ci):
            if c not in (None, "") and QColor(str(c)).isValid():
                colors.add(str(c))
    if not colors:
        colors.add("#808080")
    root = QgsRuleBased3DRenderer.Rule(None)
    for c in sorted(colors):
        col = QColor(c)
        if kind == "poly3d":
            sym = QgsPolygon3DSymbol()
            sym.setAltitudeClamping(absolute)
            sym.setExtrusionHeight(0.0)
            dd = sym.dataDefinedProperties()
            dd.setProperty(QgsPolygon3DSymbol.PropertyExtrusionHeight, QgsProperty.fromField("ext_h"))
            sym.setDataDefinedProperties(dd)
            try:
                sym.setAddBackFaces(True)       # 壁を両側から見えるように
            except AttributeError:
                pass
            mat = QgsPhongMaterialSettings()
            mat.setDiffuse(col)
            mat.setAmbient(col.darker(150))
            sym.setMaterialSettings(mat)
        elif kind == "line3d":
            sym = QgsLine3DSymbol()
            sym.setAltitudeClamping(absolute)
            sym.setRenderAsSimpleLines(True)
            sym.setWidth(2.0)
            mat = QgsSimpleLineMaterialSettings()
            mat.setAmbient(col)
            sym.setMaterialSettings(mat)
        else:
            sym = QgsPoint3DSymbol()
            sym.setAltitudeClamping(absolute)
            sym.setShape(QgsPoint3DSymbol.Sphere)
            sym.setShapeProperties({"radius": 0.5})
            mat = QgsPhongMaterialSettings()
            mat.setDiffuse(col)
            mat.setAmbient(col.darker(150))
            sym.setMaterialSettings(mat)
        expr = "coalesce(\"color\", '#808080') = '%s'" % c if ci >= 0 else ""
        root.appendChild(QgsRuleBased3DRenderer.Rule(sym, expr, c))
    lyr.setRenderer3D(QgsRuleBased3DRenderer(root))
    lyr.trigger3DUpdate() if hasattr(lyr, "trigger3DUpdate") else None
    return True


def set_profile_props(lyr):
    """3D線・3D点を QGIS の「標高断面図」で見られるようにする（Z をそのまま標高として使う）"""
    try:
        ep = lyr.elevationProperties()
        absolute = CP.pick(lambda: Qgis.AltitudeClamping.Absolute, lambda: 0)
        vertex = CP.pick(lambda: Qgis.AltitudeBinding.Vertex, lambda: 0)
        ep.setClamping(absolute)
        ep.setBinding(vertex)
        ep.setZOffset(0.0)
        ep.setZScale(1.0)
        ep.setExtrusionEnabled(False)
        try:
            ep.setShowByDefaultInElevationProfilePlots(True)
        except AttributeError:
            pass
        try:
            ep.setRespectLayerSymbology(True)
        except AttributeError:
            pass
        if lyr.customProperty("fgcad/kind") == "poly3d" or lyr.fields().indexOf("ext_h") >= 0:
            # 短冊を下端（Z）から ext_h だけ押し出して、標高断面図・3D で面に見せる
            from qgis.core import QgsFillSymbol, QgsSimpleFillSymbolLayer
            ep.setExtrusionEnabled(True)
            ep.setExtrusionHeight(1.0)              # 既定値（実際の高さは ext_h で決まる）
            dd = ep.dataDefinedProperties()
            dd.setProperty(CP.ELEV_EXTRUSION, QgsProperty.fromField("ext_h"))
            ep.setDataDefinedProperties(dd)
            ep.setRespectLayerSymbology(False)            # 短冊の境目に線が出ないよう、断面図用の塗りを使う
            ps = QgsFillSymbol()
            sl = QgsSimpleFillSymbolLayer()
            sl.setStrokeStyle(Qt.NoPen)
            sl.setDataDefinedProperty(CP.SL_FILL_COLOR, QgsProperty.fromExpression(FILL_COLOR_EXPR))
            ps.changeSymbolLayer(0, sl)
            ep.setProfileFillSymbol(ps)
    except Exception:
        pass


# ---------------------------------------------------------------- ストア
def _add_missing_fields(lyr, spec):
    """古いバージョンで作った GPKG に、後から増えた属性列を追加する"""
    from qgis.core import QgsField
    try:
        miss = [QgsField(n, t) for n, t in spec if lyr.fields().indexOf(n) < 0]
        if miss:
            lyr.dataProvider().addAttributes(miss)
            lyr.updateFields()
    except Exception:
        pass


class CadStore(object):
    """1つの作図空間（平面 or 断面）の CAD レイヤ群"""

    def __init__(self, gpkg, space="plan", title="FG CAD", crs=None, kinds=("line", "point", "text", "line3d", "fill"),
                 add_to_legend=True, group_path=None, prefix=None, extra_tables=None):
        self.gpkg = gpkg
        self.space = space
        self.title = title
        self.enforce_names = space == "plan"
        self.crs = crs if crs is not None else QgsProject.instance().crs()
        self.layers = {}
        self.add_to_legend = add_to_legend
        self.group_path = group_path or ["FG CAD"]
        self.prefix = prefix or ("cad" if space == "plan" else "sec_%s" % space)
        self.undo_stack = []
        self.redo_stack = []
        self.src_tag = None
        self.recreated = False        # GPKG が無くなっていたので作り直した
        self.missing_file = not os.path.exists(gpkg)
        tabs = [(self.table(k), KINDS[k][1], KINDS[k][2], self.crs) for k in kinds] + list(extra_tables or [])
        ensure_tables(gpkg, tabs)
        self._load(kinds)

    def table(self, kind):
        return "%s_%s" % (self.prefix, kind)

    def _group(self):
        root = QgsProject.instance().layerTreeRoot()
        g = root
        for nm in self.group_path:
            child = g.findGroup(nm)
            g = child if child else g.insertGroup(0, nm)
        return g

    def _load(self, kinds):
        prj = QgsProject.instance()
        for k in kinds:
            jname, spec, wkb = KINDS[k]
            table = self.table(k)
            # 既にプロジェクトにあれば再利用
            found = None
            for lyr in (prj.mapLayers().values() if self.add_to_legend else []):
                if lyr.customProperty("fgcad/table") == table and lyr.customProperty("fgcad/gpkg") == self.gpkg:
                    found = lyr
                    break
            place = None
            if found is not None and (self.missing_file or not found.isValid()):
                # GPKG が消された・開けないレイヤ：外して、作り直したファイルで開き直す（同じ位置に）
                node = prj.layerTreeRoot().findLayer(found.id())
                if node is not None:
                    place = (node.parent(), node.parent().children().index(node))
                prj.removeMapLayer(found.id())
                found = None
                self.recreated = True
            if found is None:
                found = self._open(k, *(place or (None, -1)))
            elif self.enforce_names and found.name() != "%s_%s" % (self.title, jname):
                found.setName("%s_%s" % (self.title, jname))      # レイヤ名（XX_線 など）を設定に合わせる
            if k in ("line3d", "point3d", "poly3d"):
                set_profile_props(found)
                set_3d_renderer(found)
            if found.customProperty("fgcad/style_ver") != STYLE_VER:
                STYLERS[k](found)
                found.setCustomProperty("fgcad/style_ver", STYLE_VER)
                found.triggerRepaint()
            self.layers[k] = found
            _add_missing_fields(found, spec)
        # 同じ GPKG の別レイヤへ書込んだ後に初回アクセスすると失敗する環境があるため、先に接続を確立しておく
        for lyr in self.layers.values():
            try:
                lyr.dataProvider().featureCount()
                lyr.extent()
            except Exception:
                pass

    def _open(self, k, parent=None, index=-1):
        """テーブルを開いてプロジェクトに加える"""
        prj = QgsProject.instance()
        jname, spec, wkb = KINDS[k]
        table = self.table(k)
        lyr = ensure_gpkg_layer(self.gpkg, table, spec, wkb, self.crs)
        lyr.setName("%s_%s" % (self.title, jname))
        lyr.setCustomProperty("fgcad/table", table)
        lyr.setCustomProperty("fgcad/gpkg", self.gpkg)
        lyr.setCustomProperty("fgcad/space", self.space)
        lyr.setCustomProperty("fgcad/kind", k)
        STYLERS[k](lyr)
        lyr.setCustomProperty("fgcad/style_ver", STYLE_VER)
        if not self.add_to_legend:
            # 断面図のレイヤはプロジェクトに登録しない（地図の座標系とは別の「断面の座標」なので、登録すると
            # QGIS が地図の座標系との変換を探して「…の間に可能な変換がありません」を出すため）。
            # 断面図ウィンドウのキャンバスだけで表示する。レイヤはこのストアが持ち続ける
            return lyr
        prj.addMapLayer(lyr, False)
        if self.add_to_legend:
            if parent is not None:
                parent.insertLayer(index, lyr)
            else:
                self._group().addLayer(lyr)
        return lyr

    # ---------------------------------------------------- 座標系
    def crs_mismatch(self, target):
        """プロジェクトの座標系と違うレイヤ [(kind, レイヤ)]"""
        out = []
        for k, lyr in self.layers.items():
            try:
                if lyr.crs() != target:
                    out.append((k, lyr))
            except RuntimeError:
                pass
        return out

    def feature_count(self):
        n = 0
        for lyr in self.layers.values():
            try:
                n += lyr.featureCount()
            except RuntimeError:
                pass
        return n

    def adopt_crs(self, target):
        """作図データの座標系を target（プロジェクトの座標系）に合わせる。
        地物は地図上の位置が変わらないよう座標変換する。ただし、座標系の違いのために
        プロジェクトの座標のまま保存されてしまった地物は、座標を変えずに直す。
        戻り値: (座標変換した件数, 座標をそのまま直した件数)"""
        prj = QgsProject.instance()
        root = prj.layerTreeRoot()
        mism = self.crs_mismatch(target)
        if not mism:
            return 0, 0
        n_tr = n_keep = 0
        feats = {}
        for k, lyr in mism:
            feats[k], nt, nk = convert_features(lyr, target)
            n_tr += nt
            n_keep += nk
        # レイヤ一覧での位置・表示を覚えてから、同じ GPKG のレイヤをいったん全部閉じる
        place = {}
        for k, lyr in self.layers.items():
            node = root.findLayer(lyr.id())
            if node is not None:
                parent = node.parent()
                place[k] = (parent, parent.children().index(node), node.itemVisibilityChecked())
        order = sorted(self.layers, key=lambda k: place.get(k, (None, 1e9))[1])
        prj.removeMapLayers([l.id() for l in self.layers.values()])
        self.layers = {}
        self.crs = target
        for k, _l in mism:
            jname, spec, wkb = KINDS[k]
            _create_table(self.gpkg, self.table(k), spec, wkb, target)
        for k in order:
            parent, index, visible = place.get(k, (None, -1, True))
            new = self._open(k, parent, index)
            _add_missing_fields(new, KINDS[k][1])
            n2 = root.findLayer(new.id())
            if n2 is not None:
                n2.setItemVisibilityChecked(visible)
            self.layers[k] = new
        # 書き込む前に、開き直したレイヤの接続を確立しておく（_load と同じ理由）
        for lyr in self.layers.values():
            try:
                lyr.dataProvider().featureCount()
                lyr.extent()
            except Exception:
                pass
        for k, items in feats.items():
            if items:
                self.add_features(k, items)
                self.layers[k].updateExtents()
        self.undo_stack = []
        self.redo_stack = []
        return n_tr, n_keep

    def all_layers(self):
        return [self.layers[k] for k in ("line", "line3d", "point", "text", "fill") if k in self.layers]

    @staticmethod
    def is_cad_layer(lyr):
        return lyr is not None and lyr.customProperty("fgcad/kind") is not None

    # ---------------------------------------------------- 追加・変更
    def add_features(self, kind, items):
        """items: [(QgsGeometry, {field: value})] → 追加した fid のリスト"""
        return self.add_to_layer(self.layers[kind], items)

    def tagging(self, label):
        """取り込み中に追加する地物へ、取り込み元（src＝「取り込みID|説明」）を付ける（with 文で使う）。
        取り込んだデータを、あとで1つのグループとして選択・移動・削除できるようにする"""
        import uuid
        store = self

        class _Tag(object):
            def __enter__(self_):
                store.src_tag = "%s|%s" % (uuid.uuid4().hex[:10], label)
                return store.src_tag

            def __exit__(self_, *a):
                store.src_tag = None
        return _Tag()

    def add_to_layer(self, lyr, items):
        feats = []
        tag = getattr(self, "src_tag", None)
        if tag:
            items = [(g, dict(a, src=a.get("src") or tag)) for g, a in items]
        for geom, attrs in items:
            f = QgsFeature(lyr.fields())
            f.setGeometry(geom)
            for k, v in attrs.items():
                idx = lyr.fields().indexOf(k)
                if idx >= 0:
                    f.setAttribute(idx, v)
            feats.append(f)
        ok, added = lyr.dataProvider().addFeatures(feats)
        if not ok:
            raise IOError("地物を追加できません: %s" % lyr.dataProvider().lastError())
        fids = [f.id() for f in added]
        lyr.triggerRepaint()
        return fids

    def get_feature(self, lyr, fid):
        it = lyr.getFeatures(QgsFeatureRequest(fid))
        f = QgsFeature()
        ok = it.nextFeature(f)
        it.close()
        return f if ok else None

    def change_geometry(self, lyr, fid, geom):
        old = self.get_feature(lyr, fid)
        lyr.dataProvider().changeGeometryValues({fid: geom})
        lyr.triggerRepaint()
        return QgsGeometry(old.geometry()) if old else None

    def delete(self, lyr, fids):
        olds = [QgsFeature(f) for f in lyr.getFeatures(QgsFeatureRequest().setFilterFids(list(fids)))]
        lyr.dataProvider().deleteFeatures(list(fids))
        lyr.triggerRepaint()
        return olds

    # ---------------------------------------------------- 元に戻す
    def push_undo(self, ops):
        """ops: [("added", lyr, [fids]) | ("changed", lyr, fid, old_geom) | ("deleted", lyr, [feats])
                 | ("attrs", lyr, fid, {idx: old})]。新しい操作をしたら「やり直す」の記録は消える"""
        if ops:
            self.undo_stack.append(ops)
            del self.undo_stack[:-100]
            self.redo_stack = []

    def _revert(self, ops):
        """ops を取り消す → 取り消した操作を元に戻すための ops（同じ形。もう一度 _revert すれば元どおり）"""
        inv = []
        for op in reversed(ops):
            lyr = op[1]
            pr = lyr.dataProvider()
            if op[0] == "added":
                feats = [QgsFeature(f) for f in lyr.getFeatures(QgsFeatureRequest().setFilterFids(list(op[2])))]
                pr.deleteFeatures(op[2])
                inv.append(("deleted", lyr, feats))
            elif op[0] == "changed":
                cur = self.get_feature(lyr, op[2])
                pr.changeGeometryValues({op[2]: op[3]})
                inv.append(("changed", lyr, op[2], QgsGeometry(cur.geometry()) if cur else op[3]))
            elif op[0] == "deleted":
                old_ids = [f.id() for f in op[2]]
                ok, added = pr.addFeatures([QgsFeature(f) for f in op[2]])
                new_ids = [f.id() for f in added]
                inv.append(("added", lyr, new_ids))
                self._remap(lyr, dict(zip(old_ids, new_ids)))     # 復活した地物の番号が変わるので付け替える
            elif op[0] == "attrs":
                cur = self.get_feature(lyr, op[2])
                inv.append(("attrs", lyr, op[2], {i: cur.attributes()[i] for i in op[3]} if cur else op[3]))
                pr.changeAttributeValues({op[2]: op[3]})
            lyr.triggerRepaint()
        return inv

    def _remap(self, lyr, m):
        if not m:
            return
        for stack in (self.undo_stack, self.redo_stack):
            for ops in stack:
                for i, op in enumerate(ops):
                    if op[1] is not lyr:
                        continue
                    if op[0] == "added":
                        ops[i] = ("added", lyr, [m.get(x, x) for x in op[2]])
                    elif op[0] in ("changed", "attrs"):
                        ops[i] = (op[0], lyr, m.get(op[2], op[2]), op[3])

    def undo(self):
        if not self.undo_stack:
            return False
        ops = self.undo_stack.pop()
        self.redo_stack.append(self._revert(ops))
        return True

    def redo(self):
        """「元に戻す」で戻しすぎたときに、ひとつ進める"""
        if not getattr(self, "redo_stack", None):
            return False
        ops = self.redo_stack.pop()
        self.undo_stack.append(self._revert(ops))
        return True
