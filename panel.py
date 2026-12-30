# -*- coding: utf-8 -*-
"""
FG CAD Studio - メインパネル（作図パレット・スタイル・拘束・コマンド入力・断面・入出力）
"""
import json
import os
import math
import re

from qgis.PyQt.QtCore import Qt, QSize
from qgis.PyQt.QtGui import QColor, QIcon, QPixmap, QPainter, QPen
from qgis.PyQt.QtWidgets import (QWidget, QDockWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QFormLayout,
                                 QGroupBox, QLabel, QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox, QCheckBox,
                                 QPushButton, QToolButton, QToolBox, QTabWidget, QScrollArea, QFileDialog,
                                 QMessageBox, QSizePolicy, QFrame)
from qgis.core import QgsSettings, QgsProject, QgsRectangle, QgsMapLayerProxyModel, QgsRasterLayer, Qgis, QgsFeatureRequest
from qgis.PyQt.QtWidgets import QListWidget, QListWidgetItem, QAbstractItemView
from qgis.gui import QgsColorButton

from . import commands as C
from .core.cadmodel import SXF_LINETYPES, SXF_LINETYPE_JA, SXF_WIDTHS
from .core import geom as G
from .tools import CadTool, configure_snapping

from .theme import QSS as THEME
from . import icons as ICONS
from . import compat as CP

LT_ICON_W, LT_ICON_H = 96, 14


def width_icon(wmm, w=LT_ICON_W, h=LT_ICON_H, px_per_mm=5.0):
    """線幅の凡例（実際の太さの比率で線を描く）"""
    ratio = 2
    pm = QPixmap(w * ratio, h * ratio)
    pm.fill(Qt.transparent)
    pa = QPainter(pm)
    pa.setRenderHint(QPainter.Antialiasing, True)
    pen = QPen(QColor("#1e3a2f"))
    pen.setWidthF(max(1.0, min(wmm * px_per_mm, h - 2)) * ratio)
    pen.setCapStyle(Qt.FlatCap)
    pa.setPen(pen)
    y = h * ratio / 2.0
    pa.drawLine(2 * ratio, int(y), (w - 2) * ratio, int(y))
    pa.end()
    pm.setDevicePixelRatio(ratio)
    return QIcon(pm)


def linetype_icon(pitch, w=LT_ICON_W, h=LT_ICON_H, px_per_mm=2.6):
    """線種ピッチ(mm)から見本の線を描いたアイコンを作る（点は最小 2px で見えるように）"""
    ratio = 2  # 高解像度画面でもにじまないよう2倍で描く
    pm = QPixmap(w * ratio, h * ratio)
    pm.fill(Qt.transparent)
    pa = QPainter(pm)
    pa.setRenderHint(QPainter.Antialiasing, True)
    pen = QPen(QColor("#1e3a2f"))
    pen.setWidthF(2.0 * ratio)
    pen.setCapStyle(Qt.FlatCap)
    pa.setPen(pen)
    y = h * ratio / 2.0
    x0, x1 = 2 * ratio, (w - 2) * ratio
    if not pitch:
        pa.drawLine(int(x0), int(y), int(x1), int(y))
    else:
        segs = [max(v * px_per_mm * ratio, 2.0 * ratio) for v in pitch]
        x, i = x0, 0
        while x < x1:
            L = segs[i % len(segs)]
            if i % 2 == 0:  # 線部
                pa.drawLine(int(x), int(y), int(min(x + L, x1)), int(y))
            x += L
            i += 1
    pa.end()
    pm.setDevicePixelRatio(ratio)
    return QIcon(pm)

S_PREFIX = "fg_cad_studio/"


def _dbl(v, lo, hi, dec, step=None):
    sp = QDoubleSpinBox()
    sp.setRange(lo, hi)
    sp.setDecimals(dec)
    sp.setValue(v)
    if step:
        sp.setSingleStep(step)
    return sp


def screen_angle(canvas):
    """地図表示の右向きが、地図座標でどの向きか（東から反時計回りの度）。地図を回転させていればその分ずれる"""
    try:
        m2p = canvas.getCoordinateTransform()
        w, h = canvas.width(), canvas.height()
        a = m2p.toMapCoordinates(int(w / 2), int(h / 2))
        b = m2p.toMapCoordinates(int(w / 2) + 100, int(h / 2))
        return G.norm_deg(math.degrees(math.atan2(b.y() - a.y(), b.x() - a.x())))
    except Exception:
        return 0.0


TOOL_COLS = 3          # ツールボタンを横に並べる数
# ボタンに表示する短い名前（正式名と説明はツールチップと「作図中のツール」に表示）
SHORT_LABELS = {
    "polyline": "連続線", "line": "線分", "freehand": "フリーハンド", "angle_line": "角度指定線", "perp": "垂線",
    "parallel": "平行線・複線", "bisector": "二等分線", "centerline": "中心線", "rect": "長方形", "polygon": "正多角形",
    "bend": "曲げ線", "spline": "スプライン", "clothoid": "クロソイド",
    "circle_cr": "円 中心・半径", "circle_2p": "円 2点", "circle_3p": "円 3点", "arc_3p": "円弧 3点",
    "arc_cse": "円弧 中心", "semicircle": "半円", "ellipse": "楕円", "tangent": "接線",
    "measure": "計測", "measure_note": "計測記入", "dim": "寸法線", "dim_angle": "角度寸法",
    "divide": "等分点", "measure_pts": "等間隔点", "measure_lines": "等間隔線", "par_array": "等間隔平行線",
    "leader": "引出線", "balloon": "吹出し", "arrow": "矢印線", "text": "文字", "point": "点・座標",
    "fillet": "フィレット", "chamfer": "面取り", "trim": "トリム", "extend": "延長", "break": "分割",
    "move": "移動", "copy": "複写", "rotate": "回転", "mirror": "鏡像", "scale": "拡大縮小",
    "array_rect": "矩形配列", "array_polar": "円形配列",
    "hatch": "地質模様", "hatch_user": "ユーザシンボル", "fill_solid": "塗りつぶし", "fill_hatch": "ハッチ着色",
    "slope_line": "勾配線", "grade_line": "等勾配線",
    "sel_pick": "選択", "sel_erase": "クリックで削除", "sel_vertex": "頂点を動かす", "sel_vdel": "頂点を削除", "sel_vadd": "頂点を追加", "sel_text": "文字の書換え",
    "sel_style": "スタイル変更",
}



def ucs_azimuth(s):
    """図面X軸（縦軸）の向きを、地図の北から時計回りの角度で（0〜360）"""
    a = getattr(s, "ucs_angle", None)
    return G.norm_deg(90.0 - (90.0 if a is None else float(a)))

