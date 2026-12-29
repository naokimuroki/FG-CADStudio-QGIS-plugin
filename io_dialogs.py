# -*- coding: utf-8 -*-
"""
FG CAD Studio - CADファイルの読込・書出しダイアログ
"""
import math
import os
import uuid

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QLineEdit, QPushButton,
                                 QFileDialog, QComboBox, QDoubleSpinBox, QCheckBox, QLabel, QDialogButtonBox,
                                 QListWidget, QListWidgetItem, QMessageBox, QGroupBox, QRadioButton,
                                 QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView)
from qgis.core import QgsProject, QgsVectorLayer, QgsRectangle, QgsWkbTypes

from .core import geom as G
from .core import dxf_io, sxf_io
from .core.cadmodel import Entity, Drawing
from .core.sxf_io import PAPER_SIZES, PAPER_CODE
from .convert import drawing_to_store, layers_to_drawing, extra_to_drawing, label_spec
from .store import CadStore, KINDS_2D
from . import compat as _CP
CP_GT = {"point": _CP.GT_POINT, "line": _CP.GT_LINE, "poly": _CP.GT_POLY}


def _dbl(v, lo, hi, dec):
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(dec)
    s.setValue(v)
    return s


WHITE = ((255, 255, 255), (254, 254, 254), (255, 255, 254), (254, 255, 255))


def foreground_to_black(dw):
    """白（DXF の色番号7・255、SXF の白など、CAD で「背景と反対の前景色」として使う白）を黒にする。
    黒い画面の CAD では白で見えるが、QGIS の白い地図の上では見えなくなる（文字・枠・凡例が消えたように見える）ため"""
    n = 0
    for e in dw.entities:
        if e.color is not None and tuple(e.color[:3]) in WHITE:
            e.color = (0, 0, 0)
            n += 1
    for k, c in list(dw.layer_color.items()):
        if c is not None and tuple(c[:3]) in WHITE:
            dw.layer_color[k] = (0, 0, 0)
    rep = dw.meta.setdefault("report", {})
    rep["white"] = rep.get("white", 0) + n
    return n


def apply_poly_widths(dw, k, scale):
    """幅付きポリライン（DXF の 40/41/43）の幅を、用紙上の線幅（mm）にする。k: 図面の単位 → m"""
    for e in dw.entities:
        pw = e.attrs.pop("pwidth", None) if e.attrs else None
        if pw:
            mm = pw * k * 1000.0 / float(scale or 1.0)
            e.width = round(max(0.13, min(mm, 5.0)), 3)


def read_cad_file(path, sfc_mode="paper", include_sheet=True, seg_deg=5.0, include_hidden=False):
    dw = _read_cad_file(path, sfc_mode, include_sheet, seg_deg, include_hidden)
    foreground_to_black(dw)
    return dw


def _read_cad_file(path, sfc_mode="paper", include_sheet=True, seg_deg=5.0, include_hidden=False):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".dxf":
        return dxf_io.read_dxf(path, seg_deg, include_hidden)
    if ext in (".sfc", ".p21"):
        return sxf_io.read_sxf(path, sfc_mode, include_sheet)
    if ext in (".sfz", ".p2z"):
        import zipfile
        import tempfile
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist() if n.lower().endswith((".sfc", ".p21"))]
            if not names:
                raise ValueError("圧縮ファイル内に SFC/P21 がありません")
            tmp = tempfile.mkdtemp()
            z.extract(names[0], tmp)
            return sxf_io.read_sxf(os.path.join(tmp, names[0]), sfc_mode, include_sheet)
    raise ValueError("対応していない形式です: %s" % ext)


def place_drawing(dw, scale=1.0, swap=False, dx=0.0, dy=0.0):
    """縮尺・XY入替・平行移動（円弧を保持）"""
    if swap:
        dw.transform(lambda p: (p[1] * scale + dx, p[0] * scale + dy), scale=scale, rot_deg=-90.0, mirror=True)
    elif scale != 1.0 or dx or dy:
        dw.transform(lambda p: (p[0] * scale + dx, p[1] * scale + dy), scale=scale)
    return dw


PAPER_LIST = ["A0", "A1", "A2", "A3", "A4"]
DXF_UNITS = {1: 0.0254, 2: 0.3048, 4: 0.001, 5: 0.01, 6: 1.0, 7: 1000.0, 14: 0.1}


