# -*- coding: utf-8 -*-
"""
FG CAD Studio - 作図マップツールの枠組み（スナップ・座標入力・ラバーバンド・地物選択）
"""
import json
import math
import re

from qgis.PyQt.QtCore import Qt, QPoint
from qgis.PyQt.QtGui import QColor
from qgis.core import (QgsWkbTypes, QgsGeometry, QgsPointXY, QgsPoint, QgsLineString, QgsRectangle,
                       QgsCoordinateTransform, QgsProject, QgsFeatureRequest, QgsVectorLayer,
                       QgsMapLayer, QgsSnappingConfig, QgsTolerance, Qgis)
from qgis.gui import QgsMapTool, QgsRubberBand, QgsSnapIndicator, QgsVertexMarker

from .core import geom as G
from . import compat as CP


# ================================================================ 幾何変換ヘルパ
def pts_to_geom(pts, z=False):
    if z:
        return QgsGeometry(QgsLineString([QgsPoint(p[0], p[1], p[2] if len(p) > 2 and p[2] is not None else 0.0)
                                          for p in pts]))
    return QgsGeometry.fromPolylineXY([QgsPointXY(p[0], p[1]) for p in pts])


def geom_parts(g):
    """QgsGeometry → [(pts, closed)] 線・面の各部分（曲線は分割）"""
    if g is None or g.isEmpty():
        return []
    if QgsWkbTypes.isCurvedType(g.wkbType()):
        g = QgsGeometry(g.constGet().segmentize())
    out = []
    t = QgsWkbTypes.geometryType(g.wkbType())
    if t == CP.GT_LINE:
        lines = g.asMultiPolyline() if g.isMultipart() else [g.asPolyline()]
        for ln in lines:
            pts = [(p.x(), p.y()) for p in ln]
            if len(pts) >= 2:
                out.append((pts, G.dist(pts[0], pts[-1]) < 1e-9))
    elif t == CP.GT_POLY:
        polys = g.asMultiPolygon() if g.isMultipart() else [g.asPolygon()]
        for poly in polys:
            for ring in poly:
                pts = [(p.x(), p.y()) for p in ring]
                if len(pts) >= 3:
                    out.append((pts, True))
    elif t == CP.GT_POINT:
        pp = g.asMultiPoint() if g.isMultipart() else [g.asPoint()]
        for p in pp:
            out.append(([(p.x(), p.y())], False))
    return out


def geom_z_points(g):
    """Z付き頂点列（各部分）"""
    out = []
    for part in g.constParts():
        if hasattr(part, "is3D") and hasattr(part, "x") and not hasattr(part, "points"):   # 点（QgsPoint）
            out.append([(part.x(), part.y(), part.z() if part.is3D() else None)])
        elif hasattr(part, "points"):
            out.append([(p.x(), p.y(), p.z() if p.is3D() else None) for p in part.points()])
        else:
            try:
                ring = part.exteriorRing()
                out.append([(p.x(), p.y(), p.z() if p.is3D() else None) for p in ring.points()])
            except Exception:
                pass
    return out


class PickInfo(object):
    def __init__(self, layer, fid, pts, closed, click, geom, attrs):
        self.layer = layer
        self.fid = fid
        self.pts = pts
        self.closed = closed
        self.click = click
        self.geom = geom
        self.attrs = attrs or {}
        self.seg_index, self.foot, _ = G.nearest_segment(pts, click) if len(pts) > 1 else (0, pts[0], 0)

    @property
    def is_cad(self):
        return self.layer is not None and self.layer.customProperty("fgcad/kind") is not None

    @property
    def params(self):
        try:
            return json.loads(self.attrs.get("params") or "{}") or {}
        except Exception:
            return {}

    def segment(self):
        i = self.seg_index or 0
        return self.pts[i], self.pts[min(i + 1, len(self.pts) - 1)]


