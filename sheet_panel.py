# -*- coding: utf-8 -*-
"""
FG CAD Studio - 方眼紙のパネル（平面図の「方眼紙」タブと、断面図ウィンドウの「方眼紙」タブで共用）

用紙サイズ・縮尺・方眼間隔・基準の角・用紙の向きを決めて、キャンバス上（または座標で）方眼紙を置く。
断面図では、横＝追加距離、縦＝標高（鉛直表示倍率を掛けた画面上の長さ）。座標値の記入は追加距離・標高で書く。
"""
import json

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QFormLayout, QGroupBox, QLabel,
                                 QComboBox, QDoubleSpinBox, QSpinBox, QCheckBox, QPushButton, QLineEdit, QScrollArea,
                                 QFrame, QMessageBox)
from qgis.core import QgsSettings, QgsRectangle

S_PREFIX = "fg_cad_studio/"


def _dbl(v, lo, hi, dec, step=None):
    sp = QDoubleSpinBox()
    sp.setRange(lo, hi)
    sp.setDecimals(dec)
    sp.setValue(v)
    if step:
        sp.setSingleStep(step)
    return sp


class SheetPanel(QWidget):
    def __init__(self, plugin, canvas_getter, store_getter, space="plan", draw=None, section_getter=None, parent=None):
        super(SheetPanel, self).__init__(parent)
        self.plugin = plugin
        self.canvas = canvas_getter
        self.store = store_getter
        self.space = space
        self.draw = draw
        self.section = section_getter or (lambda: None)
        self.key = "sheet" if space == "plan" else "sheet_section"
        self._build()

    def label_xy(self):
        """座標値の記入に使う値（断面図は 追加距離・標高）。平面図は None（地図座標のまま）"""
        if self.space == "plan":
            return None
        sd = self.section()
        if sd is None:
            return None
        return lambda p, sd=sd: (p[0] - sd.x0, p[1] / sd.ve)

    def _angle_from_canvas(self):
        """QGIS キャンバスの回転（時計回り°）を用紙の向き（地図X軸から反時計回り°）にする"""
        try:
            r = float(self.canvas().rotation())
        except Exception:
            r = 0.0
        self.sh_angle.setValue(((r + 180.0) % 360.0) - 180.0)

    def on_changed(self):
        try:
            if self.draw is not None:
                self.draw.layer_tbl.refresh()
        except Exception:
            pass

    def _build(self):
        from .sheet import SheetDef, PAPERS, ANCHORS
        try:
            self.sheet_def = SheetDef.from_dict(json.loads(QgsSettings().value(S_PREFIX + self.key, "{}") or "{}"))
        except Exception:
            self.sheet_def = SheetDef()
        if self.space != "plan" and not QgsSettings().value(S_PREFIX + self.key, ""):
            self.sheet_def.scale = float(self.plugin.settings.sec_scale or 200)
            self.sheet_def.step = 5.0
            self.sheet_def.anchor = "ll"
        sd = self.sheet_def
        self.sheet_tool = None
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.NoFrame)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        w = self
        v = QVBoxLayout(w)
        v.setContentsMargins(2, 2, 2, 2)
        sa.setWidget(w)
        self.scroll = sa
        if self.space != "plan":
            from .ui_info import with_info
            note = QLabel("断面図の方眼紙")
            v.addWidget(with_info(note, "横は追加距離、縦は標高（鉛直表示倍率を掛けた画面上の長さ）です。<br>"
                                  "方眼は用紙上で正方形なので、標高の間隔は「方眼間隔 ÷ 鉛直表示倍率」になります。<br>"
                                  "「座標で置く」は「追加距離, 標高」で入力し、座標値の記入も追加距離・標高で書きます。",
                                  "断面図の方眼紙", stretch=False))

        gb = QGroupBox("用紙・縮尺・方眼")
        f = QFormLayout(gb)
        h = QHBoxLayout()
        self.sh_paper = QComboBox()
        for n, pw, ph in PAPERS:
            self.sh_paper.addItem("%s（%d×%d）" % (n, ph, pw), n)
        self.sh_paper.addItem("自由サイズ", "custom")
        self.sh_orient = QComboBox()
        self.sh_orient.addItems(["横置き", "縦置き"])
        h.addWidget(self.sh_paper, 2)
        h.addWidget(self.sh_orient, 1)
        f.addRow("用紙", h)
        hc = QHBoxLayout()
        self.sh_cw = _dbl(sd.custom_w or 841, 10, 5000, 0)
        self.sh_ch = _dbl(sd.custom_h or 594, 10, 5000, 0)
        self.sh_cw.setSuffix(" mm")
        self.sh_ch.setSuffix(" mm")
        hc.addWidget(self.sh_cw)
        hc.addWidget(QLabel("×"))
        hc.addWidget(self.sh_ch)
        self.sh_custom_row = QWidget()
        self.sh_custom_row.setLayout(hc)
        hc.setContentsMargins(0, 0, 0, 0)
        f.addRow("自由サイズ", self.sh_custom_row)
        self.sh_scale = _dbl(sd.scale, 1, 1e7, 0, 50)
        self.sh_scale.setPrefix("1 : ")
        f.addRow("縮尺", self.sh_scale)
        hs = QHBoxLayout()
        self.sh_step = _dbl(sd.step, 0.01, 1e6, 2, 1)
        self.sh_step.setSuffix(" m")
        self.sh_major = QSpinBox()
        self.sh_major.setRange(0, 100)
        self.sh_major.setValue(int(sd.major or 0))
        self.sh_major.setSpecialValueText("なし")
        self.sh_major.setSuffix(" マスごと")
        hs.addWidget(self.sh_step)
        hs.addWidget(QLabel("太線"))
        hs.addWidget(self.sh_major)
        f.addRow("方眼間隔", hs)
        self.sh_margin = _dbl(sd.margin, 0, 200, 1, 5)
        self.sh_margin.setSuffix(" mm")
        f.addRow("用紙の余白", self.sh_margin)
        self.sh_info = QLabel("")
        self.sh_info.setObjectName("tip")
        self.sh_info.setWordWrap(True)
        f.addRow(self.sh_info)
        v.addWidget(gb)

        gb2 = QGroupBox("置き方")
        g = QGridLayout(gb2)
        self.sh_anchor = QComboBox()
        for k, nm in ANCHORS:
            self.sh_anchor.addItem(nm, k)
        g.addWidget(QLabel("基準の角"), 0, 0)
        g.addWidget(self.sh_anchor, 0, 1, 1, 2)
        self.sh_angle = _dbl(sd.angle, -360, 360, 4, 1)
        self.sh_angle.setSuffix(" °")
        b_ucs = QPushButton("図面X軸に合わせる")
        b_ucs.setObjectName("light")
        b_ucs.setToolTip("基本設定の図面X軸の向きを用紙の向きにする")
        # 用紙の横＝図面の横（図面Y軸＝X軸から時計回り90°）
        b_ucs.clicked.connect(lambda: self.sh_angle.setValue(
            ((float(self.plugin.settings.ucs_angle if self.plugin.settings.ucs_angle is not None else 90.0) - 90.0
              + 180.0) % 360.0) - 180.0))
        # QGIS キャンバスの向き（地図の回転。時計回り）＝ 用紙の向き（地図X軸から反時計回り）
        b_cv = QPushButton("キャンバスの向きに合わせる")
        b_cv.setObjectName("light")
        b_cv.setToolTip("QGIS キャンバス（地図）の回転角を用紙の向きにする（画面に対して用紙がまっすぐになる）")
        b_cv.clicked.connect(self._angle_from_canvas)
        self.b_canvas_angle = b_cv
        g.addWidget(QLabel("用紙の向き"), 1, 0)
        g.addWidget(self.sh_angle, 1, 1, 1, 2)
        hb_ = QHBoxLayout()           # 向きの決め方のボタンは別の行に（パネルの幅を広げない）
        hb_.setSpacing(4)
        hb_.addWidget(b_cv)
        hb_.addWidget(b_ucs)
        self.angle_btn_row = hb_
        g.addLayout(hb_, 2, 1, 1, 2)
        if self.space != "plan":
            b_ucs.hide()
            b_cv.hide()
        self.sh_snap_pt = QCheckBox("基準の角を点データに吸着")
        self.sh_snap_vx = QCheckBox("線・面の頂点にも吸着")
        self.sh_align = QCheckBox("方眼線を座標の切りの良い値にそろえる（向き0°のとき）")
        self.sh_frame = QCheckBox("用紙枠も描く（CADレイヤ「図枠」）")
        self.sh_labels = QCheckBox("方眼に座標値を記入")
        for i, cb in enumerate((self.sh_snap_pt, self.sh_snap_vx, self.sh_align, self.sh_frame, self.sh_labels)):
            g.addWidget(cb, 3 + i, 0, 1, 3)
        b_place = QPushButton("キャンバス上で置く")
        b_place.setObjectName("run")
        b_place.setToolTip("マウスで動かし、クリックで決定（右クリック・Escで中止）")
        b_place.clicked.connect(self.sheet_start_place)
        g.addWidget(b_place, 8, 0, 1, 3)
        self.sh_xy = QLineEdit()
        self.sh_xy.setPlaceholderText("基準の角の座標 X, Y（地図座標）" if self.space == "plan"
                                      else "基準の角の 追加距離, 標高（m）")
        b_xy = QPushButton("座標で置く")
        b_xy.clicked.connect(self.sheet_place_xy)
        g.addWidget(self.sh_xy, 9, 0, 1, 2)
        g.addWidget(b_xy, 9, 2)
        v.addWidget(gb2)

        gb3 = QGroupBox("配置した方眼紙")
        v3 = QVBoxLayout(gb3)
        from qgis.PyQt.QtWidgets import QListWidget
        self.sh_list = QListWidget()
        self.sh_list.setMinimumHeight(90)
        self.sh_list.itemDoubleClicked.connect(lambda *a: self.sheet_zoom())
        v3.addWidget(self.sh_list)
        hb = QGridLayout()
        for i, (t, fn, tip) in enumerate((("ズーム", self.sheet_zoom, "選んだ方眼紙の範囲を表示"),
                                          ("削除", self.sheet_delete, "選んだ方眼紙の線・文字を削除（元に戻す可）"),
                                          ("設定を読込", self.sheet_load_def, "選んだ方眼紙の用紙・縮尺・方眼の設定をこのタブに戻す"),
                                          ("印刷レイアウト作成", self.sheet_layout,
                                           "同じ用紙・縮尺・範囲・向きの印刷レイアウトを作る（そのまま「印刷レイアウトをCADで出力」にも使えます）"))):
            b = QPushButton(t)
            b.setObjectName("light")
            b.setToolTip(tip)
            b.clicked.connect(fn)
            hb.addWidget(b, i // 2, i % 2)
            if self.space != "plan" and fn == self.sheet_layout:
                b.hide()
        v3.addLayout(hb)
        v.addWidget(gb3)
        self.sh_status = QLabel("")
        self.sh_status.setWordWrap(True)
        v.addWidget(self.sh_status)
        v.addStretch(1)

        # 初期値
        i = self.sh_paper.findData("custom" if (sd.custom_w > 0 and sd.custom_h > 0) else sd.paper)
        self.sh_paper.setCurrentIndex(max(0, i))
        self.sh_orient.setCurrentIndex(0 if sd.landscape else 1)
        self.sh_anchor.setCurrentIndex(max(0, self.sh_anchor.findData(sd.anchor)))
        self.sh_snap_pt.setChecked(bool(sd.snap_points))
        self.sh_snap_vx.setChecked(bool(sd.snap_vertices))
        self.sh_align.setChecked(bool(sd.align))
        self.sh_frame.setChecked(bool(sd.frame))
        self.sh_labels.setChecked(bool(sd.labels))
        for wdg in (self.sh_paper, self.sh_orient, self.sh_anchor):
            wdg.currentIndexChanged.connect(self._sheet_changed)
        for wdg in (self.sh_cw, self.sh_ch, self.sh_scale, self.sh_step, self.sh_margin, self.sh_angle):
            wdg.valueChanged.connect(self._sheet_changed)
        self.sh_major.valueChanged.connect(self._sheet_changed)
        for wdg in (self.sh_snap_pt, self.sh_snap_vx, self.sh_align, self.sh_frame, self.sh_labels):
            wdg.toggled.connect(self._sheet_changed)
        self._sheet_changed()
        self.sheet_refresh_list()
        return sa

    def _sheet_changed(self, *a):
        sd = self.sheet_def
        pk = self.sh_paper.currentData()
        custom = pk == "custom"
        self.sh_custom_row.setEnabled(custom)
        if custom:
            sd.custom_w, sd.custom_h = self.sh_cw.value(), self.sh_ch.value()
        else:
            sd.paper, sd.custom_w, sd.custom_h = pk, 0.0, 0.0
        sd.landscape = self.sh_orient.currentIndex() == 0
        sd.scale = self.sh_scale.value()
        sd.step = self.sh_step.value()
        sd.major = self.sh_major.value()
        sd.margin = self.sh_margin.value()
        sd.angle = self.sh_angle.value()
        sd.anchor = self.sh_anchor.currentData() or "ll"
        sd.snap_points = self.sh_snap_pt.isChecked()
        sd.snap_vertices = self.sh_snap_vx.isChecked()
        sd.align = self.sh_align.isChecked()
        sd.frame = self.sh_frame.isChecked()
        sd.labels = self.sh_labels.isChecked()
        w, h = sd.paper_mm()
        W, H = sd.paper_m()
        nx, ny = sd.counts()
        on_paper = sd.step * 1000.0 / sd.scale
        txt = "用紙 %g×%g mm → 実寸 %.1f×%.1f m ／ 方眼 %d×%d マス（紙の上で %.3g mm 間隔）" % (w, h, W, H, nx, ny, on_paper)
        if nx * ny > 40000:
            txt += "<br><b>マスが多すぎます。方眼間隔を広げてください。</b>"
        elif on_paper < 2:
            txt += "<br>紙の上の間隔が細かすぎて印刷では潰れるかもしれません。"
        self.sh_info.setText(txt)
        QgsSettings().setValue(S_PREFIX + self.key, json.dumps(sd.to_dict(), ensure_ascii=False))
        if self.sheet_tool is not None:
            try:
                self.sheet_tool.refresh()
            except RuntimeError:
                self.sheet_tool = None

    def _sheet_ok(self):
        cv = self.canvas()
        if cv.mapSettings().destinationCrs().isGeographic():
            QMessageBox.warning(self, "方眼紙", "地図の座標系が緯度経度です。平面直角座標系など、メートル単位の投影座標系にしてください。")
            return False
        nx, ny = self.sheet_def.counts()
        if nx * ny > 40000:
            QMessageBox.warning(self, "方眼紙", "マスが多すぎます（%d×%d）。方眼間隔を広げてください。" % (nx, ny))
            return False
        return True

    def _confirm_layers(self):
        """方眼紙を記録する CAD レイヤ（方眼・図枠）を確かめる"""
        s = self.plugin.settings
        if not getattr(s, "confirm_layer", True):
            return True
        from .layer_confirm import LayerConfirmDialog
        sd = self.sheet_def
        dlg = LayerConfirmDialog(self.window(), self.plugin, self.store(), s, title="方眼紙",
                                 fixed=[("方眼の CAD レイヤ", sd.grid_layer or "方眼"),
                                        ("用紙枠の CAD レイヤ", sd.frame_layer or "図枠")])
        if not dlg.exec_():
            return False
        dlg.apply()
        g, f = dlg.fixed_names()
        sd.grid_layer, sd.frame_layer = g or "方眼", f or "図枠"
        self._sheet_changed()
        return True

    def sheet_start_place(self):
        from .sheet import SheetPlaceTool
        if not self._sheet_ok():
            return
        if not self._confirm_layers():
            return
        cv = self.canvas()
        self.store()
        if self.sheet_tool is not None:
            try:
                self.sheet_tool.remove_items()
            except RuntimeError:
                pass
        self.sheet_tool = SheetPlaceTool(cv, lambda: self.sheet_def, self._sheet_place,
                                         on_status=self.sh_status.setText)
        cv.setMapTool(self.sheet_tool)
        cv.setFocus()
        self.sh_status.setText("マウスで方眼紙を動かし、クリックで決定します（右クリック・Escで中止）")

    def sheet_place_xy(self):
        from .core import units as U
        if not self._sheet_ok():
            return
        t = self.sh_xy.text().replace("，", ",").replace("、", ",")
        try:
            xs = [float(x) for x in t.split(",")]
            if len(xs) != 2:
                raise ValueError
        except ValueError:
            QMessageBox.warning(self, "方眼紙", "基準の角の座標を「X, Y」の形で入力してください。")
            return
        if not self._confirm_layers():
            return
        if self.space != "plan":
            sd_ = self.section()
            if sd_ is not None:       # 追加距離・標高 → 断面図の座標
                xs = [xs[0] + sd_.x0, xs[1] * sd_.ve]
        self._sheet_place((xs[0], xs[1]))

    def _sheet_place(self, anchor):
        from .sheet import write_sheet
        st = self.store()
        try:
            write_sheet(st, self.sheet_def, anchor, label_xy=self.label_xy())
        except Exception as ex:
            QMessageBox.warning(self, "方眼紙", "方眼紙を書き込めませんでした: %s" % ex)
            return
        cv = self.canvas()
        if self.sheet_tool is not None:
            try:
                self.sheet_tool.remove_items()
                cv.unsetMapTool(self.sheet_tool)
            except RuntimeError:
                pass
            self.sheet_tool = None
        cv.refresh()
        self.sheet_refresh_list()
        self.on_changed()
        lx, ly = self.label_xy()(anchor) if self.label_xy() else anchor
        self.sh_status.setText("方眼紙を置きました: %s（基準の角 %.3f, %.3f）。CADレイヤ「%s」「%s」に入っています。"
                               % (self.sheet_def.title(), lx, ly, self.sheet_def.grid_layer or "方眼",
                                  self.sheet_def.frame_layer or "図枠"))

    def sheet_refresh_list(self):
        from .sheet import list_sheets
        self.sh_list.clear()
        try:
            st = self.store()
            items = list_sheets(st)
        except Exception:
            items = []
        from qgis.PyQt.QtWidgets import QListWidgetItem
        for sid, title, bb in items:
            it = QListWidgetItem("%s　［%s］" % (title, sid))
            it.setData(Qt.UserRole, sid)
            it.setData(Qt.UserRole + 1, bb)
            self.sh_list.addItem(it)

    def _sheet_sel(self):
        it = self.sh_list.currentItem()
        if it is None:
            if self.sh_list.count() == 1:
                it = self.sh_list.item(0)
            else:
                QMessageBox.information(self, "方眼紙", "一覧から方眼紙を選んでください。")
                return None, None
        return it.data(Qt.UserRole), it.data(Qt.UserRole + 1)

    def sheet_zoom(self):
        sid, bb = self._sheet_sel()
        if sid is None:
            return
        cv = self.canvas()
        r = QgsRectangle(bb)
        r.scale(1.05)
        cv.setExtent(r)
        cv.refresh()

    def sheet_delete(self):
        from .sheet import delete_sheet
        sid, _ = self._sheet_sel()
        if sid is None:
            return
        n = delete_sheet(self.store(), sid)
        self.canvas().refresh()
        self.sheet_refresh_list()
        self.on_changed()
        self.sh_status.setText("方眼紙を削除しました（%d 件）。「ひとつ戻す」で戻せます。" % n)

    def sheet_load_def(self):
        from .sheet import sheet_def_of
        sid, _ = self._sheet_sel()
        if sid is None:
            return
        d, anchor = sheet_def_of(self.store(), sid)
        if d is None:
            return
        for wdg, val in ((self.sh_scale, d.scale), (self.sh_step, d.step), (self.sh_margin, d.margin),
                         (self.sh_angle, d.angle), (self.sh_cw, d.custom_w or self.sh_cw.value()),
                         (self.sh_ch, d.custom_h or self.sh_ch.value())):
            wdg.setValue(val)
        self.sh_major.setValue(int(d.major or 0))
        self.sh_paper.setCurrentIndex(max(0, self.sh_paper.findData("custom" if d.custom_w > 0 else d.paper)))
        self.sh_orient.setCurrentIndex(0 if d.landscape else 1)
        self.sh_anchor.setCurrentIndex(max(0, self.sh_anchor.findData(d.anchor)))
        self.sh_frame.setChecked(bool(d.frame))
        self.sh_labels.setChecked(bool(d.labels))
        self.sh_align.setChecked(bool(d.align))
        if anchor:
            self.sh_xy.setText("%.3f, %.3f" % (anchor[0], anchor[1]))
        self._sheet_changed()

    def sheet_layout(self):
        from .sheet import sheet_def_of, make_layout
        sid, _ = self._sheet_sel()
        if sid is None:
            return
        d, anchor = sheet_def_of(self.store(), sid)
        if d is None:
            return
        lay = make_layout(d, anchor, layers=self.canvas().layers())
        self.sh_status.setText("印刷レイアウト「%s」を作りました（プロジェクト→レイアウト から開けます）。" % lay.name())
        try:
            self.plugin.iface.openLayoutDesigner(lay)
        except Exception:
            pass

