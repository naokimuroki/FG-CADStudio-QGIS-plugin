# -*- coding: utf-8 -*-
"""
FG CAD Studio - 印刷レイアウト → CAD（DXF / SFC / P21）

地図アイテムの範囲・縮尺・回転・用紙上の位置をそのまま反映し、
ベクタレイヤの線・面・点、ラベル（QGISのラベル配置結果）、レイアウトの文字・図形・枠・縮尺記号を
線と文字の CAD データとして出力する。
SFC は地図を「尺度付きの部分図（実座標mm）」として用紙に配置するため、汎用CADでも実長・座標を読める。
"""
import math
import os

from qgis.PyQt.QtCore import QSizeF, QSize, Qt
from qgis.PyQt.QtGui import QImage, QPainter
from qgis.PyQt.QtWidgets import (QDialog, QVBoxLayout, QFormLayout, QComboBox, QLineEdit, QPushButton, QHBoxLayout,
                                 QFileDialog, QCheckBox, QLabel, QDialogButtonBox, QMessageBox)
from qgis.core import (QgsProject, QgsLayoutItemMap, QgsLayoutItemLabel, QgsLayoutItemShape, QgsLayoutItemPolyline,
                       QgsLayoutItemPolygon, QgsLayoutItemScaleBar, QgsLayoutItemPage, QgsGeometry, QgsPointXY,
                       QgsCoordinateTransform, QgsVectorLayer, QgsMapRendererCustomPainterJob, QgsUnitTypes,
                       QgsRectangle, QgsWkbTypes, QgsFeatureRequest, QgsLayoutItemLegend, QgsLayoutItemPicture)

from .core import geom as G
from .core import dxf_io, sxf_io
from .core.cadmodel import Entity, Drawing
from .core.sxf_io import PAPER_SIZES
from .convert import layer_to_entities
from . import compat as CP

PT_TO_MM = 25.4 / 72.0


def _paper_of(w, h):
    for code, (nm, L, S) in PAPER_SIZES.items():
        if abs(w - L) < 1.5 and abs(h - S) < 1.5:
            return nm, 1
        if abs(w - S) < 1.5 and abs(h - L) < 1.5:
            return nm, 0
    return "FREE", 1 if w >= h else 0


def _to_mm(layout, v):
    try:
        u = layout.units()
        return layout.convertToLayoutUnits(v) if False else v * QgsUnitTypes.fromUnitToUnitFactor(u, CP.LU_MM)
    except Exception:
        return v


def _map_layers(m):
    prj = QgsProject.instance()
    if m.followVisibilityPreset() and m.followVisibilityPresetName():
        return prj.mapThemeCollection().mapThemeVisibleLayers(m.followVisibilityPresetName())
    if m.keepLayerSet() and m.layers():
        return list(m.layers())
    return prj.layerTreeRoot().checkedLayers()


def _label_entities(m, ms, layers_ok):
    """地図アイテムを描画してラベル配置結果を取り出す（地図座標）"""
    out = []
    try:
        img = QImage(ms.outputSize(), QImage.Format_ARGB32_Premultiplied)
        img.fill(0)
        p = QPainter(img)
        job = QgsMapRendererCustomPainterJob(ms, p)
        job.start()
        job.waitForFinished()
        p.end()
        res = job.takeLabelingResults()
    except Exception:
        return out
    if res is None:
        return out
    for lp in res.allLabels():
        try:
            if getattr(lp, "isUnplaced", False):
                continue
            lyr = QgsProject.instance().mapLayer(lp.layerID)
            if lyr is None or lyr.id() not in layers_ok or lyr.customProperty("fgcad/kind") == "text":
                continue
            cps = lp.cornerPoints
            if len(cps) < 4:
                r = lp.labelRect
                cps = [QgsPointXY(r.xMinimum(), r.yMinimum()), QgsPointXY(r.xMaximum(), r.yMinimum()),
                       QgsPointXY(r.xMaximum(), r.yMaximum()), QgsPointXY(r.xMinimum(), r.yMaximum())]
            p0, p1, p3 = (cps[0].x(), cps[0].y()), (cps[1].x(), cps[1].y()), (cps[3].x(), cps[3].y())
            ang = G.angle_deg(p0, p1)
            h = G.dist(p0, p3) * 0.78
            col = (0, 0, 0)
            try:
                c = lyr.labeling().settings().format().color()
                col = (c.red(), c.green(), c.blue())
            except Exception:
                pass
            # 下端の余白（ディセンダ）分を少し持ち上げる
            base = G.add(p0, G.mul(G.unit(G.sub(p3, p0)), G.dist(p0, p3) * 0.18))
            out.append(Entity("text", pts=[base], text=lp.labelText, height=h, angle=ang, anchor=1,
                              layer="ラベル_" + lyr.name(), color=col))
        except Exception:
            continue
    return out