def pick_feature(canvas, pt, tol_px=8, geom_types=("line", "polygon"), cad_only=False, layers=None):
    """クリック位置付近の地物を選ぶ（CAD レイヤ優先）"""
    tol = tol_px * canvas.mapUnitsPerPixel()
    best = None
    dcrs = canvas.mapSettings().destinationCrs()
    want = set()
    if "line" in geom_types:
        want.add(CP.GT_LINE)
    if "polygon" in geom_types:
        want.add(CP.GT_POLY)
    if "point" in geom_types:
        want.add(CP.GT_POINT)
    cand_layers = layers if layers is not None else canvas.layers()
    for lyr in cand_layers:
        if not isinstance(lyr, QgsVectorLayer) or lyr.geometryType() not in want:
            continue
        is_cad = lyr.customProperty("fgcad/kind") is not None
        if cad_only and not is_cad:
            continue
        if lyr.customProperty("fgcad/kind") == "text":
            continue
        tr = None
        if lyr.crs().isValid() and dcrs.isValid() and lyr.crs() != dcrs:
            tr = QgsCoordinateTransform(lyr.crs(), dcrs, QgsProject.instance())
        rect = QgsRectangle(pt[0] - tol, pt[1] - tol, pt[0] + tol, pt[1] + tol)
        if tr:
            try:
                rect = tr.transformBoundingBox(rect, CP.TR_REVERSE)
            except Exception:
                continue
        req = QgsFeatureRequest().setFilterRect(rect).setLimit(200)
        for f in lyr.getFeatures(req):
            g = QgsGeometry(f.geometry())
            if g.isEmpty():
                continue
            if tr:
                g.transform(tr)
            for pts, closed in geom_parts(g):
                if len(pts) == 1:
                    d = G.dist(pts[0], pt)
                else:
                    d = G.nearest_segment(pts, pt)[2]
                d_eff = d - (tol * 0.3 if is_cad else 0.0)
                if d <= tol and (best is None or d_eff < best[0]):
                    attrs = dict(zip(lyr.fields().names(), f.attributes()))
                    best = (d_eff, PickInfo(lyr, f.id(), pts, closed, pt, g, attrs))
    return best[1] if best else None


def polygon_at(canvas, pt, store_layers=None):
    """点を含む閉じた図形（ポリゴン地物 or 閉じた CAD 線）を探し rings を返す"""
    dcrs = canvas.mapSettings().destinationCrs()
    best = None
    for lyr in canvas.layers():
        if not isinstance(lyr, QgsVectorLayer):
            continue
        gt = lyr.geometryType()
        if gt not in (CP.GT_POLY, CP.GT_LINE):
            continue
        tr = None
        if lyr.crs().isValid() and dcrs.isValid() and lyr.crs() != dcrs:
            tr = QgsCoordinateTransform(lyr.crs(), dcrs, QgsProject.instance())
        p = QgsPointXY(pt[0], pt[1])
        rect = QgsRectangle(p.x() - 1e-6, p.y() - 1e-6, p.x() + 1e-6, p.y() + 1e-6)
        if gt == CP.GT_LINE:
            rect = canvas.extent()
        if tr:
            try:
                rect = tr.transformBoundingBox(rect, CP.TR_REVERSE)
            except Exception:
                continue
        for f in lyr.getFeatures(QgsFeatureRequest().setFilterRect(rect).setLimit(5000)):
            g = QgsGeometry(f.geometry())
            if tr:
                g.transform(tr)
            if gt == CP.GT_LINE:
                for pts, closed in geom_parts(g):
                    if closed and len(pts) >= 4:
                        pg = QgsGeometry.fromPolygonXY([[QgsPointXY(*q) for q in pts]])
                        if pg.contains(QgsGeometry.fromPointXY(p)):
                            a = pg.area()
                            if best is None or a < best[0]:
                                best = (a, [pts])
            else:
                if g.contains(QgsGeometry.fromPointXY(p)):
                    polys = g.asMultiPolygon() if g.isMultipart() else [g.asPolygon()]
                    for poly in polys:
                        pg = QgsGeometry.fromPolygonXY(poly)
                        if pg.contains(QgsGeometry.fromPointXY(p)):
                            rings = [[(q.x(), q.y()) for q in r] for r in poly]
                            a = pg.area()
                            if best is None or a < best[0]:
                                best = (a, rings)
    return best[1] if best else None


# ================================================================ 座標入力の解析
NUM = r"[-+]?\d+(?:\.\d*)?(?:[eE][-+]?\d+)?|[-+]?\.\d+"


def parse_input(text, last=None, survey_xy=False):
    """'x,y' / '@dx,dy' / '@d<a' / 'd' / '<a' を解釈。
    戻り値: ("point", (x,y)) | ("dist", d) | ("angle", a) | None"""
    s = text.strip().replace("，", ",").replace("＜", "<").replace("＠", "@").replace(" ", "")
    if not s:
        return None
    m = re.fullmatch(r"@(%s)<(%s)" % (NUM, NUM), s)
    if m and last is not None:
        return "point", G.polar(last, float(m.group(1)), float(m.group(2)))
    m = re.fullmatch(r"@(%s),(%s)" % (NUM, NUM), s)
    if m and last is not None:
        a, b = float(m.group(1)), float(m.group(2))
        if survey_xy:
            a, b = b, a
        return "point", (last[0] + a, last[1] + b)
    m = re.fullmatch(r"(%s),(%s)" % (NUM, NUM), s)
    if m:
        a, b = float(m.group(1)), float(m.group(2))
        if survey_xy:
            a, b = b, a
        return "point", (a, b)
    m = re.fullmatch(r"<(%s)" % NUM, s)
    if m:
        return "angle", float(m.group(1))
    m = re.fullmatch(NUM, s)
    if m:
        return "dist", float(s)
    return None


