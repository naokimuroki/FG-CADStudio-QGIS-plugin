# -*- coding: utf-8 -*-
"""
FG CAD Studio - 選択・削除・頂点の移動・文字の書き換え・レイヤとスタイルの変更

QGIS のレイヤパネルでどのレイヤを選んでいるかに関係なく、作図データ（線・点・文字・3D線）の中から
クリックしたものを扱う。寸法・計測記入など、1回の作図でできた線・矢印・文字は「1つのグループ」
（属性 grp が同じ）として一緒に選べる。

選択は QGIS の選択と同じものを使うので、QGIS 標準の選択・削除ボタンと混ぜて使っても食い違わない。
"""
import math
import uuid

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import QInputDialog, QDialog
from qgis.core import QgsGeometry, QgsPointXY, QgsRectangle, QgsFeatureRequest, QgsWkbTypes
from qgis.gui import QgsMapTool, QgsRubberBand

from .core import geom as G
from . import compat as CP


def new_grp():
    return uuid.uuid4().hex[:10]


# ---------------------------------------------------------------- 文字の外形（おおよそ）
def text_polygon(attrs, p):
    """文字の外形（地図座標の多角形）。全角1字＝高さ×1.0、半角＝×0.6 の幅で見積もる"""
    h = float(attrs.get("height") or 1.0)
    t = str(attrs.get("text") or "")
    lines = t.split("\n") or [""]
    w = max(sum((1.0 if ord(c) > 0xff else 0.6) for c in ln) for ln in lines) * h
    hh = h * (1 + 1.5 * (len(lines) - 1))
    anc = int(attrs.get("anchor") or 1)
    col, row = (anc - 1) % 3, (anc - 1) // 3
    x0 = -w * col / 2.0
    y0 = -hh * row / 2.0 - h * 1.5 * (len(lines) - 1) * (1 if row == 0 else 0)
    a = math.radians(float(attrs.get("angle") or 0.0))
    ca, sa = math.cos(a), math.sin(a)
    out = []
    for dx, dy in ((x0, y0), (x0 + w, y0), (x0 + w, y0 + hh), (x0, y0 + hh), (x0, y0)):
        out.append(QgsPointXY(p[0] + dx * ca - dy * sa, p[1] + dx * sa + dy * ca))
    return QgsGeometry.fromPolygonXY([out])


def feature_shape(lyr, f):
    """選択判定に使う形（文字は外形の多角形）"""
    g = f.geometry()
    if lyr.customProperty("fgcad/kind") == "text" and g is not None and not g.isEmpty():
        p = g.asPoint()
        return text_polygon(dict(zip(lyr.fields().names(), f.attributes())), (p.x(), p.y()))
    return g


# ---------------------------------------------------------------- 拾う
def pick_candidates(store, canvas, pt, tol_px=8):
    """クリック位置の近くにある地物を近い順に → [(点数, レイヤ, 地物)]（重なった線を順に選ぶため）。
    面（塗りつぶし・ハッチ着色）は外周の近くで拾い、内側をクリックしたときは線・点・文字より後にする"""
    tol = tol_px * canvas.mapUnitsPerPixel()
    pg = QgsGeometry.fromPointXY(QgsPointXY(pt[0], pt[1]))
    out = []
    for lyr in store.all_layers():
        kind = lyr.customProperty("fgcad/kind")
        big = tol * (40 if kind == "text" else 1)      # 文字は挿入点から離れていても外形内なら拾う
        rect = QgsRectangle(pt[0] - big, pt[1] - big, pt[0] + big, pt[1] + big)
        for f in lyr.getFeatures(QgsFeatureRequest().setFilterRect(rect).setLimit(500)):
            shp = feature_shape(lyr, f)
            if shp is None or shp.isEmpty():
                continue
            if kind == "fill":
                d = QgsGeometry(shp.constGet().boundary()).distance(pg)
                if d > tol:
                    if not shp.contains(pg):
                        continue
                    d = tol * 1.5            # 面の内側：ほかに何も無いときに選ばれる
                out.append((d + tol * 0.01, lyr, f))
                continue
            d = shp.distance(pg)
            if d > tol:
                continue
            # 点・文字は線より優先（重なっていても拾いやすく）
            score = d - (tol * 0.5 if kind in ("text", "point", "point3d") else 0.0)
            out.append((score, lyr, f))
    out.sort(key=lambda t: t[0])
    return out


def pick_any(store, canvas, pt, tol_px=8):
    """クリック位置に近い作図データの地物（線・点・文字・3D線・面、レイヤを問わない）→ (レイヤ, 地物) or None"""
    c = pick_candidates(store, canvas, pt, tol_px)
    return (c[0][1], c[0][2]) if c else None


KIND_JA = {"line": "線", "line3d": "3D線", "point": "点", "point3d": "3D点", "text": "文字", "fill": "面"}


def describe(lyr, f, ctx=None):
    """「線（CADレイヤ「外形」・取込：図面A）」のような説明"""
    kind = lyr.customProperty("fgcad/kind")
    nm = f["cad_layer"] if lyr.fields().indexOf("cad_layer") >= 0 else None
    where = ""
    sp = lyr.customProperty("fgcad/space") or ""
    if sp.startswith(("import_", "geo_", "secimp_")):
        title = lyr.name().rsplit("_", 1)[0] if sp.startswith(("import_", "geo_")) else ""
        if ctx is not None:
            for st in ctx.edit_stores():
                if lyr in st.layers.values():
                    title = st.title
        where = "・取込：%s" % title
    k = KIND_JA.get(kind, "?")
    if kind == "fill":
        k = "面（塗りつぶし）" if f["kind"] == "solid" else "面（ハッチ着色）"
    return "%s（CADレイヤ「%s」%s）" % (k, nm if nm not in (None, "") else "0", where)


class StoreView(object):
    """選択・編集の対象（平面図では作図データ＋取り込んだ図面、断面図ではその断面図）"""

    def __init__(self, ctx):
        self.ctx = ctx
        self.layers = ctx.store.layers

    def all_layers(self):
        return self.ctx.edit_layers()

    def push_undo(self, ops):
        self.ctx.store.push_undo(ops)

    def delete(self, lyr, fids):
        return self.ctx.store.delete(lyr, fids)

    def change_geometry(self, lyr, fid, g):
        return self.ctx.store.change_geometry(lyr, fid, g)

    def text_layers(self):
        return [l for l in self.all_layers() if l.customProperty("fgcad/kind") == "text"]


