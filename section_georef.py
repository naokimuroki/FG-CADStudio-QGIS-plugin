# -*- coding: utf-8 -*-
"""
FG CAD Studio - 断面図CADのジオリファレンス（地図上の2点に合わせて断面図を取り込む）

1. 地図（平面図）で断面の始点・終点の2点をクリックする。2点が同じ線（取り込んだ図面の断面線・作図した線）の
   上にあれば、その線に沿った区間を断面線にする（折れた断面線にも対応）。そうでなければ2点を結ぶ直線。
2. 断面図のCADファイルを、用紙サイズ・横の縮尺・縦の縮尺を指定して読み、図面上で
   「始点」「終点」「標高の分かる点（とその標高）」をクリックする。
3. 平面の2点間の長さと、断面図上の2点間の長さは一致するとは限らない。図面の大きさは変えず、
   差を始点と終点で半分ずつ分け合う（2点の中央を合わせる）。縦は標高の基準点で合わせる
   （標高の分かる2点目を使えば、縦の縮尺も合わせられる）。
"""
import copy
import math
import os

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QLineEdit, QPushButton,
                                 QComboBox, QDoubleSpinBox, QCheckBox, QFileDialog, QMessageBox, QGroupBox,
                                 QDialogButtonBox, QSplitter, QWidget)
from qgis.core import (QgsProject, QgsVectorLayer, QgsFeature, QgsGeometry, QgsPointXY, QgsRectangle,
                       QgsFeatureRequest, QgsSingleSymbolRenderer, QgsLineSymbol, QgsPalLayerSettings,
                       QgsTextFormat, QgsVectorLayerSimpleLabeling, QgsMarkerSymbol, QgsProperty, QgsSymbolLayer)
from qgis.gui import QgsMapCanvas, QgsMapTool, QgsRubberBand, QgsMapToolPan, QgsMapCanvasSnappingUtils

from .core import geom as G
from . import compat as CP

PAPERS = ["A0", "A1", "A2", "A3", "A4"]


# ================================================================ 地図で2点
class TwoPointTool(QgsMapTool):
    """地図で2点をクリック（線の頂点・線上に吸着）。右クリック・Esc で中止"""

    def __init__(self, canvas, plugin, cb, on_cancel=None):
        super(TwoPointTool, self).__init__(canvas)
        self.plugin = plugin
        self.cb = cb
        self.on_cancel = on_cancel
        self.pts = []
        from .snap import SnapEngine, SnapMarker
        s = copy.copy(plugin.settings)
        s.snap_on = True                         # この操作では、作図補助の設定にかかわらず吸着させる
        s.snap_flags = {"end": True, "int": True, "near": True, "mid": False, "cen": False, "qua": False,
                        "tan": False, "perp": False, "grid": False}
        self.snapper = SnapEngine(canvas, s)
        self.marker = SnapMarker(canvas)
        self.band = QgsRubberBand(canvas, CP.GT_LINE)
        self.band.setColor(QColor("#d4007a"))
        self.band.setWidth(2)
        self.setCursor(Qt.CrossCursor)
        self._msg("断面の始点をクリック（線の端点・頂点・線上に吸着します。右クリックで中止）")

    def _msg(self, t):
        try:
            self.plugin.iface.mainWindow().statusBar().showMessage(t, 15000)
            self.plugin.iface.messageBar().pushMessage("断面図の取り込み", t, CP.MSG_INFO, 8)
        except Exception:
            pass

    def _snap(self, e):
        p = self.toMapCoordinates(e.pos())
        raw = (p.x(), p.y())
        q, kind = self.snapper.snap(raw)
        if q is not None:
            self.marker.show(q, kind)
            return q
        self.marker.hide()
        return raw

    def canvasMoveEvent(self, e):
        q = self._snap(e)
        if self.pts:
            self.band.reset(CP.GT_LINE)
            for p in (self.pts[0], q):
                self.band.addPoint(QgsPointXY(p[0], p[1]), True)

    def canvasReleaseEvent(self, e):
        if e.button() == Qt.RightButton:
            self._cancel()
            return
        if e.button() != Qt.LeftButton:
            return
        q = self._snap(e)
        self.pts.append(q)
        if len(self.pts) == 1:
            self._msg("断面の終点をクリック")
            return
        p1, p2 = self.pts[:2]
        self.pts = []
        self.band.reset(CP.GT_LINE)
        self.marker.hide()
        self.canvas().unsetMapTool(self)
        self.cb(p1, p2)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self._cancel()

    def _cancel(self):
        self.pts = []
        self.band.reset(CP.GT_LINE)
        self.marker.hide()
        self.canvas().unsetMapTool(self)
        if self.on_cancel:
            self.on_cancel()

    def deactivate(self):
        self.band.reset(CP.GT_LINE)
        self.marker.hide()
        super(TwoPointTool, self).deactivate()


