# -*- coding: utf-8 -*-
"""
FG CAD Studio - 断面図に CSV の数値を取り込む

CSV の1行目（列名）を見て、「水平方向（m）」「鉛直方向（m）」に使う列を選ぶ。
断面図の上で基準点（数値の 0, 0 の位置）をクリックして決め、そこから数値を読んで点を打つ／線でつなぐ。
"""
import os

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QGridLayout, QLabel, QLineEdit,
                                 QPushButton, QFileDialog, QComboBox, QDoubleSpinBox, QRadioButton, QButtonGroup,
                                 QTableWidget, QTableWidgetItem, QGroupBox, QDialogButtonBox, QMessageBox,
                                 QAbstractItemView, QHeaderView)
from qgis.core import QgsGeometry, QgsPointXY
from qgis.gui import QgsRubberBand, QgsColorButton

from . import compat as CP
from .commands import Command, PT
from .section_import import read_csv_rows

H_KEYS = ("追加距離", "距離", "横", "chainage", "station", "dist", "sta", "s")
V_KEYS = ("標高", "高さ", "縦", "elev", "height", "z", "深度", "depth", "h")


def _f(v):
    try:
        return float(str(v).strip().replace("，", "").replace(",", "")) if str(v).strip() != "" else None
    except (TypeError, ValueError):
        return None


def has_header(rows):
    """1行目に数値でない文字があれば列名の行とみなす"""
    if not rows:
        return False
    return any(c.strip() != "" and _f(c) is None for c in rows[0])


def guess(names, keys, avoid=-1):
    low = [n.strip().lower() for n in names]
    for k in keys:
        for i, n in enumerate(low):
            if i != avoid and n == k.lower():
                return i
    for k in keys:
        if len(k) < 2:
            continue
        for i, n in enumerate(low):
            if i != avoid and k.lower() in n:
                return i
    return -1


class _PickCmd(Command):
    """断面図の上で1点をクリックする（吸着・座標入力が使える）"""
    key, label = "csv_base", "CSV の基準点"
    tip = "CSV の数値の 0, 0 にする位置をクリック（吸着が使えます）"
    steps = [(PT, "基準点（CSV の数値の 0, 0 にする位置）をクリック")]

    def __init__(self, cb):
        self.cb = cb

    def finish(self, ctx, pts, picks):
        self.cb(pts[0])
        return None