def _val(v):
    return None if v is None or (hasattr(v, "isNull") and v.isNull()) or v == "" else v


def group_members(store, grp, field="grp"):
    """同じグループ（grp）・同じ取り込み（src）の地物 {レイヤ: [fid]}"""
    out = {}
    if not grp:
        return out
    expr = '"%s" = \'%s\'' % (field, str(grp).replace("'", "''"))
    for lyr in store.all_layers():
        if lyr.fields().indexOf(field) < 0:
            continue
        ids = [f.id() for f in lyr.getFeatures(QgsFeatureRequest().setFilterExpression(expr).setFlags(CP.FR_NOGEOM))]
        if ids:
            out[lyr] = ids
    return out


def _sheet_members(store, lyr, f):
    """方眼紙の線・座標値なら、同じ方眼紙のもの {レイヤ: [fid]}"""
    import json
    try:
        names = lyr.fields().names()
        raw = None
        if "kind" in names and str(_val(f["kind"]) or "").startswith("sheet_"):
            raw = _val(f["params"])
        elif "note" in names and "\"sheet\"" in str(_val(f["note"]) or ""):
            raw = _val(f["note"])
        if not raw:
            return {}
        sid = json.loads(raw).get("sheet")
        if not sid:
            return {}
    except Exception:
        return {}
    pat = '%%"sheet": "%s"%%' % sid
    out = {}
    for l2 in store.all_layers():
        nm = l2.fields().names()
        if "kind" in nm and "params" in nm:
            expr = "\"kind\" LIKE 'sheet_%%' AND \"params\" LIKE '%s'" % pat
        elif "note" in nm:
            expr = "\"note\" LIKE '%s'" % pat
        else:
            continue
        ids = [x.id() for x in l2.getFeatures(QgsFeatureRequest().setFilterExpression(expr).setFlags(CP.FR_NOGEOM))]
        if ids:
            out[l2] = ids
    return out


# 選択の単位（小さい順）
UNITS = ["地物1つ", "作図単位", "CADレイヤ単位", "データ単位"]
UNIT_DEFAULT = "作図単位"


def unit_of(v):
    """単位：True/グループ → "grp"、False/1つずつ → "one"、CADレイヤ → "lay"、取り込み → "src" """
    if v is True or v is None:
        return "grp"
    if v is False:
        return "one"
    v = str(v)
    if v.startswith("取り込") or v.startswith("データ単位"):
        return "src"
    if v.startswith("CADレイヤ"):
        return "lay"
    if v.startswith("1つ") or v.startswith("地物"):
        return "one"
    return "grp"


def layer_members(store, lyr, f):
    """同じデータ単位（同じファイル）の、同じ CAD レイヤの地物 {レイヤ: [fid]}（線・点・文字・面をまたぐ）"""
    if lyr.fields().indexOf("cad_layer") < 0:
        return {}
    nm = _val(f["cad_layer"])
    nm = "0" if nm in (None, "") else str(nm)
    gp = lyr.customProperty("fgcad/gpkg")
    if nm == "0":
        expr = "(\"cad_layer\" IS NULL OR \"cad_layer\" = '' OR \"cad_layer\" = '0')"
    else:
        expr = "\"cad_layer\" = '%s'" % nm.replace("'", "''")
    out = {}
    for l2 in store.all_layers():
        if l2.customProperty("fgcad/gpkg") != gp or l2.fields().indexOf("cad_layer") < 0:
            continue
        ids = [x.id() for x in l2.getFeatures(QgsFeatureRequest().setFilterExpression(expr).setFlags(CP.FR_NOGEOM))]
        if ids:
            out[l2] = ids
    return out


def expand(store, lyr, f, use_group=True):
    """クリックした地物 → 単位ごとに {レイヤ: [fid]}
    use_group: True/"grp"＝作図単位、False/"one"＝地物1つ、"lay"＝CADレイヤ単位、"src"＝データ単位"""
    unit = use_group if use_group in ("grp", "one", "src", "lay") else ("grp" if use_group else "one")
    if unit == "one":
        return {lyr: [f.id()]}
    if unit == "lay":
        m = layer_members(store, lyr, f)
        return m or {lyr: [f.id()]}
    if unit == "src":
        src = _val(f["src"]) if lyr.fields().indexOf("src") >= 0 else None
        if src:
            m = group_members(store, src, "src")
            if m:
                return m
        # 取り込んだ図面（平面図）は、図面ごとが1つの取り込み
        sp = lyr.customProperty("fgcad/space") or ""
        if sp.startswith(("import_", "geo_", "secimp_")):
            gp = lyr.customProperty("fgcad/gpkg")
            out = {}
            for l2 in store.all_layers():
                if l2.customProperty("fgcad/gpkg") == gp:
                    ids = [x.id() for x in l2.getFeatures(QgsFeatureRequest().setFlags(CP.FR_NOGEOM))]
                    if ids:
                        out[l2] = ids
            if out:
                return out
        unit = "grp"
    grp = _val(f["grp"]) if unit == "grp" and lyr.fields().indexOf("grp") >= 0 else None
    m = group_members(store, grp) if grp else {}
    if not m and unit == "grp":
        m = _sheet_members(store, lyr, f)        # 以前の版の方眼紙（グループの印が無い）も1枚ごとに
    if not m:
        m = {lyr: [f.id()]}
    return m


SHAPES = ["長方形（ドラッグ）", "多角形（クリック、右クリックで確定）", "フリーハンド（ドラッグで囲む）",
          "円（中心から半径をドラッグ）"]
HIT_MODES = ["一部でも掛かった地物を選択", "全てを囲んだ地物を選択"]


def shape_of(v):
    v = str(v or "")
    if v.startswith("多角形"):
        return "polygon"
    if v.startswith("フリーハンド"):
        return "freehand"
    if v.startswith("円"):
        return "radius"
    return "rect"


def in_geom(store, rg, crossing):
    """範囲（多角形）で選ぶ。crossing=少しでも掛かったもの、False=完全に囲まれたもの → {レイヤ: [fid]}"""
    out = {}
    bb = rg.boundingBox()
    for lyr in store.all_layers():
        kind = lyr.customProperty("fgcad/kind")
        r2 = QgsRectangle(bb)
        if kind == "text" and crossing:
            r2.grow(max(bb.width(), bb.height()))
        for f in lyr.getFeatures(QgsFeatureRequest().setFilterRect(r2)):
            shp = feature_shape(lyr, f)
            if shp is None or shp.isEmpty():
                continue
            ok = shp.intersects(rg) if crossing else rg.contains(shp)
            if ok:
                out.setdefault(lyr, []).append(f.id())
    return out