# ================================================================ 作図ツール
class CadTool(QgsMapTool):
    """コマンド（commands.Command）を実行する汎用マップツール"""

    def __init__(self, canvas, command, ctx):
        super(CadTool, self).__init__(canvas)
        self.canvas_ = canvas
        self.cmd = command
        self.ctx = ctx
        self.points = []
        self.picks = []
        self.cur = None
        self.rb = QgsRubberBand(canvas, CP.GT_LINE)
        self.rb.setColor(QColor(230, 0, 180, 220))
        self.rb.setWidth(2)
        self.rb_pts = QgsRubberBand(canvas, CP.GT_POINT)
        self.rb_pts.setColor(QColor(0, 120, 255))
        self.rb_pts.setIconSize(8)
        self.rb_pick = QgsRubberBand(canvas, CP.GT_LINE)
        self.rb_pick.setColor(QColor(255, 140, 0, 200))
        self.rb_pick.setWidth(4)
        self.snap_ind = QgsSnapIndicator(canvas)
        from .snap import SnapEngine, SnapMarker
        self.snapper = SnapEngine(canvas, ctx.s, ctx)
        self.marker = SnapMarker(canvas)
        self.rb_guide = QgsRubberBand(canvas, CP.GT_LINE)
        self.rb_guide.setColor(QColor(0, 150, 200, 160))
        self.rb_guide.setWidth(1)
        self.rb_guide.setLineStyle(Qt.DashLine)
        self.snap_kind = None
        self.constraint = None
        self.drawing_free = False
        self.setCursor(Qt.CrossCursor)

    # ------------------------------------------------------------ 状態
    def step(self):
        steps = self.cmd.steps
        n = len(self.points) + len(self.picks)
        if self.cmd.repeat:
            if n < len(steps):
                return steps[n]
            return steps[-1]
        return steps[n] if n < len(steps) else None

    def prompt(self):
        st = self.step()
        base = self.cmd.label
        if st is None:
            return base
        return "%s：%s" % (base, st[1])

    def reset(self):
        self.drawing_free = False
        self.points = []
        self.picks = []
        self.rb.reset(CP.GT_LINE)
        self.rb_pts.reset(CP.GT_POINT)
        self.rb_pick.reset(CP.GT_LINE)
        self.cmd.reset()
        self.ctx.status(self.prompt())

    def activate(self):
        super(CadTool, self).activate()
        self.ctx.active_tool = self
        self.ctx.cmd = self.cmd
        self.ctx.status(self.prompt())
        if self.cmd.immediate:
            self._finish()

    def deactivate(self):
        self.rb.reset(CP.GT_LINE)
        self.rb_pts.reset(CP.GT_POINT)
        self.rb_pick.reset(CP.GT_LINE)
        self.snap_ind.setMatch(type(self.snap_ind.match())())
        self.marker.remove()
        self.rb_guide.reset(CP.GT_LINE)
        if self.ctx.active_tool is self:
            self.ctx.active_tool = None
        super(CadTool, self).deactivate()

    # ------------------------------------------------------------ 座標
    def last_point(self):
        return self.points[-1] if self.points else None

    def _resolve(self, e):
        """作図補助（オブジェクトスナップ・直交・角度刻み・平行/直角・グリッド）と距離・角度固定を適用"""
        from .snap import constrain, SNAP_LABEL
        q = self.toMapCoordinates(e.pos())
        raw = (q.x(), q.y())
        last = self.last_point()
        st = self.step()
        is_pt = st is not None and st[0] == "point"
        sp, kind = self.snapper.snap(raw, last if is_pt else None)
        self.rb_guide.reset(CP.GT_LINE)
        self.constraint = None
        if sp is not None and kind != "grid":
            self.snap_kind = SNAP_LABEL.get(kind)
            self.marker.show(sp, kind)
            p = sp
            lock_d = self.ctx.lock_dist()
            if last is not None and is_pt and lock_d is not None and not (e.modifiers() & Qt.ControlModifier):
                p = self.ctx.polar_real(last, lock_d, G.angle_deg(last, p))
            return p
        self.marker.hide()
        self.snap_kind = None
        p = raw
        if last is not None and is_pt:
            lock_a = self.ctx.lock_angle()
            lock_d = self.ctx.lock_dist()
            if lock_a is not None:
                la = self.ctx.angle_to_map(lock_a, last)
                d = G.dot(G.sub(p, last), (math.cos(math.radians(la)), math.sin(math.radians(la))))
                p = G.polar(last, d, la)
                dirv = la
                self.constraint = "角度固定"
            else:
                p, dirv, self.constraint = constrain(self.ctx, last, p, bool(e.modifiers() & Qt.ShiftModifier))
                if dirv is None and kind == "grid":
                    p = sp
                    self.snap_kind = SNAP_LABEL.get("grid")
                    self.marker.show(sp, "grid")
            if lock_d is not None:
                p = self.ctx.polar_real(last, lock_d, G.angle_deg(last, p) if G.dist(last, p) > 1e-12
                                        else (dirv if dirv is not None else 0.0))
            if dirv is not None:
                L = 5000 * self.canvas_.mapUnitsPerPixel()
                self.rb_guide.addPoint(QgsPointXY(*G.polar(last, -L, dirv)), False)
                self.rb_guide.addPoint(QgsPointXY(*G.polar(last, L, dirv)), True)
        elif kind == "grid":
            p = sp
            self.snap_kind = SNAP_LABEL.get("grid")
            self.marker.show(sp, "grid")
        return p

    def pick_reference(self, mode):
        """平行/直角の基準線を次のクリックで選ぶ"""
        self.ref_pick = mode
        self.ctx.status("基準にする線をクリックしてください（%s）" % ("平行" if mode == "par" else "直角"))

    # ------------------------------------------------------------ マウス
    def canvasMoveEvent(self, e):
        if self.drawing_free:
            q = self.toMapCoordinates(e.pos())
            p = (q.x(), q.y())
            if G.dist(self.points[-1], p) > 2 * self.canvas_.mapUnitsPerPixel():
                self.points.append(p)
            self.rb.reset(CP.GT_LINE)
            if len(self.points) >= 2:
                self.rb.addGeometry(pts_to_geom(self.points), None)
            return
        p = self._resolve(e)
        self.cur = p
        self._preview(p)
        last = self.last_point()
        if last is not None:
            try:
                tag = "  [%s]" % "・".join(x for x in (self.snap_kind, self.constraint) if x) \
                    if (self.snap_kind or self.constraint) else ""
                self.ctx.status("%s   L=%s（%s）  %s%s" % (self.prompt(), self.ctx.fmt_dist(last, p), self.ctx.dist_mode_label(),
                                                         self.ctx.fmt_dir(last, p), tag))
            except Exception:
                self.ctx.status("%s   L=%.3f" % (self.prompt(), G.dist(last, p)))
        else:
            try:
                tag = "  [%s]" % self.snap_kind if self.snap_kind else ""
                self.ctx.status("%s   %s%s" % (self.prompt(), self.ctx.fmt_coord(p, multiline=False), tag))
            except Exception:
                pass

    def _preview(self, p):
        self.rb.reset(CP.GT_LINE)
        try:
            geoms = self.cmd.preview(self.ctx, self.points, self.picks, p)
        except Exception:
            geoms = []
        for pts in geoms or []:
            if len(pts) >= 2:
                self.rb.addGeometry(pts_to_geom(pts), None)

    def canvasPressEvent(self, e):
        if getattr(self.cmd, "freehand", False) and e.button() == Qt.LeftButton and not getattr(self, "ref_pick", None):
            self.drawing_free = True
            p = self._resolve(e)
            self.points = [p]

    def canvasReleaseEvent(self, e):
        if getattr(self, "ref_pick", None) and e.button() == Qt.LeftButton:
            q = self.toMapCoordinates(e.pos())
            pk = pick_feature(self.canvas_, (q.x(), q.y()))
            if pk is None:
                self.ctx.warn("線が見つかりません")
                return
            a, b = pk.segment()
            self.ctx.s.ref_angle = G.angle_deg(a, b)
            self.ctx.s.ref_mode = self.ref_pick
            self.ref_pick = None
            if self.ctx.on_aid_changed:
                self.ctx.on_aid_changed()
            self.ctx.status("基準線を設定しました（%s）。%s" % ("平行" if self.ctx.s.ref_mode == "par" else "直角", self.prompt()))
            return
        if getattr(self.cmd, "freehand", False) and e.button() == Qt.LeftButton:
            if self.drawing_free:
                self.drawing_free = False
                p = self._resolve(e)
                if not self.points or G.dist(self.points[-1], p) > 0:
                    self.points.append(p)
                if len(self.points) >= 2:
                    self._finish()
                else:
                    self.reset()
            return
        if e.button() == Qt.RightButton:
            if self.cmd.repeat and len(self.points) >= self.cmd.min_points:
                self._finish()
            else:
                self.reset()
            return
        if e.button() != Qt.LeftButton:
            return
        p = self._resolve(e)
        self.feed_point(p)

    def feed_point(self, p):
        st = self.step()
        if st is None:
            return
        if st[0] == "pick":
            pk = pick_feature(self.canvas_, p, geom_types=st[2] if len(st) > 2 else ("line", "polygon"),
                              cad_only=False)
            if pk is None:
                self.ctx.warn("線（地物）が見つかりません。線の近くをクリックしてください")
                return
            self.picks.append(pk)
            self.rb_pick.addGeometry(pts_to_geom(pk.pts), None)
        else:
            self.points.append(p)
            self.rb_pts.addPoint(QgsPointXY(p[0], p[1]))
        nxt = self.step()
        if self.cmd.ready(self.ctx, self.points, self.picks):
            self._finish()
        else:
            self.ctx.status(self.prompt())

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.reset()
            e.accept()
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter):
            if self.cmd.repeat and len(self.points) >= self.cmd.min_points:
                self._finish()
            e.accept()
        elif e.key() == Qt.Key_Backspace and self.points:
            self.points.pop()
            self.rb_pts.reset(CP.GT_POINT)
            for q in self.points:
                self.rb_pts.addPoint(QgsPointXY(q[0], q[1]))
            if self.cur:
                self._preview(self.cur)
            e.accept()
        else:
            e.ignore()

    # ------------------------------------------------------------ キーボード座標入力
    def handle_input(self, text):
        st = self.step()
        last = self.last_point()
        try:
            r = self.ctx.parse_input(text, last, self.cur)
        except ValueError as ex:
            r = None
        if r is None:
            self.ctx.warn("入力を解釈できません: %s（例: 100,200 / @10,5 / @25<30 / @25<30°15′ / 25 / <30 / 36°30′15″,136°45′10″）" % text)
            return
        kind, v = r
        if kind == "angle":
            self.ctx.set_lock_angle_map(v)
            return
        if kind == "dist":
            if st is not None and st[0] == "point" and last is not None:
                ang = self.ctx.lock_angle()
                ang = self.ctx.angle_to_map(ang, last) if ang is not None else (
                    G.angle_deg(last, self.cur) if self.cur else self.ctx.ucs())
                self.feed_point(self.ctx.polar_real(last, v, ang))
            else:
                self.cmd.numeric_input(self.ctx, v)
                if self.cur:
                    self._preview(self.cur)
            return
        if st is not None and st[0] == "point":
            self.feed_point(v)
        else:
            self.ctx.warn("今は線（地物）を選択する段階です")

    # ------------------------------------------------------------ 確定
    def _finish(self):
        self.ctx.cmd = self.cmd
        self.ctx.begin()
        try:
            msg = self.cmd.finish(self.ctx, self.points, self.picks)
            if msg:
                self.ctx.info(msg)
        except Exception as ex:
            import traceback
            self.ctx.warn("%s: %s" % (self.cmd.label, ex))
            traceback.print_exc()
        finally:
            self.ctx.end()
        self.reset()


# ================================================================ スナップ設定
def configure_snapping(utils, enabled=True, tol_px=12):
    cfg = utils.config()
    cfg.setEnabled(enabled)
    cfg.setMode(CP.SNAP_ALL_LAYERS)
    try:
        cfg.setTypeFlag(Qgis.SnappingType.Vertex | Qgis.SnappingType.Segment |
                        Qgis.SnappingType.MiddleOfSegment | Qgis.SnappingType.Centroid |
                        Qgis.SnappingType.LineEndpoint)
    except Exception:
        try:
            cfg.setTypeFlag(Qgis.SnappingTypes(Qgis.SnappingType.Vertex | Qgis.SnappingType.Segment)) if hasattr(cfg, 'setTypeFlag') else cfg.setType(QgsSnappingConfig.VertexAndSegment)
        except Exception:
            pass
    cfg.setTolerance(tol_px)
    cfg.setUnits(CP.TOL_PIXELS)
    cfg.setIntersectionSnapping(True)
    utils.setConfig(cfg)
    return cfg