class CsvSectionDialog(QDialog):
    """断面図に CSV を取り込む（開いたまま断面図をクリックできる）"""

    def __init__(self, plugin, win, sd):
        super(CsvSectionDialog, self).__init__(win, Qt.Tool)
        self.plugin = plugin
        self.win = win
        self.sd = sd
        self.mgr = plugin.sections
        self.rows = []
        self.header = False
        self._pick_tool = None
        self._prev_tool = None
        self.setWindowTitle("CSV を断面図に取り込む")
        from .theme import apply as _theme
        _theme(self)
        v = QVBoxLayout(self)

        # 1. ファイル
        g1 = QGroupBox("1. CSV ファイル")
        h = QHBoxLayout(g1)
        self.path = QLineEdit()
        self.path.setMinimumWidth(320)
        self.path.editingFinished.connect(lambda: self.load(self.path.text()))
        b = QPushButton("選ぶ…")
        b.clicked.connect(self._browse)
        h.addWidget(self.path, 1)
        h.addWidget(b)
        v.addWidget(g1)

        # 2. 列（1行目を見て選ぶ）
        g2 = QGroupBox("2. 使う列（CSV の1行目を見て選ぶ）")
        v2 = QVBoxLayout(g2)
        f2 = QFormLayout()
        v2.addLayout(f2)
        self.c_h = QComboBox()
        self.c_v = QComboBox()
        self.c_t = QComboBox()
        f2.addRow("水平方向（m）", self.c_h)
        f2.addRow("鉛直方向（m）", self.c_v)
        f2.addRow("文字にする列（任意）", self.c_t)
        self.table = QTableWidget(0, 0)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setMinimumHeight(130)
        self.table.setMaximumHeight(180)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(22)
        v2.addWidget(self.table)
        self.n_lbl = QLabel("")
        self.n_lbl.setObjectName("tip")
        v2.addWidget(self.n_lbl)
        v.addWidget(g2)

        # 3. 基準点（数値の 0, 0 の位置）
        g3 = QGroupBox("3. 基準点（CSV の数値の 0, 0 を置く位置）")
        f3 = QGridLayout(g3)
        self.b_s = QDoubleSpinBox()
        self.b_z = QDoubleSpinBox()
        for sp in (self.b_s, self.b_z):
            sp.setRange(-1e7, 1e7)
            sp.setDecimals(3)
            sp.setKeyboardTracking(False)
        f3.addWidget(QLabel("追加距離（m）"), 0, 0)
        f3.addWidget(self.b_s, 0, 1)
        f3.addWidget(QLabel("標高（m）"), 0, 2)
        f3.addWidget(self.b_z, 0, 3)
        self.b_pick = QPushButton("断面図の上でクリックして決める")
        self.b_pick.setObjectName("run")
        self.b_pick.setCheckable(True)
        self.b_pick.toggled.connect(self._pick)
        f3.addWidget(self.b_pick, 1, 0, 1, 4)
        note = QLabel("点の位置＝基準点＋（水平方向の値, 鉛直方向の値）。0, 0 のままなら、CSV の値をそのまま追加距離・標高として使います。")
        note.setObjectName("tip")
        note.setWordWrap(True)
        f3.addWidget(note, 2, 0, 1, 4)
        v.addWidget(g3)

        # 4. 描き方
        g4 = QGroupBox("4. 描写方法")
        f4 = QFormLayout(g4)
        hh = QHBoxLayout()
        self.r_pt = QRadioButton("点のみ")
        self.r_ln = QRadioButton("点を線でつなぐ")
        self.r_pt.setChecked(True)
        grp = QButtonGroup(self)
        grp.addButton(self.r_pt)
        grp.addButton(self.r_ln)
        hh.addWidget(self.r_pt)
        hh.addWidget(self.r_ln)
        hh.addStretch(1)
        f4.addRow("描写方法", hh)
        self.name = QLineEdit("CSV")
        f4.addRow("CAD レイヤ", self.name)
        self.color = QgsColorButton()
        self.color.setColor(QColor("#0a7f8c"))
        f4.addRow("色", self.color)
        v.addWidget(g4)

        self.msg = QLabel("赤い印が、取り込む位置の下見です。")
        self.msg.setObjectName("tip")
        self.msg.setWordWrap(True)
        v.addWidget(self.msg)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("取り込む")
        bb.button(QDialogButtonBox.Cancel).setText("閉じる")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

        cv = win.canvas
        self.rb_ln = QgsRubberBand(cv, CP.GT_LINE)
        self.rb_ln.setColor(QColor(220, 30, 30, 200))
        self.rb_ln.setWidth(2)
        self.rb_pt = QgsRubberBand(cv, CP.GT_POINT)
        self.rb_pt.setColor(QColor(220, 30, 30, 220))
        self.rb_pt.setIconSize(7)
        for w in (self.c_h, self.c_v, self.c_t):
            w.currentIndexChanged.connect(self.preview)
        for w in (self.b_s, self.b_z):
            w.valueChanged.connect(self.preview)
        self.r_pt.toggled.connect(self.preview)
        self.resize(max(580, self.sizeHint().width()), max(760, self.sizeHint().height()))

    # ------------------------------------------------ ファイルと列
    def _browse(self):
        p = QFileDialog.getOpenFileName(self, "CSV ファイル", os.path.dirname(self.path.text() or ""),
                                        "CSV (*.csv *.txt);;すべて (*)")[0]
        if p:
            self.path.setText(p)
            self.load(p)

    def load(self, path):
        if not path or not os.path.exists(path):
            return
        try:
            self.rows = read_csv_rows(path)
        except Exception as ex:
            QMessageBox.warning(self, "CSV", "読めませんでした: %s" % ex)
            return
        self.header = has_header(self.rows)
        ncol = max([len(r) for r in self.rows] + [0])
        names = []
        for i in range(ncol):
            if self.header and i < len(self.rows[0]) and self.rows[0][i].strip():
                names.append(self.rows[0][i].strip())
            else:
                names.append("列%d" % (i + 1))
        self.names = names
        data = self.rows[1:] if self.header else self.rows
        for cb in (self.c_h, self.c_v, self.c_t):
            cb.blockSignals(True)
            cb.clear()
        for i, n in enumerate(names):
            ex = next((r[i] for r in data if i < len(r) and r[i].strip()), "")
            lab = "%s（例: %s）" % (n, ex) if ex else n
            self.c_h.addItem(lab, i)
            self.c_v.addItem(lab, i)
            self.c_t.addItem(lab, i)
        self.c_t.insertItem(0, "（なし）", -1)
        num = [i for i in range(ncol) if any(_f(r[i]) is not None for r in data if i < len(r))]
        ih = guess(names, H_KEYS) if self.header else -1
        iv = guess(names, V_KEYS, avoid=ih) if self.header else -1
        if ih < 0:
            ih = num[0] if num else 0
        if iv < 0:
            rest = [i for i in num if i != ih]
            iv = rest[0] if rest else min(1, max(0, ncol - 1))
        self.c_h.setCurrentIndex(ih)
        self.c_v.setCurrentIndex(iv)
        self.c_t.setCurrentIndex(0)
        for cb in (self.c_h, self.c_v, self.c_t):
            cb.blockSignals(False)
        # 先頭の数行を見せる
        self.table.clear()
        self.table.setColumnCount(ncol)
        self.table.setHorizontalHeaderLabels(names)
        show = data[:8]
        self.table.setRowCount(len(show))
        for r, row in enumerate(show):
            for c in range(ncol):
                self.table.setItem(r, c, QTableWidgetItem(row[c] if c < len(row) else ""))
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        base = os.path.splitext(os.path.basename(path))[0]
        if self.name.text() in ("", "CSV"):
            self.name.setText(base)
        self.preview()

    def values(self):
        """[(横, 縦, 文字)]（数値でない行は飛ばす）、飛ばした行の数"""
        if not self.rows:
            return [], 0
        ih, iv, it = self.c_h.currentData(), self.c_v.currentData(), self.c_t.currentData()
        out, skip = [], 0
        for r in (self.rows[1:] if self.header else self.rows):
            a = _f(r[ih]) if ih is not None and ih < len(r) else None
            b = _f(r[iv]) if iv is not None and iv < len(r) else None
            if a is None or b is None:
                skip += 1
                continue
            t = r[it].strip() if it is not None and it >= 0 and it < len(r) else ""
            out.append((a, b, t))
        return out, skip

    def section_points(self):
        """断面図の座標 [(x, y, 文字)]"""
        vals, _skip = self.values()
        s0, z0 = self.b_s.value(), self.b_z.value()
        sd = self.sd
        return [(sd.x0 + s0 + a, (z0 + b) * sd.ve, t) for a, b, t in vals]

    def preview(self, *_a):
        self.rb_ln.reset(CP.GT_LINE)
        self.rb_pt.reset(CP.GT_POINT)
        pts = self.section_points()
        vals, skip = self.values()
        self.n_lbl.setText("%s　数値の行 %d 行%s" % ("1行目は列名" if self.header else "1行目から数値",
                                                  len(vals), "（数値でない %d 行は飛ばします）" % skip if skip else ""))
        for x, y, _t in pts:
            self.rb_pt.addPoint(QgsPointXY(x, y), False)
            if self.r_ln.isChecked():
                self.rb_ln.addPoint(QgsPointXY(x, y), False)
        self.rb_pt.updatePosition()
        self.rb_ln.updatePosition()
        self.rb_pt.update()
        self.rb_ln.update()

    # ------------------------------------------------ 基準点をクリック
    def _pick(self, on):
        cv = self.win.canvas
        if on:
            ctx = self.win.draw.ctx_getter()
            if ctx is None:
                self.b_pick.setChecked(False)
                return
            from .tools import CadTool
            self._prev_tool = cv.mapTool()
            self._pick_tool = CadTool(cv, _PickCmd(self.picked), ctx)
            cv.setMapTool(self._pick_tool)
            cv.setFocus()
            self.msg.setText("断面図の上で、CSV の数値の 0, 0 にする位置をクリックしてください（吸着・座標入力が使えます）。")
            self.win.raise_()
        else:
            self._end_pick()

    def _end_pick(self):
        cv = self.win.canvas
        if self._pick_tool is not None and cv.mapTool() is self._pick_tool:
            if self._prev_tool is not None:
                cv.setMapTool(self._prev_tool)
            else:
                cv.unsetMapTool(self._pick_tool)
        self._pick_tool = None

    def picked(self, p):
        """断面図の座標 → 基準点の追加距離・標高"""
        s = p[0] - self.sd.x0
        z = p[1] / self.sd.ve if self.sd.ve else p[1]
        self.b_s.blockSignals(True)
        self.b_z.blockSignals(True)
        self.b_s.setValue(s)
        self.b_z.setValue(z)
        self.b_s.blockSignals(False)
        self.b_z.blockSignals(False)
        self.b_pick.blockSignals(True)
        self.b_pick.setChecked(False)
        self.b_pick.blockSignals(False)
        self._end_pick()
        self.msg.setText("基準点：追加距離 %.3f m、標高 %.3f m。赤い印が、取り込む位置の下見です。" % (s, z))
        self.preview()
        self.raise_()
        self.activateWindow()

    # ------------------------------------------------ 取り込み
    def _ok(self):
        pts = self.section_points()
        if not pts:
            QMessageBox.information(self, "CSV", "取り込める数値の行がありません。CSV ファイルと、水平方向・鉛直方向の列を確かめてください。")
            return
        if self.r_ln.isChecked() and len(pts) < 2:
            QMessageBox.information(self, "CSV", "線でつなぐには、数値の行が2行以上必要です。")
            return
        layer = self.name.text().strip() or "CSV"
        col = self.color.color().name()
        title = "CSV（%s）" % os.path.basename(self.path.text())
        st = self.mgr.new_import(self.sd, title)
        try:
            with st.tagging(title):
                if self.r_ln.isChecked():
                    st.add_features("line", [(QgsGeometry.fromPolylineXY([QgsPointXY(x, y) for x, y, _t in pts]),
                                              {"cad_layer": layer, "color": col, "linetype": "continuous",
                                               "width": 0.25, "kind": "import"})])
                else:
                    st.add_features("point", [(QgsGeometry.fromPointXY(QgsPointXY(x, y)),
                                               {"cad_layer": layer, "color": col, "marker": 2, "size": 2.0})
                                              for x, y, _t in pts])
                th = self.plugin.settings.text_mm * self.plugin.settings.scale / 1000.0
                txt = [(QgsGeometry.fromPointXY(QgsPointXY(x, y)),
                        {"cad_layer": layer, "color": col, "text": t, "height": th, "angle": 0.0, "anchor": 1,
                         "font": "MS ゴシック"}) for x, y, t in pts if t]
                if txt:
                    st.add_features("text", txt)
        except Exception as ex:
            try:
                self.mgr.remove_import(self.sd, st)
            except Exception:
                pass
            QMessageBox.warning(self, "CSV", "取り込めませんでした: %s" % ex)
            return
        self.result_msg = "「%s」に %d %s取り込みました" % (layer, len(pts), "点を" if self.r_pt.isChecked() else "点を線でつないで")
        self.accept()

    def done(self, r):
        self._end_pick()
        self.rb_ln.reset(CP.GT_LINE)
        self.rb_pt.reset(CP.GT_POINT)
        super(CsvSectionDialog, self).done(r)