class DrawWidget(QWidget):
    """作図パレット（地図用・断面用で共用）"""

    def __init__(self, plugin, parent, canvas_getter, ctx_getter, space="plan", external_common=False):
        """external_common=True：「基本設定」「作図補助」をこの中に置かず、units_page / aid_page として
        パネルの上のタブに出す（平面図パネル。CADレイヤもタブ）"""
        super(DrawWidget, self).__init__(parent)
        self.plugin = plugin
        self.external_common = external_common
        self.show_units_cb = None       # 「基本設定」を開く（パネルが設定）
        self.s = plugin.settings
        self.canvas_getter = canvas_getter
        self.ctx_getter = ctx_getter
        self.space = space
        self.cmd = None
        self.tool = None
        self.ctx = None
        self.buttons = {}
        self.setStyleSheet(THEME)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(2, 2, 2, 2)
        outer.setSpacing(3)

        # ================= 上段：モード（何をするか）→ そのモードのボタン =================
        bar = QWidget()
        bar.setObjectName("modebar")
        bar.setAttribute(Qt.WA_StyledBackground, True)   # 薄緑の帯を描く（ボタンより上下に太く）
        hb = QHBoxLayout(bar)
        hb.setContentsMargins(4, 6, 4, 6)
        hb.setSpacing(4)
        from qgis.PyQt.QtWidgets import QButtonGroup, QStackedWidget, QSplitter
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.mode_stack = QStackedWidget()
        self.mode_btns = []
        by_key = dict((c.key, c) for c in C.COMMANDS)
        for mi, (mlabel, micon, sections) in enumerate(C.MODES):
            mb = QToolButton()
            mb.setObjectName("mode")
            mb.setText(mlabel)
            mb.setIcon(ICONS.icon(micon))
            mb.setIconSize(QSize(18, 18))
            mb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            mb.setCheckable(True)
            mb.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            self.mode_group.addButton(mb, mi)
            hb.addWidget(mb)
            self.mode_btns.append(mb)
            page = QWidget()
            gl = QGridLayout(page)
            gl.setHorizontalSpacing(3)
            gl.setVerticalSpacing(2)
            gl.setContentsMargins(0, 1, 0, 1)
            for cc in range(TOOL_COLS):
                gl.setColumnStretch(cc, 1)
            row = 0
            for sec_title, keys in sections:
                if sec_title:
                    lb = QLabel(sec_title)
                    lb.setObjectName("subhead")
                    gl.addWidget(lb, row, 0, 1, TOOL_COLS)
                    row += 1
                for i, k in enumerate(keys):
                    cls = by_key.get(k)
                    if cls is None:
                        continue
                    b = QToolButton()
                    b.setObjectName("cmd")
                    b.setIcon(ICONS.icon(cls.key))
                    b.setIconSize(QSize(18, 18))
                    b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
                    b.setText(SHORT_LABELS.get(cls.key, cls.label))
                    b.setToolTip("<b>%s</b><br>%s" % (cls.label, cls.tip or ""))
                    b.setMinimumWidth(40)
                    b.setCheckable(True)
                    b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                    b.clicked.connect(lambda chk, c=cls: self.activate(c))
                    gl.addWidget(b, row + i // TOOL_COLS, i % TOOL_COLS)
                    self.buttons[cls.key] = b
                row += (len(keys) + TOOL_COLS - 1) // TOOL_COLS
            gl.setRowStretch(row, 1)
            self.mode_stack.addWidget(page)
        self.mode_group.idClicked.connect(self._set_mode) if hasattr(self.mode_group, "idClicked") \
            else self.mode_group.buttonClicked[int].connect(self._set_mode)
        outer.addWidget(bar)

        split = QSplitter(Qt.Vertical)
        split.setChildrenCollapsible(False)
        self.splitter = split
        outer.addWidget(split, 1)

        # ---- 上側（モードのボタン・作図中の手順と入力）
        top_sa = QScrollArea()
        top_sa.setWidgetResizable(True)
        top_sa.setFrameShape(QFrame.NoFrame)
        top_sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        top = QWidget()
        tl = QVBoxLayout(top)
        tl.setContentsMargins(2, 1, 2, 1)
        tl.setSpacing(3)
        top_sa.setWidget(top)
        tl.addWidget(self.mode_stack)

        self.param_box = QGroupBox("")          # 見出しの代わりにツール名を1行目に出す（高さを詰める）
        self.param_box.setObjectName("tool")
        self.param_form = QFormLayout(self.param_box)
        self.param_form.setVerticalSpacing(2)
        self.param_form.setContentsMargins(4, 2, 4, 2)
        hd = QWidget()
        hl = QHBoxLayout(hd)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(4)
        self.tool_name = QLabel("上のボタンからツールを選んでください")
        self.tool_name.setObjectName("toolname")
        # ツールの使い方は ⓘ ボタンでポップアップ（パネルに説明文を並べない）
        from .ui_info import InfoButton
        self.tip_text = ("ツールの使い方", "上のボタンからツールを選ぶと、ここにそのツールの使い方が出ます。")
        self.tip_btn = InfoButton(lambda: self.tip_text, "ツールの使い方", tooltip="選んでいるツールの使い方を見る")
        hl.addWidget(self.tool_name, 1)
        hl.addWidget(self.tip_btn)
        self.param_form.addRow(hd)
        tl.addWidget(self.param_box)

        # 距離・角度の固定とキー入力（作図中に使うのでモードの直下）
        gi = QGridLayout()
        gi.setHorizontalSpacing(3)
        gi.setVerticalSpacing(2)
        self.dist_ed = QLineEdit()
        self.dist_ed.setPlaceholderText("固定しない")
        self.dist_ed.textChanged.connect(self._lock_changed)
        self.ang_ed = QLineEdit()
        self.ang_ed.setPlaceholderText("固定しない")
        self.ang_ed.textChanged.connect(self._lock_changed)
        self.input_ed = QLineEdit()
        self.input_ed.setPlaceholderText("Enter で確定：100,200 / @10,5 / @25<30°15′ / 25 / <30 / 36°30′15″,136°45′10″")
        self.input_ed.returnPressed.connect(self._input)
        gi.addWidget(self.input_ed, 0, 0, 1, 4)
        # ほかの設定と同じく、緑の小見出し・薄黄色の囲みに入れる
        self.input_box = QGroupBox("座標入力")
        self.input_box.setLayout(gi)
        gi.setContentsMargins(4, 2, 4, 4)
        tl.addWidget(self.input_box)
        # 距離・角度を指定（作図中に使うので座標入力のすぐ下。空欄なら固定しない）
        self.lock_box = QGroupBox("距離・角度を指定")
        gl_ = QGridLayout(self.lock_box)
        gl_.setContentsMargins(4, 2, 4, 4)
        gl_.setHorizontalSpacing(4)
        gl_.addWidget(QLabel("距離"), 0, 0)
        gl_.addWidget(self.dist_ed, 0, 1)
        gl_.addWidget(QLabel("角度"), 0, 2)
        gl_.addWidget(self.ang_ed, 0, 3)
        gl_.setColumnStretch(1, 1)
        gl_.setColumnStretch(3, 1)
        self.dist_ed.setToolTip("線の長さを固定（単位は基本設定タブの距離の設定。空欄なら固定しない）")
        self.ang_ed.setToolTip("線の向きを固定（角度の基準・表記は基本設定タブの設定。空欄なら固定しない）")
        tl.addWidget(self.lock_box)

        # 選択・選択解除・ひとつ戻す・ひとつ進む・選択削除（QGIS 標準のアイコン）
        h3 = QHBoxLayout()
        h3.setSpacing(3)
        from qgis.core import QgsApplication as _QA

        def _tb(text, icon, tip, fn):
            b = QToolButton()
            b.setObjectName("act")
            b.setText(text)
            ic = _QA.getThemeIcon(icon)
            if not ic.isNull():
                b.setIcon(ic)
                b.setIconSize(QSize(16, 16))
            b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            b.setToolTip(tip)
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            b.clicked.connect(fn)
            h3.addWidget(b)
            return b
        self.b_sel = _tb("選択", "/mActionSelectRectangle.svg",
                         "クリック・ドラッグで線・点・文字を選ぶ（レイヤを問わない。Shift で追加・外す）",
                         lambda: self.activate(C.SelectCmd))
        _tb("選択解除", "/mActionDeselectAll.svg", "作図データの選択を解除", self.clear_selection)
        _tb("ひとつ戻す", "/mActionUndo.svg", "ひとつ戻す（元に戻す）", self.undo)
        _tb("ひとつ進む", "/mActionRedo.svg", "ひとつ進む（戻しすぎたときにやり直す）", self.redo)
        self.b_del = _tb("選択削除", "/mActionDeleteSelected.svg",
                         "選択中の作図データ（線・点・文字。レイヤを問わない）を削除", self.delete_selected)
        # ツールのボタンの並びのすぐ下に置き、その下にツールの設定（単位など）を出す
        tl.insertLayout(tl.indexOf(self.param_box), h3)
        self.status_lbl = QLabel("")
        self.status_lbl.setWordWrap(True)
        tl.addWidget(self.status_lbl)
        tl.addStretch(1)
        split.addWidget(top_sa)

        # ================= 下段：どのモードでも共通（スタイル・レイヤ・作図補助・表示） =================
        bot_sa = QScrollArea()
        bot_sa.setWidgetResizable(True)
        bot_sa.setFrameShape(QFrame.NoFrame)
        bot_sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        bot = QWidget()
        lay = QVBoxLayout(bot)
        lay.setContentsMargins(2, 1, 2, 1)
        lay.setSpacing(3)
        bot_sa.setWidget(bot)

        # ---- スタイル
        gb = QGroupBox("現在選択中（作業中）のCADレイヤ")
        f = QGridLayout(gb)
        f.setContentsMargins(4, 2, 4, 2)
        f.setHorizontalSpacing(4)
        f.setVerticalSpacing(3)
        self.layer_cb = QComboBox()
        self.layer_cb.setEditable(True)
        self.layer_cb.addItems(["0", "外形線", "中心線", "寸法線", "文字", "地形", "構造物", "補助線"])
        self.layer_cb.setEditText(self.s.layer)
        self.layer_cb.editTextChanged.connect(self._layer_switched)
        self.layer_cb.setToolTip("作図に使う CADレイヤの名前（新しい名前を入力するとCADレイヤが増えます）")
        self.color_btn = QgsColorButton()
        self.color_btn.setColor(QColor(self.s.color))
        self.color_btn.colorChanged.connect(self._style_changed)
        self.color_btn.setMinimumWidth(50)
        self.color_btn.setMaximumWidth(80)
        f.addWidget(QLabel("レイヤ"), 0, 0)
        f.addWidget(self.layer_cb, 0, 1)
        f.addWidget(QLabel("色"), 0, 2)
        f.addWidget(self.color_btn, 0, 3)
        self.width_cb = QComboBox()
        self.width_cb.setEditable(True)
        self.width_cb.setIconSize(QSize(40, LT_ICON_H))
        self.width_cb.setMinimumWidth(90)
        for w in SXF_WIDTHS:   # CAD製図（JIS Z 8114 / SXF）の標準線幅
            self.width_cb.addItem(width_icon(w, w=40), "%g" % w)
        self._set_width_text(self.s.width)
        self.width_cb.editTextChanged.connect(self._style_changed)
        self.width_cb.setToolTip("線幅（mm）。CAD製図の標準線幅から選ぶか、数値を入力")
        self.lt_cb = QComboBox()
        self.lt_cb.setIconSize(QSize(LT_ICON_W, LT_ICON_H))
        for (n, pitch), ja in zip(SXF_LINETYPES, SXF_LINETYPE_JA):
            self.lt_cb.addItem(linetype_icon(pitch), ja, n)
        self.lt_cb.setCurrentIndex(max(0, self.lt_cb.findData(self.s.linetype)))
        self.lt_cb.currentIndexChanged.connect(self._style_changed)
        f.addWidget(QLabel("線種"), 1, 0)
        f.addWidget(self.lt_cb, 1, 1)
        f.addWidget(QLabel("線幅"), 1, 2)
        f.addWidget(self.width_cb, 1, 3)
        self.scale_sp = _dbl(self.s.scale, 1, 1e7, 0)
        self.scale_sp.setPrefix("1 : ")
        self.scale_sp.setSingleStep(50)
        self.scale_sp.valueChanged.connect(self._style_changed)
        self.txt_sp = _dbl(self.s.text_mm, 0.5, 100, 2)
        self.txt_sp.setSuffix(" mm")
        self.txt_sp.valueChanged.connect(self._style_changed)
        f.setColumnStretch(1, 3)
        f.setColumnStretch(3, 2)

        self.common_tabs = QTabWidget()
        self.common_tabs.setObjectName("common")
        # ① 図面の向き・縮尺・単位（水平・垂直などの基準になるので最初に決める）
        uw = QWidget()
        ul = QVBoxLayout(uw)
        ul.setContentsMargins(0, 0, 0, 0)
        ul.setSpacing(2)
        self.unit_box = QWidget()
        self._build_units(self.unit_box)
        ul.addWidget(self.unit_box)
        hsc = QHBoxLayout()
        hsc.setContentsMargins(4, 0, 4, 0)
        hsc.addWidget(QLabel("作図縮尺" if space == "plan" else "作図縮尺（横）"))
        hsc.addWidget(self.scale_sp, 2)
        hsc.addWidget(QLabel("文字の大きさ"))
        hsc.addWidget(self.txt_sp, 1)
        ul.addLayout(hsc)
        hs = QHBoxLayout()
        hs.setContentsMargins(4, 0, 4, 0)
        self.step_sp = _dbl(self.s.angle_step, 0.1, 180, 1)
        self.step_sp.valueChanged.connect(self._style_changed)
        self.step_sp.valueChanged.connect(self._step_sync)
        hs.addWidget(QLabel("Shift刻み°"))
        hs.addWidget(self.step_sp)
        # 初期値は測量座標（X北, Y東）。数学座標がよいときだけチェックして XY を入れ替える
        self.survey_chk = QCheckBox("数学座標(x東,y北)")
        self.survey_chk.setToolTip("初期値は測量座標（X＝北・縦, Y＝東・横 の順）です。\n"
                                   "数学座標（x＝東・横, y＝北・縦 の順）で入力・表示したいときにチェックします。")
        self.survey_chk.setChecked(not self.s.survey_xy)
        self.survey_chk.toggled.connect(self._style_changed)
        hs.addWidget(self.survey_chk)
        if space != "plan":
            self.survey_chk.hide()
        ul.addLayout(hs)
        ul.addStretch(1)
        self.common_tabs.addTab(uw, "基本設定")
        # ② CADレイヤ（書き込むレイヤとスタイル ＋ レイヤごとのスタイル一覧）
        lw = QWidget()
        lv = QVBoxLayout(lw)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(3)
        lv.addWidget(gb)
        # CADレイヤ一覧も、ほかの設定と同じく緑の小見出し・薄黄色の囲みに入れる
        self.layer_list_box = QGroupBox("CADレイヤ一覧")
        llv = QVBoxLayout(self.layer_list_box)
        llv.setContentsMargins(4, 2, 4, 4)
        llv.setSpacing(3)
        self.layer_tbl = CadLayerTable(self)
        llv.addWidget(self.layer_tbl, 1)
        lv.addWidget(self.layer_list_box, 1)
        self.common_tabs.addTab(lw, "CADレイヤ")
        # ③ 作図補助（起動時はオフ）。距離・角度の指定は作図タブの「距離・角度を指定」へ
        self.aid = QWidget()
        av = QVBoxLayout(self.aid)
        av.setContentsMargins(0, 0, 0, 0)
        av.setSpacing(2)
        aid_in = QWidget()
        self._build_aid(aid_in)
        av.addWidget(aid_in)
        av.addStretch(1)
        self.units_page = uw
        self.layer_page = lw
        if external_common == "all":
            # 断面図ウィンドウ：基本設定・CADレイヤ・作図補助はすべてウィンドウ上のタブへ
            while self.common_tabs.count():
                self.common_tabs.removeTab(0)
            for wdg in (uw, lw, self.aid):
                # 親を外したまま show() すると、一瞬だけ独立したウィンドウとして開いてしまう
                # （macOS ではフルスクリーンの別デスクトップに切り替わる）。表示は、置き先に入れてから行う
                wdg.setParent(None)
            self.common_tabs.deleteLater()
            self.common_tabs = None
            self.aid_page = self.aid
            bot_sa.hide()
        elif external_common:
            # 平面図パネル：基本設定・CADレイヤ・作図補助はパネル上のタブへ（断面図ウィンドウと同じ）。
            # 平面図タブは作図ツールだけにして、下段は出さない
            while self.common_tabs.count():
                self.common_tabs.removeTab(0)
            for wdg in (uw, lw, self.aid):
                # 親を外したまま show() すると、一瞬だけ独立したウィンドウとして開いてしまう
                # （macOS ではフルスクリーンの別デスクトップに切り替わる）。表示は、置き先に入れてから行う
                wdg.setParent(None)
            self.common_tabs.deleteLater()
            self.common_tabs = None
            self.aid_page = self.aid
            bot_sa.hide()
        else:
            self.common_tabs.addTab(self.aid, "作図補助")
            self.aid_page = self.aid
            try:
                ti = int(QgsSettings().value(S_PREFIX + "common_tab/" + space, 0))
            except (TypeError, ValueError):
                ti = 0
            if space == "plan" and not self.s.ucs_set:
                ti = 0                       # 図面X軸が未設定なら「基本設定」から
            self.common_tabs.setCurrentIndex(max(0, min(ti, 2)))
            self.common_tabs.currentChanged.connect(self._common_tab_changed)
            lay.addWidget(self.common_tabs, 1)
        split.addWidget(bot_sa)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        try:
            sz = QgsSettings().value(S_PREFIX + "split2/" + space)
            if sz:
                split.setSizes([int(v) for v in sz])
        except Exception:
            pass
        split.splitterMoved.connect(lambda *a: QgsSettings().setValue(
            S_PREFIX + "split2/" + space, [int(v) for v in split.sizes()]))

        try:
            m0 = int(QgsSettings().value(S_PREFIX + "mode/" + space, 0))
        except (TypeError, ValueError):
            m0 = 0
        m0 = max(0, min(m0, len(self.mode_btns) - 1))
        self.mode_btns[m0].setChecked(True)
        self._set_mode(m0)

    AID_SNAPS = [("snap_end", "end", "ノード", "既存の端点・頂点に吸着"), ("snap_int", "int", "交点", "線どうしの交点に吸着"),
                 ("snap_mid", "mid", "中点", "線分・円弧の中点に吸着"), ("snap_cen", "cen", "中心", "円・円弧の中心に吸着（円周に近づける）"),
                 ("snap_qua", "qua", "四分点", "円の0°/90°/180°/270°（図面X軸基準）"),
                 ("snap_tan", "tan", "接点", "直前の点から円への接点"),
                 ("snap_perp", "perp", "垂線の足", "直前の点から線へ下ろした垂線の足"),
                 ("snap_near", "near", "線上", "線上の最も近い点"), ("snap_grid", "grid", "グリッド", "図面座標のグリッド点（間隔を指定）")]
    AID_MODES = [("aid_ortho", "ortho", "水平・垂直", "図面X軸・Y軸の方向にだけ線を引く（直交モード）"),
                 ("aid_polar", "polar", "角度刻み", "Shift刻みの角度ごとに方向をそろえる（Shiftを押し続けなくてよい）"),
                 ("aid_par", "ref_par", "平行", "押した後に基準線をクリック→その線に平行な方向だけに引く"),
                 ("aid_perp", "ref_perp", "直角", "押した後に基準線をクリック→その線に直角な方向だけに引く")]

    def _build_aid(self, w):
        from qgis.PyQt.QtWidgets import QButtonGroup
        g = QGridLayout(w)
        g.setContentsMargins(2, 2, 2, 2)
        g.setSpacing(3)
        self.aid_btns = {}

        def mk(icon_key, text, tip):
            b = QToolButton()
            b.setObjectName("aid")
            b.setCheckable(True)
            b.setIcon(ICONS.icon(icon_key))
            b.setIconSize(QSize(24, 24))
            b.setText(text)
            b.setToolTip(tip)
            b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            return b
        master = mk("aid_snap", "吸着ON", "オブジェクトスナップ全体のオン・オフ")
        master.toggled.connect(self._aid_changed)
        self.aid_btns["_on"] = master
        g.addWidget(master, 0, 0)
        for i, (ik, key, text, tip) in enumerate(self.AID_SNAPS):
            b = mk(ik, text, tip)
            b.toggled.connect(self._aid_changed)
            self.aid_btns[key] = b
            r, c = divmod(i + 1, 5)
            g.addWidget(b, r, c)
        row = 2
        h = QHBoxLayout()
        h.addWidget(QLabel("グリッド間隔（m）"))
        # 吸着「グリッド」の見えないマス目の間隔（図面X軸・原点に合わせて並ぶ）
        self.grid_sp = _dbl(1.0, 0.001, 1e6, 3)
        self.grid_sp.valueChanged.connect(self._aid_changed)
        h.addWidget(self.grid_sp)
        h.addSpacing(12)
        # Shift の角度刻みは、基本設定タブと作図補助タブのどちらからでも変えられる（同じ設定）
        h.addWidget(QLabel("Shift刻み°"))
        self.step_sp2 = _dbl(self.s.angle_step, 0.1, 180, 1)
        self.step_sp2.setToolTip("角度刻み・Shift を押したときの刻み角（基本設定タブの「Shift刻み°」と同じ設定）")
        self.step_sp2.valueChanged.connect(lambda v: self.step_sp.setValue(v))
        h.addWidget(self.step_sp2)
        h.addStretch(1)
        g.addLayout(h, row, 0, 1, 5)
        for i, (ik, key, text, tip) in enumerate(self.AID_MODES):
            b = mk(ik, text, tip)
            b.clicked.connect(lambda chk, k=key: self._mode_clicked(k, chk))
            self.aid_btns[key] = b
            g.addWidget(b, row + 1, i)
        clr = QPushButton("解除")
        clr.setObjectName("light")
        clr.setToolTip("水平・垂直／角度刻み／平行・直角をすべて解除")
        clr.clicked.connect(self._mode_clear)
        g.addWidget(clr, row + 1, 4)
        self.aid_lbl = QLabel("")
        self.aid_lbl.setObjectName("tip")
        self.aid_lbl.setWordWrap(True)
        g.addWidget(self.aid_lbl, row + 2, 0, 1, 5)
        self._aid_from_settings()

    def _aid_from_settings(self):
        from .snap import DEFAULT_FLAGS
        s = self.s
        fl = dict(DEFAULT_FLAGS)
        fl.update(s.snap_flags or {})
        for k, b in self.aid_btns.items():
            b.blockSignals(True)
            if k == "_on":
                b.setChecked(bool(s.snap_on))
            elif k in fl:
                b.setChecked(bool(fl[k]))
            elif k == "ortho":
                b.setChecked(bool(s.ortho))
            elif k == "polar":
                b.setChecked(bool(s.polar))
            elif k in ("ref_par", "ref_perp"):
                b.setChecked(s.ref_mode == k[4:])
            b.blockSignals(False)
        self.grid_sp.blockSignals(True)
        self.grid_sp.setValue(float(s.grid_step or 1.0))
        self.grid_sp.blockSignals(False)
        for k in fl:
            self.aid_btns[k].setEnabled(bool(s.snap_on))
        msg = []
        if s.ortho:
            msg.append("水平・垂直（図面X軸 北から %g° 基準）" % ucs_azimuth(s))
        if s.polar:
            msg.append("角度刻み %g°" % float(s.angle_step))
        if s.ref_mode in ("par", "perp"):
            msg.append(("基準線に平行" if s.ref_mode == "par" else "基準線に直角") +
                       ("（基準線未指定：線をクリック）" if s.ref_angle is None else ""))
        self.aid_lbl.setText("拘束: " + ("、".join(msg) if msg else "なし（Shiftで一時的に角度刻み）"))

    def _aid_changed(self, *a):
        s = self.s
        s.snap_on = self.aid_btns["_on"].isChecked()
        s.snap_flags = dict((k, self.aid_btns[k].isChecked()) for _, k, _, _ in self.AID_SNAPS)
        s.grid_step = self.grid_sp.value()
        self.plugin.save_settings()
        self._aid_from_settings()
        self.plugin.refresh_aid_widgets(self)

    def _ucs_check(self):
        """図面X軸が未設定なら注意し、決め方を選んでもらう → 続けてよければ True"""
        if self.space != "plan" or self.s.ucs_set:
            return True
        box = QMessageBox(QMessageBox.Information, "図面X軸の向き",
                          "水平・垂直や角度刻みは、図面X軸の向きが基準です。\n"
                          "まずは、図面X軸（縦軸）の向きを決めてください（今は仮に地図の北を使っています）。", parent=self)
        b_view = box.addButton("地図表示に合わせる（上向き＝X軸）", QMessageBox.AcceptRole)
        b_tab = box.addButton("「基本設定」で決める", QMessageBox.ActionRole)
        box.addButton("このまま使う", QMessageBox.RejectRole)
        box.setDefaultButton(b_view)
        box.exec_()
        c = box.clickedButton()
        if c is b_view:
            self._ucs_view()
            return True
        if c is b_tab:
            self.show_units()
            return False
        return True

    def _mode_clicked(self, key, chk):
        s = self.s
        if chk and key in ("ortho", "polar") and not self._ucs_check():
            self._aid_from_settings()
            return
        if key == "ortho":
            s.ortho = chk
            if chk:
                s.polar = False
                s.ref_mode = None
        elif key == "polar":
            s.polar = chk
            if chk:
                s.ortho = False
                s.ref_mode = None
        else:
            key = key[4:]
            if chk:
                s.ortho = s.polar = False
                s.ref_mode = key
                s.ref_angle = None
                tool = self.tool if (self.tool is not None and self.ctx and self.ctx.active_tool is self.tool) else None
                if tool is None:
                    s.ref_mode = None
                    self.status("先に作図ツールを選んでから押してください")
                else:
                    tool.pick_reference(key)
            else:
                s.ref_mode = None
                s.ref_angle = None
        self.plugin.save_settings()
        self._aid_from_settings()
        self.plugin.refresh_aid_widgets(self)

    def _mode_clear(self):
        s = self.s
        s.ortho = s.polar = False
        s.ref_mode = None
        s.ref_angle = None
        self._aid_from_settings()
        self.plugin.refresh_aid_widgets(self)

    UNIT_CHOICES = {
        "angle_ref": [("grid", "方位角：座標北から時計回り（基本）"), ("drawing", "図面の横（図面Y軸）から反時計回り（CADと同じ）")],
        "sec_angle_ref": [("horiz", "水平から反時計回り（勾配の角度・基本）"), ("zenith", "Z軸（天頂）から時計回り（天頂角）")],
        "angle_fmt": [("dms", "度分秒"), ("dec", "10進（度）")],
        "dist_mode": [("plane", "地球上（座標平面上の距離）"), ("paper", "図面上（作図縮尺で換算）")],
        "dist_unit": [("mm", "mm"), ("m", "m"), ("km", "km")],
        "coord_fmt": [("map", "地図座標（m）"), ("ucs", "図面座標（図面X軸・原点基準）"),
                      ("dec", "緯度経度（10進）"), ("dms", "緯度経度（度分秒）")],
    }

    def _build_units(self, w):
        if self.space != "plan":
            return self._build_units_section(w)
        g = QGridLayout(w)
        g.setContentsMargins(4, 2, 4, 2)
        g.addWidget(QLabel("図面X軸の向き"), 0, 0)
        self.ucs_ed = QLineEdit()
        self.ucs_ed.setToolTip("図面X軸（縦軸）の向き。地図の北から時計回りの角度（0° = 北）。度分秒（例 32°15′20″）か10進で入力")
        self.ucs_ed.editingFinished.connect(self._ucs_typed)
        g.addWidget(self.ucs_ed, 0, 1, 1, 2)
        hb = QHBoxLayout()
        for t, fn in (("地図表示に合わせる", self._ucs_view), ("線に合わせる", lambda: self._ucs_tool("line")),
                      ("2点で指定", lambda: self._ucs_tool("2p")), ("リセット", self._ucs_reset)):
            b = QPushButton(t)
            b.setObjectName("light")
            b.clicked.connect(fn)
            hb.addWidget(b)
        g.addLayout(hb, 1, 0, 1, 3)
        self.ucs_lbl = QLabel("")
        self.ucs_lbl.setObjectName("tip")
        self.ucs_lbl.setWordWrap(True)
        g.addWidget(self.ucs_lbl, 2, 0, 1, 3)
        self.unit_cbs = {}
        row = 3
        for key, label in (("angle_ref", "角度の基準"), ("angle_fmt", "角度の表記"), ("dist_mode", "距離"),
                           ("coord_fmt", "座標の表記・入力")):
            cb = QComboBox()
            for v, t in self.UNIT_CHOICES[key]:
                cb.addItem(t, v)
            cb.currentIndexChanged.connect(self._units_changed)
            self.unit_cbs[key] = cb
            g.addWidget(QLabel(label), row, 0)
            if key == "dist_mode":
                g.addWidget(cb, row, 1)
                h = QHBoxLayout()
                cu = QComboBox()
                for v, t in self.UNIT_CHOICES["dist_unit"]:
                    cu.addItem(t, v)
                cu.currentIndexChanged.connect(self._units_changed)
                self.unit_cbs["dist_unit"] = cu
                h.addWidget(cu)
                g.addLayout(h, row, 2)
            else:
                g.addWidget(cb, row, 1, 1, 2)
            row += 1
        self._build_prec(g, row)
        g.setColumnStretch(1, 1)
        self._units_from_settings()

    def _build_prec(self, g, row):
        """文字にする距離・角度の小数点以下の桁（角度は、度分秒なら秒の小数点以下、10進なら度の小数点以下）"""
        g.addWidget(QLabel("小数点以下の桁数"), row, 0)
        h = QHBoxLayout()
        self.prec_sp = QSpinBox()
        self.prec_sp.setRange(0, 6)
        self.prec_sp.setSuffix(" 桁")
        self.prec_sp.setToolTip("距離（と座標）を文字にするときの小数点以下の桁数")
        self.prec_sp.valueChanged.connect(self._units_changed)
        self.aprec_lbl = QLabel("角度")
        self.aprec_sp = QSpinBox()
        self.aprec_sp.setRange(0, 6)
        self.aprec_sp.setSuffix(" 桁")
        self.aprec_sp.valueChanged.connect(self._units_changed)
        h.addWidget(QLabel("距離"))
        h.addWidget(self.prec_sp)
        h.addSpacing(8)
        h.addWidget(self.aprec_lbl)
        h.addWidget(self.aprec_sp)
        h.addStretch(1)
        g.addLayout(h, row, 1, 1, 2)
        self.prec_ex = QLabel("")
        self.prec_ex.setObjectName("tip")
        g.addWidget(self.prec_ex, row + 1, 1, 1, 2)
        self.confirm_chk = QCheckBox("作図ツールを操作するたびに、CAD レイヤを確認する")
        self.confirm_chk.setToolTip("線・円・寸法・文字・模様・塗りつぶし・方眼紙などのツールを選ぶと、"
                                    "記録する CAD レイヤを別ウィンドウで確かめます")
        self.confirm_chk.setChecked(bool(getattr(self.s, "confirm_layer", True)))
        self.confirm_chk.toggled.connect(self._confirm_toggled)
        g.addWidget(self.confirm_chk, row + 2, 0, 1, 3)

    def _confirm_toggled(self, on):
        self.s.confirm_layer = bool(on)
        self.plugin.save_settings()
        self.plugin.refresh_unit_widgets(self)

    def _build_units_section(self, w):
        """断面図の基本設定：軸の向きは固定（横＝追加距離、Z＝標高・上向き）。角度は水平またはZ軸（天頂）から"""
        g = QGridLayout(w)
        g.setContentsMargins(4, 2, 4, 2)
        self.ucs_ed = QLineEdit("90°00′00.0″")     # 互換のため（断面図では使わない）
        self.ucs_ed.hide()
        ax = QLabel("<b>横軸</b>：追加距離（m）右向きに増える<br><b>Z軸</b>：標高（m）上向き＝天頂方向（90°、固定）")
        ax.setWordWrap(True)
        g.addWidget(ax, 0, 0, 1, 3)
        self.ucs_lbl = QLabel("")
        self.ucs_lbl.setObjectName("tip")
        self.ucs_lbl.setWordWrap(True)
        g.addWidget(self.ucs_lbl, 1, 0, 1, 3)
        self.unit_cbs = {}
        row = 2
        for key, label in (("sec_angle_ref", "角度の基準"), ("angle_fmt", "角度の表記"), ("dist_mode", "距離")):
            cb = QComboBox()
            for v, t in self.UNIT_CHOICES[key]:
                cb.addItem(t, v)
            cb.currentIndexChanged.connect(self._units_changed)
            self.unit_cbs[key] = cb
            g.addWidget(QLabel(label), row, 0)
            if key == "dist_mode":
                g.addWidget(cb, row, 1)
                h = QHBoxLayout()
                cu = QComboBox()
                for v, t in self.UNIT_CHOICES["dist_unit"]:
                    cu.addItem(t, v)
                cu.currentIndexChanged.connect(self._units_changed)
                self.unit_cbs["dist_unit"] = cu
                h.addWidget(cu)
                g.addLayout(h, row, 2)
            else:
                g.addWidget(cb, row, 1, 1, 2)
            row += 1
        self._build_prec(g, row)
        g.setColumnStretch(1, 1)
        self._units_from_settings()

    def _units_from_settings(self):
        s = self.s
        for key, cb in self.unit_cbs.items():
            cb.blockSignals(True)
            cb.setCurrentIndex(max(0, cb.findData(getattr(s, key))))
            cb.blockSignals(False)
        from .core import units as U
        dms = s.angle_fmt != "dec"
        for sp, v in ((self.prec_sp, int(s.dist_prec)),
                      (self.aprec_sp, int(s.ang_prec_dms if dms else s.ang_prec_dec))):
            sp.blockSignals(True)
            sp.setValue(v)
            sp.blockSignals(False)
        self._aprec_fmt = s.angle_fmt
        if hasattr(self, "confirm_chk"):
            self.confirm_chk.blockSignals(True)
            self.confirm_chk.setChecked(bool(getattr(s, "confirm_layer", True)))
            self.confirm_chk.blockSignals(False)
        self.aprec_lbl.setText("角度（秒）" if dms else "角度（度）")
        self.aprec_sp.setToolTip("度分秒のときは秒の小数点以下、10進のときは度の小数点以下の桁数" )
        self.prec_ex.setText("寸法・計測記入などの文字の例： %s ／ %s" % (
            U.fmt_len(123.45678, s.dist_unit if s.dist_mode != "paper" else "mm", s.dist_prec),
            U.fmt_angle(32.25569444, s.angle_fmt, s.ang_prec_dms, s.ang_prec_dec)))
        o = s.ucs_origin
        sec = self.space != "plan"
        if sec:
            self.ucs_lbl.setText("鉛直表示倍率がかかっていても、距離・角度は実際の大きさ（倍率を外した値）で表示・入力します。"
                                 "鉛直表示倍率は断面図ウィンドウ上部で変えられます")
        else:
            self.ucs_ed.setText(U.fmt_angle(ucs_azimuth(s), s.angle_fmt, s.ang_prec_dms, s.ang_prec_dec))
            if not s.ucs_set:
                self.ucs_lbl.setText("<b>図面X軸の向きが未設定です</b>（仮に地図の北を使っています）。"
                                     "水平・垂直・角度刻みはこの向きが基準なので、先に決めてください")
            else:
                self.ucs_lbl.setText("図面X軸（縦軸）は北から時計回りの角度。水平・垂直・Shift刻み・水平/垂直寸法はこの軸が基準"
                                     "（水平＝図面Y軸＝X軸から時計回り90°）。原点: %s" % (
                    "(%.3f, %.3f)" % tuple(o) if o else "地図の原点"))
            self.plugin.update_ucs_marker()

    def _units_changed(self, *a):
        s = self.s
        # 角度の桁の欄は、今表示している表記（度分秒／10進）の値
        if getattr(self, "_aprec_fmt", s.angle_fmt) != "dec":
            s.ang_prec_dms = self.aprec_sp.value()
        else:
            s.ang_prec_dec = self.aprec_sp.value()
        for key, cb in self.unit_cbs.items():
            setattr(s, key, cb.currentData())
        s.dist_prec = self.prec_sp.value()
        self.plugin.save_settings()
        self._units_from_settings()
        self.plugin.refresh_unit_widgets(self)

    def _ucs_view(self):
        """図面X軸＝今の地図表示の上向き（回転していなければ北。地図を回転させていればその上向き）"""
        if self.space != "plan":
            return
        cv = self.canvas_getter()
        self.s.ucs_angle = G.norm_deg(screen_angle(cv) + 90.0)
        self.s.ucs_set = True
        self.plugin.save_settings()
        self._units_from_settings()
        self.plugin.refresh_unit_widgets(self)
        self.status("図面X軸を地図表示の上向きにしました（%s）" % self.ucs_ed.text())

    def _ucs_typed(self):
        from .core import units as U
        try:
            self.s.ucs_angle = G.norm_deg(90.0 - U.parse_angle(self.ucs_ed.text()))   # 北から時計回り → 数学角
            self.s.ucs_set = True
        except ValueError:
            pass
        self.plugin.save_settings()
        self._units_from_settings()
        self.plugin.refresh_unit_widgets(self)

    def _ucs_reset(self):
        self.s.ucs_angle = 90.0                      # 北
        self.s.ucs_origin = None
        self.s.ucs_set = False
        self.plugin.save_settings()
        self._units_from_settings()
        self.plugin.refresh_unit_widgets(self)

    def _ucs_tool(self, mode):
        if self.space != "plan":
            return
        cb = lambda: (setattr(self.s, "ucs_set", True), self.plugin.save_settings(), self._units_from_settings(),
                      self.plugin.refresh_unit_widgets(self))
        cls = C.UcsLineCmd if mode == "line" else C.Ucs2PCmd
        cv = self.canvas_getter()
        ctx = self.ctx_getter()
        cmd = cls(cb)
        self.cmd = cmd
        self.ctx = ctx
        ctx.status_cb = self.status
        ctx.on_aid_changed = lambda: (self._aid_from_settings(), self.plugin.refresh_aid_widgets(self))
        ctx.cmd = cmd
        self._build_params(cmd)
        self.tool = CadTool(cv, cmd, ctx)
        cv.setMapTool(self.tool)
        cv.setFocus()

    def _set_width_text(self, w):
        """標準線幅なら凡例（太さの見本）も合わせて選ぶ。その他の値は入力欄に表示"""
        t = "%g" % float(w)
        self.width_cb.blockSignals(True)
        i = self.width_cb.findText(t)
        if i >= 0:
            self.width_cb.setCurrentIndex(i)
        self.width_cb.setEditText(t)
        self.width_cb.blockSignals(False)

    def _set_mode(self, i):
        self.mode_stack.setCurrentIndex(i)
        # 表示中のページの高さだけ確保する（ボタンの少ないモードで余白ができないように）
        for j in range(self.mode_stack.count()):
            w = self.mode_stack.widget(j)
            w.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred if j == i else QSizePolicy.Ignored)
        self.mode_stack.adjustSize()
        QgsSettings().setValue(S_PREFIX + "mode/" + self.space, int(i))

    def show_units(self):
        """「基本設定」（図面X軸の向き・縮尺・単位）を表に出す"""
        if self.common_tabs is not None:
            self.common_tabs.setCurrentIndex(0)
        elif self.show_units_cb:
            self.show_units_cb()

    def _common_tab_changed(self, i):
        QgsSettings().setValue(S_PREFIX + "common_tab/" + self.space, int(i))
        if self.common_tabs.widget(i).isAncestorOf(self.layer_tbl):
            self.layer_tbl.refresh()
            return
        w = self.common_tabs.widget(i)
        if hasattr(w, "refresh"):
            w.refresh()

    def _fold(self, lay, title, page, key, default_open=True, remember=True):
        hdr = QToolButton()
        hdr.setObjectName("fold")
        hdr.setText(title)
        hdr.setCheckable(True)
        hdr.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        hdr.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        k = S_PREFIX + "fold/" + key
        opened = (str(QgsSettings().value(k, "true" if default_open else "false")).lower() == "true") if remember \
            else default_open
        hdr.setChecked(not opened)
        page.setVisible(opened)
        hdr.setArrowType(Qt.DownArrow if opened else Qt.RightArrow)

        def toggle(chk):
            page.setVisible(not chk)
            hdr.setArrowType(Qt.RightArrow if chk else Qt.DownArrow)
            if remember:
                QgsSettings().setValue(k, "false" if chk else "true")
            if not chk and hasattr(page, "refresh"):
                page.refresh()
        hdr.toggled.connect(toggle)
        lay.addWidget(hdr)
        lay.addWidget(page)

    # ------------------------------------------------ 設定
    def rebind(self):
        if self.tool is not None and self.cmd is not None:
            self.activate(type(self.cmd), confirm=False)     # 付け直しでは確認しない（線などを描こうとしたときだけ）

    def refresh_from_settings(self):
        for w in (self.layer_cb, self.color_btn, self.width_cb, self.lt_cb, self.scale_sp, self.txt_sp,
                  self.step_sp, self.survey_chk):
            w.blockSignals(True)
        self.layer_cb.setEditText(self.s.layer)
        self.color_btn.setColor(QColor(self.s.color))
        self._set_width_text(self.s.width)
        self.lt_cb.setCurrentIndex(max(0, self.lt_cb.findData(self.s.linetype)))
        self.scale_sp.setValue(self.s.scale if self.space == "plan" else self.s.sec_scale)
        self.txt_sp.setValue(self.s.text_mm)
        self.step_sp.setValue(self.s.angle_step)
        self._step_sync(self.s.angle_step)
        self.survey_chk.setChecked(not self.s.survey_xy)
        if hasattr(self, "unit_cbs"):
            self._units_from_settings()
        for w in (self.layer_cb, self.color_btn, self.width_cb, self.lt_cb, self.scale_sp, self.txt_sp,
                  self.step_sp, self.survey_chk):
            w.blockSignals(False)

    def showEvent(self, e):
        self.refresh_from_settings()
        if self.external_common:
            try:
                self.layer_tbl.refresh()
            except Exception:
                pass
        super(DrawWidget, self).showEvent(e)

    def _layer_switched(self, name):
        """書き込むCADレイヤを替えたら、そのレイヤのスタイル（覚えているもの／地物のもの）を呼び出す"""
        s = self.s
        s.layer = name or "0"
        st = self.plugin.layer_style(s.layer, self.ctx.store if self.ctx else None)
        if st:
            s.color, s.linetype, s.width = st["color"], st["linetype"], float(st["width"])
            for w in (self.color_btn, self.width_cb, self.lt_cb):
                w.blockSignals(True)
            self.color_btn.setColor(QColor(s.color))
            self._set_width_text(s.width)
            self.lt_cb.setCurrentIndex(max(0, self.lt_cb.findData(s.linetype)))
            for w in (self.color_btn, self.width_cb, self.lt_cb):
                w.blockSignals(False)
        self.plugin.save_settings()
        if hasattr(self, "layer_tbl"):
            self.layer_tbl.mark_current()

    def _style_changed(self, *a):
        s = self.s
        s.layer = self.layer_cb.currentText() or "0"
        s.color = self.color_btn.color().name()
        try:
            s.width = float(self.width_cb.currentText())
        except ValueError:
            pass
        s.linetype = self.lt_cb.currentData() or "continuous"
        if self.space == "plan":
            s.scale = self.scale_sp.value()
        else:
            s.sec_scale = self.scale_sp.value()
        s.text_mm = self.txt_sp.value()
        s.angle_step = self.step_sp.value()
        s.survey_xy = not self.survey_chk.isChecked()      # チェック＝数学座標
        self.plugin.set_layer_style(s.layer, s.color, s.linetype, s.width)   # このレイヤのスタイルとして覚える
        self.plugin.save_settings()
        if hasattr(self, "layer_tbl") and self.sender() in (self.color_btn, self.width_cb, self.lt_cb):
            self.layer_tbl.refresh()

    def _step_sync(self, v):
        """基本設定タブの Shift刻み° → 作図補助タブの Shift刻み°"""
        sp = getattr(self, "step_sp2", None)
        if sp is not None and abs(sp.value() - v) > 1e-9:
            sp.blockSignals(True)
            sp.setValue(v)
            sp.blockSignals(False)

    def _lock_changed(self, *a):
        from .core import units as U

        def num(t):
            try:
                return U.parse_angle(t.strip())
            except ValueError:
                return None
        self.s.lock_dist = num(self.dist_ed.text()) if self.dist_ed.text().strip() else None
        self.s.lock_angle = num(self.ang_ed.text()) if self.ang_ed.text().strip() else None

    def show_lock(self):
        self.ang_ed.blockSignals(True)
        from .core import units as U
        self.ang_ed.setText("" if self.s.lock_angle is None else U.fmt_angle(self.s.lock_angle, self.s.angle_fmt,
                                                                                          self.s.ang_prec_dms, self.s.ang_prec_dec))
        self.ang_ed.blockSignals(False)

    def _snap(self, on):
        cv = self.canvas_getter()
        if cv is not None:
            configure_snapping(cv.snappingUtils(), on)
            if self.space == "plan":
                QgsProject.instance().setSnappingConfig(cv.snappingUtils().config())

    def _input(self):
        t = self.input_ed.text()
        self.input_ed.clear()
        if self.ctx and self.ctx.active_tool:
            self.ctx.active_tool.handle_input(t)
            cv = self.canvas_getter()
            if cv:
                cv.setFocus()
        else:
            self.status("先に作図ツールを選んでください")

    def status(self, msg):
        self.status_lbl.setText(msg)
        if self.space == "plan" and self.plugin.iface:
            self.plugin.iface.mainWindow().statusBar().showMessage(msg, 8000)

    # ------------------------------------------------ ツール
    def activate(self, cls, confirm=True):
        """ツールを選ぶ。confirm=False は、画面の切り替えなどでツールを付け直すとき（CAD レイヤの確認を出さない）"""
        cv = self.canvas_getter()
        ctx = self.ctx_getter()
        if cv is None or ctx is None:
            QMessageBox.information(self, "FG CAD Studio", "作図先（地図または断面）が準備できていません")
            for b in self.buttons.values():
                b.setChecked(False)
            return
        if self.space == "plan":
            # 作図は作業座標系で行う（プロジェクトの座標系が違えば戻すか聞く。戻さなければ作図しない）
            if not self.plugin.crs_ok_for_drawing(self):
                for b in self.buttons.values():
                    b.setChecked(False)
                return
            if self.plugin.check_crs(ask=False) is False:
                self.plugin.iface.messageBar().pushWarning(
                    "FG CAD Studio", "作図データの座標系が作業座標系と違うため、作図した線は地図に表示されません")
            ctx = self.ctx_getter()
        if self.space == "plan" and cv.mapSettings().destinationCrs().isGeographic():
            self.plugin.iface.messageBar().pushWarning(
                "FG CAD Studio", "プロジェクトCRSが緯度経度です。距離・角度を正しく扱うため、平面直角座標系などの投影座標系にしてください")
        # これから描くものを記録する CAD レイヤを、ツールを選ぶたびに確かめる（基本設定で切り替え）
        from .layer_confirm import needs_confirm, LayerConfirmDialog
        if confirm and getattr(self.s, "confirm_layer", True) and needs_confirm(cls):
            dlg = LayerConfirmDialog(self.window(), self.plugin, ctx.store, self.s, cls())
            if not dlg.exec_():
                for b in self.buttons.values():
                    b.setChecked(False)
                self.status("ツールを選び直してください（CAD レイヤの確認で「やめる」を選びました）")
                return
            dlg.apply(self)
            if hasattr(self, "confirm_chk"):
                self.confirm_chk.blockSignals(True)
                self.confirm_chk.setChecked(bool(self.s.confirm_layer))
                self.confirm_chk.blockSignals(False)
        for k, b in self.buttons.items():
            b.setChecked(k == cls.key)
        cmd = cls()
        self.cmd = cmd
        self.ctx = ctx
        ctx.status_cb = self.status
        ctx.on_lock_changed = self.show_lock
        ctx.on_aid_changed = lambda: (self._aid_from_settings(), self.plugin.refresh_aid_widgets(self))
        ctx.cmd = cmd
        self._build_params(cmd)
        try:
            self._watch_selection(ctx)
        except Exception:
            pass
        old = self.tool
        if getattr(cls, "edit_mode", None):
            # 選択・削除・頂点・文字・スタイル：レイヤを問わずクリックしたものを扱うツール
            from .edit_tools import EditTool
            self.tool = EditTool(cv, ctx, cls.edit_mode, self)
            self.tool.cmd = cmd
            ctx.active_tool = None
            self.status("")                      # 使い方は ⓘ ボタンで見る（パネルに説明文を出さない）
        else:
            self.tool = CadTool(cv, cmd, ctx)
        # ツールが終わったら、そのツールのボタンだけ戻す（次のツールに切り替えたときに、新しいボタンまで戻さない）
        self.tool.deactivated.connect(lambda t=self.tool, k=cls.key: self._tool_off(t, k))
        cv.setMapTool(self.tool)
        if old is not None and old is not self.tool:
            try:
                old.deactivated.disconnect()
            except Exception:
                pass
        for k, b in self.buttons.items():
            b.setChecked(k == cls.key)
        cv.setFocus()

    def _tool_off(self, tool, key):
        cur = getattr(getattr(self.tool, "cmd", None), "key", None)
        if self.tool is tool or self.tool is None or cur != key:
            b = self.buttons.get(key)
            if b is not None:
                b.setChecked(False)

    def _build_params(self, cmd):
        while self.param_form.rowCount() > 1:
            self.param_form.removeRow(1)
        steps = " → ".join(s[1] for s in cmd.steps)
        tip = cmd.tip or ("手順: " + steps)
        self.tool_name.setText("<b>%s</b>" % cmd.label)
        self.tool_name.setToolTip(tip)
        body = tip.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br>")
        if cmd.tip and steps:
            body += "<br><br><b>入力の順番</b><br>" + steps.replace("<", "&lt;").replace(">", "&gt;")
        body += ("<br><br><span style='color:#4a7c65'>Esc：描きかけを取り消す　Backspace：1つ前の点に戻る<br>"
                 "座標入力欄：100,200 ／ @10,5 ／ @25&lt;30 など（Enter で確定）</span>")
        self.tip_text = ("%s の使い方" % cmd.label, body)
        self.tip_btn.set_text(lambda: self.tip_text)
        vals = self.s.params.setdefault(cmd.key, {})
        for key, label, default, typ, opts in cmd.params:
            v = vals.get(key, default)
            if typ == "float" and key == "lw":
                from .widthspin import WidthSpin          # 線幅：▲▼で標準線幅に沿って動く
                w = WidthSpin()
                w.setValue(float(v))
                w.valueChanged.connect(lambda x, k=key: self._set_param(k, x))
            elif typ == "float":
                w = _dbl(float(v), -1e9, 1e9, 4)
                w.valueChanged.connect(lambda x, k=key: self._set_param(k, x))
            elif typ == "int":
                w = QSpinBox()
                w.setRange(-100000, 100000)
                w.setValue(int(v))
                w.valueChanged.connect(lambda x, k=key: self._set_param(k, x))
            elif typ == "bool":
                w = QCheckBox()
                w.setChecked(bool(v))
                w.toggled.connect(lambda x, k=key: self._set_param(k, x))
            elif typ == "color":
                w = QgsColorButton()
                w.setColor(QColor(v or "#000000"))
                w.colorChanged.connect(lambda c, k=key: self._set_param(k, c.name()))
            elif typ == "action":
                w = QPushButton(label)
                w.setObjectName("light")
                w.clicked.connect(lambda _=False, c=cmd, m=opts: (getattr(c, m)(self), self._build_params(c)))
                self.param_form.addRow(w)
                continue
            elif typ == "choice":
                if callable(opts):
                    opts = opts()
                w = QComboBox()
                w.addItems(opts)
                if v not in opts and self.cmd is not None and self.cmd.key == "hatch":
                    from .core import hatch as H   # 旧版の模様名 → 新しい表示名
                    k = H.resolve(v)
                    if k:
                        v = H.label(k)
                        self._set_param(key, v)
                if v in opts:
                    w.setCurrentText(v)
                elif opts:
                    self._set_param(key, opts[0])
                w.currentTextChanged.connect(lambda x, k=key: self._set_param(k, x))
            else:
                w = QLineEdit(str(v))
                w.textChanged.connect(lambda x, k=key: self._set_param(k, x))
            self.param_form.addRow(label, w)
        self._param_widgets = True

    def _set_param(self, key, v):
        if self.cmd is None:
            return
        p = self.s.params.setdefault(self.cmd.key, {})
        p[key] = v
        if key == "layer":
            p.pop("layer_auto", None)        # 手で書いた CAD レイヤ名はそのまま使う（模様の名前に合わせない）
        self.plugin.save_settings()

    def undo(self):
        ctx = self.ctx or self.ctx_getter()
        if ctx and ctx.store.undo():
            self.status("ひとつ戻しました（「ひとつ進む」でやり直せます）")
        else:
            self.status("戻せる操作がありません")
        self.update_sel_count()

    def redo(self):
        ctx = self.ctx or self.ctx_getter()
        if ctx and ctx.store.redo():
            self.status("ひとつ進めました")
        else:
            self.status("進める操作がありません（戻したあと、新しく作図すると進めなくなります）")
        self.update_sel_count()

    def delete_selected(self):
        ctx = self.ctx or self.ctx_getter()
        if not ctx:
            return
        ops = []
        n = 0
        for lyr in ctx.edit_layers():
            ids = lyr.selectedFeatureIds()
            if ids:
                olds = ctx.store.delete(lyr, ids)
                ops.append(("deleted", lyr, olds))
                n += len(ids)
        ctx.store.push_undo(ops)
        self.update_sel_count()
        self.status("%d 件削除しました（元に戻す で取り消せます）" % n if n else
                    "選択がありません（編集モードの「選択」でクリック・ドラッグして選びます）")

    def clear_selection(self):
        ctx = self.ctx or self.ctx_getter()
        if not ctx:
            return
        for lyr in ctx.edit_layers():
            lyr.removeSelection()
        self.update_sel_count()
        self.status("選択を解除しました")

    def _watch_selection(self, ctx):
        """作図データの選択が変わったら（QGIS 標準の選択ツールでも）件数を表示し直す"""
        seen = getattr(self, "_sel_watched", set())
        for lyr in ctx.edit_layers():
            try:
                lid = lyr.id()
            except RuntimeError:
                continue
            if lid not in seen:
                lyr.selectionChanged.connect(lambda *a: self.update_sel_count())
                seen.add(lid)
        self._sel_watched = seen
        self.update_sel_count()

    def update_sel_count(self):
        ctx = self.ctx or self.ctx_getter()
        n = 0
        if ctx:
            try:
                n = sum(l.selectedFeatureCount() for l in ctx.edit_layers())
            except RuntimeError:
                n = 0
        if hasattr(self, "b_del"):
            self.b_del.setText("選択削除（%d）" % n if n else "選択削除")

    def pan(self):
        cv = self.canvas_getter()
        if cv is None:
            return
        if self.space == "plan":
            self.plugin.iface.actionPan().trigger()
        else:
            from qgis.gui import QgsMapToolPan
            self._pan = QgsMapToolPan(cv)
            cv.setMapTool(self._pan)