def dxf_real_factor(dw, paper, scale):
    """DXF の1単位が実寸で何 m かを、用紙サイズと縮尺から判断する。

    CAD図面の描き方（用紙上の mm／実寸の m／実寸の mm など）は図面によって違うが、
    「その用紙にちょうど収まる大きさ」になる描き方は一つに決まるので、それを選ぶ。
    戻り値: (1単位あたりの m, 判断した描き方, 用紙上の大きさ mm (長辺, 短辺))
    """
    bb = dw.bbox()
    if not bb:
        return scale / 1000.0, "用紙上の mm", (0.0, 0.0)
    E1, E2 = max(bb[2] - bb[0], bb[3] - bb[1]), min(bb[2] - bb[0], bb[3] - bb[1])
    _, Lp, Sp = PAPER_SIZES[PAPER_CODE[paper]]
    cands = [("用紙上の mm", scale / 1000.0), ("実寸の m", 1.0), ("実寸の mm", 0.001), ("実寸の cm", 0.01)]
    try:
        u = int(float(dw.meta.get("insunits") or 0))
    except ValueError:
        u = 0
    best = None
    for name, f in cands:
        L = E1 * f * 1000.0 / scale          # 用紙上の長辺 mm
        S = E2 * f * 1000.0 / scale
        ratio = max(L / Lp, S / Sp)            # 1 で用紙いっぱい
        if ratio <= 0:
            continue
        # 用紙いっぱい（0.95）に近いほどよい。はみ出すものは大きく減点
        cost = abs(math.log(ratio / 0.95)) + (2.0 if ratio > 1.1 else 0.0)
        # 単位の情報（$INSUNITS）と合う描き方を少し優先
        if u in DXF_UNITS and abs(DXF_UNITS[u] - f) < 1e-12 and name != "用紙上の mm":
            cost -= 0.2
        if best is None or cost < best[0]:
            best = (cost, name, f, (L, S))
    return best[2], best[1], best[3]


def real_size_factor(dw, path, paper, scale, sxf_real=False):
    """図面を実寸（m）に直す倍率と、その説明"""
    ext = os.path.splitext(path)[1].lower()
    _, Lp, Sp = PAPER_SIZES[PAPER_CODE[paper]]
    if ext in (".sfc", ".p21", ".sfz", ".p2z"):
        if sxf_real:
            return 1.0, "部分図の尺度（1:%g）で実寸にしました" % scale
        return scale / 1000.0, "用紙上の mm を縮尺 1:%g で実寸にしました" % scale
    f, how, (L, S) = dxf_real_factor(dw, paper, scale)
    fit = "%s に収まります" % paper if max(L / Lp, S / Sp) <= 1.1 else "%s より大きくなります。用紙サイズか縮尺を確かめてください" % paper
    return f, "図面は「%s」で描かれていると判断しました（用紙上で 約 %.0f × %.0f mm。%s）" % (how, L, S, fit)