def map_item_entities(m, layout, include_labels=True):
    """地図アイテム → (地図座標のエンティティ, 地図→用紙mm(上向きY) の変換, 用紙情報)"""
    page_h = _page_size(layout)[1]
    pos = m.pagePos()
    x0, y0 = _to_mm(layout, pos.x()), _to_mm(layout, pos.y())
    w, h = _to_mm(layout, m.rect().width()), _to_mm(layout, m.rect().height())
    poly = m.visibleExtentPolygon()
    mp = [(poly.at(i).x(), poly.at(i).y()) for i in range(min(4, poly.size()))]
    # visibleExtentPolygon: 左上, 右上, 右下, 左下
    pg = [(x0, page_h - y0), (x0 + w, page_h - y0), (x0 + w, page_h - (y0 + h)), (x0, page_h - (y0 + h))]
    tr = G.fit_affine(mp, pg)
    clip = QgsGeometry.fromPolygonXY([[QgsPointXY(*q) for q in mp + [mp[0]]]])
    crs = m.crs()
    ents = []
    layers = [l for l in _map_layers(m) if isinstance(l, QgsVectorLayer)]
    for lyr in reversed(layers):
        if not lyr.isSpatial():
            continue
        ctr = None
        if lyr.crs().isValid() and crs.isValid() and lyr.crs() != crs:
            ctr = QgsCoordinateTransform(lyr.crs(), crs, QgsProject.instance())
        rect = clip.boundingBox()
        if ctr:
            try:
                rect = ctr.transformBoundingBox(rect, CP.TR_REVERSE)
            except Exception:
                continue
        req = QgsFeatureRequest().setFilterRect(rect)
        try:
            if lyr.subsetString() == "" and m.atlasDriven() is False:
                pass
        except Exception:
            pass
        if not lyr.renderer() and lyr.customProperty("fgcad/kind") is None:
            continue
        try:
            rd_ = lyr.renderer()
            if rd_ is not None and rd_.orderByEnabled():
                req.setOrderBy(rd_.orderBy())          # CADレイヤの表示順（地図の描画順と同じ）
        except Exception:
            pass
        lname = lyr.name()
        es = layer_to_entities(lyr, tr=ctr, request=req, clip=clip, layer_name=None if lyr.customProperty("fgcad/kind") else lname)
        ents += es
    if include_labels:
        dpi = 150.0
        ms = m.mapSettings(m.extent(), QSizeF(w * dpi / 25.4, h * dpi / 25.4), dpi, True)
        ents += _label_entities(m, ms, set(l.id() for l in layers))
    return ents, tr, (x0, y0, w, h)


def _page_size(layout):
    pc = layout.pageCollection()
    page = pc.page(0)
    r = page.rect()
    return _to_mm(layout, r.width()), _to_mm(layout, r.height())


def _item_rect_page(layout, it):
    page_h = _page_size(layout)[1]
    pos = it.pagePos()
    x0, y0 = _to_mm(layout, pos.x()), _to_mm(layout, pos.y())
    w, h = _to_mm(layout, it.rect().width()), _to_mm(layout, it.rect().height())
    return x0, y0, w, h, page_h


