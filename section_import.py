# -*- coding: utf-8 -*-
"""
FG CAD Studio - 断面への外部データ取込
（点・交差・3D線・別DEM面・ボーリング柱状CSV・CSV）
"""
import csv
import re
import io
import json
import math
import os

from qgis.PyQt.QtWidgets import (QDialog, QFormLayout, QDialogButtonBox, QDoubleSpinBox, QComboBox, QLineEdit,
                                 QCheckBox, QLabel, QVBoxLayout, QHBoxLayout, QPushButton, QFileDialog, QMessageBox)
from qgis.core import (QgsMapLayerProxyModel, QgsGeometry, QgsPointXY, QgsCoordinateTransform, QgsProject,
                       QgsWkbTypes, QgsFeatureRequest, QgsRectangle, QgsFieldProxyModel)
from qgis.gui import QgsMapLayerComboBox, QgsFieldComboBox, QgsColorButton
from qgis.PyQt.QtGui import QColor

from .core import geom as G
from .core import hatch as H
from .tools import pts_to_geom, geom_parts, geom_z_points
from . import compat as CP

SOIL_RULES = [  # (キーワード, 模様キー) 上から順に判定。模様は全地連 要領（案）2017 の表3-1〜3-9・表4-1〜4-3
    ("破砕", "fault"), ("断層", "fault"),
    ("盛土", "fill"), ("埋土", "fill"), ("埋め土", "fill"), ("表土", "topsoil"), ("耕作土", "topsoil"), ("耕土", "topsoil"),
    ("コンクリート", "concrete"), ("アスファルト", "asphalt"), ("砕石", "crushed"), ("廃棄物", "waste"),
    ("瓦礫", "rubble"), ("ガラ", "rubble"),
    ("泥炭", "peat"), ("ピート", "peat"), ("黒泥", "peat"),
    ("火山礫凝灰岩", "lapilli_tuff"), ("凝灰角礫岩", "tuff_breccia"), ("溶結凝灰岩", "welded_tuff"),
    ("軽石凝灰岩", "pumice_tuff"), ("軽石質凝灰岩", "pumice_tuff"), ("火山角礫岩", "volcanic_breccia"), ("凝灰岩", "tuff"),
    ("角礫岩", "breccia"), ("礫岩", "conglomerate"), ("砂岩", "sandstone"), ("シルト岩", "siltstone"), ("泥岩", "mudstone"),
    ("頁岩", "shale"), ("粘板岩", "slate"), ("スレート", "slate"), ("石灰岩", "limestone"), ("チャート", "chert"),
    ("花崗", "granite"), ("花こう", "granite"), ("流紋岩", "rhyolite"), ("安山岩", "andesite"), ("玄武岩", "basalt"),
    ("溶岩", "lava"), ("片麻岩", "gneiss"), ("片岩", "schist"), ("蛇紋岩", "serpentinite"),
    ("風化", "weathered"), ("軟岩", "weathered"), ("岩", "weathered"),
    ("崖錐", "talus"), ("玉石", "cobble"), ("転石", "cobble"), ("巨礫", "cobble"),
    ("貝殻混", "shell_sand"), ("貝", "shell"),
    ("植物片混じり粘", "plant_clay"), ("植物片混り粘", "plant_clay"), ("植物片混じりシルト", "plant_silt"),
    ("植物片混りシルト", "plant_silt"), ("植物", "plant"), ("木片", "wood"),
    ("腐植", "organic"), ("有機", "organic"),
    ("軽石", "pumice"), ("スコリア", "scoria"), ("ローム", "loam"), ("火山灰", "volcanic_ash"),
    ("砂礫", "sandy_gravel"), ("礫混じり粘", "gravelly_clay"), ("礫混り粘", "gravelly_clay"),
    ("礫混じり砂", "gravelly_sand"), ("礫混り砂", "gravelly_sand"), ("礫", "gravel"), ("砂利", "gravel"),
    ("砂質土", "sandy_soil"), ("シルト質砂", "sandy_soil"), ("シルト混じり砂", "sandy_soil"), ("粘土質砂", "sandy_soil"),
    ("砂", "sand"), ("粘性土", "cohesive"), ("シルト", "silt"), ("粘土", "clay"),
]


