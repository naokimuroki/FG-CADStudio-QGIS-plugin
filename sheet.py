# -*- coding: utf-8 -*-
"""
FG CAD Studio - 方眼紙

用紙サイズ・縮尺・方眼間隔から、地図上に灰色破線の方眼（と用紙枠）を作る。
置き場所はキャンバス上でマウスを動かして決める（基準の角を既存の点・頂点に吸着できる）。
決定すると作図データ（GPKG）の CADレイヤ「方眼」「図枠」に線として書き込むので、そのまま CAD に出力できる。
"""
import json
import math
import uuid

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.core import (QgsGeometry, QgsPointXY, QgsRectangle, QgsVectorLayer, QgsFeatureRequest, QgsProject,
                       QgsCoordinateTransform, QgsWkbTypes, QgsPrintLayout, QgsLayoutItemMap, QgsLayoutSize,
                       QgsLayoutPoint)
from qgis.gui import QgsMapTool, QgsRubberBand, QgsVertexMarker

from . import compat as CP
from .tools import pts_to_geom

# 用紙（mm, 縦置きの 幅×高さ）
PAPERS = [("A0", 841, 1189), ("A1", 594, 841), ("A2", 420, 594), ("A3", 297, 420), ("A4", 210, 297),
          ("B1", 728, 1030), ("B2", 515, 728), ("B3", 364, 515), ("B4", 257, 364)]
PAPER_MM = dict((n, (w, h)) for n, w, h in PAPERS)

ANCHORS = [("ll", "左下"), ("lr", "右下"), ("ul", "左上"), ("ur", "右上"), ("c", "中心")]

GRID_LAYER = "方眼"
FRAME_LAYER = "図枠"
GRID_COLOR = "#999999"
FRAME_COLOR = "#666666"