def in_rect(store, rect, crossing):
    """矩形で選ぶ。window=完全に囲まれたもの、crossing=少しでも掛かったもの → {レイヤ: [fid]}"""
    rg = QgsGeometry.fromRect(rect)
    out = {}
    for lyr in store.all_layers():
        kind = lyr.customProperty("fgcad/kind")
        r2 = QgsRectangle(rect)
        if kind == "text" and crossing:
            r2.grow(max(rect.width(), rect.height()))
        for f in lyr.getFeatures(QgsFeatureRequest().setFilterRect(r2)):
            shp = feature_shape(lyr, f)
            if shp is None or shp.isEmpty():
                continue
            ok = shp.intersects(rg) if crossing else rg.contains(shp)
            if ok:
                out.setdefault(lyr, []).append(f.id())
    return out


def selection(store):
    return {l: list(l.selectedFeatureIds()) for l in store.all_layers() if l.selectedFeatureCount()}


def set_selection(store, sel, mode="set"):
    """mode: set（置き換え）/ add（加える）/ toggle（反転）"""
    for lyr in store.all_layers():
        ids = set(sel.get(lyr, []))
        cur = set(lyr.selectedFeatureIds())
        if mode == "set":
            new = ids
        elif mode == "add":
            new = cur | ids
        else:
            new = cur ^ ids
        if new != cur:
            lyr.selectByIds(list(new))


def delete_ids(store, sel):
    ops = []
    n = 0
    for lyr, ids in sel.items():
        if ids:
            ops.append(("deleted", lyr, store.delete(lyr, ids)))
            n += len(ids)
    if ops:
        store.push_undo(ops)
    return n


def count(sel):
    return sum(len(v) for v in sel.values())