# 土は語尾で主な模様を決める（例: 砂混じりシルト → シルト、シルト混じり砂礫 → 砂礫）
SOIL_SUFFIX = [("砂礫", "sandy_gravel"), ("礫質土", "sandy_gravel"), ("砂質土", "sandy_soil"), ("粘性土", "cohesive"),
               ("玉石", "cobble"), ("転石", "cobble"), ("礫", "gravel"), ("砂利", "gravel"), ("砂", "sand"),
               ("シルト", "silt"), ("粘土", "clay"), ("ローム", "loam"), ("火山灰", "volcanic_ash")]
_SOIL_FIRST = ("fault", "fill", "topsoil", "concrete", "asphalt", "crushed", "waste", "rubble", "peat")
_SOIL_MIX = ("gravelly_clay", "gravelly_sand", "plant_clay", "plant_silt", "shell_sand")


def soil_pattern(name):
    """土質名・岩石名 → 模様キー（全地連 要領（案）2017 の模様）"""
    s = re.sub(r"[（(][^）)]*[）)]", "", str(name or "")).replace(" ", "").replace("　", "")
    for kw, key in SOIL_RULES:          # 層相・人工物・泥炭
        if key in _SOIL_FIRST and kw in s:
            return key
    rock = s.endswith("岩") or "岩" in s and s.endswith(("互層", "岩盤"))
    for kw, key in SOIL_RULES:          # 岩・火砕岩
        if (rock or key in ("tuff", "lapilli_tuff", "welded_tuff", "chert", "slate", "lava")) and kw in s and \
                key not in _SOIL_FIRST and key not in _SOIL_MIX:
            if key in ("cobble", "talus", "gravel", "sand", "silt", "clay", "organic", "plant", "shell", "wood"):
                continue
            return key
    for kw, key in SOIL_RULES:          # 混じりの組み合わせ（植物片混じり粘土 など）
        if key in _SOIL_MIX and kw in s:
            return key
    for kw, key in SOIL_RULES:
        if key in ("talus", "pumice", "scoria", "organic", "plant", "wood", "shell") and kw in s and s.endswith(kw[-1]):
            return key
    for suf, key in SOIL_SUFFIX:
        if s.endswith(suf):
            return key
    for kw, key in SOIL_RULES:
        if kw in s:
            return key
    return "hatch45"


def read_csv_rows(path):
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "cp932"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    rows = list(csv.reader(io.StringIO(text)))
    rows = [r for r in rows if any(c.strip() for c in r)]
    return rows


def _col(header, *names):
    h = [c.strip().lower() for c in header]
    for n in names:
        if n.lower() in h:
            return h.index(n.lower())
    return None


def _f(v):
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return None