from .layer_table import CadLayerTable  # noqa: E402  データ単位→CADレイヤの2階層の一覧


class FgCadPanel(QDockWidget):
    def __init__(self, plugin):
        super(FgCadPanel, self).__init__("FG CAD Studio")
        self.plugin = plugin
        self.setObjectName("FgCadStudioPanel")
        w = QWidget()
        w.setObjectName("fgcad_root")
        w.setStyleSheet(THEME)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(2, 2, 2, 2)
        # 作業座標系・作図データの保存先（「基本設定」タブの一番上）
        h = QHBoxLayout()
        h.setSpacing(4)
        self.path_lbl = QLabel("")
        self.path_lbl.setWordWrap(True)
        self.crs_lbl = QLabel("")
        self.crs_lbl.setObjectName("crs")
        b = QPushButton("保存先…")
        b.setObjectName("small")
        b.clicked.connect(self.choose_gpkg)
        bt = QPushButton("レイヤ名…")
        bt.setObjectName("small")
        bt.setToolTip("作図データのレイヤ名の頭（XX → XX_線・XX_点・XX_文字・XX_3D線・XX_3D点・XX_断面線）")
        bt.clicked.connect(self.choose_title)
        bc = QPushButton("座標系…")
        bc.setObjectName("small")
        bc.setToolTip("作業する座標系（作図・断面・CAD読込に使う座標系）を確認・変更")
        bc.clicked.connect(self.choose_crs)
        h.addWidget(self.path_lbl, 1)
        h.addWidget(self.crs_lbl)
        h.addWidget(bc)
        h.addWidget(bt)
        h.addWidget(b)
        tabs = QTabWidget()
        tabs.setObjectName("main")
        tabs.setUsesScrollButtons(True)
        lay.addWidget(tabs)
        self.tabs = tabs
        self.draw = DrawWidget(plugin, self, lambda: plugin.iface.mapCanvas(), plugin.map_ctx, "plan",
                               external_common=True)
        self.draw.show_units_cb = lambda: self.tabs.setCurrentIndex(0)
        # 基本設定：作業座標系・保存先 ＋ 図面の向き・縮尺・単位（全体に関わる設定）
        base = QWidget()
        bl = QVBoxLayout(base)
        bl.setContentsMargins(2, 2, 2, 2)
        gh = QGroupBox("作業座標系・作図データ")
        ghl = QVBoxLayout(gh)
        ghl.setContentsMargins(4, 2, 4, 2)
        ghl.addLayout(h)
        bl.addWidget(gh)
        gu = QGroupBox("図面の向き・縮尺・単位")
        gul = QVBoxLayout(gu)
        gul.setContentsMargins(2, 2, 2, 2)
        gul.addWidget(self.draw.units_page)
        self.draw.units_page.show()     # 置き先に入れてから表示する
        bl.addWidget(gu)
        gm = QGroupBox("操作マニュアル")
        gml = QHBoxLayout(gm)
        gml.setContentsMargins(4, 2, 4, 4)
        bm = QPushButton("操作マニュアルを開く（ブラウザ）")
        bm.setToolTip("プラグインに同梱の操作マニュアル（HTML）を、いつも使っているブラウザで開きます")
        bm.clicked.connect(self.open_manual)
        gml.addWidget(bm)
        self.manual_ver = QLabel("")
        self.manual_ver.setObjectName("tip")
        gml.addWidget(self.manual_ver)
        gml.addStretch(1)
        try:
            from .manual import manual_version
            self.manual_ver.setText(manual_version())
        except Exception:
            pass
        bl.addWidget(gm)
        bl.addStretch(1)
        tabs.addTab(self._scroll(base), "基本設定")
        tabs.addTab(self._scroll(self._io_tab()), "入出力")
        tabs.addTab(self.draw.layer_page, "CADレイヤ")     # 現在選択中のCADレイヤ＋CADレイヤ一覧（断面図ウィンドウと同じ）
        tabs.addTab(self.draw, "平面図")
        tabs.addTab(self._scroll(self._section_tab()), "断面図")
        tabs.addTab(self._sheet_tab(), "方眼紙")
        tabs.addTab(self._scroll(self.draw.aid_page), "作図補助")
        try:
            ti = int(QgsSettings().value(S_PREFIX + "main_tab3", 3))       # v0.1.41：CADレイヤタブが増えたのでキーを変える
        except (TypeError, ValueError):
            ti = 3
        if not plugin.settings.ucs_set:
            ti = 0                    # 図面X軸が未設定なら「基本設定」から
        tabs.setCurrentIndex(max(0, min(ti, tabs.count() - 1)))
        tabs.currentChanged.connect(lambda i: QgsSettings().setValue(S_PREFIX + "main_tab3", int(i)))
        self.setWidget(w)
        self.update_path()

    @staticmethod
    def _scroll(widget):
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.NoFrame)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sa.setWidget(widget)
        widget.show()      # 置き先（スクロール領域）に入れてから表示する（親の無いまま show しない）
        # 横は縮めず（パネルの幅の下限を中身に合わせる）、縦だけスクロールする。
        # ほかのパネル（プロセッシングなど）を開いて縦が狭くなっても、文字がつぶれない
        try:
            w = widget.minimumSizeHint().width()
            sa.setMinimumWidth(min(560, w + sa.verticalScrollBar().sizeHint().width() + 4))
        except Exception:
            pass
        return sa

    def update_path(self):
        from .crs_setup import crs_text, ZONE_EPSG
        self.path_lbl.setText("作図データ: %s（レイヤ名 %s_…）" % (os.path.basename(self.plugin.gpkg_path()),
                                                            self.plugin.plan_title()))
        self.path_lbl.setToolTip(self.plugin.gpkg_path())
        wc = self.plugin.work_crs()
        if wc is None:
            self.crs_lbl.setText("座標系 未設定")
        else:
            z = ZONE_EPSG.get(wc.authid())
            self.crs_lbl.setText("第%s系" % z[0] if z else wc.authid())
        self.crs_lbl.setToolTip("作業座標系: " + crs_text(wc))

    def open_manual(self):
        from .manual import open_manual
        if not open_manual():
            QMessageBox.warning(self, "操作マニュアル", "操作マニュアル（help/manual.html）が見つからないか、ブラウザで開けませんでした")

    def choose_crs(self):
        wc = self.plugin.work_crs()
        if self.plugin.choose_work_crs(self) and self.plugin.work_crs() != wc:
            self.draw.layer_tbl.refresh()
        self.update_path()

    def choose_title(self):
        from qgis.PyQt.QtWidgets import QInputDialog
        t, ok = QInputDialog.getText(self, "作図データのレイヤ名",
                                     "レイヤ名の頭（XX → XX_線・XX_点・XX_文字・XX_3D線・XX_3D点・XX_断面線）",
                                     text=self.plugin.plan_title())
        if ok:
            self.plugin.set_plan_title(t)

    def choose_gpkg(self):
        p, _ = QFileDialog.getSaveFileName(self, "作図データの保存先（GeoPackage）", self.plugin.gpkg_path(),
                                           "GeoPackage (*.gpkg)")
        if p:
            if not p.lower().endswith(".gpkg"):
                p += ".gpkg"
            self.plugin.set_gpkg_path(p)
            self.update_path()

    # ------------------------------------------------ 方眼紙タブ
    def _sheet_tab(self):
        from .sheet_panel import SheetPanel
        self.sheet_panel = SheetPanel(self.plugin, lambda: self.plugin.iface.mapCanvas(), self.plugin.plan_store,
                                      space="plan", draw=self.draw, parent=self)
        return self.sheet_panel.scroll

    # ------------------------------------------------ 断面タブ
    def _section_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        gb = QGroupBox("標高データ（DEM）")
        f = QFormLayout(gb)
        self.dem_cb = QComboBox()
        self.dem_cb.setToolTip("断面の地表線・勾配線・点の標高取得に使います")
        f.addRow("標高の取得元", self.dem_cb)
        rb = QPushButton("一覧を更新")
        rb.setObjectName("light")
        rb.clicked.connect(self.fill_dem)
        f.addRow(rb)
        self.dem_cb.currentIndexChanged.connect(self.dem_changed)
        lay.addWidget(gb)
        gb2 = QGroupBox("任意の断面を描く")
        g = QFormLayout(gb2)
        s = self.plugin.settings.params
        self.ve_sp = _dbl(s.get("new_section", {}).get("ve", 1.0), 0.1, 100, 2)
        g.addRow("鉛直表示倍率", self.ve_sp)
        self.step_sp = _dbl(1.0, 0.1, 100, 2)
        g.addRow("標高の取得間隔(m)", self.step_sp)
        b1 = QPushButton("地図に断面線を引く（右クリックで確定）")
        b1.setObjectName("run")
        b1.clicked.connect(lambda: self.plugin.start_section_tool("draw", self.ve_sp.value(), self.step_sp.value()))
        b2 = QPushButton("既存の線を選んで断面にする")
        b2.setObjectName("run")
        b2.clicked.connect(lambda: self.plugin.start_section_tool("pick", self.ve_sp.value(), self.step_sp.value()))
        g.addRow(b1)
        g.addRow(b2)
        lay.addWidget(gb2)
        gb3 = QGroupBox("断面とその横断面も描く")
        g3 = QFormLayout(gb3)
        self.cb_step = _dbl(20.0, 0.1, 1e5, 2)
        self.cb_left = _dbl(15.0, 0.1, 1e5, 2)
        self.cb_right = _dbl(15.0, 0.1, 1e5, 2)
        self.cb_st = _dbl(20.0, 0, 1e5, 2)
        self.cb_long = QCheckBox("縦断面も作る")
        self.cb_long.setChecked(True)
        self.cb_vel = _dbl(5.0, 0.1, 100, 2)
        g3.addRow("測点間隔(m)", self.cb_step)
        g3.addRow("左幅 / 右幅(m)", self._pair(self.cb_left, self.cb_right))
        g3.addRow("No.の単位(m)", self.cb_st)
        self.cb_prefix = QLineEdit(str(s.get("cross_batch", {}).get("prefix", "") or ""))
        self.cb_prefix.setPlaceholderText("中心線n_No.（空なら自動）")
        self.cb_prefix.setToolTip("横断面の名前の頭。例「A測線_No.」→ A測線_No.0、A測線_No.1 …（縦断面は A測線_縦断）")
        g3.addRow("名前の頭", self.cb_prefix)
        g3.addRow(self.cb_long, self.cb_vel)
        b3 = QPushButton("中心線を選んで横断を一括作成")
        b3.setObjectName("run")
        b3.clicked.connect(self.start_cross)
        g3.addRow(b3)
        lay.addWidget(gb3)
        gb4 = QGroupBox("CAD断面図を取り込む")
        g4 = QVBoxLayout(gb4)
        b5 = QPushButton("地図で2点を選んで、断面図CADを取り込む")
        b5.setObjectName("run")
        b5.clicked.connect(lambda: self.plugin.open_section_georef())
        from .ui_info import with_info
        g4.addWidget(with_info(b5, "平面図の断面線（取り込んだ図面の線・作図した線）の始点・終点をクリックし、断面図のCADファイルを"
                               "その2点に合わせて取り込みます。<br>2点が同じ線の上なら、その線に沿った断面になります。<br>"
                               "長さの差は、図面の大きさを変えずに始点・終点で半分ずつ分け合います。",
                               "CAD断面図を取り込む"))
        lay.addWidget(gb4)
        # ---- 作った断面（一覧・元に戻す・削除）
        gb5 = QGroupBox("作成した断面図")
        g5 = QVBoxLayout(gb5)
        self.sec_list = QListWidget()
        self.sec_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.sec_list.setMinimumHeight(120)
        self.sec_list.itemSelectionChanged.connect(self._sec_list_selected)
        self.sec_list.itemDoubleClicked.connect(lambda it: self.plugin.open_section_window(it.data(Qt.UserRole)))
        g5.addWidget(self.sec_list)
        h5 = QHBoxLayout()
        h5.setSpacing(3)
        for t, fn, tip_ in (("元に戻す", self.sec_undo, "直前に作った断面（横断の一括作成ならそのグループ全部）を消す"),
                            ("選択を削除", self.sec_delete, "一覧・地図で選んだ断面を削除（Shift・Ctrl で複数選べます）"),
                            ("地図で選ぶ", self.sec_pick, "地図の断面線をクリックして選ぶ（Shift で追加）"),
                            ("グループを選ぶ", self.sec_select_group, "選んだ断面と同じ中心線の横断面・縦断面をまとめて選ぶ")):
            b = QPushButton(t)
            b.setObjectName("small")
            b.setToolTip(tip_)
            b.clicked.connect(fn)
            h5.addWidget(b)
        g5.addLayout(h5)
        lay.addWidget(gb5)
        b4 = QPushButton("断面図ウィンドウを開く")
        b4.setObjectName("run")
        b4.clicked.connect(lambda: self.plugin.open_section_window())
        from .ui_info import with_info
        lay.addWidget(with_info(b4, "断面図ウィンドウでは、左のタブで地図と同じ作図ができます。<br>"
                                "描いた線・点・塗りつぶしは「3Dデータ出力」で地図の3D線・3D点・3D面になり、"
                                "「QGIS標高断面図を確認」で QGIS の標高断面図に表示できます。", "断面図ウィンドウ"))
        lay.addStretch(1)
        self.fill_dem()
        self.refresh_section_list()
        QgsProject.instance().layersAdded.connect(lambda *a: self.fill_dem())
        QgsProject.instance().layersRemoved.connect(lambda *a: self.fill_dem())
        return w

    def _pair(self, a, b):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(a)
        h.addWidget(b)
        return w

    def fill_dem(self):
        cur = self.dem_cb.currentData()
        self.dem_cb.blockSignals(True)
        self.dem_cb.clear()
        self.dem_cb.addItem("（なし）", None)
        self.dem_cb.addItem("国土地理院 標高タイル（DEM1A→5A→5B→10B）", "gsi")
        for lyr in QgsProject.instance().mapLayers().values():
            if isinstance(lyr, QgsRasterLayer):
                self.dem_cb.addItem("ラスタ: " + lyr.name(), lyr.id())
        i = self.dem_cb.findData(cur) if cur else -1
        if i < 0:
            saved = QgsSettings().value(S_PREFIX + "dem", "")
            i = self.dem_cb.findData(saved) if saved else -1
        self.dem_cb.setCurrentIndex(max(0, i))
        self.dem_cb.blockSignals(False)
        first = not getattr(self, "_dem_init", False)
        self._dem_init = True
        if (first and self.dem_cb.currentData()) or (not first and self.dem_cb.currentData() != cur):
            self.dem_changed()

    def dem_changed(self, *a):
        d = self.dem_cb.currentData()
        QgsSettings().setValue(S_PREFIX + "dem", d or "")
        self.plugin.set_dem(d)

    def start_cross(self):
        self.plugin.settings.params["cross_batch"] = {
            "step": self.cb_step.value(), "left": self.cb_left.value(), "right": self.cb_right.value(),
            "station": self.cb_st.value(), "long": self.cb_long.isChecked(), "ve_long": self.cb_vel.value(),
            "prefix": self.cb_prefix.text().strip()}
        self.plugin.start_section_tool("cross", 1.0, self.step_sp.value())

    # ------------------------------------------------ 作った断面の管理
    def refresh_section_list(self):
        if not hasattr(self, "sec_list"):
            return
        try:
            secs = self.plugin.sections.load()
        except Exception:
            return
        sel = set(self._sec_selected_ids())
        self.sec_list.blockSignals(True)
        self.sec_list.clear()
        order = sorted(secs.values(), key=lambda sd: (sd.parent or sd.name, sd.kind != "縦断", sd.station, sd.name))
        for sd in order:
            it = QListWidgetItem("%s（%s, L=%.1f m）" % (sd.name, sd.kind, sd.length))
            it.setData(Qt.UserRole, sd.id)
            self.sec_list.addItem(it)
            it.setSelected(sd.id in sel)
        self.sec_list.blockSignals(False)
        self._watch_sec_layer()

    def _watch_sec_layer(self):
        lyr = self.plugin.sections.layer
        if lyr is None or getattr(self, "_sec_watched", None) == lyr.id():
            return
        try:
            lyr.selectionChanged.connect(self._sec_layer_selected)
            self._sec_watched = lyr.id()
        except RuntimeError:
            pass

    def _sec_selected_ids(self):
        return [it.data(Qt.UserRole) for it in self.sec_list.selectedItems()] if hasattr(self, "sec_list") else []

    def _sec_list_selected(self):
        """一覧で選んだ断面を、地図の断面線でも選択表示する"""
        lyr = self.plugin.sections.plan_layer()
        secs = self.plugin.sections.sections
        fids = [secs[i].fid for i in self._sec_selected_ids() if i in secs and secs[i].fid is not None]
        self._sec_sync = True
        try:
            lyr.selectByIds(fids)
        finally:
            self._sec_sync = False

    def _sec_layer_selected(self, *a):
        if getattr(self, "_sec_sync", False):
            return
        lyr = self.plugin.sections.layer
        if lyr is None:
            return
        fids = set(lyr.selectedFeatureIds())
        self.sec_list.blockSignals(True)
        for i in range(self.sec_list.count()):
            it = self.sec_list.item(i)
            sd = self.plugin.sections.sections.get(it.data(Qt.UserRole))
            it.setSelected(sd is not None and sd.fid in fids)
        self.sec_list.blockSignals(False)

    def sec_select_group(self):
        secs = self.plugin.sections.sections
        keys = set()
        for i in self._sec_selected_ids():
            sd = secs.get(i)
            if sd is not None:
                keys.add(sd.parent or re.sub(r"_縦断$", "", sd.name))
        for i in range(self.sec_list.count()):
            it = self.sec_list.item(i)
            sd = secs.get(it.data(Qt.UserRole))
            if sd is not None and (sd.parent in keys or re.sub(r"_縦断$", "", sd.name) in keys):
                it.setSelected(True)

    def sec_pick(self):
        from .edit_tools import SectionPickTool
        lyr = self.plugin.sections.plan_layer()
        cv = self.plugin.iface.mapCanvas()
        self._sec_pick_tool = SectionPickTool(cv, lyr)
        cv.setMapTool(self._sec_pick_tool)
        self.plugin.iface.messageBar().pushMessage("断面", "地図の断面線をクリックして選びます（Shift で追加、右クリックで終了）",
                                                   CP.MSG_INFO, 6)

    def sec_delete(self):
        ids = self._sec_selected_ids()
        if not ids:
            QMessageBox.information(self, "断面", "削除する断面を一覧か地図で選んでください")
            return
        names = [self.plugin.sections.sections[i].name for i in ids if i in self.plugin.sections.sections]
        r = QMessageBox.question(self, "断面", "%d 断面を削除します。断面図に描いた線・文字も消えます（元に戻せません）。\n\n・%s"
                                 % (len(names), "\n・".join(names[:15]) + ("\n…" if len(names) > 15 else "")))
        if r != QMessageBox.Yes:
            return
        n = self.plugin.delete_sections(ids)
        self.plugin.msg("%d 断面を削除しました" % n, CP.MSG_INFO)

    def sec_undo(self):
        b = self.plugin.section_batches
        if not b:
            QMessageBox.information(self, "断面", "元に戻せる断面がありません（このセッションで作った断面だけ戻せます）")
            return
        label, ids = b[-1]
        r = QMessageBox.question(self, "断面", "直前に作った %s を消します（%d 断面）。よろしいですか？" % (label, len(ids)))
        if r != QMessageBox.Yes:
            return
        n = self.plugin.delete_sections(ids)
        self.plugin.msg("%s を元に戻しました（%d 断面を削除）" % (label, n), CP.MSG_INFO)

    # ------------------------------------------------ 入出力タブ
    def _io_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        items = [
            ("CADファイルを読み込む（DXF / SFC / P21）", self.plugin.open_import,
             "CADレイヤとして読み込み、色・線種・線幅・文字を保持します。SFCの部分図は実座標(m)でも読めます"),
            ("CADファイルに書き出す（DXF / SFC / P21）", lambda: self.plugin.open_export(),
             "CADレイヤ（＋任意のレイヤ）を書き出します。SFC/P21は尺度付きの部分図として用紙に配置"),
            ("印刷レイアウトをCADで出力", self.plugin.open_layout_export,
             "用紙・縮尺を整えたレイアウトを、線・文字のCADデータとして出力（地図は実寸の部分図）"),
            ("CAD図面のジオリファレンス", self.plugin.open_georef,
             "取り込んだ図面の頂点と、座標入力 or 地図クリックを対応づけて変換（ヘルマート/アフィン）"),
        ]
        for title, fn, tip in items:
            b = QPushButton(title)
            b.setMinimumHeight(34)
            b.setObjectName("run")
            b.clicked.connect(lambda chk=False, f=fn: f())
            from .ui_info import with_info
            lay.addWidget(with_info(b, tip, title))
        lay.addStretch(1)
        return w