def layout_sheet_entities(layout, maps_frames=True):
    """地図以外のレイアウト要素 → 用紙mm（上向きY）のエンティティ"""
    out = []
    pw, ph = _page_size(layout)
    skipped = {}
    for it in layout.items():
        if not hasattr(it, "pagePos") or isinstance(it, QgsLayoutItemPage):
            continue
        try:
            if not it.isVisible():
                continue
        except Exception:
            pass
        try:
            if it.page() != 0:
                continue
        except Exception:
            pass
        x0, y0, w, h, page_h = _item_rect_page(layout, it)
        rect = [(x0, page_h - y0), (x0 + w, page_h - y0), (x0 + w, page_h - y0 - h), (x0, page_h - y0 - h),
                (x0, page_h - y0)]
        if isinstance(it, QgsLayoutItemMap):
            if maps_frames and it.frameEnabled():
                out.append(Entity("line", pts=rect, layer="図郭", width=max(0.13, _to_mm(layout, it.frameStrokeWidth().length())
                                                                        if hasattr(it.frameStrokeWidth(), "length") else 0.35)))
            continue
        if isinstance(it, QgsLayoutItemLabel):
            txt = it.currentText()
            try:
                fsize = it.textFormat().size()
                unit = it.textFormat().sizeUnit()
                hmm = fsize * PT_TO_MM if unit == CP.RU_POINTS else fsize
                c = it.textFormat().color()
            except Exception:
                f = it.font()
                hmm = f.pointSizeF() * PT_TO_MM
                c = it.fontColor()
            ha = int(it.hAlign())
            col = 1 if ha & Qt.AlignHCenter else (2 if ha & Qt.AlignRight else 0)
            mx = _to_mm(layout, it.marginX()) if hasattr(it, "marginX") else 1.0
            lines = str(txt).split("\n")
            tx = x0 + mx if col == 0 else (x0 + w / 2 if col == 1 else x0 + w - mx)
            for k, line in enumerate(lines):
                ty = page_h - y0 - mx - hmm * (1.0 + 1.4 * k)
                out.append(Entity("text", pts=[(tx, ty)], text=line, height=hmm * 0.75, anchor=1 + col,
                                  layer="レイアウト文字", color=(c.red(), c.green(), c.blue())))
            if it.frameEnabled():
                out.append(Entity("line", pts=rect, layer="レイアウト枠"))
            continue
        if isinstance(it, QgsLayoutItemShape):
            st = it.shapeType()
            if st == CP.SHAPE_ELLIPSE:
                out.append(Entity("ellipse", center=(x0 + w / 2, page_h - y0 - h / 2), rx=w / 2, ry=h / 2, rot=0,
                                  a0=0, a1=0, layer="レイアウト図形"))
            elif st == CP.SHAPE_TRIANGLE:
                out.append(Entity("line", pts=[(x0, page_h - y0 - h), (x0 + w / 2, page_h - y0), (x0 + w, page_h - y0 - h),
                                               (x0, page_h - y0 - h)], layer="レイアウト図形"))
            else:
                out.append(Entity("line", pts=rect, layer="レイアウト図形"))
            continue
        if isinstance(it, (QgsLayoutItemPolyline, QgsLayoutItemPolygon)):
            nodes = it.nodes()
            pts = [(x0 + _to_mm(layout, nodes.at(i).x()), page_h - y0 - _to_mm(layout, nodes.at(i).y()))
                   for i in range(nodes.size())]
            if isinstance(it, QgsLayoutItemPolygon) and pts:
                pts.append(pts[0])
            if len(pts) >= 2:
                out.append(Entity("line", pts=pts, layer="レイアウト図形"))
            continue
        if isinstance(it, QgsLayoutItemScaleBar):
            out += _scalebar(it, x0, page_h - y0 - h, w, h)
            continue
        nm = type(it).__name__
        skipped[nm] = skipped.get(nm, 0) + 1
    return out, skipped