class SectionImportDialog(QDialog):
    TITLES = {"points": "平面図レイヤの点を断面線に投影", "cross": "平面図レイヤの線と断面線の交点を描写",
              "lines3d": "平面図の3D線・点を断面線に投影",
              "surface": "別のDEM面を追加", "boring": "ボーリング柱状CSV", "csv": "CSV（座標点）を追加"}

    def __init__(self, plugin, parent, sd, kind):
        super(SectionImportDialog, self).__init__(parent)
        self.plugin = plugin
        self.sd = sd
        self.kind = kind
        self.mgr = plugin.sections
        self.setWindowTitle(self.TITLES[kind])
        from .theme import apply as _theme
        _theme(self)
        lay = QVBoxLayout(self)
        self.form = QFormLayout()
        lay.addLayout(self.form)
        self.w = {}
        getattr(self, "_ui_" + kind)()
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    # ---------------------------------------------------- UI
    def _layer(self, filters, label="レイヤ"):
        cb = QgsMapLayerComboBox()
        cb.setFilters(filters)
        self.form.addRow(label, cb)
        self.w["layer"] = cb
        return cb

    def _field(self, key, label, allow_empty=True):
        fc = QgsFieldComboBox()
        fc.setAllowEmptyFieldName(allow_empty)
        self.w["layer"].layerChanged.connect(fc.setLayer)
        fc.setLayer(self.w["layer"].currentLayer())
        self.form.addRow(label, fc)
        self.w[key] = fc
        return fc

    def _dbl(self, key, label, val, lo=0.0, hi=1e7, dec=3):
        sp = QDoubleSpinBox()
        sp.setRange(lo, hi)
        sp.setDecimals(dec)
        sp.setValue(val)
        self.form.addRow(label, sp)
        self.w[key] = sp
        return sp

    def _color(self, key, label, c):
        b = QgsColorButton()
        b.setColor(QColor(c))
        self.form.addRow(label, b)
        self.w[key] = b

    def _text(self, key, label, val):
        e = QLineEdit(val)
        self.form.addRow(label, e)
        self.w[key] = e

    def _file(self, label, flt):
        h = QHBoxLayout()
        e = QLineEdit()
        e.setMinimumWidth(260)
        b = QPushButton("…")
        b.clicked.connect(lambda: e.setText(QFileDialog.getOpenFileName(self, label, "", flt)[0] or e.text()))
        h.addWidget(e)
        h.addWidget(b)
        self.form.addRow(label, h)
        self.w["file"] = e

    def _ui_points(self):
        self._layer(CP.LF_POINT)
        self._dbl("buffer", "断面線からの取込範囲（m）", 20.0)
        zc = QComboBox()
        zc.addItems(["DEM（地表）", "ジオメトリのZ", "属性フィールド"])
        self.form.addRow("標高の取り方", zc)
        self.w["zmode"] = zc
        self._field("zfield", "標高フィールド")
        self._field("label", "ラベルにするフィールド")
        self._field("depth", "深度フィールド（あれば地表から下げた位置にも記入）")
        self._color("color", "色", "#0050c8")
        self.form.addRow(QLabel("※ 断面線から離れた点は、断面線へ直角に投影します"))

    def _ui_cross(self):
        self._layer(CP.layer_filters("line", "polygon"))
        self._field("label", "ラベルにするフィールド")
        self._dbl("tick", "印の高さ（m）", 3.0)
        self._color("color", "色", "#d40000")

    def _ui_lines3d(self):
        self._layer(CP.layer_filters("point", "line"), "レイヤ（点・線）")
        self._dbl("buffer", "断面線からの取込範囲（m）", 20.0)
        zc = QComboBox()
        zc.addItems(["ジオメトリのZ（3D線・3D点）", "標高フィールド", "地表（DEM）− 深度フィールド"])
        self.form.addRow("高さの取り方", zc)
        self.w["zmode"] = zc
        self._field("zfield", "標高フィールド")
        self._field("depth", "深度フィールド（地表からの深さ, m）")
        self._field("label", "ラベルにするフィールド（土質名など）")
        self._field("cat", "CADレイヤ・色を分けるフィールド（土質名など）")
        self._field("hole", "点を縦に結ぶフィールド（孔名など。同じ値の点を上から順に線で結ぶ）")
        self._color("color", "色（分けないとき）", "#008a3a")
        self._text("name", "CADレイヤ名", "3D")
        self.form.addRow(QLabel("※ 断面線から離れた点・線は、断面線へ直角に投影します。\n"
                                "※ 色を分けると、CADレイヤも「CADレイヤ名_値」に分かれます（書き出し時にそのまま分かれます）"))

    def _ui_surface(self):
        self._layer(CP.LF_RASTER, "ラスタ（GeoTIFF等）")
        self._text("name", "面の名前", "基岩面")
        self._color("color", "色", "#8a2be2")
        lt = QComboBox()
        from .core.cadmodel import SXF_LINETYPES, SXF_LINETYPE_JA
        for (n, _), ja in zip(SXF_LINETYPES, SXF_LINETYPE_JA):
            lt.addItem(ja, n)
        lt.setCurrentIndex(1)
        self.form.addRow("線種", lt)
        self.w["ltype"] = lt
        self.w["depth_mode"] = QCheckBox("値は地表からの深度（地表標高 − 値 を描く）")
        self.form.addRow(self.w["depth_mode"])

    def _ui_boring(self):
        self._file("CSVファイル", "CSV (*.csv *.txt)")
        self._dbl("buffer", "断面線からの取込範囲（m, X/Y列がある場合）", 50.0)
        self._dbl("width_mm", "柱の幅（用紙mm）", 6.0, 0.5, 100, 1)
        self.w["hatch"] = QCheckBox("土質名から地質模様を自動で入れる")
        self.w["hatch"].setChecked(True)
        self.form.addRow(self.w["hatch"])
        self.w["label"] = QCheckBox("土質名を記入")
        self.w["label"].setChecked(True)
        self.form.addRow(self.w["label"])
        self.form.addRow(QLabel(
            "列（見出し行が必要・日本語/英語どちらでも可）:\n"
            "  孔名(id), X, Y または 追加距離(chainage), 孔口標高(z, 空欄=DEM),\n"
            "  上端深度(top), 下端深度(bottom), 土質(soil), 模様(pattern, 任意)\n"
            "  1行 = 1地層。同じ孔名の行がまとめて1本の柱になります"))

    def _ui_csv(self):
        self._file("CSVファイル", "CSV (*.csv *.txt)")
        m = QComboBox()
        m.addItems(["追加距離,標高", "X,Y,Z（断面へ投影）"])
        self.form.addRow("列の形式", m)
        self.w["mode"] = m
        self._dbl("buffer", "取込範囲（m, XYZ時）", 20.0)
        self._text("name", "レイヤ名", "CSV")
        self._color("color", "色", "#0a7f8c")
        self.w["as_line"] = QCheckBox("線として結ぶ（オフ=点）")
        self.w["as_line"].setChecked(True)
        self.form.addRow(self.w["as_line"])

    # ---------------------------------------------------- 実行
    def _ok(self):
        # 取り込みデータの入れ物に入れる（断面図の作図データとは別。納得したら「作図データへ移す」）
        lyr = self.w.get("layer").currentLayer() if self.w.get("layer") is not None else None
        what = lyr.name() if lyr is not None else (os.path.basename(self.w["file"].text()) if "file" in self.w else "")
        title = "%s（%s）" % (self.TITLES.get(self.kind, self.kind), what) if what else self.TITLES.get(self.kind, self.kind)
        self._target = self.mgr.new_import(self.sd, title)
        try:
            with self._target.tagging(title):
                msg = getattr(self, "_run_" + self.kind)()
            if self._target.feature_count() == 0:       # 何も入らなかった入れ物は残さない
                self.mgr.remove_import(self.sd, self._target)
        except Exception as ex:
            try:
                self.mgr.remove_import(self.sd, self._target)
            except Exception:
                pass
            import traceback
            traceback.print_exc()
            QMessageBox.warning(self, "取込", "取り込めませんでした: %s" % ex)
            return
        if msg:
            QMessageBox.information(self, "取込", msg)
        self.accept()

    def _store(self):
        t = getattr(self, "_target", None)
        return t if t is not None else self.mgr.store(self.sd)

    def _tr(self, lyr):
        prj_crs = QgsProject.instance().crs()
        if lyr.crs().isValid() and prj_crs.isValid() and lyr.crs() != prj_crs:
            return QgsCoordinateTransform(lyr.crs(), prj_crs, QgsProject.instance())
        return None

    def _bbox(self, buf):
        xs = [p[0] for p in self.sd.pts]
        ys = [p[1] for p in self.sd.pts]
        return QgsRectangle(min(xs) - buf, min(ys) - buf, max(xs) + buf, max(ys) + buf)

    def _ctx(self):
        return self.plugin.make_ctx(None, self._store(), space="section")

    def _text_h(self):
        return self.plugin.settings.text_mm * self.plugin.settings.scale / 1000.0

    def _add_text(self, st, p, text, color, anchor=1, layer="取込"):
        st.add_features("text", [(QgsGeometry.fromPointXY(QgsPointXY(*p)),
                                  {"cad_layer": layer, "color": color, "text": str(text), "height": self._text_h(),
                                   "angle": 0.0, "anchor": anchor, "font": "MS ゴシック"})])

    def _add_line(self, st, pts, color, layer, kind="import", width=0.25, ltype="continuous"):
        return st.add_features("line", [(pts_to_geom(pts), {"cad_layer": layer, "color": color, "linetype": ltype,
                                                            "width": width, "kind": kind})])

    def _feat_iter(self, lyr, buf):
        tr = self._tr(lyr)
        rect = self._bbox(buf)
        if tr:
            rect = tr.transformBoundingBox(rect, CP.TR_REVERSE)
        for f in lyr.getFeatures(QgsFeatureRequest().setFilterRect(rect)):
            g = QgsGeometry(f.geometry())
            if tr:
                g.transform(tr)
            yield f, g

    def _run_points(self):
        lyr = self.w["layer"].currentLayer()
        if lyr is None:
            raise ValueError("レイヤを選んでください")
        buf = self.w["buffer"].value()
        zmode = self.w["zmode"].currentIndex()
        zf, lf, df = self.w["zfield"].currentField(), self.w["label"].currentField(), self.w["depth"].currentField()
        dem = self.plugin.settings.dem
        col = self.w["color"].color().name()
        st = self._store()
        n = 0
        th = self._text_h()
        for f, g in self._feat_iter(lyr, buf):
            zs = geom_z_points(g)
            for i, (pts, _) in enumerate(geom_parts(g)):
                p = pts[0]
                s, off = self.sd.project(p)
                if abs(off) > buf or s < -1e-6 or s > self.sd.length + 1e-6:
                    continue
                if zmode == 1:
                    z = zs[i][0][2] if zs and zs[i] and zs[i][0][2] is not None else None
                elif zmode == 2:
                    z = _f(f[zf]) if zf else None
                else:
                    z = dem.z(p[0], p[1]) if dem else None
                if z is None:
                    continue
                q = self.sd.to_section(s, z)
                st.add_features("point", [(QgsGeometry.fromPointXY(QgsPointXY(*q)),
                                           {"cad_layer": lyr.name(), "color": col, "marker": 2, "size": 2.0})])
                lab = str(f[lf]) if lf and f[lf] is not None else ""
                if lab:
                    self._add_text(st, (q[0] + th * 0.4, q[1] + th * 0.4), lab, col, 1, lyr.name())
                if df and _f(f[df]) is not None:
                    d = _f(f[df])
                    q2 = self.sd.to_section(s, z - d)
                    self._add_line(st, [q, q2], col, lyr.name(), ltype="dashed")
                    st.add_features("point", [(QgsGeometry.fromPointXY(QgsPointXY(*q2)),
                                               {"cad_layer": lyr.name(), "color": col, "marker": 5, "size": 2.5})])
                    self._add_text(st, (q2[0] + th * 0.4, q2[1]), "%s %.2fm" % (lab, d), col, 4, lyr.name())
                n += 1
        return "%d 点を投影しました" % n

    def _run_cross(self):
        lyr = self.w["layer"].currentLayer()
        if lyr is None:
            raise ValueError("レイヤを選んでください")
        lf = self.w["label"].currentField()
        tick = self.w["tick"].value()
        col = self.w["color"].color().name()
        dem = self.plugin.settings.dem
        st = self._store()
        sec = pts_to_geom(self.sd.pts)
        n = 0
        for f, g in self._feat_iter(lyr, 1.0):
            gg = g
            if QgsWkbTypes.geometryType(g.wkbType()) == CP.GT_POLY:
                gg = QgsGeometry(g.constGet().boundary())
            x = sec.intersection(gg)
            if x.isEmpty():
                continue
            pts = []
            for part in x.constParts():
                if hasattr(part, "x"):
                    pts.append((part.x(), part.y()))
                elif hasattr(part, "points"):
                    pts += [(q.x(), q.y()) for q in part.points()]
            for p in pts:
                s, _ = self.sd.project(p)
                z = dem.z(p[0], p[1]) if dem else 0.0
                if z is None:
                    z = 0.0
                a = self.sd.to_section(s, z)
                b = self.sd.to_section(s, z + tick)
                self._add_line(st, [a, b], col, lyr.name(), width=0.35)
                lab = str(f[lf]) if lf and f[lf] is not None else lyr.name()
                self._add_text(st, b, lab, col, 2, lyr.name())
                n += 1
        return "%d か所の交差を記入しました" % n

    PALETTE = ["#c0392b", "#2471a3", "#1e8449", "#b9770e", "#7d3c98", "#117a65", "#a04000", "#2e4053",
               "#d35400", "#5b2c6f"]

    def _run_lines3d(self):
        """平面図の3D線・3D点（または標高・深度の属性を持つ点・線）を断面に投影する"""
        lyr = self.w["layer"].currentLayer()
        if lyr is None:
            raise ValueError("レイヤを選んでください")
        zmode = self.w["zmode"].currentIndex()
        zf, df = self.w["zfield"].currentField(), self.w["depth"].currentField()
        lf, cf, hf = self.w["label"].currentField(), self.w["cat"].currentField(), self.w["hole"].currentField()
        if zmode == 0 and not QgsWkbTypes.hasZ(lyr.wkbType()):
            raise ValueError("このレイヤにはZ値がありません。「標高フィールド」か「地表（DEM）− 深度フィールド」を選んでください")
        if zmode == 1 and not zf:
            raise ValueError("標高フィールドを選んでください")
        dem = self.plugin.settings.dem
        if zmode == 2 and (not df or dem is None):
            raise ValueError("深度フィールドと、地表のDEM（断面図タブ「標高データ（DEM）」）が必要です")
        buf = self.w["buffer"].value()
        base_col = self.w["color"].color().name()
        name = self.w["name"].text().strip() or lyr.name()
        is_pt = QgsWkbTypes.geometryType(lyr.wkbType()) == CP.GT_POINT
        st = self._store()
        th = self._text_h()
        cats = {}

        def style(f):
            if not cf:
                return name, base_col
            v = f[cf]
            v = "" if v is None or (hasattr(v, "isNull") and v.isNull()) else str(v)
            if v not in cats:
                cats[v] = self.PALETTE[len(cats) % len(self.PALETTE)]
            return ("%s_%s" % (name, v) if v else name), cats[v]

        def z_of(f, x, y, gz):
            if zmode == 0:
                return gz
            if zmode == 1:
                return _f(f[zf])
            d = _f(f[df])
            g0 = dem.z(x, y)
            return None if d is None or g0 is None else g0 - d

        n_pt = n_ln = 0
        holes = {}
        for f, g in self._feat_iter(lyr, buf):
            for part in geom_z_points(g):
                if is_pt:
                    x, y, gz = part[0]
                    s_, off = self.sd.project((x, y))
                    z = z_of(f, x, y, gz)
                    if z is None or abs(off) > buf or s_ < -1e-6 or s_ > self.sd.length + 1e-6:
                        continue
                    layer, col = style(f)
                    q = self.sd.to_section(s_, z)
                    st.add_features("point", [(QgsGeometry.fromPointXY(QgsPointXY(*q)),
                                               {"cad_layer": layer, "color": col, "marker": 2, "size": 2.0})])
                    lab = f[lf] if lf else None
                    if lab is not None and not (hasattr(lab, "isNull") and lab.isNull()) and str(lab) != "":
                        self._add_text(st, (q[0] + th * 0.4, q[1]), str(lab), col, 4, layer)
                    if hf:
                        holes.setdefault(str(f[hf]), []).append((z, q, layer, col))
                    n_pt += 1
                    continue
                layer, col = style(f)
                cur = []
                for x, y, gz in part:
                    s_, off = self.sd.project((x, y))
                    z = z_of(f, x, y, gz)
                    if z is not None and abs(off) <= buf and -1e-6 <= s_ <= self.sd.length + 1e-6:
                        cur.append(self.sd.to_section(s_, z))
                    else:
                        if len(cur) >= 2:
                            self._add_line(st, cur, col, layer)
                            n_ln += 1
                        cur = []
                if len(cur) >= 2:
                    self._add_line(st, cur, col, layer)
                    n_ln += 1
        # 同じ孔の点を上から順に結ぶ（区間ごとに下の点の色）
        n_col = 0
        for key, items in holes.items():
            items.sort(key=lambda t: -t[0])
            for (z1, q1, _l1, _c1), (z2, q2, l2, c2) in zip(items, items[1:]):
                self._add_line(st, [q1, q2], c2, l2, width=0.5)
            if len(items) >= 2:
                n_col += 1
        msg = []
        if n_pt:
            msg.append("点 %d 個" % n_pt)
        if n_ln:
            msg.append("線 %d 本" % n_ln)
        if n_col:
            msg.append("縦に結んだ孔 %d 本" % n_col)
        if cats:
            msg.append("CADレイヤ %d 種（%s）" % (len(cats), "、".join(k or "（空）" for k in list(cats)[:8])))
        return ("投影しました: " + "・".join(msg)) if msg else "取込範囲に点・線がありませんでした"

    def _run_surface(self):
        from .dem import DemSampler
        lyr = self.w["layer"].currentLayer()
        if lyr is None:
            raise ValueError("ラスタを選んでください")
        dem = DemSampler(lyr)
        name = self.w["name"].text() or lyr.name()
        col = self.w["color"].color().name()
        lt = self.w["ltype"].currentData()
        if self.w["depth_mode"].isChecked():
            ground = self.plugin.settings.dem
            if ground is None:
                raise ValueError("深度として扱うには、地表のDEMを設定してください")

            class _Depth(object):
                def name(s2):
                    return name

                def z(s2, x, y):
                    a, b = ground.z(x, y), dem.z(x, y)
                    return None if a is None or b is None else a - b

                def profile(s2, pts, step):
                    return DemSampler.profile(s2, pts, step)
            src = _Depth()
        else:
            src = dem
        prof, rng = self.mgr.ground(self.sd, src, name=name, color=col, width=0.35)
        st = self._store()
        lyr2 = st.layers["line"]
        ids = [f.id() for f in lyr2.getFeatures() if f["kind"] == "ground" and f["cad_layer"] == name]
        if ids and lt != "continuous":
            idx = lyr2.fields().indexOf("linetype")
            lyr2.dataProvider().changeAttributeValues({i: {idx: lt} for i in ids})
        return "「%s」を追加しました（%d 点）" % (name, len(prof))

    def _run_csv(self):
        path = self.w["file"].text()
        rows = read_csv_rows(path)
        if not rows:
            raise ValueError("CSVが空です")
        mode = self.w["mode"].currentIndex()
        col = self.w["color"].color().name()
        name = self.w["name"].text() or "CSV"
        st = self._store()
        start = 1 if _f(rows[0][0]) is None else 0
        pts = []
        for r in rows[start:]:
            if mode == 0:
                s, z = _f(r[0]), _f(r[1]) if len(r) > 1 else None
                if s is None or z is None:
                    continue
                pts.append((s + self.sd.x0, z * self.sd.ve))
            else:
                x, y, z = _f(r[0]), _f(r[1]), _f(r[2]) if len(r) > 2 else None
                if None in (x, y, z):
                    continue
                s, off = self.sd.project((x, y))
                if abs(off) <= self.w["buffer"].value():
                    pts.append(self.sd.to_section(s, z))
        if mode == 1:
            pts.sort(key=lambda p: p[0])
        if self.w["as_line"].isChecked() and len(pts) >= 2:
            self._add_line(st, pts, col, name)
        else:
            st.add_features("point", [(QgsGeometry.fromPointXY(QgsPointXY(*p)),
                                       {"cad_layer": name, "color": col, "marker": 2, "size": 2.0}) for p in pts])
        return "%d 点を取り込みました" % len(pts)

    def _run_boring(self):
        rows = read_csv_rows(self.w["file"].text())
        if len(rows) < 2:
            raise ValueError("CSVにデータがありません")
        h = rows[0]
        c_id = _col(h, "孔名", "id", "ボーリング名", "name", "孔番号")
        c_x, c_y = _col(h, "x", "x座標", "東西"), _col(h, "y", "y座標", "南北")
        c_s = _col(h, "追加距離", "chainage", "距離", "station")
        c_z = _col(h, "孔口標高", "z", "標高", "elevation")
        c_t = _col(h, "上端深度", "top", "上端")
        c_b = _col(h, "下端深度", "bottom", "下端", "深度")
        c_soil = _col(h, "土質", "soil", "土質名", "地層", "地質")
        c_pat = _col(h, "模様", "pattern")
        if c_id is None or c_b is None:
            raise ValueError("「孔名」「下端深度」の列が必要です")
        bores = {}
        for r in rows[1:]:
            if len(r) <= max(c for c in (c_id, c_b) if c is not None):
                continue
            bid = r[c_id].strip()
            b = bores.setdefault(bid, {"rows": [], "x": None, "y": None, "s": None, "z": None})
            g = lambda c: r[c] if c is not None and c < len(r) else ""
            for k, c in (("x", c_x), ("y", c_y), ("s", c_s), ("z", c_z)):
                if b[k] is None and _f(g(c)) is not None:
                    b[k] = _f(g(c))
            b["rows"].append((_f(g(c_t)), _f(g(c_b)), g(c_soil).strip(), g(c_pat).strip()))
        st = self._store()
        dem = self.plugin.settings.dem
        sc = self.plugin.settings.scale / 1000.0
        w = self.w["width_mm"].value() * sc
        buf = self.w["buffer"].value()
        th = self._text_h()
        nb = 0
        for bid, b in bores.items():
            if b["s"] is not None:
                s = b["s"] - self.sd.x0 if False else b["s"]
                p = None
            elif b["x"] is not None and b["y"] is not None:
                p = (b["x"], b["y"])
                s, off = self.sd.project(p)
                if abs(off) > buf:
                    continue
            else:
                continue
            z0 = b["z"]
            if z0 is None:
                pp = p if p is not None else G.point_at(self.sd.pts, s)[0]
                z0 = dem.z(pp[0], pp[1]) if dem else None
            if z0 is None:
                continue
            X = s + self.sd.x0
            ve = self.sd.ve
            prev = 0.0
            for top, bot, soil, pat in b["rows"]:
                if bot is None:
                    continue
                top = prev if top is None else top
                prev = bot
                y0, y1 = (z0 - top) * ve, (z0 - bot) * ve
                rect = [(X - w / 2, y0), (X + w / 2, y0), (X + w / 2, y1), (X - w / 2, y1), (X - w / 2, y0)]
                self._add_line(st, rect, "#000000", "柱状図", width=0.25)
                if self.w["hatch"].isChecked():
                    key = H.resolve(pat) or soil_pattern(soil)
                    lines = H.generate(key, [rect], sc * 0.6, 1.0, 0.0, seed=hash(bid + soil) % 9999)
                    if lines:
                        st.add_features("line", [(pts_to_geom(l), {"cad_layer": "模様_" + H.PATTERN_NAMES.get(key, key),
                                                                   "color": "#000000", "linetype": "continuous",
                                                                   "width": 0.13, "kind": "hatch"}) for l in lines])
                if self.w["label"].isChecked() and soil:
                    self._add_text(st, (X + w / 2 + th * 0.3, (y0 + y1) / 2), soil, "#000000", 4, "柱状図")
                self._add_text(st, (X - w / 2 - th * 0.3, y1), "%.2f" % bot, "#333333", 6, "柱状図")
            self._add_text(st, (X, z0 * ve + th * 0.6), "%s（%.2f）" % (bid, z0), "#000000", 2, "柱状図")
            nb += 1
        return "%d 本のボーリング柱状を描きました" % nb