class SheetDef(object):
    def __init__(self, **kw):
        self.paper = "A1"
        self.landscape = True
        self.custom_w = 0.0        # 自由サイズ（mm）。0 なら paper を使う
        self.custom_h = 0.0
        self.scale = 500.0
        self.step = 5.0            # 方眼間隔（m, 地図単位）
        self.margin = 0.0          # 用紙の余白（mm）
        self.major = 0             # 何マスごとに太線（0=なし）
        self.angle = 0.0           # 用紙の向き（地図X軸から反時計回り、度）
        self.anchor = "ll"         # 基準にする方眼の角
        self.align = False         # 方眼線を座標の切りの良い値にそろえる（向き 0° のとき）
        self.frame = True          # 用紙枠も書く
        self.labels = False        # 方眼に座標値を記入
        self.snap_points = True
        self.snap_vertices = False
        self.grid_layer = GRID_LAYER    # 方眼を記録する CAD レイヤ
        self.frame_layer = FRAME_LAYER  # 用紙枠を記録する CAD レイヤ
        for k, v in kw.items():
            setattr(self, k, v)

    def to_dict(self):
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, d):
        s = cls()
        for k, v in (d or {}).items():
            if hasattr(s, k):
                setattr(s, k, v)
        return s

    # ---------------------------------------------------- 寸法
    def paper_mm(self):
        if self.custom_w > 0 and self.custom_h > 0:
            w, h = self.custom_w, self.custom_h
        else:
            w, h = PAPER_MM.get(self.paper, (594, 841))
        if self.landscape and h > w or (not self.landscape and w > h):
            w, h = h, w
        return float(w), float(h)

    def paper_m(self):
        w, h = self.paper_mm()
        k = float(self.scale) / 1000.0
        return w * k, h * k

    def counts(self):
        """用紙（余白を除く）に入る方眼のマス数"""
        W, H = self.paper_m()
        m = self.margin * float(self.scale) / 1000.0
        st = max(1e-9, float(self.step))
        nx = int(math.floor((W - 2 * m) / st + 1e-9))
        ny = int(math.floor((H - 2 * m) / st + 1e-9))
        return max(1, nx), max(1, ny)

    def title(self):
        w, h = self.paper_mm()
        nm = ("%s%s" % (self.paper, "横" if self.landscape else "縦")) if not (self.custom_w > 0 and self.custom_h > 0) \
            else "%g×%gmm" % (w, h)
        return "%s 1:%g 方眼%gm" % (nm, self.scale, self.step)

    # ---------------------------------------------------- 形（ローカル座標：基準点が原点・用紙X軸が x）
    def local_rects(self):
        """(方眼の矩形, 用紙の矩形)  各 (x0, y0, x1, y1)。原点＝基準の角（中心）"""
        W, H = self.paper_m()
        m = self.margin * float(self.scale) / 1000.0
        nx, ny = self.counts()
        gw, gh = nx * self.step, ny * self.step
        a = self.anchor
        # 方眼の矩形（原点＝基準の角）
        gx0 = {"ll": 0, "ul": 0, "lr": -gw, "ur": -gw, "c": -gw / 2.0}[a]
        gy0 = {"ll": 0, "lr": 0, "ul": -gh, "ur": -gh, "c": -gh / 2.0}[a]
        grid = (gx0, gy0, gx0 + gw, gy0 + gh)
        # 用紙は方眼を基準の角の側に寄せて配置（余白を確保）、中心のときは中央
        if a in ("ll", "ul"):
            px0 = gx0 - m
        elif a in ("lr", "ur"):
            px0 = gx0 + gw + m - W
        else:
            px0 = gx0 + gw / 2.0 - W / 2.0
        if a in ("ll", "lr"):
            py0 = gy0 - m
        elif a in ("ul", "ur"):
            py0 = gy0 + gh + m - H
        else:
            py0 = gy0 + gh / 2.0 - H / 2.0
        paper = (px0, py0, px0 + W, py0 + H)
        return grid, paper

    def build(self, anchor_pt, label_xy=None):
        """地図座標で {"grid": [(pts, major)], "frame": pts, "grid_rect": pts, "labels": [(p, text, angle)]}"""
        ox, oy = anchor_pt
        a = math.radians(float(self.angle))
        ca, sa = math.cos(a), math.sin(a)

        def T(x, y):
            return (ox + x * ca - y * sa, oy + x * sa + y * ca)
        (gx0, gy0, gx1, gy1), (px0, py0, px1, py1) = self.local_rects()
        st = float(self.step)
        nx, ny = self.counts()
        mj = int(self.major or 0)
        lines = []
        for i in range(nx + 1):
            x = gx0 + i * st
            lines.append(([T(x, gy0), T(x, gy1)], bool(mj and i % mj == 0)))
        for j in range(ny + 1):
            y = gy0 + j * st
            lines.append(([T(gx0, y), T(gx1, y)], bool(mj and j % mj == 0)))
        frame = [T(px0, py0), T(px1, py0), T(px1, py1), T(px0, py1), T(px0, py0)]
        grect = [T(gx0, gy0), T(gx1, gy0), T(gx1, gy1), T(gx0, gy1), T(gx0, gy0)]
        labels = []
        if self.labels:
            every = mj if mj else 1
            off = 1.5 * float(self.scale) / 1000.0
            for i in range(0, nx + 1, every):
                x = gx0 + i * st
                p = T(x, gy0 - off)
                q = T(x, gy0)
                val = (label_xy(q)[0] if label_xy else q[0]) if abs(self.angle) < 1e-9 else i * st
                labels.append((p, _fmt_coord(val), self.angle, 8))
            for j in range(0, ny + 1, every):
                y = gy0 + j * st
                p = T(gx0 - off, y)
                q = T(gx0, y)
                val = (label_xy(q)[1] if label_xy else q[1]) if abs(self.angle) < 1e-9 else j * st
                labels.append((p, _fmt_coord(val), self.angle, 6))
        return {"grid": lines, "frame": frame, "grid_rect": grect, "labels": labels,
                "paper_center": T((px0 + px1) / 2.0, (py0 + py1) / 2.0)}

    def align_point(self, p):
        """方眼線を座標の切りの良い値にそろえる（基準の角を方眼間隔の倍数へ）"""
        if not self.align or abs(float(self.angle)) > 1e-9:
            return p
        st = float(self.step)
        return (round(p[0] / st) * st, round(p[1] / st) * st)