class ImportDialog(QDialog):
    """CAD図面を、用紙サイズと縮尺から実寸（m）にして取り込む。位置・向きは取り込んだあとジオリファレンスで合わせる"""

    def __init__(self, plugin, parent=None, target_store=None):
        super(ImportDialog, self).__init__(parent)
        self.plugin = plugin
        self.target_store = target_store
        self.result_store = None
        self.setWindowTitle("CADファイルを読み込む")
        from .theme import apply as _theme
        _theme(self)
        self.resize(600, 380)
        from qgis.core import QgsSettings
        q = QgsSettings()
        lay = QVBoxLayout(self)
        f = QFormLayout()
        lay.addLayout(f)
        h = QHBoxLayout()
        self.path = QLineEdit()
        self.path.textChanged.connect(self._file_changed)
        b = QPushButton("参照…")
        b.clicked.connect(self._browse)
        h.addWidget(self.path)
        h.addWidget(b)
        f.addRow("ファイル", h)
        self.paper = QComboBox()
        self.paper.addItems(PAPER_LIST)
        self.paper.setCurrentText(str(q.value("fg_cad_studio/import_paper", "A1")))
        self.paper.currentIndexChanged.connect(self._preview)
        f.addRow("用紙サイズ", self.paper)
        self.scale = _dbl(float(q.value("fg_cad_studio/import_scale", 1000.0)), 1, 1e7, 0)
        self.scale.setPrefix("1 : ")
        self.scale.setSingleStep(50)
        self.scale.valueChanged.connect(self._preview)
        f.addRow("縮尺", self.scale)
        tip = QLabel("図面を作った用紙サイズと縮尺から、地図のほかのレイヤ（地理院タイルなど）と同じ実寸（m）で取り込みます。"
                     "位置と向きは、取り込んだあと「ジオリファレンス」で合わせてください。")
        tip.setObjectName("tip")
        tip.setWordWrap(True)
        f.addRow(tip)
        # 読み込み先は1つに決まる：平面図から → 図面ごとの新しいCADレイヤ、断面図から → その断面図
        # （作図データ・ほかの図面に書き足すことはしない。平面と断面の2Dデータは分けて管理する）
        self.dest = QComboBox()
        if target_store is not None:
            self.dest.addItem("この断面図に、取り込みデータとして取り込む（作図データとは別の入れ物。納得したら作図データへ移す）", "target")
        else:
            self.dest.addItem("新規のCADレイヤとして取り込む（図面ごとに別のレイヤ。あとでジオリファレンスできます）", "new")
        self.dest.setEnabled(False)
        f.addRow("読み込み先", self.dest)
        if target_store is not None:
            sn = QLabel("※ ここでは横と縦を同じ縮尺で、位置も合わせずに取り込みます。断面図の縦の縮尺（例 V 1:500）と"
                        "追加距離・標高を合わせるには、「断面図CADを地図の2点に合わせて取り込む」を使ってください。")
            sn.setObjectName("tip")
            sn.setWordWrap(True)
            f.addRow(sn)
        self.hidden_chk = QCheckBox("非表示・フリーズのレイヤも取り込む（DXF）")
        self.hidden_chk.setToolTip("CADで非表示（OFF）・フリーズにしているレイヤは、CADの画面と同じになるよう既定では取り込みません")
        self.hidden_chk.toggled.connect(self._preview)
        f.addRow(self.hidden_chk)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        lay.addWidget(self.info)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._cache = {}
        self._file_scale = None
        self._preview()

    def _browse(self):
        p, _ = QFileDialog.getOpenFileName(self, "CADファイル", "", "CAD (*.dxf *.sfc *.p21 *.sfz *.p2z);;DXF (*.dxf);;SXF (*.sfc *.p21)")
        if p:
            self.path.setText(p)

    def _raw(self, mode):
        """読み込んだ図面（読み直さないよう覚えておく）"""
        p = self.path.text().strip()
        hid = self.hidden_chk.isChecked()
        key = (p, mode, os.path.getmtime(p), hid)
        if key not in self._cache:
            self._cache[key] = read_cad_file(p, mode, True, include_hidden=hid)
        return self._cache[key]

    def _is_sxf(self):
        return os.path.splitext(self.path.text().strip())[1].lower() in (".sfc", ".p21", ".sfz", ".p2z")

    def _file_changed(self, *a):
        """SXF はファイルに用紙と縮尺が記録されていれば、それを初期値にする"""
        self._file_scale = None
        p = self.path.text().strip()
        if self._is_sxf() and os.path.exists(p):
            try:
                dw = self._raw("paper")
                sh = dw.meta.get("sheet") or {}
                t = sh.get("type")
                if isinstance(t, int) and 0 <= t <= 4:
                    self.paper.setCurrentText(PAPER_LIST[t])
                elif str(sh.get("paper", "")).upper() in PAPER_LIST:
                    self.paper.setCurrentText(str(sh["paper"]).upper())
                if not dw.meta.get("file_scale"):
                    real = self._raw("real")
                    ps = real.meta.get("partial_scales") or []
                    if ps and not real.meta.get("no_partial"):
                        self._file_scale = float(ps[0])
                else:
                    self._file_scale = float(dw.meta["file_scale"])
                if self._file_scale:
                    self.scale.setValue(self._file_scale)
            except Exception:
                pass
        self._preview()

    def _read(self):
        """実寸（m）に直した図面と説明"""
        import copy
        p = self.path.text().strip()
        paper, scale = self.paper.currentText(), self.scale.value()
        sxf_real = False
        if self._is_sxf():
            # 部分図の尺度とおなじ縮尺なら、部分図の実座標をそのまま使う（部分図ごとに尺度が違っても正しい）
            real = None
            if self._file_scale and abs(self._file_scale - scale) < 1e-6:
                real = self._raw("real")
                sxf_real = not real.meta.get("no_partial")
            dw = copy.deepcopy(real if sxf_real else self._raw("paper"))
        else:
            dw = copy.deepcopy(self._raw("paper"))
        k, how = real_size_factor(dw, p, paper, scale, sxf_real)
        apply_poly_widths(dw, k, scale)
        place_drawing(dw, k)
        return dw, how

    def _preview(self, *a):
        p = self.path.text().strip()
        if not p or not os.path.exists(p):
            self.info.setText("")
            return
        try:
            dw, how = self._read()
            bb = dw.bbox()
            t = ("%s。読み込む大きさ: 約 %.1f m × %.1f m（%d 要素）" % (
                how, bb[2] - bb[0], bb[3] - bb[1], len(dw.entities)) if bb else how)
            rep = dxf_io.report_text(dw)
            if rep:
                t += "\n" + "\n".join(rep)
            self.info.setText(t)
        except Exception as ex:
            self.info.setText("読めません: %s" % ex)

    def _ok(self):
        p = self.path.text().strip()
        if not os.path.exists(p):
            QMessageBox.warning(self, "読込", "ファイルがありません")
            return
        try:
            from qgis.core import QgsSettings
            QgsSettings().setValue("fg_cad_studio/import_paper", self.paper.currentText())
            QgsSettings().setValue("fg_cad_studio/import_scale", self.scale.value())
            dw, how = self._read()
            d = self.dest.currentData()
            if d == "target":
                store = self.target_store
                if callable(store):        # 断面図：ファイルごとに取り込みデータの入れ物を作る
                    store = store(os.path.splitext(os.path.basename(p))[0])
            else:
                name = self.plugin.unique_title(os.path.splitext(os.path.basename(p))[0])   # 選んだファイルの名前のまま
                sid = uuid.uuid4().hex[:6]
                store = CadStore(self.plugin.import_gpkg(name), space="import_" + sid, title=name, crs=self.plugin.target_crs(),
                                 kinds=KINDS_2D, prefix="imp_%s" % sid, group_path=["FG CAD", name])
                self.plugin.import_stores.append(store)
            with store.tagging(os.path.basename(p)):      # 取り込んだデータを1つのまとまりとして扱えるように
                counts = drawing_to_store(dw, store)
            self.result_store = store
            msg = "読み込みました: 線 %d / 点 %d / 文字 %d\n%s" % (
                counts.get("line", 0), counts.get("point", 0), counts.get("text", 0), how)
            un = dw.meta.get("unsupported") or {}
            if un:
                msg += "\n未対応の要素: " + ", ".join("%s×%d" % kv for kv in un.items())
            rep = dxf_io.report_text(dw)
            if rep:
                msg += "\n" + "\n".join(rep)
            elif dw.meta.get("warnings"):
                msg += "\n注意: " + "; ".join(dw.meta["warnings"][:5])
            if d == "new":
                msg += "\n位置と向きは「ジオリファレンス」で合わせてください。"
            QMessageBox.information(self, "読込", msg)
            if d != "target":
                bb = dw.bbox()
                if bb:
                    r = QgsRectangle(*bb)
                    r.scale(1.1)
                    self.plugin.iface.mapCanvas().setExtent(r)
                    self.plugin.iface.mapCanvas().refresh()
            self.accept()
        except Exception as ex:
            import traceback
            traceback.print_exc()
            QMessageBox.warning(self, "読込", "読み込めませんでした: %s" % ex)


