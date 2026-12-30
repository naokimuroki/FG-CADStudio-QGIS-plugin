# -*- coding: utf-8 -*-
"""
FG CAD Studio - CAD図面のジオリファレンス

取り込んだCAD図面の頂点（スナップで正確に選択）と、
座標値の入力 または 地図のクリック（既存の地物にスナップ可）を対応づけ、
図面を歪めない当てはめ（移動・回転・全体の縮尺）で図面全体を変換する。
座標の表示・入力は、日本の図面と同じ測量座標（X＝北、Y＝東）。
"""

import math

from qgis.PyQt.QtCore import Qt, QRectF
from qgis.PyQt.QtGui import QColor, QPen, QFont, QFontMetricsF
from qgis.PyQt.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QSplitter, QWidget, QComboBox, QPushButton,
                                 QTableWidget, QTableWidgetItem, QLabel, QCheckBox, QMessageBox,
                                 QHeaderView, QAbstractItemView)
from qgis.core import QgsRectangle, QgsPointXY, QgsFeatureRequest
from qgis.gui import (QgsMapCanvas, QgsMapToolPan, QgsMapCanvasSnappingUtils, QgsSnapIndicator, QgsMapTool,
                      QgsMapCanvasItem)

from .core import geom as G
from .ctx import xform_feature
from .tools import configure_snapping
from . import compat as CP


class SnapPointTool(QgsMapTool):
    def __init__(self, canvas, cb):
        super(SnapPointTool, self).__init__(canvas)
        self.cb = cb
        self.ind = QgsSnapIndicator(canvas)
        self.setCursor(Qt.CrossCursor)

    def canvasMoveEvent(self, e):
        self.ind.setMatch(self.canvas().snappingUtils().snapToMap(e.pos()))

    def canvasReleaseEvent(self, e):
        if e.button() == Qt.RightButton and getattr(self, "on_cancel", None):
            self.on_cancel()
            return
        if e.button() != Qt.LeftButton:
            return
        m = self.canvas().snappingUtils().snapToMap(e.pos())
        p = m.point() if m.isValid() else self.toMapCoordinates(e.pos())
        self.cb((p.x(), p.y()), m.isValid())

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape and getattr(self, "on_cancel", None):
            self.on_cancel()

    def deactivate(self):
        self.ind.setMatch(type(self.ind.match())())
        super(SnapPointTool, self).deactivate()


class GcpMarker(QgsMapCanvasItem):
    """対応点の印（十字と行番号）。左の図面と QGIS の地図の両方に出す"""

    def __init__(self, canvas, p, n, color="#d00000"):
        super(GcpMarker, self).__init__(canvas)
        self.p = QgsPointXY(p[0], p[1])
        self.n = n
        self.color = QColor(color)
        self.setZValue(200)
        self.updatePosition()

    def set_number(self, n):
        self.n = n
        self.update()

    def set_point(self, p):
        self.p = QgsPointXY(p[0], p[1])
        self.updatePosition()

    def boundingRect(self):
        return QRectF(-12, -30, 60, 44)

    def paint(self, painter, option=None, widget=None):
        painter.setRenderHint(painter.Antialiasing, True)
        s = 8
        painter.setPen(QPen(QColor(255, 255, 255, 230), 4))
        painter.drawLine(-s, 0, s, 0)
        painter.drawLine(0, -s, 0, s)
        painter.setPen(QPen(self.color, 2))
        painter.drawLine(-s, 0, s, 0)
        painter.drawLine(0, -s, 0, s)
        f = QFont(painter.font())
        f.setBold(True)
        f.setPointSizeF(10)
        painter.setFont(f)
        t = str(self.n)
        w = QFontMetricsF(f).horizontalAdvance(t) if hasattr(QFontMetricsF, "horizontalAdvance") else 8 * len(t)
        r = QRectF(5, -26, w + 8, 18)
        painter.setPen(QPen(self.color, 1.5))
        painter.setBrush(QColor(255, 255, 255, 235))
        painter.drawRoundedRect(r, 4, 4)
        painter.drawText(r, Qt.AlignCenter, t)

    def updatePosition(self):
        self.setPos(self.toCanvasCoordinates(self.p))

    def remove(self):
        try:
            self.mapCanvas().scene().removeItem(self)
        except Exception:
            pass