def _fmt_coord(v):
    return ("%.3f" % v).rstrip("0").rstrip(".")


# ======================================================== 吸着（点・頂点）
def find_snap(canvas, p, tol_px=14, points=True, vertices=False, exclude_ids=()):
    """キャンバス上の表示中ベクタの点（と線・面の頂点）から p に最も近いものを返す (x, y) / None"""
    if not points and not vertices:
        return None
    mupp = canvas.mapUnitsPerPixel()
    tol = tol_px * mupp
    dst = canvas.mapSettings().destinationCrs()
    best, bd = None, tol
    for lyr in canvas.layers():
        if not isinstance(lyr, QgsVectorLayer) or lyr.id() in exclude_ids:
            continue
        gt = lyr.geometryType()
        is_pt = gt == CP.GT_POINT
        if is_pt and not points:
            continue
        if not is_pt and not vertices:
            continue
        if gt not in (CP.GT_POINT, CP.GT_LINE, CP.GT_POLY):
            continue
        rect = QgsRectangle(p[0] - tol, p[1] - tol, p[0] + tol, p[1] + tol)
        xf = None
        if lyr.crs() != dst:
            xf = QgsCoordinateTransform(lyr.crs(), dst, QgsProject.instance())
            try:
                rect = xf.transformBoundingBox(rect, CP.TR_REVERSE)
            except Exception:
                continue
        req = QgsFeatureRequest().setFilterRect(rect).setNoAttributes()
        req.setLimit(500)
        it = lyr.getFeatures(req)
        try:
            for f in it:
                g = f.geometry()
                if g is None or g.isEmpty():
                    continue
                if xf is not None:
                    g = QgsGeometry(g)
                    g.transform(xf)
                for v in g.vertices():
                    d = math.hypot(v.x() - p[0], v.y() - p[1])
                    if d <= bd:
                        bd, best = d, (v.x(), v.y())
        finally:
            it.close()
    return best


# ======================================================== 配置ツール
class SheetPlaceTool(QgsMapTool):
    """マウスで方眼紙を動かし、クリックで決定。右クリック/Esc で中止"""

    def __init__(self, canvas, sheet_getter, on_place, on_status=None, exclude_ids=()):
        super(SheetPlaceTool, self).__init__(canvas)
        self.canvas_ = canvas
        self.sheet_getter = sheet_getter
        self.on_place = on_place
        self.on_status = on_status or (lambda m: None)
        self.exclude_ids = exclude_ids
        self.rb_grid = QgsRubberBand(canvas, CP.GT_LINE)
        self.rb_grid.setColor(QColor(110, 110, 110, 200))
        self.rb_grid.setWidth(1)
        try:
            self.rb_grid.setLineStyle(Qt.DashLine)
        except Exception:
            pass
        self.rb_frame = QgsRubberBand(canvas, CP.GT_LINE)
        self.rb_frame.setColor(QColor(67, 162, 140, 230))
        self.rb_frame.setWidth(2)
        self.marker = QgsVertexMarker(canvas)
        self.marker.setColor(QColor("#e67e00"))
        self.marker.setIconSize(16)
        self.marker.setPenWidth(3)
        self.marker.setIconType(QgsVertexMarker.ICON_BOX)
        self.marker.hide()
        self.last = None
        self.setCursor(Qt.CrossCursor)

    def resolve(self, p):
        sd = self.sheet_getter()
        s = find_snap(self.canvas_, p, points=sd.snap_points, vertices=sd.snap_vertices,
                      exclude_ids=self.exclude_ids)
        if s is not None:
            return s, True
        return sd.align_point(p), False

    def preview(self, p):
        sd = self.sheet_getter()
        anchor, snapped = self.resolve(p)
        self.last = anchor
        b = sd.build(anchor)
        g = QgsGeometry.fromMultiPolylineXY([[QgsPointXY(*q) for q in pts] for pts, _ in b["grid"]])
        self.rb_grid.setToGeometry(g, None)
        self.rb_frame.setToGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(*q) for q in b["frame"]]), None)
        self.rb_frame.addGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(*q) for q in b["grid_rect"]]), None)
        if snapped:
            self.marker.setCenter(QgsPointXY(*anchor))
            self.marker.show()
        else:
            self.marker.hide()
        nx, ny = sd.counts()
        self.on_status("%s ／ %d×%d マス ／ 基準の角 %s (%.3f, %.3f)%s　クリックで決定・右クリックで中止"
                       % (sd.title(), nx, ny, dict(ANCHORS).get(sd.anchor, ""), anchor[0], anchor[1],
                          "　［吸着］" if snapped else ""))
        return anchor

    def refresh(self):
        if self.last is not None:
            self.preview(self.last)

    def canvasMoveEvent(self, e):
        q = self.toMapCoordinates(e.pos())
        self.preview((q.x(), q.y()))

    def canvasReleaseEvent(self, e):
        if e.button() == Qt.RightButton:
            self.cancel()
            return
        q = self.toMapCoordinates(e.pos())
        anchor = self.preview((q.x(), q.y()))
        self.clear()
        self.on_place(anchor)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.cancel()

    def cancel(self):
        self.clear()
        self.on_status("方眼紙の配置を中止しました")
        try:
            self.canvas_.unsetMapTool(self)
        except Exception:
            pass

    def clear(self):
        for rb in (self.rb_grid, self.rb_frame):
            rb.reset(CP.GT_LINE)
        self.marker.hide()

    def deactivate(self):
        self.clear()
        super(SheetPlaceTool, self).deactivate()

    def remove_items(self):
        self.clear()
        for it in (self.rb_grid, self.rb_frame, self.marker):
            try:
                self.canvas_.scene().removeItem(it)
            except Exception:
                pass