# ---------------------------------------------------------------- マップツール
class EditTool(QgsMapTool):
    """mode: select / erase / vertex / text / restyle"""

    def __init__(self, canvas, ctx, mode, panel):
        super(EditTool, self).__init__(canvas)
        self.cv = canvas
        self.ctx = ctx
        self.view = StoreView(ctx)
        self.mode = mode
        self.panel = panel
        self.cmd = None            # パネルのボタン表示用（_tool_off）
        self.press = None
        self.drag = None
        self.band = None
        self.vert = None           # 頂点の移動中: (レイヤ, 地物, 頂点番号, 元の点列)
        self._cyc = None           # 重なった地物を順に選ぶ: (クリック位置, 候補の並び, 今の番号, 今の選択)
        self._cyc_msg = ""
        self._cyc_shift = False
        self.lasso = []            # 多角形・フリーハンドで囲む点
        self.hover = None          # カーソルの下の地物を示す線
        from .snap import SnapEngine, SnapMarker
        self.snapper = SnapEngine(canvas, ctx.s, ctx)
        self.marker = SnapMarker(canvas)
        self.setCursor(Qt.ArrowCursor if mode == "select" else Qt.CrossCursor)

    # ---- 共通
    def _pt(self, e):
        p = self.toMapCoordinates(e.pos())
        return (p.x(), p.y())

    def _shape(self):
        return shape_of(self.ctx.param("shape")) if self.mode == "select" else "rect"

    def _crossing(self):
        return "囲ん" not in str(self.ctx.param("hit") or "")      # 新旧どちらの名前でも

    def _draw_lasso(self, pts, closed=True, color="#2e9c5a"):
        b = self._band(True, color, dashed=self._crossing())
        for q in pts:
            b.addPoint(QgsPointXY(q[0], q[1]), True)
        if len(pts) == 1:
            b.addPoint(QgsPointXY(pts[0][0], pts[0][1]), True)

    def _select_geom(self, pts, shift):
        """囲んだ点列で選ぶ"""
        if len(pts) < 3:
            return False
        rg = QgsGeometry.fromPolygonXY([[QgsPointXY(*q) for q in list(pts) + [pts[0]]]])
        if not rg.isGeosValid():
            rg = rg.makeValid()
        if rg.isEmpty() or rg.area() <= 0:
            return False
        sel = in_geom(self.view, rg, self._crossing())
        sel = self._expand_all(sel)
        set_selection(self.view, sel, "add" if shift else "set")
        return True

    @staticmethod
    def _circle_pts(c, r, n=72):
        return [(c[0] + r * math.cos(2 * math.pi * i / n), c[1] + r * math.sin(2 * math.pi * i / n)) for i in range(n)]

    def _group_on(self):
        cmd = self.ctx.cmd
        vals = self.ctx.s.params.get(cmd.key, {}) if cmd else {}
        if "unit" not in vals and "group" in vals:      # 以前の設定（まとめて扱う ON/OFF）
            return unit_of(bool(vals["group"]))
        return unit_of(self.ctx.param("unit"))

    def status(self, t):
        if self.ctx.status_cb:
            self.ctx.status_cb(t)

    def _band(self, poly=True, color="#2a7fd4", dashed=False):
        if self.band is None:
            self.band = QgsRubberBand(self.cv, CP.GT_POLY if poly else CP.GT_LINE)
        self.band.reset(CP.GT_POLY if poly else CP.GT_LINE)
        c = QColor(color)
        self.band.setStrokeColor(c)
        f = QColor(c)
        f.setAlpha(40)
        self.band.setFillColor(f)
        self.band.setWidth(1)
        self.band.setLineStyle(Qt.DashLine if dashed else Qt.SolidLine)
        return self.band

    def _clear_band(self):
        if self.band is not None:
            self.band.reset(CP.GT_POLY)

    def deactivate(self):
        if self.hover is not None:
            self.hover.reset(CP.GT_LINE)
        if getattr(self, "vmark", None) is not None:
            self.vmark.hide()
        self._clear_vertex_marks()
        self._clear_band()
        self.marker.hide()
        super(EditTool, self).deactivate()

    # ---- マウス
    def canvasPressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        self.press = (e.pos(), self._pt(e))
        if self.mode == "vertex":
            self._vertex_begin(self._pt(e))
        if self.mode == "select" and self._shape() == "freehand":
            self.lasso = [self._pt(e)]

    def canvasMoveEvent(self, e):
        p = self._pt(e)
        if self.mode == "vertex" and self.vert is not None:
            self._vertex_drag(p)
            return
        if self.mode == "select" and self._shape() == "polygon" and self.lasso:
            self._draw_lasso(self.lasso + [p])
            self.status("多角形で選択：クリックで頂点、右クリック・Enter で確定、Esc で取りやめ（%d 点）" % len(self.lasso))
            return
        if self.press is None and self.mode in ("select", "erase", "restyle"):
            self._hover(p)
            return
        if self.press is None and self.mode in ("vdel", "vadd", "vertex"):
            self._vhover(p)
            return
        if self.press is None or self.mode != "select":
            return
        if (e.pos() - self.press[0]).manhattanLength() < 5:
            return
        sh = self._shape()
        if sh == "freehand":
            if not self.lasso or (e.pos() - getattr(self, "_last_pos", self.press[0])).manhattanLength() >= 3:
                self.lasso.append(p)
                self._last_pos = e.pos()
            self._draw_lasso(self.lasso)
            self.drag = ("freehand",)
            self.status("フリーハンドで囲んで選択（%s）。離すと選びます" %
                        ("一部でも掛かった地物" if self._crossing() else "全てを囲んだ地物"))
            return
        if sh == "radius":
            c = self.press[1]
            r = G.dist(c, p)
            self._draw_lasso(self._circle_pts(c, r))
            self.drag = ("radius", c, r)
            self.status("円で選択：半径 %s（%s）。離すと選びます" %
                        (self.ctx.fmt_len_value(r) if hasattr(self.ctx, "fmt_len_value") else "%.3f" % r,
                         "一部でも掛かった地物" if self._crossing() else "全てを囲んだ地物"))
            return
        if sh == "polygon":
            return
        a = self.press[1]
        crossing = p[0] < a[0]       # 右→左は交差（掛かったもの）、左→右は窓（囲んだもの）
        b = self._band(True, "#2e9c5a" if crossing else "#2a7fd4", dashed=crossing)
        for q in ((a[0], a[1]), (p[0], a[1]), (p[0], p[1]), (a[0], p[1])):
            b.addPoint(QgsPointXY(q[0], q[1]), True)
        self.drag = (a, p, crossing)
        self.status("%s選択（%s）" % ("交差" if crossing else "窓",
                                    "一部でも掛かった地物" if crossing else "全てを囲んだ地物"))

    def canvasReleaseEvent(self, e):
        if e.button() == Qt.RightButton:
            if self.mode == "select" and self._shape() == "polygon" and len(self.lasso) >= 3:
                self._finish_polygon(bool(e.modifiers() & Qt.ShiftModifier))
                return
            self.lasso = []
            self.panel_cancel()
            return
        if e.button() != Qt.LeftButton:
            return
        p = self._pt(e)
        shift = bool(e.modifiers() & Qt.ShiftModifier)
        try:
            if self.mode == "vertex":
                self._vertex_end(p)
            elif self.mode == "select" and self._shape() == "polygon":
                self.lasso.append(p)
                self.status("多角形で選択：クリックで頂点、右クリック・Enter で確定（%d 点）" % len(self.lasso))
            elif self.mode == "select" and self.drag is not None and self.drag[0] in ("freehand", "radius"):
                if self.drag[0] == "freehand":
                    self.lasso.append(p)
                    ok = self._select_geom(self.lasso, shift)
                else:
                    ok = self._select_geom(self._circle_pts(self.drag[1], self.drag[2]), shift)
                if not ok:
                    self._click_select(p, shift)
                self.lasso = []
                self._report()
            elif self.mode == "select":
                if self.drag is not None:
                    a, b, crossing = self.drag
                    rect = QgsRectangle(QgsPointXY(*a), QgsPointXY(*b))
                    sel = in_rect(self.view, rect, crossing)
                    sel = self._expand_all(sel)
                    set_selection(self.view, sel, "add" if shift else "set")
                else:
                    self._click_select(p, shift)
                self._report()
            elif self.mode == "erase":
                self._erase(p)
            elif self.mode == "vdel":
                self._vertex_delete(p)
                self._vhover(p)
            elif self.mode == "vadd":
                self._vertex_add(p)
                self._vhover(p)
            elif self.mode == "text":
                self._edit_text(p)
            elif self.mode == "restyle":
                self._restyle(p)
        finally:
            self.press = None
            self.drag = None
            self._clear_band()
            if self.mode == "select" and self.lasso and self._shape() == "polygon":
                self._draw_lasso(self.lasso)

    def _finish_polygon(self, shift=False):
        pts = list(self.lasso)
        self.lasso = []
        self._clear_band()
        if not self._select_geom(pts, shift):
            self.status("多角形は3点以上クリックしてください")
        self._report()

    def keyPressEvent(self, e):
        if self.mode == "select" and self._shape() == "polygon" and self.lasso:
            if e.key() in (Qt.Key_Return, Qt.Key_Enter):
                self._finish_polygon(bool(e.modifiers() & Qt.ShiftModifier))
                e.accept()
                return
            if e.key() == Qt.Key_Escape:
                self.lasso = []
                self._clear_band()
                self.status("多角形での選択を取りやめました")
                e.accept()
                return
            if e.key() == Qt.Key_Backspace:
                self.lasso.pop()
                self._draw_lasso(self.lasso) if self.lasso else self._clear_band()
                e.accept()
                return
        if e.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            n = delete_ids(self.view, selection(self.view))
            self.status("%d 件削除しました（元に戻す で取り消せます）" % n)
            e.accept()
            return
        if e.key() == Qt.Key_Escape:
            if self.vert is not None:
                self.vert = None
                self._clear_band()
                self.status("頂点の移動を取りやめました")
            else:
                set_selection(self.view, {}, "set")
                self._report()
            e.accept()
            return
        e.ignore()

    def panel_cancel(self):
        if self.vert is not None:
            self.vert = None
            self._clear_band()
            return
        if self.mode == "select":
            set_selection(self.view, {}, "set")
            self._report()

    # ---- 選択
    def _expand_all(self, sel):
        """範囲で選んだものを、選択の単位に広げる（地物1つならそのまま）"""
        unit = self._group_on()
        if unit == "one":
            return sel
        out = {}
        for lyr, ids in sel.items():
            for f in lyr.getFeatures(QgsFeatureRequest().setFilterFids(ids).setFlags(CP.FR_NOGEOM)):
                for l2, ids2 in expand(self.view, lyr, f, unit).items():
                    out.setdefault(l2, set()).update(ids2)
        return {k: list(v) for k, v in out.items()}

    # ---- 重なった地物を順に選ぶ・カーソルの下を示す
    def _hover(self, p):
        cands = pick_candidates(self.view, self.cv, p)
        if self.hover is None:
            self.hover = QgsRubberBand(self.cv, CP.GT_LINE)
            self.hover.setStrokeColor(QColor(255, 140, 0, 220))
            self.hover.setWidth(3)
        self.hover.reset(CP.GT_LINE)
        if not cands:
            return
        lyr, f = cands[0][1], cands[0][2]
        # 同じ所でクリックを重ねているときは、次に選ばれる地物を示す
        if self._cyc is not None and G.dist(self._cyc[0], p) <= 4 * self.cv.mapUnitsPerPixel() and len(self._cyc[1]) > 1:
            nk = self._cyc[1][(self._cyc[2] + 1) % len(self._cyc[1])]
            for c in cands:
                if (c[1].id(), c[2].id()) == nk:
                    lyr, f = c[1], c[2]
        shp = feature_shape(lyr, f)
        if shp is not None and not shp.isEmpty():
            if QgsWkbTypes.geometryType(shp.wkbType()) == CP.GT_POLY:
                shp = QgsGeometry(shp.constGet().boundary())
            if QgsWkbTypes.geometryType(shp.wkbType()) == CP.GT_POINT:
                q = shp.asPoint()
                r = 4 * self.cv.mapUnitsPerPixel()
                shp = QgsGeometry.fromPolylineXY([QgsPointXY(q.x() - r, q.y() - r), QgsPointXY(q.x() + r, q.y() - r),
                                                  QgsPointXY(q.x() + r, q.y() + r), QgsPointXY(q.x() - r, q.y() + r),
                                                  QgsPointXY(q.x() - r, q.y() - r)])
            self.hover.setToGeometry(shp, None)
        if len(cands) > 1 and self.mode == "select":
            self.status("ここには %d 件重なっています。クリックで %s を選びます（同じ所をもう一度クリックすると次）" %
                        (len(cands), describe(lyr, f, self.ctx)))

    def _pick_cycle(self, p):
        """クリック → (レイヤ, 地物), 何番目, 候補数, 前に選んだもの（同じ所の2回目以降）"""
        cands = pick_candidates(self.view, self.cv, p)
        if not cands:
            self._cyc = None
            return None, 0, 0, None
        keys = [(c[1].id(), c[2].id()) for c in cands]
        by_key = dict(zip(keys, cands))
        prev = None
        unit = self._group_on()
        same_sel = self._cyc is not None and self._cyc[3] is not None and \
            {l: sorted(v) for l, v in selection(self.view).items()} == {l: sorted(v) for l, v in self._cyc[3].items()}
        if self._cyc is not None and G.dist(self._cyc[0], p) <= 4 * self.cv.mapUnitsPerPixel() \
                and set(self._cyc[1]) == set(keys) and len(self._cyc) > 4 and self._cyc[4] == unit \
                and (same_sel or self._cyc_shift):
            keys = self._cyc[1]
            idx = (self._cyc[2] + 1) % len(keys)
            prev = self._cyc[3]
        else:
            idx = 0
        c = by_key[keys[idx]]
        self._cyc = [p, keys, idx, None, unit]
        return (c[1], c[2]), idx, len(keys), prev

    def _click_select(self, p, shift):
        self._cyc_shift = shift
        hit, idx, n, prev = self._pick_cycle(p)
        self._cyc_msg = ""
        if hit is None:
            if not shift:
                set_selection(self.view, {}, "set")
            return
        sel = expand(self.view, hit[0], hit[1], self._group_on())
        if prev is not None and shift:
            set_selection(self.view, prev, "toggle")     # 前の候補を外して、次の候補を加える
            set_selection(self.view, sel, "toggle")
        elif prev is not None:
            set_selection(self.view, sel, "set")
        else:
            set_selection(self.view, sel, "toggle" if shift else "set")
        self._cyc[3] = sel
        if n > 1:
            self._cyc_msg = "重なり %d 件のうち %d 件目：%s。同じ所をもう一度クリックすると次を選びます" % (
                n, idx + 1, describe(hit[0], hit[1], self.ctx))
        else:
            self._cyc_msg = describe(hit[0], hit[1], self.ctx)
        self._hover(p)
        return
        sel = expand(self.view, hit[0], hit[1], self._group_on())
        set_selection(self.view, sel, "toggle" if shift else "set")

    def _report(self):
        sel = selection(self.view)
        n = count(sel)
        if n:
            parts = []
            for lyr, ids in sel.items():
                parts.append("%s %d" % (KIND_JA.get(lyr.customProperty("fgcad/kind"), "?"), len(ids)))
            self.status("%d 件を選択中（%s）。%sDelete で削除、Esc で解除。移動・複写などは編集の各ボタンで"
                        % (n, "・".join(parts), (self._cyc_msg + "。") if self._cyc_msg else ""))
        else:
            self.status("選択なし。クリックで選択（Shift で追加・外す）、ドラッグで範囲選択")
        if self.panel is not None:
            self.panel.update_sel_count()

    # ---- 削除
    def _erase(self, p):
        hit = pick_any(self.view, self.cv, p)
        if hit is None:
            self.status("削除するものがありません。線・点・文字の上をクリックしてください")
            return
        sel = expand(self.view, hit[0], hit[1], self._group_on())
        n = delete_ids(self.view, sel)
        self.status("%d 件削除しました（元に戻す で取り消せます）" % n)

    # ---- 文字の書き換え
    def _edit_text(self, p):
        st = self.view
        pg = QgsGeometry.fromPointXY(QgsPointXY(p[0], p[1]))
        tol = 8 * self.cv.mapUnitsPerPixel()
        best = None
        rect = QgsRectangle(p[0] - tol * 40, p[1] - tol * 40, p[0] + tol * 40, p[1] + tol * 40)
        for lyr_ in st.text_layers():
            for f in lyr_.getFeatures(QgsFeatureRequest().setFilterRect(rect)):
                d = feature_shape(lyr_, f).distance(pg)
                if d <= tol and (best is None or d < best[0]):
                    best = (d, f, lyr_)
        if best is None:
            self.status("文字の上をクリックしてください")
            return
        f, lyr = best[1], best[2]
        dlg = TextEditDialog(self.cv, f, self.ctx)
        if not dlg.exec_():
            return
        new = dlg.values()                      # {"text", "height", "bold", "italic", "underline"}
        flds = lyr.fields()
        _missing = [k for k in new if flds.indexOf(k) < 0]
        if _missing:
            from .store import _add_missing_fields, TEXT_FIELDS
            _add_missing_fields(lyr, TEXT_FIELDS)
            flds = lyr.fields()
        chg, old = {}, {}
        for k, v in new.items():
            i = flds.indexOf(k)
            if i < 0:
                continue
            ov = f[k] if k in f.fields().names() else None
            if ov != v and not (k != "text" and ov in (None, 0) and v in (None, 0)):
                chg[i] = v
                old[i] = ov
        if not chg:
            return
        lyr.dataProvider().changeAttributeValues({f.id(): chg})
        st.push_undo([("attrs", lyr, f.id(), old)])
        lyr.triggerRepaint()
        self.status("文字を書き換えました：「%s」（高さ %.3g mm）" % (new["text"].replace("\n", " ")[:30],
                                                       new["height"] / self.ctx.mm(1.0)))

    # ---- レイヤ・スタイルを今の設定に
    def _restyle(self, p):
        hit = pick_any(self.view, self.cv, p)
        if hit is None:
            self.status("線・点・文字の上をクリックしてください")
            return
        sel = expand(self.view, hit[0], hit[1], self._group_on())
        n = apply_style(self.view, sel, self.ctx.s)
        self.status("%d 件を CADレイヤ「%s」・今のスタイルにしました" % (n, self.ctx.s.layer))

    # ---- 頂点の削除・追加
    def _vmarker(self):
        if getattr(self, "vmark", None) is None:
            from qgis.gui import QgsVertexMarker
            self.vmark = QgsVertexMarker(self.cv)
            self.vmark.setIconSize(14)
            self.vmark.setZValue(1000)
            self.vmark.setPenWidth(3)
        return self.vmark

    # 頂点の見える化：カーソルの下の線・面の全頂点を □ で示す（QGIS の頂点ツールと同じ考え方）
    def _clear_vertex_marks(self):
        for m in getattr(self, "vmarks", []):
            try:
                self.cv.scene().removeItem(m)
            except Exception:
                pass
        self.vmarks = []
        self._vmarks_key = None

    def _show_vertices(self, lyr, f):
        """地物 f の頂点に □ を付ける（同じ地物なら付け直さない）"""
        from qgis.gui import QgsVertexMarker
        g = f.geometry()
        key = (lyr.id(), f.id(), g.asWkb() if g is not None else None)
        if key == getattr(self, "_vmarks_key", None):
            return
        self._clear_vertex_marks()
        self._vmarks_key = key
        if g is None or g.isEmpty():
            return
        n = 0
        for v in g.vertices():
            n += 1
            if n > 2000:
                break
            m = QgsVertexMarker(self.cv)
            m.setIconType(QgsVertexMarker.ICON_BOX)
            m.setIconSize(9)
            m.setPenWidth(2)
            m.setColor(QColor("#d4380d"))
            try:
                m.setFillColor(QColor(255, 255, 255, 200))
            except Exception:
                pass
            m.setCenter(QgsPointXY(v.x(), v.y()))
            self.vmarks.append(m)

    def _feature_under(self, p):
        """頂点を扱う地物（線・3D線・面。頂点を動かすときは点・文字も）"""
        kinds = VERTEX_KINDS + (("point", "point3d", "text") if self.mode == "vertex" else ())
        for c in pick_candidates(self.view, self.cv, p, 10):
            if c[1].customProperty("fgcad/kind") in kinds:
                return c[1], c[2]
        return None

    def _vhover(self, p):
        m = self._vmarker()
        from qgis.gui import QgsVertexMarker
        under = self._feature_under(p)
        if under is not None:
            self._show_vertices(*under)
        else:
            self._clear_vertex_marks()
        if self.mode == "vertex":
            hit = nearest_vertex(self.view, self.cv, p) if under is None or \
                under[0].customProperty("fgcad/kind") in VERTEX_KINDS else None
            if hit is None and under is not None:
                g = under[1].geometry()
                hit = (0, under[0], under[1], 0, (g.asPoint().x(), g.asPoint().y())) if g and not g.isEmpty() and \
                    QgsWkbTypes.geometryType(g.wkbType()) == CP.GT_POINT else None
            if hit is None:
                m.hide()
                self.status("動かす頂点の近くを押してください（線・面の頂点は □ で表示します）")
                return
            m.setColor(QColor("#1f6fd1"))
            m.setIconType(QgsVertexMarker.ICON_CIRCLE)
            m.setIconSize(16)
            m.setCenter(QgsPointXY(*hit[4]))
            m.show()
            self.status("この頂点（○）を押したまま動かします：%s" % describe(hit[1], hit[2], self.ctx))
            return
        m.setIconSize(16)
        if self.mode == "vdel":
            hit = nearest_vertex(self.view, self.cv, p)
            if hit is None:
                m.hide()
                self.status("消す頂点の近くをクリックしてください（線・3D線・面の頂点）")
                return
            m.setColor(QColor("#c0392b"))
            m.setIconType(QgsVertexMarker.ICON_X)
            m.setCenter(QgsPointXY(*hit[4]))
            m.show()
            self.status("クリックでこの頂点を消します：%s" % describe(hit[1], hit[2], self.ctx))
        else:
            hit = nearest_segment(self.view, self.cv, p)
            if hit is None:
                m.hide()
                self.status("頂点を足す線の上をクリックしてください（線・3D線・面の辺）")
                return
            m.setColor(QColor("#1e8449"))
            m.setIconType(QgsVertexMarker.ICON_CROSS)
            m.setCenter(QgsPointXY(*hit[4]))
            m.show()
            self.status("クリックでここに頂点を足します：%s" % describe(hit[1], hit[2], self.ctx))

    def _vertex_delete(self, p):
        hit = nearest_vertex(self.view, self.cv, p)
        if hit is None:
            self.status("消す頂点の近くをクリックしてください")
            return
        _, lyr, f, i, q = hit
        if _parametric(lyr, f):
            self.status("円・円弧・楕円は、頂点ではなく「移動」「拡大縮小」で編集してください")
            return
        try:
            g = delete_vertex(lyr, f, i)
        except ValueError as ex:
            self.status(str(ex))
            return
        old = self.view.change_geometry(lyr, f.id(), g)
        self.view.push_undo([("changed", lyr, f.id(), old)])
        self._vmarks_key = None
        self.status("頂点を消しました（ひとつ戻す で取り消せます）")

    def _vertex_add(self, p):
        hit = nearest_segment(self.view, self.cv, p)
        if hit is None:
            self.status("頂点を足す線の上をクリックしてください")
            return
        _, lyr, f, after, q = hit
        if _parametric(lyr, f):
            self.status("円・円弧・楕円には頂点を足せません")
            return
        try:
            g = insert_vertex(lyr, f, after, q)
        except ValueError as ex:
            self.status(str(ex))
            return
        old = self.view.change_geometry(lyr, f.id(), g)
        self.view.push_undo([("changed", lyr, f.id(), old)])
        self._vmarks_key = None
        self.status("頂点を足しました。動かすときは「頂点を動かす」で（ひとつ戻す で取り消せます）")

    # ---- 頂点の移動
    def _vertex_begin(self, p):
        tol = 10 * self.cv.mapUnitsPerPixel()
        best = None
        for lyr in self.view.all_layers():
            rect = QgsRectangle(p[0] - tol, p[1] - tol, p[0] + tol, p[1] + tol)
            for f in lyr.getFeatures(QgsFeatureRequest().setFilterRect(rect)):
                g = f.geometry()
                if g is None or g.isEmpty():
                    continue
                verts = [(v.x(), v.y(), v.z() if QgsWkbTypes.hasZ(g.wkbType()) else None) for v in g.vertices()]
                for i, v in enumerate(verts):
                    d = G.dist(v, p)
                    if d <= tol and (best is None or d < best[0]):
                        best = (d, lyr, f, i, verts)
        if best is None:
            self.status("動かす頂点（線の頂点・点・文字の位置）の近くを押してください")
            return
        _, lyr, f, i, verts = best
        prm = f["params"] if lyr.fields().indexOf("params") >= 0 else None
        if prm and any(k in str(prm) for k in ('"circle"', '"arc"', '"ellipse"')):
            self.status("円・円弧・楕円は、頂点ではなく「移動」「拡大縮小」で編集してください")
            return
        self.vert = (lyr, f, i, verts)
        self._clear_vertex_marks()
        self.status("頂点を動かしています。離した位置に移します（Esc で取りやめ）")

    def _snapped(self, p):
        q, kind = self.snapper.snap(p)
        if q is not None:
            self.marker.show(q, kind)
            return q
        self.marker.hide()
        return p

    def _vertex_drag(self, p):
        lyr, f, i, verts = self.vert
        q = self._snapped(p)
        pts = [v[:2] for v in verts]
        pts[i] = q
        b = self._band(False, "#e67e00")
        closed = len(pts) > 2 and G.dist(verts[0], verts[-1]) < 1e-12
        if closed and i in (0, len(pts) - 1):
            pts[0] = pts[-1] = q
        for v in pts:
            b.addPoint(QgsPointXY(v[0], v[1]), True)

    def _vertex_end(self, p):
        if self.vert is None:
            return
        lyr, f, i, verts = self.vert
        self.vert = None
        self.marker.hide()
        q = self._snapped(p)
        self.marker.hide()
        g = QgsGeometry(f.geometry())
        n = len(verts)
        closed = n > 2 and G.dist(verts[0], verts[-1]) < 1e-12 and lyr.geometryType() != CP.GT_POINT
        idx = [i] + ([n - 1 if i == 0 else 0] if closed and i in (0, n - 1) else [])
        for k in idx:
            z = verts[k][2]
            if z is not None:
                from qgis.core import QgsPoint
                g.moveVertex(QgsPoint(q[0], q[1], z), k)
            else:
                g.moveVertex(q[0], q[1], k)
        old = self.view.change_geometry(lyr, f.id(), g)
        self.view.push_undo([("changed", lyr, f.id(), old)])
        self._vmarks_key = None
        self._vhover(q)
        self.status("頂点を動かしました（元に戻す で取り消せます）")