class GeorefDialog(QDialog):
    """座標はすべて測量座標（X＝北、Y＝東）で表示・入力する"""
    COLS = ["使用", "優先", "元 X（北）", "元 Y（東）", "先 X（北）", "先 Y（東）", "残差"]
    C_USE, C_PRI, C_SRC, C_DST, C_RES = 0, 1, 2, 4, 6

    def __init__(self, plugin, parent=None):
        super(GeorefDialog, self).__init__(parent)
        self.plugin = plugin
        self.iface = plugin.iface
        self.setWindowTitle("CAD図面のジオリファレンス")
        from .theme import apply as _theme
        _theme(self)
        self.setWindowFlags(self.windowFlags() | Qt.WindowMinMaxButtonsHint)
        self.resize(1180, 820)
        self.tr = None
        self.markers = []          # 左の図面の印（行と同じ順）
        self.tmarkers = {}         # 地図の印 {行: GcpMarker}
        self._tgt_tool = None
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("対象の図面:"))
        self.src = QComboBox()
        self.src.currentIndexChanged.connect(self.load_source)
        top.addWidget(self.src, 1)
        lay.addLayout(top)
        sp = QSplitter(Qt.Horizontal)
        lay.addWidget(sp, 1)
        # 左: 図面キャンバス
        lw = QWidget()
        ll = QVBoxLayout(lw)
        ll.setContentsMargins(0, 0, 0, 0)
        self.canvas = QgsMapCanvas(lw)
        self.canvas.setCanvasColor(QColor("white"))
        self.snap = QgsMapCanvasSnappingUtils(self.canvas, self)
        configure_snapping(self.snap, True)
        self.canvas.setSnappingUtils(self.snap)
        hint = QLabel("CAD図面（ホイールで拡大・縮小、ホイールを押してドラッグで移動。端点・交点にスナップします）")
        hint.setObjectName("tip")
        hint.setWordWrap(True)
        ll.addWidget(hint)
        ll.addWidget(self.canvas, 1)
        sp.addWidget(lw)
        self._pan = QgsMapToolPan(self.canvas)
        # 右: 対応点表
        rw = QWidget()
        rl = QVBoxLayout(rw)
        rl.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        for c_ in (self.C_USE, self.C_PRI):
            self.table.horizontalHeader().setSectionResizeMode(c_, QHeaderView.ResizeToContents)
        self.table.setMinimumWidth(320)
        self.table.setMinimumHeight(150)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.itemChanged.connect(self._item_changed)
        rl.addWidget(self.table, 1)
        xy = QLabel("座標は測量座標（X＝北、Y＝東）です。数学座標（x＝東、y＝北）の値を手入力するときは、"
                    "X と Y を入れ替えて入力してください。先座標は表に直接入力もできます（既知点の座標など）。")
        xy.setObjectName("tip")
        xy.setWordWrap(True)
        rl.addWidget(xy)
        h2 = QHBoxLayout()
        b_del = QPushButton("選択した行を削除")
        b_del.setObjectName("light")
        b_del.clicked.connect(self.del_row)
        h2.addStretch(1)
        h2.addWidget(b_del)
        rl.addLayout(h2)
        from qgis.PyQt.QtWidgets import QRadioButton, QButtonGroup, QGroupBox
        gb = QGroupBox("ジオリファレンスの種類（動かすのは図面全体の位置と向きだけ。図面の中の大きさ・角度・形は変えません）")
        gl = QVBoxLayout(gb)
        self.r_all = QRadioButton("全地点で誤差を許容する（微回転・微移動）")
        self.r_pri = QRadioButton("位置合わせを優先する地点を指定（「優先」にチェックした点をぴったり合わせる）")
        self.r_all.setChecked(True)
        self.r_all.setToolTip("全部の対応点で誤差が最も小さくなるよう、微回転・微移動します")
        self.r_pri.setToolTip("表の「優先」に印を付けた地点をぴったり合わせ、向きは残りの地点で決めます")
        self.mode = QButtonGroup(self)
        self.mode.addButton(self.r_all, 0)
        self.mode.addButton(self.r_pri, 1)
        for rb in (self.r_all, self.r_pri):
            rb.toggled.connect(self._mode_changed)
            gl.addWidget(rb)
        self.scale_chk = QCheckBox("全体の縮尺も合わせる（注意：CAD データの縮尺が不明なときだけ）")
        self.scale_chk.setToolTip("図面全体を一様に拡大・縮小します。部品どうしの比率は変わりません")
        self.scale_chk.toggled.connect(lambda *a: self.compute(silent=True))
        gl.addWidget(self.scale_chk)
        rl.addWidget(gb)
        self.del_chk = QCheckBox("ジオリファレンス前のCAD図面を削除する")
        self.del_chk.setToolTip("変換した図面は新しいレイヤに出力します。チェックすると、元の（ジオリファレンス前の）図面を"
                                "レイヤ一覧とファイルから削除します")
        rl.addWidget(self.del_chk)
        self.res_lbl = QLabel("① で CAD図面上の地点をクリックして、対応点を2点以上登録してください")
        self.res_lbl.setWordWrap(True)
        rl.addWidget(self.res_lbl)
        sp.addWidget(rw)
        sp.setSizes([600, 580])
        # 下: 手順のボタン（① → ② → ③）
        hb = QHBoxLayout()
        self.b_pick = QPushButton("① CAD図面上の地点をクリック")
        self.b_pick.setCheckable(True)
        self.b_pick.clicked.connect(self.pick_source)
        self.b_tgt = QPushButton("② 地図上の地点をクリック")
        self.b_tgt.setToolTip("この画面を最小化して、QGISの地図で選択行の位置をクリックします（右クリック・Escで中止）")
        self.b_tgt.clicked.connect(self.pick_target)
        b_apply = QPushButton("③ 変換を実行")
        b_apply.setObjectName("run")
        b_apply.clicked.connect(self.apply)
        for b_ in (self.b_pick, self.b_tgt, b_apply):
            hb.addWidget(b_, 1)
        lay.addLayout(hb)
        self.fill_sources()
        self._mode_changed()
        self.pick_source()

    # ------------------------------------------------ 対象
    def fill_sources(self):
        self.src.blockSignals(True)
        self.src.clear()
        for st in self.plugin.import_stores:
            try:
                st.layers["line"].id()
            except RuntimeError:
                continue
            self.src.addItem(st.title, st)
        try:
            self.src.addItem("地図のCADレイヤ（選択地物も可）", self.plugin.plan_store())
        except Exception:
            pass
        self.src.blockSignals(False)
        self.load_source()

    def store(self):
        return self.src.currentData()

    def load_source(self, *a):
        st = self.store()
        if st is None:
            return
        self.canvas.setDestinationCrs(st.crs)
        self.canvas.setLayers(st.all_layers())
        self.zoom_full()

    def zoom_full(self):
        st = self.store()
        if not st:
            return
        ext = QgsRectangle()
        for l in st.all_layers():
            l.updateExtents()
            e = l.extent()
            if e.isEmpty():
                continue
            if ext.isEmpty():
                ext = QgsRectangle(e)
            else:
                ext.combineExtentWith(e)
        if not ext.isEmpty():
            ext.scale(1.05)
            self.canvas.setExtent(ext)
        self.canvas.refresh()

    # ------------------------------------------------ 表（測量座標 X＝北, Y＝東）
    @staticmethod
    def _txt(v):
        return "%.4f" % v

    def _set_xy(self, row, col, p):
        """地図座標 p=(東, 北) を、列 col（元=1 / 先=3）から X（北）, Y（東）で書く"""
        self.table.setItem(row, col, QTableWidgetItem(self._txt(p[1])))
        self.table.setItem(row, col + 1, QTableWidgetItem(self._txt(p[0])))

    def _get_xy(self, row, col):
        """列 col から X（北）, Y（東）を読み、地図座標 (東, 北) で返す"""
        X = float(self.table.item(row, col).text())
        Y = float(self.table.item(row, col + 1).text())
        return (Y, X)

    def _item_changed(self, it):
        # 先座標を手入力したら地図の印も動かす
        r = it.row()
        if it.column() == self.C_PRI and it.checkState() == Qt.Checked:
            # 優先する地点は1つだけ
            self.table.blockSignals(True)
            for i in range(self.table.rowCount()):
                if i != r and self.table.item(i, self.C_PRI):
                    self.table.item(i, self.C_PRI).setCheckState(Qt.Unchecked)
            self.table.blockSignals(False)
            if not self.r_pri.isChecked():
                self.r_pri.setChecked(True)
        if it.column() in (self.C_DST, self.C_DST + 1):
            try:
                p = self._get_xy(r, self.C_DST)
                self._target_marker(r, p)
            except (ValueError, AttributeError):
                self._drop_target_marker(r)
        self.compute(silent=True)

    def _target_marker(self, row, p):
        m = self.tmarkers.get(row)
        if m is None:
            self.tmarkers[row] = GcpMarker(self.iface.mapCanvas(), p, row + 1, "#1565c0")
        else:
            m.set_point(p)

    def _drop_target_marker(self, row):
        m = self.tmarkers.pop(row, None)
        if m is not None:
            m.remove()

    # ------------------------------------------------ 点の登録
    def pick_source(self, *a):
        self._src_tool = SnapPointTool(self.canvas, self._on_source)
        self.canvas.setMapTool(self._src_tool)
        self.b_pick.setChecked(True)

    def _on_source(self, p, snapped):
        r = self.table.rowCount()
        self.table.blockSignals(True)
        self.table.insertRow(r)
        chk = QTableWidgetItem()
        chk.setFlags(chk.flags() | Qt.ItemIsUserCheckable)
        chk.setCheckState(Qt.Checked)
        self.table.setItem(r, self.C_USE, chk)
        pri = QTableWidgetItem()
        pri.setFlags((pri.flags() | Qt.ItemIsUserCheckable) & ~Qt.ItemIsEditable)
        pri.setCheckState(Qt.Checked if (r == 0 and self.r_pri.isChecked()) else Qt.Unchecked)
        pri.setToolTip("位置合わせを優先する地点（1つだけ）")
        self.table.setItem(r, self.C_PRI, pri)
        self._set_xy(r, self.C_SRC, p)
        self.table.setItem(r, self.C_DST, QTableWidgetItem(""))
        self.table.setItem(r, self.C_DST + 1, QTableWidgetItem(""))
        it = QTableWidgetItem("")
        it.setFlags(it.flags() & ~Qt.ItemIsEditable)
        self.table.setItem(r, self.C_RES, it)
        self.table.blockSignals(False)
        self.table.selectRow(r)
        self.markers.append(GcpMarker(self.canvas, p, r + 1))
        self.res_lbl.setText("点 %d を追加しました%s。② で地図上の地点をクリックするか、先座標を表に入力してください" %
                             (r + 1, "（スナップ）" if snapped else ""))

    def _target_row(self):
        """選択行。無ければ先座標の空いている最初の行"""
        r = self.table.currentRow()
        if r >= 0:
            return r
        for i in range(self.table.rowCount()):
            if not (self.table.item(i, self.C_DST) and self.table.item(i, self.C_DST).text().strip()):
                return i
        return -1

    def pick_target(self):
        r = self._target_row()
        if r < 0:
            QMessageBox.information(self, "ジオリファレンス", "先に ① で CAD図面上の地点をクリックしてください")
            return
        cv = self.iface.mapCanvas()
        self._tgt_prev = cv.mapTool()
        self._tgt_tool = SnapPointTool(cv, lambda p, s, row=r: self._on_target(row, p, s))
        self._tgt_tool.on_cancel = self._cancel_target
        cv.setMapTool(self._tgt_tool)
        # QGIS 標準のジオリファレンサと同じく、この画面をしまって地図で選ばせる
        self.showMinimized()
        try:
            self.iface.mainWindow().raise_()
            self.iface.mainWindow().activateWindow()
            cv.setFocus()
            self.iface.messageBar().pushMessage(
                "ジオリファレンス", "地図上で点 %d の位置をクリックしてください（既存地物にスナップ。右クリック・Escで中止）" % (r + 1),
                level=CP.MSG_INFO, duration=0)
        except Exception:
            pass
        self.res_lbl.setText("QGISの地図で点 %d の位置をクリックしてください" % (r + 1))

    def _end_target(self):
        cv = self.iface.mapCanvas()
        if self._tgt_tool is not None:
            try:
                cv.unsetMapTool(self._tgt_tool)
            except Exception:
                pass
            self._tgt_tool = None
        try:
            self.iface.messageBar().clearWidgets()
        except Exception:
            pass
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _cancel_target(self):
        self._end_target()
        self.res_lbl.setText("地図上の地点の選択を中止しました")

    def _on_target(self, row, p, snapped):
        self.table.blockSignals(True)
        self._set_xy(row, self.C_DST, p)
        self.table.blockSignals(False)
        self._target_marker(row, p)
        if self._tgt_tool is not None:
            self._end_target()
        self.compute(silent=True)

    def del_row(self):
        r = self.table.currentRow()
        if r < 0:
            return
        self.table.removeRow(r)
        if r < len(self.markers):
            self.markers.pop(r).remove()
        self._drop_target_marker(r)
        self.tmarkers = {(k - 1 if k > r else k): m for k, m in self.tmarkers.items()}
        for i, m in enumerate(self.markers):
            m.set_number(i + 1)
        for k, m in self.tmarkers.items():
            m.set_number(k + 1)
        self.compute(silent=True)

    def _clear_markers(self):
        for m in self.markers:
            m.remove()
        self.markers = []
        for m in self.tmarkers.values():
            m.remove()
        self.tmarkers = {}

    def done(self, r):
        self._clear_markers()
        if self._tgt_tool is not None:
            try:
                self.iface.mapCanvas().unsetMapTool(self._tgt_tool)
            except Exception:
                pass
        super(GeorefDialog, self).done(r)

    def closeEvent(self, e):
        self._clear_markers()
        super(GeorefDialog, self).closeEvent(e)

    # ------------------------------------------------ 計算
    def _mode_changed(self, *a):
        pri = self.r_pri.isChecked()
        self.table.setColumnHidden(self.C_PRI, not pri)
        if pri and self.table.rowCount() and not any(
                self.table.item(i, self.C_PRI).checkState() == Qt.Checked for i in range(self.table.rowCount())):
            self.table.blockSignals(True)
            r = max(0, self.table.currentRow())
            self.table.item(r, self.C_PRI).setCheckState(Qt.Checked)
            self.table.blockSignals(False)
        self.compute(silent=True)

    def pairs(self):
        """戻り値: src, dst（地図座標 東・北）, 行番号, 優先する地点の番号（src の中の位置。無ければ -1）"""
        src, dst, rows, anchor = [], [], [], -1
        for r in range(self.table.rowCount()):
            try:
                if self.table.item(r, self.C_USE).checkState() != Qt.Checked:
                    continue
                v = [float(self.table.item(r, c).text()) for c in (self.C_SRC, self.C_SRC + 1, self.C_DST, self.C_DST + 1)]
            except (ValueError, AttributeError):
                continue
            if self.table.item(r, self.C_PRI).checkState() == Qt.Checked:
                anchor = len(src)
            # 表は X（北）, Y（東）。計算は地図座標（東, 北）
            src.append((v[1], v[0]))
            dst.append((v[3], v[2]))
            rows.append(r)
        return src, dst, rows, anchor

    def compute(self, silent=False):
        src, dst, rows, anchor = self.pairs()
        self.tr = None
        pri = self.r_pri.isChecked()
        sc = self.scale_chk.isChecked()
        try:
            if pri:
                if anchor < 0:
                    raise ValueError("表の「優先」で、位置合わせを優先する地点を1つ選んでください")
                if sc and len(src) < 2:
                    raise ValueError("縮尺も合わせるには、優先する地点のほかに1点以上必要です")
                tr = G.fit_anchored(src, dst, anchor, scale=sc)
            else:
                if len(src) < 2:
                    raise ValueError("対応点を2点以上登録してください（1点だけなら「位置合わせを優先する地点を指定」で平行移動できます）")
                tr = G.fit_rigid(src, dst, scale=None if sc else 1.0)
        except ValueError as ex:
            self.res_lbl.setText(str(ex))
            return None
        res, rms = G.residuals(tr, src, dst)
        self.table.blockSignals(True)
        for r in range(self.table.rowCount()):
            self.table.item(r, self.C_RES).setText("")
        for (dx, dy, d), r in zip(res, rows):
            self.table.item(r, self.C_RES).setText("%.4f" % d)
        self.table.blockSignals(False)
        self.tr = tr
        mx = max(r[2] for r in res) if res else 0.0
        a = math.degrees(math.atan2(tr.p[3], tr.p[0]))
        msg = "回転 %.4f°%s / 移動 X（北）%.3f・Y（東）%.3f" % (
            a, (" / 全体の縮尺 %.6f" % tr.scale) if sc else "（縮尺は 1 のまま）", tr.p[5], tr.p[2])
        self._desc = msg
        msg += "\n点数 %d / RMS誤差 %.4f / 最大残差 %.4f" % (len(src), rms, mx)
        if pri and anchor >= 0:
            msg += "（点 %d をぴったり合わせています）" % (rows[anchor] + 1)
        # 取り込み時の縮尺の誤りが疑われるとき
        if not sc and len(src) >= 2:
            k = G.fit_rigid(src, dst, scale=None).scale
            if abs(k - 1.0) > 0.01:
                msg += ("\n※ 図面と地図の大きさが %.2f 倍違うようです。取り込み時の縮尺の設定を確かめるか、"
                        "「全体の縮尺も合わせる」を使ってください" % k)
        elif sc and abs(tr.scale - 1.0) > 0.001:
            msg += "\n※ 図面全体を %.4f 倍にします（個々の部品の比率は変わりません）" % tr.scale
        self.res_lbl.setText(msg)
        return tr

    # ------------------------------------------------ 実行
    def apply(self):
        tr = self.compute()
        st = self.store()
        if tr is None or st is None:
            QMessageBox.warning(self, "ジオリファレンス", "変換を計算できません（対応点が不足）")
            return
        t = tuple(tr.p)
        plan = st is self.plugin.plan_store()
        only_sel = plan and any(l.selectedFeatureCount() for l in st.all_layers())
        delete = self.del_chk.isChecked()
        if delete and QMessageBox.question(
                self, "ジオリファレンス",
                ("変換した図面を新しいレイヤに出力し、ジオリファレンス前の「%s」を削除します。よろしいですか？" % st.title)
                if not plan else "変換した地物を新しいレイヤに出力し、地図のCADレイヤからは削除します。よろしいですか？") \
                != QMessageBox.Yes:
            return
        n = 0
        bbox = None
        # 変換した図面は、いつも新しいレイヤに出力する（元の図面は残すか、削除するかを選ぶ）
        from .store import CadStore
        import uuid
        sid = uuid.uuid4().hex[:6]
        if plan:
            title = self.plugin.unique_title("地図のCADレイヤ（ジオリファレンス後）")
        else:
            title = st.title if delete else self.plugin.unique_title(st.title + "（ジオリファレンス後）")
        kinds = tuple(k for k in ("line", "line3d", "point", "text") if k in st.layers)
        out = CadStore(self.plugin.import_gpkg(title if not delete or plan else title + "（ジオリファレンス後）"),
                       space="geo_" + sid, title=title, kinds=kinds, prefix="geo_%s" % sid, crs=self.plugin.target_crs(),
                       group_path=["FG CAD", title])
        moved = {}
        for kind, lyr in st.layers.items():
            if kind not in out.layers:
                continue
            req = QgsFeatureRequest()
            if only_sel:
                req.setFilterFids(lyr.selectedFeatureIds())
            adds = []
            for ft in lyr.getFeatures(req):
                g, attrs, na = xform_feature(lyr, ft, t)
                a2 = dict(attrs)
                a2.update(na)
                a2.pop("fid", None)
                adds.append((g, a2))
                moved.setdefault(kind, []).append(ft.id())
                bb = g.boundingBox()
                bbox = QgsRectangle(bb) if bbox is None else (bbox.combineExtentWith(bb) or bbox)
                n += 1
            if adds:
                out.add_features(kind, adds)
        self.plugin.import_stores.append(out)
        self.last_out = out
        removed = ""
        if delete:
            if plan:
                ops = []
                for kind, fids in moved.items():
                    lyr = st.layers[kind]
                    ops.append(("deleted", lyr, st.delete(lyr, fids)))
                st.push_undo(ops)
                removed = "\n地図のCADレイヤから、変換した地物を削除しました（平面図タブの「ひとつ戻す」で戻せます）。"
            else:
                self.canvas.setLayers([])
                ok = self.plugin.remove_store(st)
                removed = "\nジオリファレンス前の図面を削除しました。" + ("" if ok else "（ファイルは使用中のため残りました）")
        if bbox is not None and not bbox.isEmpty():
            bbox.scale(1.1)
            self.iface.mapCanvas().setExtent(bbox)
            self.iface.mapCanvas().refresh()
        self._clear_markers()
        self.table.setRowCount(0)
        self.fill_sources()
        i = self.src.findData(out)
        if i >= 0:
            self.src.setCurrentIndex(i)
        QMessageBox.information(self, "ジオリファレンス", "%d 件の地物を変換して「%s」に出力しました。\n%s%s" % (
            n, title, getattr(self, "_desc", tr.describe()), removed))