# ================================================================ 書出し
def auto_paper(w_mm, h_mm, margin=20.0):
    for code in (4, 3, 2, 1, 0):
        _, L, S = PAPER_SIZES[code]
        if w_mm + 2 * margin <= L and h_mm + 2 * margin <= S:
            return PAPER_SIZES[code][0], 1
        if w_mm + 2 * margin <= S and h_mm + 2 * margin <= L:
            return PAPER_SIZES[code][0], 0
    return "FREE", 1


def sheet_frame(sw, sh, margin=10.0):
    return [Entity("line", pts=[(margin, margin), (sw - margin, margin), (sw - margin, sh - margin),
                                (margin, sh - margin), (margin, margin)], layer="図枠", width=0.7)]


class ExportDialog(QDialog):
    def __init__(self, plugin, parent=None, store=None, section=None):
        super(ExportDialog, self).__init__(parent)
        self.plugin = plugin
        self.store = store or plugin.plan_store()
        self.section = section
        self.setWindowTitle("CADファイルに書き出す" + ("（断面 %s）" % section.name if section else ""))
        from .theme import apply as _theme
        _theme(self)
        self.resize(820, 760)
        lay = QVBoxLayout(self)
        lay.setSpacing(6)
        from qgis.PyQt.QtWidgets import QGridLayout
        g = QGridLayout()
        g.setHorizontalSpacing(8)
        g.setVerticalSpacing(4)
        lay.addLayout(g)
        self.fmt = QComboBox()
        self.fmt.addItems(["DXF（R12, Shift_JIS）", "SFC（SXF Ver.3.1 フィーチャコメント）", "P21（SXF / STEP AP202・試験的）"])
        self.fmt.currentIndexChanged.connect(self._fmt)
        g.addWidget(QLabel("形式"), 0, 0)
        g.addWidget(self.fmt, 0, 1, 1, 3)
        h = QHBoxLayout()
        self.path = QLineEdit()
        b = QPushButton("参照…")
        b.clicked.connect(self._browse)
        h.addWidget(self.path)
        h.addWidget(b)
        g.addWidget(QLabel("出力ファイル"), 1, 0)
        g.addLayout(h, 1, 1, 1, 3)
        # DXF
        self.dxf_unit = QComboBox()
        self.dxf_unit.addItems(["m（地図単位のまま・実座標）", "mm（×1000・実座標）", "用紙mm（縮尺を掛けて配置）"])
        g.addWidget(QLabel("DXFの単位"), 2, 0)
        g.addWidget(self.dxf_unit, 2, 1)
        self.z_chk = QCheckBox("3D線のZ値を出力（DXFのみ）")
        self.z_chk.setChecked(True)
        g.addWidget(self.z_chk, 2, 2, 1, 2)
        # SXF
        self.scale = _dbl(plugin.settings.scale, 1, 1e7, 0)
        self.scale.setPrefix("1 : ")
        g.addWidget(QLabel("尺度"), 3, 0)
        g.addWidget(self.scale, 3, 1)
        self.name = QLineEdit(section.name if section else "平面図")
        g.addWidget(QLabel("図面名"), 3, 2)
        g.addWidget(self.name, 3, 3)
        self.paper = QComboBox()
        self.paper.addItems(["自動", "A0", "A1", "A2", "A3", "A4"])
        self.orient = QComboBox()
        self.orient.addItems(["横", "縦"])
        g.addWidget(QLabel("用紙"), 4, 0)
        g.addWidget(self.paper, 4, 1)
        g.addWidget(QLabel("向き"), 4, 2)
        g.addWidget(self.orient, 4, 3)
        self.frame_chk = QCheckBox("図枠（用紙の内側10mm）を描く")
        self.frame_chk.setChecked(True)
        g.addWidget(self.frame_chk, 5, 0, 1, 2)
        self.real_chk = QCheckBox("実座標を保つ（SXFで座標値を読み取れる）")
        self.real_chk.setToolTip("部分図の原点＝座標原点にします")
        self.real_chk.setChecked(section is None)
        g.addWidget(self.real_chk, 5, 2, 1, 2)
        self.sel_chk = QCheckBox("選択地物のみ（選択があるレイヤ）")
        g.addWidget(self.sel_chk, 6, 0, 1, 4)
        g.setColumnStretch(1, 1)
        g.setColumnStretch(3, 1)
        # ---- 出力するデータ（作図データ・取り込んだ図面・QGIS のレイヤ）
        gb = QGroupBox("出力するデータ（統合する／無視する）")
        gl = QVBoxLayout(gb)
        self.src_tbl = QTableWidget(0, 5)
        self.src_tbl.setHorizontalHeaderLabels(["出力", "データ", "種類・件数", "CADレイヤ名", "文字にする"])
        hh = self.src_tbl.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Interactive)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        self.src_tbl.verticalHeader().setVisible(False)
        self.src_tbl.setSelectionMode(QAbstractItemView.NoSelection)
        self.src_tbl.setMinimumHeight(190)
        gl.addWidget(self.src_tbl, 1)
        self.rows = []
        self._fill_sources()
        for c, w in ((0, 96), (2, 150), (3, 190), (4, 140)):
            self.src_tbl.setColumnWidth(c, w)
        # 書き出すファイルの中では、いつも「統合する」にしたデータを1つの図面にまとめる（元のデータは変えない）。
        # チェックを入れたときだけ、作図データ（元のデータ）も変わる
        self.m_store = QCheckBox("作図データも統合する（ファイル出力に合わせ、取込CADとGIS作図を統合する）")
        self.m_store.setChecked(False)
        self.m_store.setToolTip("チェックなし：書き出すファイルの中だけでまとめ、作図データ・取り込みデータは変えません。\n"
                                "チェックあり：「統合する」にしたデータを作図データにも取り込み、あとで CAD として編集できるようにします"
                                "（作図データが変わります）。")
        gl.addWidget(self.m_store)
        tip = QLabel("QGISのレイヤは記号の色・線幅で線・点にし、「CADレイヤ名」のCADレイヤに入れます。CAD図面は属性を持てないため、"
                     "必要な属性は「文字にする」で文字として書き込みます。位置のないデータとラスタは出力できません。")
        tip.setToolTip("・文字は、点は右上、線は中央、面は内側に置きます。大きさは基本設定の文字の大きさです。\n"
                       "・「作図データも統合する」では、元の属性を作図データの note 欄に JSON で残します。\n"
                       "・SFC/P21 では、作図データを実寸(mm)の部分図として尺度を付けて用紙に配置します。")
        tip.setObjectName("tip")
        tip.setWordWrap(True)
        gl.addWidget(tip)
        lay.addWidget(gb, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("書き出す")
        bb.button(QDialogButtonBox.Cancel).setText("キャンセル")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._fmt(0)

    def _fmt(self, i):
        dxf = i == 0
        self.dxf_unit.setEnabled(dxf)
        self.z_chk.setEnabled(dxf)
        for w in (self.paper, self.orient, self.name, self.real_chk):
            w.setEnabled(not dxf)
        ext = [".dxf", ".sfc", ".p21"][i]
        p = self.path.text()
        if p:
            self.path.setText(os.path.splitext(p)[0] + ext)

    def _browse(self):
        ext = [".dxf", ".sfc", ".p21"][self.fmt.currentIndex()]
        p, _ = QFileDialog.getSaveFileName(self, "出力ファイル", self.path.text() or ("drawing" + ext), "*%s" % ext)
        if p:
            if not p.lower().endswith(ext):
                p += ext
            self.path.setText(p)

    # ------------------------------------------------ 出力するデータの一覧
    def _fill_sources(self):
        """作図データ・取り込んだCAD図面・QGISのベクタレイヤを一覧にする"""
        prj = QgsProject.instance()
        rows = [dict(kind="store", store=self.store, title=self.store.title + "（作図データ）", on=True)]
        if self.section is None:
            for st in self.plugin.import_stores:
                try:
                    st.layers["line"].id()
                except (RuntimeError, KeyError):
                    continue
                if st is self.store:
                    continue
                rows.append(dict(kind="store", store=st, title=st.title + "（CAD図面）", on=False))
            if self.store is not self.plugin.plan_store():
                ps = self.plugin.plan_store()
                rows.insert(1, dict(kind="store", store=ps, title=ps.title + "（作図データ）", on=False))
            root = prj.layerTreeRoot()
            for lyr in prj.mapLayers().values():
                if not isinstance(lyr, QgsVectorLayer) or lyr.customProperty("fgcad/kind") is not None \
                        or lyr.customProperty("fgcad/table") == "cad_sections":
                    continue
                node = root.findLayer(lyr.id())
                rows.append(dict(kind="layer", layer=lyr, title=lyr.name(), on=False,
                                 visible=bool(node and node.isVisible())))
        else:
            # 断面図の取り込みデータ（まだ作図データへ移していないもの）
            for st in self.plugin.sections.imports(self.section):
                rows.append(dict(kind="store", store=st, title=st.title + "（取り込みデータ）", on=False, sec_import=True))
        self.rows = rows
        t = self.src_tbl
        t.setRowCount(len(rows))
        for i, r in enumerate(rows):
            cb = QComboBox()
            cb.addItems(["統合する", "無視する"])
            nm = QComboBox()
            tx = QComboBox()
            if r["kind"] == "store":
                n = r["store"].feature_count()
                info = "CAD %d件" % n
                nm.addItem("元のCADレイヤ名のまま", ("keep", None))
                nm.addItem("図面名「%s」にまとめる" % r["store"].title, ("drawing", r["store"].title))
                tx.addItem("—", None)
                tx.setEnabled(False)
            else:
                lyr = r["layer"]
                gt = lyr.geometryType()
                gname = {CP_GT["point"]: "点", CP_GT["line"]: "線", CP_GT["poly"]: "面"}.get(gt)
                info = "%s %d件" % (gname or "位置なし", lyr.featureCount())
                nm.addItem("レイヤ名「%s」" % lyr.name(), ("layer", lyr.name()))
                tx.addItem("なし", None)
                lab = label_spec(lyr)
                if lab:
                    tx.addItem("表示中のラベル", lab)
                for fld in lyr.fields():
                    nm.addItem("属性「%s」の値" % fld.name(), ("field", fld.name()))
                    tx.addItem("属性「%s」" % fld.name(), '"%s"' % fld.name().replace('"', '""'))
                if gname is None:
                    r["on"] = False
                    cb.setCurrentIndex(1)
                    for w in (cb, nm, tx):
                        w.setEnabled(False)
                    info = "位置がないため出力できません"
                if r.get("visible") and gname:
                    info += "・地図に表示中"
            cb.setCurrentIndex(0 if r["on"] else 1)
            it = QTableWidgetItem(r["title"])
            it.setFlags(Qt.ItemIsEnabled)
            it.setToolTip(r["title"])
            inf = QTableWidgetItem(info)
            inf.setFlags(Qt.ItemIsEnabled)
            inf.setToolTip(info)
            t.setCellWidget(i, 0, cb)
            t.setItem(i, 1, it)
            t.setItem(i, 2, inf)
            t.setCellWidget(i, 3, nm)
            t.setCellWidget(i, 4, tx)
            r["w"] = (cb, nm, tx)

    def chosen(self):
        """[(行, 名前の付け方, 文字にする式)]（「統合する」の行だけ）"""
        out = []
        for r in self.rows:
            cb, nm, tx = r["w"]
            if cb.isEnabled() and cb.currentIndex() == 0:
                out.append((r, nm.currentData(), tx.currentData()))
        return out

    def ignored_visible(self):
        """地図に表示中なのに「無視する」にしたデータ"""
        out = []
        for r in self.rows:
            cb, nm, tx = r["w"]
            if not cb.isEnabled() or cb.currentIndex() == 0:
                continue
            if r["kind"] == "layer" and r.get("visible"):
                out.append(r["title"])
            elif r["kind"] == "store" and r.get("sec_import"):
                if r["store"].feature_count():
                    out.append(r["title"])
            elif r["kind"] == "store":
                try:
                    root = QgsProject.instance().layerTreeRoot()
                    if any((root.findLayer(l.id()) and root.findLayer(l.id()).isVisible() and l.featureCount())
                           for l in r["store"].all_layers()):
                        out.append(r["title"])
                except RuntimeError:
                    pass
        return out

    def _items(self, rows):
        items = []
        for r, name, text in rows:
            if r["kind"] == "store":
                for l in r["store"].all_layers():
                    items.append(dict(layer=l, cad=True, name=name, text=None, store=r["store"]))
            else:
                items.append(dict(layer=r["layer"], cad=False, name=name, text=text))
        return items

    def collect(self):
        crs = self.store.crs if self.section is None else None
        use_z = self.fmt.currentIndex() == 0 and self.z_chk.isChecked()
        th = self.plugin.settings.text_mm * float(self.plugin.settings.scale) / 1000.0
        return extra_to_drawing(self._items(self.chosen()), crs, use_z=use_z, selected_only=self.sel_chk.isChecked(),
                                text_height=th, rank=self.order_rank())

    def order_rank(self):
        """CADレイヤの表示順（CADレイヤ一覧の「表示順」）→ 要素の順位。並びを決めていなければ None（取り込み順のまま）"""
        from . import layer_order as LO
        keys = LO.load(self.plugin, self.section)
        if not keys:
            return None
        rk = LO.ranks(keys)

        def rank(it, nm):
            st = it.get("store")
            if st is None or nm is None:
                return -1                 # QGIS のレイヤ（点・ラベルなど）は手前に
            return rk.get(LO.okey(st, nm), -1)
        return rank

    def merge_into_store(self):
        """「作図データも統合する」：作図データ以外の統合するデータを作図データに取り込む → 取り込んだ件数"""
        rows = [x for x in self.chosen() if not (x[0]["kind"] == "store" and x[0]["store"] is self.store)]
        if not rows:
            return 0
        th = self.plugin.settings.text_mm * float(self.plugin.settings.scale) / 1000.0
        dw = extra_to_drawing(self._items(rows), self.store.crs, use_z=True, selected_only=self.sel_chk.isChecked(),
                              text_height=th, keep_attrs=True)
        with self.store.tagging("統合したデータ"):
            res = drawing_to_store(dw, self.store, z=True)
        for r, name, text in rows:     # 取り込んだので、次からは作図データに含まれる
            r["w"][0].setCurrentIndex(1)
        for r in self.rows:
            if r["kind"] == "store" and r["store"] is self.store:
                r["w"][0].setCurrentIndex(0)
        return sum(res.values())

    def _ok(self):
        p = self.path.text().strip()
        if not p:
            QMessageBox.warning(self, "書出し", "出力ファイルを指定してください")
            return
        if not self.chosen():
            QMessageBox.warning(self, "書出し", "「統合する」にしたデータがありません")
            return
        ign = self.ignored_visible()
        if ign:
            r = QMessageBox.question(self, "書出し", "地図に表示中の次のデータは「無視する」になっているため、出力しません。\n\n・%s"
                                     "\n\nこのまま書き出しますか？（「いいえ」で一覧に戻って選び直せます）" % "\n・".join(ign))
            if r != QMessageBox.Yes:
                return
        merged = 0
        try:
            if self.m_store.isChecked():
                others = [x[0]["title"] for x in self.chosen()
                          if not (x[0]["kind"] == "store" and x[0]["store"] is self.store)]
                if others:
                    r = QMessageBox.question(self, "書出し", "次のデータを作図データ（%s）に取り込んでから書き出します。"
                                             "元のデータはそのまま残ります。\n\n・%s\n\nよろしいですか？"
                                             % (self.store.title, "\n・".join(others)))
                    if r != QMessageBox.Yes:
                        return
                    merged = self.merge_into_store()
            dw = self.collect()
            if not dw.entities:
                raise ValueError("出力する要素がありません")
            fill_mode = "hatch"
            if self.fmt.currentIndex() != 0 and any(e.kind == "fill" for e in dw.entities):
                r = QMessageBox.question(
                    self, "書出し", "SFC／P21 では色の塗りつぶしができません。ハッチ線に代替して出力しますか？\n\n"
                    "はい：細かい間隔のハッチ線で、塗りつぶしたように見せます\nいいえ：色塗りは出力しません",
                    QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel, QMessageBox.Yes)
                if r == QMessageBox.Cancel:
                    return
                fill_mode = "hatch" if r == QMessageBox.Yes else "drop"
            msg = export_drawing(dw, p, self.fmt.currentIndex(), self.dxf_unit.currentIndex(), self.scale.value(),
                                 self.paper.currentText(), 1 if self.orient.currentIndex() == 0 else 0,
                                 self.name.text(), self.frame_chk.isChecked(), self.real_chk.isChecked(),
                                 fill_mode=fill_mode)
            if merged:
                msg += "\n作図データに %d 件を取り込みました（平面図タブの「元に戻す」で取り消せます）。" % merged
            QMessageBox.information(self, "書出し", msg)
            self.accept()
        except Exception as ex:
            import traceback
            traceback.print_exc()
            QMessageBox.warning(self, "書出し", "書き出せませんでした: %s" % ex)


def verify_written(path, fmt, n_written, layers):
    """書き出したファイルを読み直して、要素と CADレイヤがそろっているか確かめる → 結果の1行"""
    try:
        if fmt == 0:
            rd = dxf_io.read_dxf(path, include_hidden=True)
        else:
            rd = sxf_io.read_sxf(path, "paper", True)
    except Exception as ex:
        return "読み直しの確認：読めませんでした（%s）" % ex
    n = len(rd.entities)
    got = set(str(e.layer).upper() for e in rd.entities)
    miss = [l for l in layers if str(l).upper() not in got and l != "0"]
    if n >= n_written and not miss:
        return "読み直しの確認：OK（%d 要素を読み戻せました）" % n
    msg = "読み直しの確認：%d 要素中 %d を読み戻しました" % (n_written, n)
    if miss:
        msg += "。読み戻せないCADレイヤ: %s" % "、".join(miss[:5])
    return msg


def export_drawing(dw, path, fmt, dxf_unit, scale, paper, orient, name, frame, keep_real, fill_mode="hatch"):
    msg = _export_drawing(dw, path, fmt, dxf_unit, scale, paper, orient, name, frame, keep_real, fill_mode)
    return msg


def _export_drawing(dw, path, fmt, dxf_unit, scale, paper, orient, name, frame, keep_real, fill_mode="hatch"):
    from .core import cadsafe
    # CAD に渡す前の点検・整形（楕円・スプラインの折線化、壊れた要素・Shift_JIS に無い文字・レイヤ名など）
    fixes = cadsafe.prepare(dw, encoding="cp932")
    fix_txt = ("\nCAD向けに整えた内容: " + " / ".join(cadsafe.summary(fixes))) if fixes else ""
    used_layers = sorted(set(e.layer for e in dw.entities))
    n = len(dw.entities)
    if fmt == 0:
        if dxf_unit == 1:
            dw.transform(lambda p: (p[0] * 1000.0, p[1] * 1000.0), scale=1000.0)
            for e in dw.entities:
                if e.kind == "line":
                    e.pts = [(q[0], q[1]) + tuple(v * 1000.0 for v in q[2:3]) for q in e.pts]
        elif dxf_unit == 2:
            bb = dw.bbox()
            k = 1000.0 / scale
            dw.transform(lambda p: ((p[0] - bb[0]) * k + 20, (p[1] - bb[1]) * k + 20), scale=k)
        dw.meta["ltscale"] = 1.0 if dxf_unit == 2 else scale / 1000.0 * (1000.0 if dxf_unit == 1 else 1.0)
        # 単位（読み込み時の判定用）: 実寸 m=6, 実寸 mm=4。用紙上の mm は実寸ではないので書かない
        dw.meta["insunits"] = {0: 6, 1: 4}.get(dxf_unit)
        dxf_io.write_dxf(dw, path)
        return "DXF を書き出しました（%d 要素）\n%s%s\n%s" % (n, path, fix_txt, verify_written(path, 0, n, used_layers))
    # SXF：塗りつぶし（色塗りの面）は書けないので、密なハッチ線に代える（または出力しない）
    from .core.fillgeom import fills_to_lines, drop_fills, DENSE_MM
    if fill_mode == "hatch":
        dw.entities, n_fill = fills_to_lines(dw.entities, DENSE_MM * float(scale) / 1000.0)
        if n_fill:
            fix_txt += "\n色塗り %d 面を、間隔 %.2f mm のハッチ線で塗りつぶしたように出力しました" % (n_fill, DENSE_MM)
    else:
        dw.entities, n_fill = drop_fills(dw.entities)
        if n_fill:
            fix_txt += "\n注意: 色塗り %d 面は出力していません（SFC/P21 は塗りつぶしができないため）" % n_fill
    n = len(dw.entities)
    bb = dw.bbox() or (0, 0, 1, 1)
    ratio = 1.0 / scale
    wmm, hmm = (bb[2] - bb[0]) * 1000 * ratio, (bb[3] - bb[1]) * 1000 * ratio
    if paper == "自動":
        paper, orient = auto_paper(wmm, hmm)
    if paper == "FREE":
        sw, sh = wmm + 60, hmm + 60
    else:
        _, L, S = PAPER_SIZES[PAPER_CODE[paper]]
        sw, sh = (L, S) if orient == 1 else (S, L)
    cx, cy = (bb[0] + bb[2]) / 2 * 1000, (bb[1] + bb[3]) / 2 * 1000
    if keep_real:
        place = (sw / 2 - cx * ratio, sh / 2 - cy * ratio)
        part, _ = sxf_io.prepare_partial(dw, scale, paper if paper != "FREE" else "A1", orient, name=name, place=place)
    else:
        # 原点を図形の左下に寄せる（座標値は相対）
        ox, oy = bb[0], bb[1]
        dw.transform(lambda p: (p[0] - ox, p[1] - oy))
        place = (sw / 2 - (bb[2] - bb[0]) / 2 * 1000 * ratio, sh / 2 - (bb[3] - bb[1]) / 2 * 1000 * ratio)
        part, _ = sxf_io.prepare_partial(dw, scale, "A1", orient, name=name, place=place)
    sheet = {"name": name or "sheet1", "paper": paper, "orient": orient, "w": sw, "h": sh}
    sheet_ents = sheet_frame(sw, sh) if frame else []
    if fmt == 1:
        sxf_io.write_sfc(path, sheet_entities=sheet_ents, partials=[part], sheet=sheet)
    else:
        # P21 は用紙座標に展開して書出し
        rd = sxf_io.SfcReader()
        flat = []
        for e in part["entities"]:
            e2 = sxf_io._clone(e)
            px, py, r = part["x"], part["y"], part["ratio"]
            e2.transform(lambda q: (px + q[0] * r, py + q[1] * r), scale=r)
            flat.append(e2)
        sheet["scale"] = scale
        sxf_io.write_p21(path, sheet_ents + flat, sheet=sheet)
    return "%s を書き出しました（%d 要素, 用紙 %s, 尺度 1/%g）\n%s%s\n%s" % (
        "SFC" if fmt == 1 else "P21", n, paper if paper != "FREE" else "自由(%.0f×%.0f)" % (sw, sh), scale, path,
        fix_txt, verify_written(path, fmt, n, used_layers))