def _scalebar(sb, x0, ybottom, w, h):
    out = []
    try:
        m = sb.linkedMap()
        if m is None:
            return out
        scale = m.scale()
        units_per_seg = sb.unitsPerSegment()
        nseg = sb.numberOfSegments()
        nleft = sb.numberOfSegmentsLeft()
        mu = sb.mapUnitsPerScaleBarUnit()
        seg_mm = units_per_seg * mu * 1000.0 / scale
        y = ybottom + h * 0.45
        x = x0 + 2.0
        tot = nseg + nleft
        out.append(Entity("line", pts=[(x, y), (x + seg_mm * tot, y)], layer="縮尺記号", width=0.35))
        bar_h = 1.5
        for i in range(tot + 1):
            xx = x + seg_mm * i
            out.append(Entity("line", pts=[(xx, y), (xx, y + bar_h)], layer="縮尺記号", width=0.25))
            val = (i - nleft) * units_per_seg
            out.append(Entity("text", pts=[(xx, y + bar_h + 0.8)], text="%g" % abs(val), height=2.0, anchor=2,
                              layer="縮尺記号"))
        for i in range(tot):
            if i % 2 == 0:
                xx = x + seg_mm * i
                out.append(Entity("line", pts=[(xx, y + bar_h / 2), (xx + seg_mm, y + bar_h / 2)], layer="縮尺記号",
                                  width=0.7))
        lab = sb.unitLabel() or ""
        if lab:
            out.append(Entity("text", pts=[(x + seg_mm * tot + 1.5, y)], text=lab, height=2.0, anchor=1, layer="縮尺記号"))
    except Exception:
        pass
    return out


def export_layout(layout, path, fmt, include_labels=True, dxf_real=False, page_border=False):
    """fmt: 0=DXF 1=SFC 2=P21"""
    pw, ph = _page_size(layout)
    paper, orient = _paper_of(pw, ph)
    sheet = {"name": layout.name(), "paper": paper, "orient": orient, "w": pw, "h": ph}
    sheet_ents, skipped = layout_sheet_entities(layout)
    if page_border:
        sheet_ents.append(Entity("line", pts=[(0, 0), (pw, 0), (pw, ph), (0, ph), (0, 0)], layer="用紙"))
    maps = [it for it in layout.items() if isinstance(it, QgsLayoutItemMap)]
    partials = []
    flat = list(sheet_ents)
    info = []
    for i, m in enumerate(maps):
        ents, tr, box = map_item_entities(m, layout, include_labels)
        if fmt != 0:      # SFC/P21 は塗りつぶしができないので、塗りつぶしは密なハッチ線にする
            from .core.fillgeom import fills_to_lines, DENSE_MM
            ents, n_fill = fills_to_lines(ents, DENSE_MM * m.scale() / 1000.0)
            if n_fill:
                info.append("塗りつぶし %d 面をハッチ線で出力" % n_fill)
        a, b, c, d, e, f = tr.p
        k = math.sqrt(abs(a * e - b * d))
        rot = math.degrees(math.atan2(d, a))
        info.append("地図%d: 1/%g, %d 要素%s" % (i + 1, m.scale(), len(ents), "（回転 %.2f°）" % rot if abs(rot) > 1e-6 else ""))
        if fmt == 1:
            # 実座標(mm)の部分図として配置
            loc = []
            for en in ents:
                en.transform(lambda q: (q[0] * 1000.0, q[1] * 1000.0), scale=1000.0)
                loc.append(en)
            org = tr.apply((0.0, 0.0))
            partials.append({"name": "地図%d" % (i + 1), "flag": 1, "entities": loc, "x": org[0], "y": org[1],
                             "angle": rot, "ratio": k / 1000.0})
        elif fmt == 0 and dxf_real:
            flat += ents
        else:
            for en in ents:
                en.transform(lambda q: tr.apply(q)[:2], scale=k, rot_deg=rot)
                flat.append(en)
    # CAD に渡す前の点検・整形
    from .core import cadsafe
    fixes = {}
    flat, _ = cadsafe.prepare_list(flat, rep=fixes)
    sheet_ents, _ = cadsafe.prepare_list(sheet_ents, rep=fixes)
    for pt in partials:
        pt["entities"], _ = cadsafe.prepare_list(pt["entities"], rep=fixes)
    if fmt == 0:
        dw = Drawing()
        for en in flat:
            dw.add(en)
        dxf_io.write_dxf(dw, path)
    elif fmt == 1:
        sxf_io.write_sfc(path, sheet_entities=sheet_ents, partials=partials, sheet=sheet)
    else:
        sxf_io.write_p21(path, flat, sheet=sheet)
    msg = "出力しました: %s\n用紙 %s（%.0f×%.0f mm）\n%s" % (path, paper, pw, ph, "\n".join(info))
    if fixes:
        msg += "\nCAD向けに整えた内容: " + " / ".join(cadsafe.summary(fixes))
    try:
        from .io_dialogs import verify_written
        n = len(sheet_ents) + sum(len(pt["entities"]) for pt in partials) if fmt == 1 else len(flat)
        msg += "\n" + verify_written(path, fmt, n, [])
    except Exception:
        pass
    if skipped:
        msg += "\n（未対応のため省略: %s）" % ", ".join("%s×%d" % kv for kv in skipped.items())
    return msg


