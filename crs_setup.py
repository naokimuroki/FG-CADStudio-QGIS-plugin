# -*- coding: utf-8 -*-
"""
FG CAD Studio - 作業座標系の選択

プラグインを使い始めるときに、このプロジェクトで作図・断面・CAD読込に使う座標系（作業座標系）を決める。
決めた座標系はプロジェクトに保存して固定し、作図データ（GeoPackage）もこの座標系で作る。
"""
import math
import os
import sqlite3

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QRadioButton, QComboBox,
                                 QDialogButtonBox, QButtonGroup, QFrame)
from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsProject, QgsPointXY, QgsSettings

from .theme import QSS as THEME

ENTRY = ("fg_cad_studio", "work_crs")
S_LAST = "fg_cad_studio/last_work_crs"

# 平面直角座標系（JGD2011）: (系, EPSG, 主な地域, 原点の緯度, 原点の経度)
ZONES = [
    ("I", 6669, "長崎県、鹿児島県の一部", 33.0, 129.5),
    ("II", 6670, "福岡・佐賀・熊本・大分・宮崎・鹿児島県", 33.0, 131.0),
    ("III", 6671, "山口・島根・広島県", 36.0, 132 + 10 / 60.0),
    ("IV", 6672, "香川・愛媛・徳島・高知県", 33.0, 133.5),
    ("V", 6673, "兵庫・鳥取・岡山県", 36.0, 134 + 20 / 60.0),
    ("VI", 6674, "京都・大阪・福井・滋賀・三重・奈良・和歌山", 36.0, 136.0),
    ("VII", 6675, "石川・富山・岐阜・愛知県", 36.0, 137 + 10 / 60.0),
    ("VIII", 6676, "新潟・長野・山梨・静岡県", 36.0, 138.5),
    ("IX", 6677, "東京都・福島・栃木・茨城・埼玉・千葉・群馬・神奈川", 36.0, 139 + 50 / 60.0),
    ("X", 6678, "青森・秋田・山形・岩手・宮城県", 40.0, 140 + 50 / 60.0),
    ("XI", 6679, "北海道（小樽・函館など西部）", 44.0, 140.25),
    ("XII", 6680, "北海道（札幌・旭川など中央部）", 44.0, 142.25),
    ("XIII", 6681, "北海道（網走・釧路など東部）", 44.0, 144.25),
    ("XIV", 6682, "東京都（小笠原諸島の一部）", 26.0, 142.0),
    ("XV", 6683, "沖縄県（沖縄本島など）", 26.0, 127.5),
    ("XVI", 6684, "沖縄県（宮古・八重山）", 26.0, 124.0),
    ("XVII", 6685, "沖縄県（大東諸島）", 26.0, 131.0),
    ("XVIII", 6686, "東京都（沖ノ鳥島）", 20.0, 136.0),
    ("XIX", 6687, "東京都（南鳥島）", 26.0, 154.0),
]
ZONE_EPSG = {"EPSG:%d" % z[1]: z for z in ZONES}


def crs_text(crs):
    """表示用の短い名前（例：EPSG:6675 平面直角 第VII系）"""
    if crs is None or not crs.isValid():
        return "（未設定）"
    z = ZONE_EPSG.get(crs.authid())
    if z:
        return "%s 平面直角 第%s系" % (crs.authid(), z[0])
    return "%s %s" % (crs.authid() or "", crs.description())


def read_work_crs(project=None):
    prj = project or QgsProject.instance()
    v, ok = prj.readEntry(*ENTRY, "")
    if not v:
        return None
    c = QgsCoordinateReferenceSystem(v)
    if not c.isValid():
        c = QgsCoordinateReferenceSystem.fromWkt(v)
    return c if c.isValid() else None


def write_work_crs(crs, project=None):
    prj = project or QgsProject.instance()
    prj.writeEntry(ENTRY[0], ENTRY[1], crs.authid() or crs.toWkt())
    QgsSettings().setValue(S_LAST, crs.authid() or crs.toWkt())