# ======================================================== 書き込み・一覧・削除
def write_sheet(store, sd, anchor, label_xy=None):
    """作図データに方眼紙を書き込む。戻り値 シートID。label_xy：座標値の記入に使う値（断面図は追加距離・標高）"""
    sid = uuid.uuid4().hex[:8]
    b = sd.build(anchor, label_xy)
    gl = getattr(sd, "grid_layer", None) or GRID_LAYER
    fl = getattr(sd, "frame_layer", None) or FRAME_LAYER
    params = {"sheet": sid, "title": sd.title(), "anchor": [anchor[0], anchor[1]], "def": sd.to_dict()}
    pj = json.dumps(params, ensure_ascii=False)
    grp = "sheet_" + sid                      # 方眼紙の線・枠・座標値は1つのグループ（選んでまとめて消せる）
    items = []
    for pts, major in b["grid"]:
        items.append((pts_to_geom(pts), {"cad_layer": gl, "color": GRID_COLOR, "linetype": "dashed",
                                         "width": 0.25 if major else 0.13, "kind": "sheet_grid", "params": pj, "grp": grp}))
    items.append((pts_to_geom(b["grid_rect"]), {"cad_layer": gl, "color": GRID_COLOR,
                                                "linetype": "continuous", "width": 0.18,
                                                "kind": "sheet_grid", "params": pj, "grp": grp}))
    if sd.frame:
        items.append((pts_to_geom(b["frame"]), {"cad_layer": fl, "color": FRAME_COLOR,
                                                "linetype": "continuous", "width": 0.35,
                                                "kind": "sheet_frame", "params": pj, "grp": grp}))
    ops = []
    fids = store.add_features("line", items)
    ops.append(("added", store.layers["line"], fids))
    if b["labels"] and "text" in store.layers:
        h = 2.0 * float(sd.scale) / 1000.0
        titems = []
        for p, t, ang, anc in b["labels"]:
            titems.append((QgsGeometry.fromPointXY(QgsPointXY(*p)),
                           {"cad_layer": gl, "color": FRAME_COLOR, "text": t, "height": h,
                            "angle": float(ang), "anchor": int(anc), "font": "MS ゴシック", "note": pj,
                            "grp": grp}))
        tf = store.add_features("text", titems)
        ops.append(("added", store.layers["text"], tf))
    store.push_undo(ops)
    return sid