# ---------------------------------------------------------------- 頂点の削除・追加
VERTEX_KINDS = ("line", "line3d", "fill")


def _parametric(lyr, f):
    prm = f["params"] if lyr.fields().indexOf("params") >= 0 else None
    return bool(prm) and any(k in str(prm) for k in ('"circle"', '"arc"', '"ellipse"'))


def nearest_vertex(store, canvas, p, tol_px=10):
    """クリック位置に近い頂点（線・3D線・面）→ (距離, レイヤ, 地物, 頂点番号, 頂点の座標) or None"""
    tol = tol_px * canvas.mapUnitsPerPixel()
    best = None
    rect = QgsRectangle(p[0] - tol, p[1] - tol, p[0] + tol, p[1] + tol)
    for lyr in store.all_layers():
        if lyr.customProperty("fgcad/kind") not in VERTEX_KINDS:
            continue
        for f in lyr.getFeatures(QgsFeatureRequest().setFilterRect(rect)):
            g = f.geometry()
            if g is None or g.isEmpty():
                continue
            for i, v in enumerate(g.vertices()):
                d = math.hypot(v.x() - p[0], v.y() - p[1])
                if d <= tol and (best is None or d < best[0]):
                    best = (d, lyr, f, i, (v.x(), v.y()))
    return best