def zone_extent(crs):
    """座標系の範囲（適用範囲）をその座標系の矩形で。平面直角座標系なら系の県の範囲。取れなければ None"""
    from qgis.core import QgsRectangle
    try:
        b = crs.bounds()          # 緯度経度
    except Exception:
        b = None
    z = ZONE_EPSG.get(crs.authid())
    if (b is None or b.isEmpty()) and z:
        b = QgsRectangle(z[4] - 1.0, z[3] - 1.0, z[4] + 1.0, z[3] + 1.0)
    if b is None or b.isEmpty():
        return None
    try:
        tr = QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:4326"), crs, QgsProject.instance())
        r = tr.transformBoundingBox(b)
    except Exception:
        return None
    if r.isEmpty() or not all(math.isfinite(v) for v in (r.xMinimum(), r.yMinimum(), r.xMaximum(), r.yMaximum())):
        return None
    return r


def needs_jump(canvas, crs):
    """今の地図の表示が、座標系の範囲から外れている・広すぎる（地球全体など）なら True"""
    from qgis.core import QgsRectangle
    try:
        b = crs.bounds()
        ext = canvas.extent()
        src = canvas.mapSettings().destinationCrs()
        tr = QgsCoordinateTransform(src, QgsCoordinateReferenceSystem("EPSG:4326"), QgsProject.instance())
        ll = tr.transformBoundingBox(ext)
    except Exception:
        return True
    if b is None or b.isEmpty():
        return False
    if not all(math.isfinite(v) for v in (ll.xMinimum(), ll.yMinimum(), ll.xMaximum(), ll.yMaximum())):
        return True
    c = ll.center()
    big = QgsRectangle(b.xMinimum() - 0.5, b.yMinimum() - 0.5, b.xMaximum() + 0.5, b.yMaximum() + 0.5)
    if not big.contains(c):
        return True
    # 範囲の3倍より広く見ているとき（地球全体・日本全体など）
    return ll.width() > max(3.0 * b.width(), 1.0) or ll.height() > max(3.0 * b.height(), 1.0)


def gpkg_crs(path):
    """作図データ（GPKG）の地物テーブルの座標系（最初に見つかったもの）"""
    if not path or not os.path.exists(path):
        return None
    try:
        con = sqlite3.connect(path)
        try:
            r = con.execute("SELECT s.organization, s.organization_coordsys_id, s.definition "
                            "FROM gpkg_geometry_columns g JOIN gpkg_spatial_ref_sys s ON g.srs_id = s.srs_id "
                            "WHERE g.table_name LIKE 'cad_%' LIMIT 1").fetchone()
        finally:
            con.close()
    except Exception:
        return None
    if not r:
        return None
    c = QgsCoordinateReferenceSystem("%s:%s" % (r[0], r[1])) if r[0] else QgsCoordinateReferenceSystem()
    if not c.isValid() and r[2]:
        c = QgsCoordinateReferenceSystem.fromWkt(r[2])
    return c if c.isValid() else None


def guess_zone(canvas):
    """地図の中心に近い平面直角座標系（原点との距離で推定）"""
    try:
        ext = canvas.extent()
        src = canvas.mapSettings().destinationCrs()
        tr = QgsCoordinateTransform(src, QgsCoordinateReferenceSystem("EPSG:4326"), QgsProject.instance())
        ll = tr.transform(QgsPointXY(ext.center()))
        lon, lat = ll.x(), ll.y()
    except Exception:
        return None
    if not (120 < lon < 155 and 18 < lat < 47):
        return None
    best = min(ZONES, key=lambda z: (math.cos(math.radians(lat)) * (lon - z[4])) ** 2 + 0.25 * (lat - z[3]) ** 2)
    return QgsCoordinateReferenceSystem("EPSG:%d" % best[1])


