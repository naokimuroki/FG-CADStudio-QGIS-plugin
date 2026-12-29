# -*- coding: utf-8 -*-
"""
FG CAD Studio - ユーザ取込みの模様（CADで描いた模様1枚を取り込み、敷き詰めて使う）

模様はプロジェクトに依らず使えるよう、QGIS のユーザ設定フォルダ（…/fg_cad_studio/patterns/名前.json）に保存する。
模様の座標は用紙上の mm。作図縮尺に合わせて実寸にする（地質模様と同じ考え方）。
"""
import json
import os
import re

from qgis.PyQt.QtWidgets import (QDialog, QFormLayout, QLineEdit, QPushButton, QHBoxLayout, QDoubleSpinBox,
                                 QCheckBox, QLabel, QDialogButtonBox, QFileDialog, QMessageBox)
from qgis.core import QgsApplication

from .core import geom as G


def lib_dir():
    d = os.path.join(QgsApplication.qgisSettingsDirPath(), "fg_cad_studio", "patterns")
    os.makedirs(d, exist_ok=True)
    return d


def _fname(name):
    return os.path.join(lib_dir(), re.sub(r'[\\/:*?"<>|]', "_", name) + ".json")


def names():
    try:
        out = []
        for f in sorted(os.listdir(lib_dir())):
            if f.endswith(".json"):
                try:
                    with open(os.path.join(lib_dir(), f), encoding="utf-8") as fp:
                        out.append(json.load(fp).get("name") or f[:-5])
                except (OSError, ValueError):
                    continue
        return out
    except OSError:
        return []


def load(name):
    try:
        with open(_fname(name), encoding="utf-8") as fp:
            return json.load(fp)
    except (OSError, ValueError):
        return None


def save(pat):
    with open(_fname(pat["name"]), "w", encoding="utf-8") as fp:
        json.dump(pat, fp, ensure_ascii=False)


def remove(name):
    try:
        os.remove(_fname(name))
        return True
    except OSError:
        return False


def _is_frame(pts, bb, tol):
    """図面全体の外接四角形と同じ四角形（模様1枚の区切り）か"""
    if len(pts) < 4:
        return False
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    if abs(min(xs) - bb[0]) > tol or abs(max(xs) - bb[2]) > tol or abs(min(ys) - bb[1]) > tol or abs(max(ys) - bb[3]) > tol:
        return False
    return all((abs(p[0] - bb[0]) <= tol or abs(p[0] - bb[2]) <= tol) and
               (abs(p[1] - bb[1]) <= tol or abs(p[1] - bb[3]) <= tol) for p in pts)


def from_drawing(dw, name, unit_mm=1.0, frame=True, w=None, h=None, shift=0.0, rows=1, cols=1):
    """読み込んだ CAD 図面 → 模様（用紙上の mm）。frame=True なら外接四角形を模様1枚の大きさに使い、線としては描かない。
    rows・cols：図面に模様を縦 rows 行 × 横 cols 列 並べて描いたとき、その1つ分（左下）を模様1枚として使う。
    shift：段（行）ごとに横へずらす量（模様1枚の幅に対する割合。0 ならずらさない）"""
    lines = []
    skipped = 0
    for e in dw.entities:
        if e.kind in ("text", "point"):
            skipped += 1
            continue
        pts = [(p[0] * unit_mm, p[1] * unit_mm) for p in e.polyline(5.0)]
        if len(pts) >= 2:
            lines.append(pts)
    if not lines:
        raise ValueError("模様にできる線がありません（文字・点は使えません）")
    xs = [p[0] for l in lines for p in l]
    ys = [p[1] for l in lines for p in l]
    bb = (min(xs), min(ys), max(xs), max(ys))
    tol = max(bb[2] - bb[0], bb[3] - bb[1]) * 1e-6 + 1e-9
    has_frame = any(_is_frame(l, bb, tol) for l in lines)
    if frame and has_frame:
        lines = [l for l in lines if not _is_frame(l, bb, tol)]
    lines = [[(p[0] - bb[0], p[1] - bb[1]) for p in l] for l in lines]
    rows, cols = max(1, int(rows or 1)), max(1, int(cols or 1))
    pw = float(w) if w else (bb[2] - bb[0]) / cols
    ph = float(h) if h else (bb[3] - bb[1]) / rows
    if pw <= 0 or ph <= 0:
        raise ValueError("模様の幅・高さが 0 です。模様1枚の大きさを指定してください")
    if rows > 1 or cols > 1:
        # 並べて描いた模様のうち、左下の1つ分だけを切り出す（はみ出した部分は隣の模様が受け持つ）
        from .core.hatch import clip_polyline
        cell = [[(0.0, 0.0), (pw, 0.0), (pw, ph), (0.0, ph), (0.0, 0.0)]]
        cut = []
        for l in lines:
            for piece in clip_polyline(l, cell):
                if len(piece) >= 2:
                    cut.append(piece)
        lines = cut
        if not lines:
            raise ValueError("左下の1つ分に線がありません。行・列の数を確かめてください")
    return {"name": name, "w": pw, "h": ph, "shift": float(shift), "lines": lines, "rows": rows, "cols": cols,
            "frame": bool(frame and has_frame), "skipped": skipped}