def plan_path(plugin, p1, p2, canvas=None):
    """2点を通る断面線 → (点列, 説明)。2点が同じ線の上なら、その線に沿った区間"""
    cv = canvas or plugin.iface.mapCanvas()
    tol = max(1e-6, 2 * cv.mapUnitsPerPixel())       # 2点は吸着しているので、線の上にほぼ乗っている
    straight = G.dist(p1, p2)
    stores = [plugin.plan_store()] + list(plugin.import_stores)
    best = None
    from .tools import geom_parts
    for st in stores:
        try:
            lyrs = [l for l in st.all_layers() if l.geometryType() == CP.GT_LINE]
        except RuntimeError:
            continue
        for lyr in lyrs:
            rect = QgsRectangle(p1[0] - tol, p1[1] - tol, p1[0] + tol, p1[1] + tol)
            for f in lyr.getFeatures(QgsFeatureRequest().setFilterRect(rect)):
                for pts, closed in geom_parts(f.geometry()):
                    if len(pts) < 3:
                        continue          # 直線1本なら、2点を結ぶ直線と同じ
                    pts = [tuple(p[:2]) for p in pts]
                    s1, o1 = G.chainage_of(pts, p1)
                    s2, o2 = G.chainage_of(pts, p2)
                    if abs(o1) <= tol and abs(o2) <= tol and abs(s2 - s1) > tol:
                        sub = G.sub_polyline(pts, s1, s2)
                        if s2 < s1:
                            sub = G.reverse(sub)
                        # 2点を通る線が複数あるときは、いちばん短く結ぶ線（遠回りの線は選ばない）
                        if best is None or abs(s2 - s1) < best[0]:
                            best = (abs(s2 - s1), sub)
    if best is not None and len(best[1]) > 2 and best[0] > straight * (1 + 1e-6):
        return best[1], "線に沿う（折れ点 %d）" % (len(best[1]) - 2)
    return [tuple(p1[:2]), tuple(p2[:2])], "2点を結ぶ直線"


# ================================================================ 変換
def fit_section(x1, x2, plan_len, yref, zref, y2=None, z2=None):
    """断面図上の始点 x1・終点 x2（m）と平面の長さ → 追加距離と標高への変換。
    大きさは変えず、長さの差を始点・終点で半分ずつ分け合う。
    戻り値: dict(f=(x,y)->(追加距離, 標高), d=差, sgn=向き, m=縦の倍率)"""
    sgn = 1.0 if x2 >= x1 else -1.0
    ld = abs(x2 - x1)
    d = plan_len - ld
    m = 1.0
    if y2 is not None and z2 is not None and abs(y2 - yref) > 1e-9:
        m = (z2 - zref) / (y2 - yref)

    def f(p):
        return (sgn * (p[0] - x1) + d / 2.0, zref + (p[1] - yref) * m)
    return dict(f=f, d=d, sgn=sgn, m=m, ld=ld)