def nearest_segment(store, canvas, p, tol_px=8):
    """クリック位置に近い辺（線・3D線・面）→ (距離, レイヤ, 地物, 後ろの頂点番号, 辺の上の点) or None"""
    tol = tol_px * canvas.mapUnitsPerPixel()
    best = None
    rect = QgsRectangle(p[0] - tol, p[1] - tol, p[0] + tol, p[1] + tol)
    for lyr in store.all_layers():
        if lyr.customProperty("fgcad/kind") not in VERTEX_KINDS:
            continue
        for f in lyr.getFeatures(QgsFeatureRequest().setFilterRect(rect)):
            g = f.geometry()
            if g is None or g.isEmpty():
                continue
            r = g.closestSegmentWithContext(QgsPointXY(p[0], p[1]))
            sq, q, after = r[0], r[1], r[2]
            if sq < 0 or after < 0:
                continue
            d = math.sqrt(sq)
            if d <= tol and (best is None or d < best[0]):
                best = (d, lyr, f, after, (q.x(), q.y()))
    return best


def delete_vertex(lyr, f, i):
    """頂点 i を消した形 → QgsGeometry（消せないときは ValueError）"""
    g = QgsGeometry(f.geometry())
    kind = lyr.customProperty("fgcad/kind")
    if kind == "fill":
        n_before = sum(1 for _ in g.vertices())
        if not g.deleteVertex(i):
            raise ValueError("この頂点は消せません")
        if g.isEmpty() or g.area() <= 0 or sum(1 for _ in g.vertices()) >= n_before:
            raise ValueError("これ以上頂点を消すと面になりません（面ごと消すには「クリックで削除」）")
        return g
    from qgis.core import QgsPoint, QgsLineString
    pts = [v.clone() for v in g.vertices()]
    closed = len(pts) > 3 and pts[0].x() == pts[-1].x() and pts[0].y() == pts[-1].y()
    if closed:
        ring = pts[:-1]
        k = 0 if i in (0, len(pts) - 1) else i
        if len(ring) <= 3:
            raise ValueError("これ以上頂点を消すと閉じた形になりません（線ごと消すには「クリックで削除」）")
        del ring[k]
        pts = ring + [ring[0].clone()]
    else:
        if len(pts) <= 2:
            raise ValueError("線の頂点は2つより少なくできません（線ごと消すには「クリックで削除」）")
        del pts[i]
    return QgsGeometry(QgsLineString(pts))