class ImportPatternDialog(QDialog):
    """CADファイルから模様を取り込む"""

    def __init__(self, parent=None):
        super(ImportPatternDialog, self).__init__(parent)
        self.setWindowTitle("模様を取り込む（ユーザ取込み）")
        from .theme import apply as _theme
        _theme(self)
        self.resize(580, 420)
        self.dw = None
        self.result = None
        f = QFormLayout(self)
        tip = QLabel("CADで模様を1枚分（繰り返しの1単位）描いた DXF / SFC / P21 を選びます。用紙上の mm で描いてください。"
                     "いちばん外側に四角形を描いておくと、それを模様1枚の大きさとして使います（四角形は描きません）。")
        tip.setObjectName("tip")
        tip.setWordWrap(True)
        f.addRow(tip)
        h = QHBoxLayout()
        self.path = QLineEdit()
        b = QPushButton("参照…")
        b.clicked.connect(self._browse)
        h.addWidget(self.path)
        h.addWidget(b)
        f.addRow("ファイル", h)
        self.name = QLineEdit()
        f.addRow("模様の名前", self.name)
        self.unit = QDoubleSpinBox()
        self.unit.setRange(0.0001, 100000)
        self.unit.setDecimals(4)
        self.unit.setValue(1.0)
        self.unit.setSuffix(" mm")
        self.unit.setToolTip("図面の1単位が用紙上で何 mm か（mm で描いたなら 1、m で描いた原寸の 1/100 なら 10 など）")
        f.addRow("図面の1単位＝用紙上", self.unit)
        self.frame = QCheckBox("外側の四角形を模様1枚の大きさにする（四角形は描かない）")
        self.frame.setChecked(True)
        f.addRow(self.frame)
        self.w = QDoubleSpinBox()
        self.h = QDoubleSpinBox()
        for sp in (self.w, self.h):
            sp.setRange(0.0, 10000)
            sp.setDecimals(3)
            sp.setSuffix(" mm")
            sp.setSpecialValueText("自動（図面の大きさ）")
        f.addRow("模様1枚の幅", self.w)
        f.addRow("模様1枚の高さ", self.h)
        from qgis.PyQt.QtWidgets import QSpinBox
        hr = QHBoxLayout()
        self.rows = QSpinBox()
        self.cols = QSpinBox()
        for sp, suf in ((self.rows, " 行"), (self.cols, " 列")):
            sp.setRange(1, 50)
            sp.setValue(1)
            sp.setSuffix(suf)
        hr.addWidget(QLabel("縦"))
        hr.addWidget(self.rows)
        hr.addWidget(QLabel("× 横"))
        hr.addWidget(self.cols)
        hr.addStretch(1)
        self.rows.setToolTip("図面に模様を何行・何列並べて描いたか。2行以上・2列以上なら、左下の1つ分を模様1枚として使います")
        f.addRow("図面の模様の並び", hr)
        hs = QHBoxLayout()
        self.shift_chk = QCheckBox("段（行）ごとに横へずらす")
        self.shift = QDoubleSpinBox()
        self.shift.setRange(0.0, 0.99)
        self.shift.setDecimals(2)
        self.shift.setSingleStep(0.25)
        self.shift.setValue(0.5)
        self.shift.setSuffix(" × 幅")
        self.shift.setToolTip("段ごとに横へずらす量（模様1枚の幅に対する割合。レンガ積みのように半分ずらすなら 0.5）")
        self.shift.setEnabled(False)
        self.shift_chk.toggled.connect(self.shift.setEnabled)
        hs.addWidget(self.shift_chk)
        hs.addWidget(self.shift)
        hs.addStretch(1)
        f.addRow("段のずらし", hs)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        f.addRow(self.info)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("取り込む")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        f.addRow(bb)
        self.path.textChanged.connect(self._load)

    def _browse(self):
        p, _ = QFileDialog.getOpenFileName(self, "模様のCADファイル", "", "CAD (*.dxf *.sfc *.p21 *.sfz *.p2z)")
        if p:
            self.path.setText(p)

    def _load(self, *a):
        p = self.path.text().strip()
        self.dw = None
        if not p or not os.path.exists(p):
            self.info.setText("")
            return
        try:
            from .io_dialogs import read_cad_file
            self.dw = read_cad_file(p)
            if not self.name.text().strip():
                self.name.setText(os.path.splitext(os.path.basename(p))[0])
            bb = self.dw.bbox()
            self.info.setText("読み込み：%d 要素、大きさ %.3g × %.3g（図面の単位）" %
                              (len(self.dw.entities), bb[2] - bb[0], bb[3] - bb[1]) if bb else "要素がありません")
        except Exception as ex:
            self.info.setText("読めませんでした：%s" % ex)

    def _ok(self):
        if self.dw is None:
            self._load()
        if self.dw is None:
            QMessageBox.warning(self, "模様", "模様のファイルを選んでください")
            return
        name = self.name.text().strip()
        if not name:
            QMessageBox.warning(self, "模様", "模様の名前を入れてください")
            return
        if name in names() and QMessageBox.question(self, "模様", "「%s」は既にあります。置き換えますか？" % name) \
                != QMessageBox.Yes:
            return
        try:
            pat = from_drawing(self.dw, name, self.unit.value(), self.frame.isChecked(),
                               self.w.value() or None, self.h.value() or None,
                               self.shift.value() if self.shift_chk.isChecked() else 0.0,
                               self.rows.value(), self.cols.value())
        except ValueError as ex:
            QMessageBox.warning(self, "模様", str(ex))
            return
        save(pat)
        self.result = pat
        self.accept()