def suggest(plugin):
    """初期値：プロジェクトの座標系（投影座標系なら）→ 作図データの座標系 → 前回の作業座標系 → 地図の位置から推定"""
    prj = QgsProject.instance()
    web = ("EPSG:3857", "EPSG:900913")
    c = prj.crs()
    if c.isValid() and not c.isGeographic() and c.authid() not in web:
        return c, "プロジェクトの座標系"
    d = gpkg_crs(plugin.gpkg_path())
    if d is not None and not d.isGeographic() and d.authid() not in web:
        return d, "作図データの座標系"
    v = QgsSettings().value(S_LAST, "")
    if v:
        c = QgsCoordinateReferenceSystem(v)
        if c.isValid():
            return c, "前回の作業座標系"
    g = guess_zone(plugin.iface.mapCanvas())
    if g is not None:
        return g, "地図の位置から推定"
    return QgsCoordinateReferenceSystem("EPSG:6677"), ""


class WorkCrsDialog(QDialog):
    """作業座標系を選ぶ"""

    def __init__(self, plugin, parent=None, current=None):
        super(WorkCrsDialog, self).__init__(parent)
        self.plugin = plugin
        self.setWindowTitle("FG CAD Studio - 作業する座標系")
        self.setStyleSheet(THEME)
        self.setMinimumWidth(560)
        self.resize(640, 680)
        lay = QVBoxLayout(self)
        h = QLabel("<b>このプロジェクトで作業する座標系を選んでください</b>")
        lay.addWidget(h)
        t = QLabel("作図・断面・CAD図面の読み込みは、すべてこの座標系で行います。決めた座標系はプロジェクトに保存して"
                   "固定し、作図データ（GeoPackage）もこの座標系で作ります。プロジェクトの座標系もこの座標系にします。")
        t.setObjectName("tip")
        t.setWordWrap(True)
        lay.addWidget(t)

        init, why = (current, "現在の作業座標系") if current is not None else suggest(plugin)
        self.grp = QButtonGroup(self)
        self.r_zone = QRadioButton("平面直角座標系（JGD2011）")
        self.r_other = QRadioButton("その他の座標系")
        self.grp.addButton(self.r_zone)
        self.grp.addButton(self.r_other)
        lay.addWidget(self.r_zone)
        self.zone_cb = QComboBox()
        for z in ZONES:
            self.zone_cb.addItem("第%s系（EPSG:%d）　%s" % (z[0], z[1], z[2]), z[1])
        hz = QHBoxLayout()
        hz.addSpacing(22)
        hz.addWidget(self.zone_cb, 1)
        lay.addLayout(hz)
        lay.addWidget(self.r_other)
        from qgis.gui import QgsProjectionSelectionWidget
        self.sel = QgsProjectionSelectionWidget(self)
        ho = QHBoxLayout()
        ho.addSpacing(22)
        ho.addWidget(self.sel, 1)
        lay.addLayout(ho)
        if init is not None and init.authid() in ZONE_EPSG:
            self.r_zone.setChecked(True)
            self.zone_cb.setCurrentIndex(max(0, self.zone_cb.findData(ZONE_EPSG[init.authid()][1])))
            self.sel.setCrs(QgsCoordinateReferenceSystem("EPSG:6677"))
        else:
            self.r_other.setChecked(True)
            self.sel.setCrs(init if init is not None else QgsProject.instance().crs())
        self.r_zone.toggled.connect(self._enable)
        self._enable()
        if why:
            w = QLabel("初期値：%s" % why)
            w.setObjectName("tip")
            lay.addWidget(w)

        # ---- 作図データ（保存先・レイヤ名）
        from qgis.PyQt.QtWidgets import QCheckBox, QGroupBox, QGridLayout, QLineEdit, QPushButton
        gd = QGroupBox("作図データ（作業用の GeoPackage）")
        gl = QGridLayout(gd)
        self.path_ed = QLineEdit(plugin.gpkg_path())
        bp = QPushButton("参照…")
        bp.clicked.connect(self._browse)
        gl.addWidget(QLabel("保存先"), 0, 0)
        gl.addWidget(self.path_ed, 0, 1)
        gl.addWidget(bp, 0, 2)
        self.title_ed = QLineEdit(plugin.plan_title())
        self.title_ed.setPlaceholderText("FG CAD")
        self.title_ed.textChanged.connect(self._title_hint)
        gl.addWidget(QLabel("レイヤ名"), 1, 0)
        gl.addWidget(self.title_ed, 1, 1, 1, 2)
        self.title_lbl = QLabel("")
        self.title_lbl.setObjectName("tip")
        self.title_lbl.setWordWrap(True)
        gl.addWidget(self.title_lbl, 2, 1, 1, 2)
        self._title_hint()
        lay.addWidget(gd)
        self.jump_chk = QCheckBox("選んだ座標系の範囲へ地図を移動する（今の表示が範囲外か、広すぎるとき）")
        self.jump_chk.setToolTip("地球全体を見たまま平面直角座標系に切り替えると、地図の描画が重くなり固まることがあります。"
                                 "平面直角座標系なら、その系の県の範囲を表示します")
        self.jump_chk.setChecked(True)
        lay.addWidget(self.jump_chk)
        d = gpkg_crs(plugin.gpkg_path())
        if d is not None:
            line = QFrame()
            line.setFrameShape(QFrame.HLine)
            lay.addWidget(line)
            n = QLabel("作図データ（%s）は今 %s で作られています。違う座標系を選ぶと、地図上の位置を変えずに"
                       "作図データを選んだ座標系に直します。" % (os.path.basename(plugin.gpkg_path()), crs_text(d)))
            n.setObjectName("tip")
            n.setWordWrap(True)
            lay.addWidget(n)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("この座標系で作業する")
        bb.button(QDialogButtonBox.Cancel).setText("キャンセル")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.crs = None

    def _title_hint(self, *a):
        t = self.title_ed.text().strip() or "FG CAD"
        self.title_lbl.setText("レイヤ名: %s_線、%s_点、%s_文字、%s_3D線、%s_3D点、%s_断面線" % ((t,) * 6))

    def _browse(self):
        from qgis.PyQt.QtWidgets import QFileDialog
        p, _ = QFileDialog.getSaveFileName(self, "作図データの保存先（GeoPackage）", self.path_ed.text(),
                                           "GeoPackage (*.gpkg)", options=QFileDialog.DontConfirmOverwrite)
        if p:
            if not p.lower().endswith(".gpkg"):
                p += ".gpkg"
            self.path_ed.setText(p)

    def _enable(self):
        self.zone_cb.setEnabled(self.r_zone.isChecked())
        self.sel.setEnabled(self.r_other.isChecked())

    def selected(self):
        if self.r_zone.isChecked():
            return QgsCoordinateReferenceSystem("EPSG:%d" % self.zone_cb.currentData())
        return self.sel.crs()

    def _ok(self):
        from qgis.PyQt.QtWidgets import QMessageBox
        c = self.selected()
        if not c.isValid():
            QMessageBox.warning(self, "FG CAD Studio", "座標系を選んでください")
            return
        if c.isGeographic():
            QMessageBox.warning(self, "FG CAD Studio", "緯度経度の座標系では、距離・角度を正しく扱えません。"
                                                       "平面直角座標系などの投影座標系を選んでください")
            return
        p = self.path_ed.text().strip()
        if not p:
            QMessageBox.warning(self, "FG CAD Studio", "作図データの保存先を指定してください")
            return
        if not p.lower().endswith(".gpkg"):
            p += ".gpkg"
        self.gpkg = p
        self.title = self.title_ed.text().strip() or "FG CAD"
        self.crs = c
        self.accept()