def insert_vertex(lyr, f, after, q):
    """辺（after の手前）に頂点を足した形。3D線の Z は前後の頂点から直線で補う"""
    from qgis.core import QgsPoint
    g = QgsGeometry(f.geometry())
    verts = [v.clone() for v in g.vertices()]
    a, b = verts[after - 1], verts[after]
    if QgsWkbTypes.hasZ(g.wkbType()):
        L = math.hypot(b.x() - a.x(), b.y() - a.y())
        t = 0.0 if L <= 0 else math.hypot(q[0] - a.x(), q[1] - a.y()) / L
        np_ = QgsPoint(q[0], q[1], a.z() + (b.z() - a.z()) * t)
    else:
        np_ = QgsPoint(q[0], q[1])
    if not g.insertVertex(np_, after):
        raise ValueError("ここには頂点を足せません")
    return g


def apply_style(store, sel, s):
    """選んだ地物を、今の CADレイヤ名・色・線種・線幅にする"""
    ops, n = [], 0
    for lyr, ids in sel.items():
        vals = {}
        for fld, v in (("cad_layer", s.layer), ("color", s.color), ("linetype", s.linetype), ("width", float(s.width))):
            i = lyr.fields().indexOf(fld)
            if i >= 0:
                vals[i] = v
        ch, olds = {}, []
        for f in lyr.getFeatures(QgsFeatureRequest().setFilterFids(ids).setFlags(CP.FR_NOGEOM)):
            ch[f.id()] = vals
            ops.append(("attrs", lyr, f.id(), {i: f.attributes()[i] for i in vals}))
        if ch:
            lyr.dataProvider().changeAttributeValues(ch)
            lyr.triggerRepaint()
            n += len(ch)
    if ops:
        store.push_undo(ops)
    return n