class LayoutExportDialog(QDialog):
    def __init__(self, plugin, parent=None):
        super(LayoutExportDialog, self).__init__(parent)
        self.plugin = plugin
        self.setWindowTitle("印刷レイアウトをCADで出力")
        from .theme import apply as _theme
        _theme(self)
        self.resize(520, 300)
        lay = QVBoxLayout(self)
        f = QFormLayout()
        lay.addLayout(f)
        self.lc = QComboBox()
        for l in QgsProject.instance().layoutManager().printLayouts():
            self.lc.addItem(l.name())
        f.addRow("レイアウト", self.lc)
        self.fmt = QComboBox()
        self.fmt.addItems(["DXF（用紙mm）", "SFC（地図は実寸の部分図・推奨）", "P21（用紙mm・試験的）"])
        self.fmt.setCurrentIndex(1)
        f.addRow("形式", self.fmt)
        h = QHBoxLayout()
        self.path = QLineEdit()
        b = QPushButton("参照…")
        b.clicked.connect(self._browse)
        h.addWidget(self.path)
        h.addWidget(b)
        f.addRow("出力ファイル", h)
        self.lab = QCheckBox("ラベルを文字として出力（QGISの配置位置）")
        self.lab.setChecked(True)
        f.addRow(self.lab)
        self.border = QCheckBox("用紙の外形線を描く")
        f.addRow(self.border)
        note = QLabel("対応: 地図（ベクタの線・面・点、CADレイヤ、ラベル）、文字、図形、線、地図枠、縮尺記号。"
                      "ラスタ（背景地図・写真）・凡例・画像は出力されません。\n"
                      "なお、方眼紙タブを設定することで簡単に印刷レイアウトを作成することもできます。")
        note.setWordWrap(True)
        lay.addWidget(note)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _browse(self):
        ext = [".dxf", ".sfc", ".p21"][self.fmt.currentIndex()]
        p, _ = QFileDialog.getSaveFileName(self, "出力ファイル", (self.lc.currentText() or "layout") + ext, "*" + ext)
        if p:
            self.path.setText(p if p.lower().endswith(ext) else p + ext)

    def _ok(self):
        lm = QgsProject.instance().layoutManager()
        layout = lm.layoutByName(self.lc.currentText())
        if layout is None:
            QMessageBox.warning(self, "レイアウト", "印刷レイアウトがありません")
            return
        if not self.path.text():
            self._browse()
            if not self.path.text():
                return
        try:
            msg = export_layout(layout, self.path.text(), self.fmt.currentIndex(), self.lab.isChecked(),
                                False, self.border.isChecked())
            QMessageBox.information(self, "レイアウト出力", msg)
            self.accept()
        except Exception as ex:
            import traceback
            traceback.print_exc()
            QMessageBox.warning(self, "レイアウト出力", "出力できませんでした: %s" % ex)