def _sheet_expr(sid=None):
    if sid:
        return "\"kind\" LIKE 'sheet_%%' AND \"params\" LIKE '%%\"sheet\": \"%s\"%%'" % sid
    return "\"kind\" LIKE 'sheet_%'"


def list_sheets(store):
    """[(sid, title, bbox QgsRectangle)]"""
    lyr = store.layers.get("line")
    if lyr is None:
        return []
    out = {}
    order = []
    it = lyr.getFeatures(QgsFeatureRequest().setFilterExpression(_sheet_expr()))
    try:
        for f in it:
            try:
                pr = json.loads(f["params"] or "{}")
            except Exception:
                continue
            sid = pr.get("sheet")
            if not sid:
                continue
            bb = f.geometry().boundingBox()
            if sid not in out:
                out[sid] = [pr.get("title", sid), QgsRectangle(bb)]
                order.append(sid)
            else:
                out[sid][1].combineExtentWith(bb)
    finally:
        it.close()
    return [(s, out[s][0], out[s][1]) for s in order]


def delete_sheet(store, sid):
    ops = []
    lyr = store.layers["line"]
    fids = [f.id() for f in lyr.getFeatures(QgsFeatureRequest().setFilterExpression(_sheet_expr(sid)).setNoAttributes())]
    if fids:
        ops.append(("deleted", lyr, store.delete(lyr, fids)))
    tl = store.layers.get("text")
    if tl is not None and tl.fields().indexOf("note") >= 0:
        expr = "\"note\" LIKE '%%\"sheet\": \"%s\"%%'" % sid
        tf = [f.id() for f in tl.getFeatures(QgsFeatureRequest().setFilterExpression(expr).setNoAttributes())]
        if tf:
            ops.append(("deleted", tl, store.delete(tl, tf)))
    store.push_undo(ops)
    return sum(len(o[2]) for o in ops)


def sheet_def_of(store, sid):
    lyr = store.layers["line"]
    it = lyr.getFeatures(QgsFeatureRequest().setFilterExpression(_sheet_expr(sid)))
    try:
        for f in it:
            pr = json.loads(f["params"] or "{}")
            return SheetDef.from_dict(pr.get("def")), tuple(pr.get("anchor"))
    finally:
        it.close()
    return None, None


# ======================================================== 印刷レイアウト
def make_layout(sd, anchor, name=None, layers=None):
    """方眼紙と同じ用紙・縮尺・範囲・向きの印刷レイアウトを作る（地図は用紙いっぱい）"""
    prj = QgsProject.instance()
    mgr = prj.layoutManager()
    name = name or ("方眼紙 " + sd.title())
    base, k = name, 2
    while mgr.layoutByName(name) is not None:
        name = "%s (%d)" % (base, k)
        k += 1
    lay = QgsPrintLayout(prj)
    lay.initializeDefaults()
    lay.setName(name)
    w, h = sd.paper_mm()
    pg = lay.pageCollection().page(0)
    pg.setPageSize(QgsLayoutSize(w, h, CP.LU_MM))
    mp = QgsLayoutItemMap(lay)
    mp.attemptMove(QgsLayoutPoint(0, 0, CP.LU_MM))
    mp.attemptResize(QgsLayoutSize(w, h, CP.LU_MM))
    b = sd.build(anchor)
    cx, cy = b["paper_center"]
    W, H = sd.paper_m()
    mp.setExtent(QgsRectangle(cx - W / 2.0, cy - H / 2.0, cx + W / 2.0, cy + H / 2.0))
    mp.setMapRotation(float(sd.angle))
    mp.setScale(float(sd.scale))
    if layers:
        mp.setLayers(layers)
        mp.setKeepLayerSet(True)
    try:
        mp.setFrameEnabled(False)
    except Exception:
        pass
    lay.addLayoutItem(mp)
    mgr.addLayout(lay)
    return lay