class SectionPickTool(QgsMapTool):
    """地図の断面線をクリックして選ぶ（Shift で追加・外す）。右クリック・Esc で終わる"""

    def __init__(self, canvas, layer):
        super(SectionPickTool, self).__init__(canvas)
        self.lyr = layer
        self.setCursor(Qt.PointingHandCursor)

    def canvasReleaseEvent(self, e):
        if e.button() == Qt.RightButton:
            self.canvas().unsetMapTool(self)
            return
        p = self.toMapCoordinates(e.pos())
        tol = 8 * self.canvas().mapUnitsPerPixel()
        pg = QgsGeometry.fromPointXY(QgsPointXY(p.x(), p.y()))
        rect = QgsRectangle(p.x() - tol, p.y() - tol, p.x() + tol, p.y() + tol)
        best = None
        for f in self.lyr.getFeatures(QgsFeatureRequest().setFilterRect(rect)):
            d = f.geometry().distance(pg)
            if d <= tol and (best is None or d < best[0]):
                best = (d, f.id())
        cur = set(self.lyr.selectedFeatureIds())
        if best is None:
            if not (e.modifiers() & Qt.ShiftModifier):
                self.lyr.removeSelection()
            return
        if e.modifiers() & Qt.ShiftModifier:
            cur ^= {best[1]}
            self.lyr.selectByIds(list(cur))
        else:
            self.lyr.selectByIds([best[1]])

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.canvas().unsetMapTool(self)


class TextEditDialog(QDialog):
    """文字の書き換え：文字列・大きさ（高さ／フォントサイズ／文字列の幅）・太字・斜体・下線"""

    def __init__(self, parent, f, ctx):
        super(TextEditDialog, self).__init__(parent)
        from qgis.PyQt.QtWidgets import QVBoxLayout, QPlainTextEdit, QDialogButtonBox, QLabel
        from .textstyle import TextStyleBox
        self.ctx = ctx
        self.setWindowTitle("文字を書き換える")
        v = QVBoxLayout(self)
        v.addWidget(QLabel("文字（改行で複数行）"))
        self.ed = QPlainTextEdit(str(f["text"] or ""))
        self.ed.setMinimumHeight(70)
        v.addWidget(self.ed)

        def g(k):
            try:
                return f[k]
            except KeyError:
                return None
        h = float(g("height") or ctx.mm(ctx.s.text_mm)) / ctx.mm(1.0)
        self.style = TextStyleBox(h, bold=g("bold") == 1, italic=g("italic") == 1, underline=g("underline") == 1,
                                  text_fn=lambda: self.ed.toPlainText())
        v.addWidget(self.style)
        note = QLabel("大きさは用紙上の大きさです（作図縮尺 1:%g で実寸にします）。" % ctx.drawing_scale())
        note.setObjectName("tip")
        note.setWordWrap(True)
        v.addWidget(note)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("書き換える")
        bb.button(QDialogButtonBox.Cancel).setText("やめる")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self.resize(420, self.sizeHint().height())

    def values(self):
        h_mm, st = self.style.result()
        d = {"text": self.ed.toPlainText(), "height": self.ctx.mm(h_mm)}
        d.update(st)
        return d