# ================================================================ ダイアログ
class SectionGeorefDialog(QDialog):
    def __init__(self, plugin, parent, p1, p2, target=None):
        super(SectionGeorefDialog, self).__init__(parent)
        self.plugin = plugin
        self.p1, self.p2 = tuple(p1[:2]), tuple(p2[:2])
        self.path, self.path_how = plan_path(plugin, p1, p2)
        self.target = target
        self.raw = None              # 読み込んだ図面（元の座標）
        self.kx = self.ky = 1.0      # 元の座標 → m（横・縦）
        self.picks = {}              # "s" 始点, "e" 終点, "z" 標高1, "z2" 標高2 → 図面上の点（m）
        self.markers = {}
        self.result_sd = None
        self.setWindowTitle("断面図CADの取り込み（地図の2点に合わせる）")
        from .theme import apply as _theme
        _theme(self)
        self.resize(1150, 820)
        lay = QVBoxLayout(self)

        # ---- 平面の2点
        gp = QGroupBox("平面図の2点（断面の始点・終点）")
        gl = QGridLayout(gp)
        surv = lambda p: "X（北）%.3f　Y（東）%.3f" % (p[1], p[0])
        gl.addWidget(QLabel("始点　" + surv(self.p1)), 0, 0, 1, 2)
        gl.addWidget(QLabel("終点　" + surv(self.p2)), 0, 2, 1, 2)
        self.plan_len = self._plan_len()
        self.plan_lbl = QLabel("断面線: %s　長さ %.3f m" % (self.path_how, self.plan_len))
        gl.addWidget(self.plan_lbl, 1, 0, 1, 4)
        lay.addWidget(gp)

        # ---- 断面図ファイル
        gf = QGroupBox("断面図のCADファイル")
        fl = QGridLayout(gf)
        self.path_ed = QLineEdit()
        b = QPushButton("参照…")
        b.clicked.connect(self._browse)
        fl.addWidget(QLabel("ファイル"), 0, 0)
        fl.addWidget(self.path_ed, 0, 1, 1, 4)
        fl.addWidget(b, 0, 5)
        from qgis.core import QgsSettings
        q = QgsSettings()
        self.paper = QComboBox()
        self.paper.addItems(PAPERS)
        self.paper.setCurrentText(str(q.value("fg_cad_studio/secgeo_paper", "A1")))
        self.sh = self._spin(float(q.value("fg_cad_studio/secgeo_h", 500.0)))
        self.sv = self._spin(float(q.value("fg_cad_studio/secgeo_v", 500.0)))
        fl.addWidget(QLabel("用紙サイズ"), 1, 0)
        fl.addWidget(self.paper, 1, 1)
        fl.addWidget(QLabel("横の縮尺"), 1, 2)
        fl.addWidget(self.sh, 1, 3)
        fl.addWidget(QLabel("縦の縮尺"), 1, 4)
        fl.addWidget(self.sv, 1, 5)
        self.read_lbl = QLabel("")
        self.read_lbl.setObjectName("tip")
        self.read_lbl.setWordWrap(True)
        fl.addWidget(self.read_lbl, 2, 0, 1, 6)
        lay.addWidget(gf)
        self.path_ed.editingFinished.connect(self.load)
        for w in (self.paper,):
            w.currentIndexChanged.connect(self.load)
        for w in (self.sh, self.sv):
            w.editingFinished.connect(self.load)

        # ---- 図面上の点を指定（左：断面図、右：操作）
        split = QSplitter(Qt.Horizontal)
        self.canvas = QgsMapCanvas()
        self.canvas.setCanvasColor(QColor("white"))
        from .store import section_crs
        self.canvas.setDestinationCrs(section_crs())
        self.snap = QgsMapCanvasSnappingUtils(self.canvas, self)
        from .tools import configure_snapping
        configure_snapping(self.snap, True)
        self.canvas.setSnappingUtils(self.snap)
        self._pan = QgsMapToolPan(self.canvas)
        self.canvas.setMapTool(self._pan)
        split.addWidget(self.canvas)
        right = QWidget()
        rl = QVBoxLayout(right)
        tip = QLabel("左の断面図で、平面図の始点・終点に当たる位置と、標高の分かる点をクリックします"
                     "（端点・交点に吸着）。ホイールで拡大・縮小、ホイールを押して移動。")
        tip.setObjectName("tip")
        tip.setWordWrap(True)
        rl.addWidget(tip)
        g = QGridLayout()
        g.setVerticalSpacing(6)
        self.lbl = {}
        for r, (k, t) in enumerate((("s", "① 始点の位置"), ("e", "② 終点の位置"), ("z", "③ 標高の分かる点"))):
            bt = QPushButton(t)
            bt.setMinimumHeight(30)
            bt.clicked.connect(lambda chk=False, k=k: self.pick(k))
            g.addWidget(bt, r, 0)
            self.lbl[k] = QLabel("（未指定）")
            g.addWidget(self.lbl[k], r, 1)
        self.z1 = self._spin(0.0, -10000, 10000, 3, prefix="", suffix=" m")
        g.addWidget(QLabel("　その点の標高"), 3, 0)
        g.addWidget(self.z1, 3, 1)
        self.z2_chk = QCheckBox("標高の分かる2点目で、縦の縮尺も合わせる")
        g.addWidget(self.z2_chk, 4, 0, 1, 2)
        bt = QPushButton("④ 標高の分かる2点目")
        bt.setObjectName("light")
        bt.setMinimumHeight(30)
        bt.clicked.connect(lambda: self.pick("z2"))
        g.addWidget(bt, 5, 0)
        self.lbl["z2"] = QLabel("（未指定）")
        g.addWidget(self.lbl["z2"], 5, 1)
        self.z2 = self._spin(0.0, -10000, 10000, 3, prefix="", suffix=" m")
        g.addWidget(QLabel("　その点の標高"), 6, 0)
        g.addWidget(self.z2, 6, 1)
        for w in (self.z1, self.z2):
            w.valueChanged.connect(self.update_result)
        self.z2_chk.toggled.connect(self.update_result)
        rl.addLayout(g)
        self.res_lbl = QLabel("")
        self.res_lbl.setWordWrap(True)
        rl.addWidget(self.res_lbl)

        gd = QGroupBox("取り込み先")
        dl = QGridLayout(gd)
        self.dest = QComboBox()
        self.dest.addItem("新しい断面図を作る", None)
        for sd in sorted(plugin.sections.load().values(), key=lambda s: s.name):
            self.dest.addItem("断面図「%s」に取り込む" % sd.name, sd.id)
        if target is not None:
            self.dest.setCurrentIndex(max(0, self.dest.findData(target.id)))
        dl.addWidget(self.dest, 0, 0, 1, 2)
        self.name_ed = QLineEdit("")
        dl.addWidget(QLabel("断面図の名前"), 1, 0)
        dl.addWidget(self.name_ed, 1, 1)
        self.ve = self._spin(1.0, 0.1, 100, 2, prefix="", suffix=" 倍")
        dl.addWidget(QLabel("鉛直表示倍率"), 2, 0)
        dl.addWidget(self.ve, 2, 1)
        self.ground_chk = QCheckBox("DEM の地表線も描く（基本設定・断面図タブの標高データ）")
        dl.addWidget(self.ground_chk, 3, 0, 1, 2)
        self.dest.currentIndexChanged.connect(self._dest_changed)
        rl.addWidget(gd)
        rl.addStretch(1)
        from qgis.PyQt.QtWidgets import QScrollArea, QFrame
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.NoFrame)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sa.setWidget(right)
        split.addWidget(sa)
        split.setSizes([640, 500])
        lay.addWidget(split, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("取り込む")
        bb.button(QDialogButtonBox.Cancel).setText("キャンセル")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._layers = []
        self._dest_changed()
        self.update_result()

    # ---- 部品
    @staticmethod
    def _spin(v, lo=1, hi=1e7, dec=0, prefix="1 : ", suffix=""):
        s = QDoubleSpinBox()
        s.setRange(lo, hi)
        s.setDecimals(dec)
        s.setPrefix(prefix)
        s.setSuffix(suffix)
        if prefix == "1 : ":
            s.setSingleStep(50)
        s.setValue(v)
        return s

    def _dest_sd(self):
        sid = self.dest.currentData()
        return self.plugin.sections.sections.get(sid) if sid else None

    def _dest_changed(self, *a):
        sd = self._dest_sd()
        self.name_ed.setEnabled(sd is None)
        self.ve.setEnabled(sd is None)
        self.ground_chk.setEnabled(sd is None)
        if sd is None and not self.name_ed.text():
            self.name_ed.setText(os.path.splitext(os.path.basename(self.path_ed.text()))[0] or "断面図")
        self.plan_len = self._plan_len()
        self.plan_lbl.setText("断面線: %s　長さ %.3f m%s" % (
            self.path_how, self.plan_len, "（断面図「%s」の線に沿った長さ）" % sd.name if sd else ""))
        self.update_result()

    def _plan_len(self):
        sd = self._dest_sd() if hasattr(self, "dest") else None
        if sd is not None:
            return abs(sd.project(self.p2)[0] - sd.project(self.p1)[0])
        return G.poly_length(self.path)

    def _browse(self):
        p, _ = QFileDialog.getOpenFileName(self, "断面図のCADファイル", "", "CAD (*.dxf *.sfc *.p21 *.sfz *.p2z)")
        if p:
            self.path_ed.setText(p)
            if not self._dest_sd():
                self.name_ed.setText(os.path.splitext(os.path.basename(p))[0])
            self.load()

    # ---- 読み込みと表示
    def load(self, *a):
        p = self.path_ed.text().strip()
        if not p or not os.path.exists(p):
            return
        from .io_dialogs import read_cad_file, real_size_factor
        try:
            raw = read_cad_file(p, "paper", True)
            k, how = real_size_factor(copy.deepcopy(raw), p, self.paper.currentText(), self.sh.value(), False)
        except Exception as ex:
            self.read_lbl.setText("読めません: %s" % ex)
            return
        self.raw = raw
        if not self._dest_sd() and self.name_ed.text() in ("", "断面図"):
            self.name_ed.setText(os.path.splitext(os.path.basename(p))[0])
        self.kx = k
        self.ky = k * self.sv.value() / self.sh.value()
        if not self._dest_sd():
            self.ve.setValue(round(self.sh.value() / self.sv.value(), 4))   # 図面と同じ見え方（横／縦）
        from .core import dxf_io
        rep = dxf_io.report_text(raw) if p.lower().endswith(".dxf") else []
        self.read_lbl.setText("%s。横 1/%g・縦 1/%g（図面の鉛直表示倍率 %.3g 倍）。%d 要素%s" % (
            how, self.sh.value(), self.sv.value(), self.sh.value() / self.sv.value(), len(raw.entities),
            ("。" + " / ".join(rep)) if rep else ""))
        for k_ in list(self.picks):
            self.picks.pop(k_)
            self._marker(k_, None)
        for k_ in self.lbl:
            self.lbl[k_].setText("（未指定）")
        self._show()
        self.update_result()

    def scaled(self):
        """図面を m に直したもの（横 kx・縦 ky）"""
        dw = copy.deepcopy(self.raw)
        kx, ky = self.kx, self.ky
        if abs(kx - ky) < 1e-12:
            dw.transform(lambda q: (q[0] * kx, q[1] * ky), scale=kx)
        else:
            dw.explode_curves()
            for e in dw.entities:
                if e.kind == "text":
                    e.height *= kx
                e.pts = [(q[0] * kx, q[1] * ky) + tuple(q[2:]) for q in e.pts]
        return dw

    def _show(self):
        self.canvas.setLayers([])
        self._layers = []
        dw = self.scaled()
        # 断面の座標系は名前付きの独自定義（EPSG 番号なし）なので、URI ではなく setCrs で与える
        # （URI に入れると座標系不明になり、「変換がありません」の警告が出る）
        crs = self.canvas.mapSettings().destinationCrs()
        ll = QgsVectorLayer("LineString", "断面図（取り込み前）", "memory")
        tl = QgsVectorLayer("Point?field=t:string&field=a:double", "断面図の文字", "memory")
        ll.setCrs(crs)
        tl.setCrs(crs)
        lf, tf = [], []
        for e in dw.entities:
            if e.kind == "text":
                f = QgsFeature(tl.fields())
                f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(*e.pts[0][:2])))
                f["t"], f["a"] = e.text, float(e.angle or 0.0)
                tf.append(f)
                continue
            pts = e.polyline(3.0) if e.kind != "point" else [e.pts[0], e.pts[0]]
            if len(pts) >= 2:
                f = QgsFeature()
                f.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(q[0], q[1]) for q in pts]))
                lf.append(f)
        ll.dataProvider().addFeatures(lf)
        tl.dataProvider().addFeatures(tf)
        ll.setRenderer(QgsSingleSymbolRenderer(QgsLineSymbol.createSimple({"color": "#333333", "width": "0.2"})))
        ms = QgsMarkerSymbol.createSimple({"size": "0"})
        tl.setRenderer(QgsSingleSymbolRenderer(ms))
        pal = QgsPalLayerSettings()
        pal.fieldName = "t"
        fmt = QgsTextFormat()
        fmt.setSize(8)
        pal.setFormat(fmt)
        try:
            pal.dataDefinedProperties().setProperty(CP.PAL_ROTATION, QgsProperty.fromExpression('-"a"'))
        except Exception:
            pass
        tl.setLabeling(QgsVectorLayerSimpleLabeling(pal))
        tl.setLabelsEnabled(True)
        for l in (ll, tl):            # プロジェクトには加えない（このダイアログの表示だけに使う）
            self._layers.append(l)
        self.canvas.setLayers([tl, ll])
        self.snap.setConfig(self.snap.config())
        ext = ll.extent()
        if not ext.isEmpty():
            ext.scale(1.05)
            self.canvas.setExtent(ext)
        self.canvas.refresh()

    # ---- 図面上の点を指定
    def pick(self, k):
        if self.raw is None:
            QMessageBox.information(self, "断面図の取り込み", "先に断面図のCADファイルを選んでください")
            return
        from .georef import SnapPointTool
        t = SnapPointTool(self.canvas, lambda p, snapped, k=k: self._picked(k, p))
        t.on_cancel = lambda: self.canvas.setMapTool(self._pan)
        self._tool = t
        self.canvas.setMapTool(t)
        self.res_lbl.setText("左の断面図で「%s」をクリック（右クリックで中止）" % {
            "s": "始点の位置", "e": "終点の位置", "z": "標高の分かる点", "z2": "標高の分かる2点目"}[k])

    def _picked(self, k, p):
        self.picks[k] = p
        self.lbl[k].setText("x %.3f　y %.3f" % (p[0], p[1]))
        self._marker(k, p)
        self.canvas.setMapTool(self._pan)
        if k == "z2":
            self.z2_chk.setChecked(True)
        self.update_result()

    def _marker(self, k, p):
        from .georef import GcpMarker
        old = self.markers.pop(k, None)
        if old is not None:
            self.canvas.scene().removeItem(old)
        if p is not None:
            self.markers[k] = GcpMarker(self.canvas, p, {"s": "始", "e": "終", "z": "標", "z2": "標2"}[k],
                                        "#d00000" if k in ("s", "e") else "#1f6fd1")

    # ---- 変換
    def fit(self):
        if not all(k in self.picks for k in ("s", "e", "z")):
            return None
        use2 = self.z2_chk.isChecked() and "z2" in self.picks
        return fit_section(self.picks["s"][0], self.picks["e"][0], self.plan_len,
                           self.picks["z"][1], self.z1.value(),
                           self.picks["z2"][1] if use2 else None, self.z2.value() if use2 else None)

    def update_result(self, *a):
        ft = self.fit()
        if ft is None:
            self.res_lbl.setText("平面の長さ %.3f m。①始点・②終点・③標高の分かる点を指定してください" % self.plan_len)
            return
        t = ("平面の2点間 %.3f m ／ 断面図の2点間 %.3f m（差 %+.3f m）。<br>"
             "図面の大きさは変えず、差を始点・終点で半分ずつ分け合います（それぞれ %.3f m）。"
             % (self.plan_len, ft["ld"], ft["d"], abs(ft["d"]) / 2.0))
        if ft["sgn"] < 0:
            t += "<br>図面は右から左に向かって描かれているため、左右を反転して取り込みます。"
        if abs(ft["m"] - 1.0) > 1e-9:
            t += "<br>縦の縮尺を %.4f 倍に合わせます（標高の分かる2点から）。" % ft["m"]
        if self.plan_len > 0 and abs(ft["d"]) / self.plan_len > 0.05:
            t += "<br><b>長さが5%以上違います。横の縮尺や、始点・終点の位置を確かめてください。</b>"
        self.res_lbl.setText(t)

    # ---- 取り込み
    def _ok(self):
        from qgis.core import QgsSettings
        ft = self.fit()
        if self.raw is None or ft is None:
            QMessageBox.warning(self, "断面図の取り込み", "断面図のファイルと、①始点・②終点・③標高の分かる点を指定してください")
            return
        q = QgsSettings()
        q.setValue("fg_cad_studio/secgeo_paper", self.paper.currentText())
        q.setValue("fg_cad_studio/secgeo_h", self.sh.value())
        q.setValue("fg_cad_studio/secgeo_v", self.sv.value())
        mgr = self.plugin.sections
        sd = self._dest_sd()
        new = sd is None
        if new:
            sd = mgr.create(self.path, name=self.name_ed.text().strip() or None, ve=self.ve.value(), kind="縦断")
            s0, dirn = 0.0, 1.0
            self.plugin.remember_batch([sd], "断面図「%s」（CADを取り込み）" % sd.name)
        else:
            c1, c2 = sd.project(self.p1)[0], sd.project(self.p2)[0]
            s0, dirn = c1, (1.0 if c2 >= c1 else -1.0)
        # 取り込みデータの入れ物に入れる（納得したら「作図データへ移す」）
        st = mgr.new_import(sd, os.path.splitext(os.path.basename(self.path_ed.text().strip()))[0] or "CAD断面図")
        f0 = ft["f"]
        kx, ky = self.kx, self.ky

        def fn(p):
            ch, z = f0((p[0] * kx, p[1] * ky))
            return sd.to_section(s0 + dirn * ch, z)
        dw = copy.deepcopy(self.raw)
        from .io_dialogs import apply_poly_widths
        apply_poly_widths(dw, kx, self.sh.value())
        sgn = ft["sgn"] * dirn
        if sgn < 0:          # 左右反転：文字は読める向きのまま
            for e in dw.entities:
                if e.kind == "text":
                    col = (e.anchor - 1) % 3
                    e.anchor = e.anchor - col + (2 - col)
        from .convert import drawing_to_store
        with st.tagging(os.path.basename(self.path_ed.text().strip()) or "CAD断面図"):
            counts = drawing_to_store(dw, st, fn=fn, text_scale=kx)
        if new and self.ground_chk.isChecked():
            self.plugin._fill_ground(sd)
        self.result_sd = sd
        self._cleanup()
        QMessageBox.information(
            self, "断面図の取り込み",
            "断面図「%s」に取り込みました（線 %d / 点 %d / 文字 %d）。\n"
            "平面の2点間 %.3f m、断面図の2点間 %.3f m の差 %+.3f m を、始点・終点で %.3f m ずつ分け合いました。"
            % (sd.name, counts.get("line", 0), counts.get("point", 0), counts.get("text", 0),
               self.plan_len, ft["ld"], ft["d"], abs(ft["d"]) / 2.0))
        self.accept()

    def _cleanup(self):
        self.canvas.setLayers([])
        self._layers = []

    def reject(self):
        self._cleanup()
        super(SectionGeorefDialog, self).reject()


def start(plugin, target=None, parent=None):
    """地図で2点を選んでから、断面図の取り込み画面を開く"""
    cv = plugin.iface.mapCanvas()

    def done(p1, p2):
        dlg = SectionGeorefDialog(plugin, parent or plugin.iface.mainWindow(), p1, p2, target)
        if dlg.exec_() and dlg.result_sd is not None:
            plugin.open_section_window(dlg.result_sd.id)
            if plugin.section_win:
                plugin.section_win.zoom_full()
    plugin._secgeo_tool = TwoPointTool(cv, plugin, done)
    cv.setMapTool(plugin._secgeo_tool)
    cv.setFocus()
    return plugin._secgeo_tool
