# -*- coding: utf-8 -*-
"""
FG CAD Studio - 断面（縦断・横断）の作成・断面ウィンドウ・3D化

断面座標系: X = 追加距離(m) + x0,  Y = 標高(m) × 鉛直表示倍率(ve)
"""
import json
import math
import os
import uuid

from qgis.PyQt.QtCore import Qt, QVariant
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (QMainWindow, QToolBar, QComboBox, QLabel, QDoubleSpinBox, QAction,
                                 QDockWidget, QMessageBox, QInputDialog, QMenu, QToolButton, QWidget,
                                 QHBoxLayout, QStatusBar)
from qgis.core import (QgsGeometry, QgsPointXY, QgsRectangle, QgsFeatureRequest, QgsProject, QgsWkbTypes,
                       QgsPalLayerSettings, QgsVectorLayerSimpleLabeling, QgsTextFormat, QgsLineSymbol,
                       QgsSingleSymbolRenderer, QgsUnitTypes)
from qgis.gui import QgsMapCanvas, QgsMapToolPan, QgsMapCanvasSnappingUtils

from .core import geom as G
from .commands import Command, PT, PK
from .store import CadStore, ensure_gpkg_layer, section_crs, KINDS_2D
from .tools import pts_to_geom, geom_parts, configure_snapping, CadTool
from . import compat as CP

SEC_FIELDS = [("sec_id", QVariant.String), ("name", QVariant.String), ("ve", QVariant.Double),
              ("step", QVariant.Double), ("x0", QVariant.Double), ("kind", QVariant.String),
              ("parent", QVariant.String), ("station", QVariant.Double)]


def nice_step(span, target=8):
    if span <= 0:
        return 1.0
    raw = span / target
    p = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 5, 10):
        if raw <= m * p:
            return m * p
    return 10 * p


class SectionDef(object):
    def __init__(self, sec_id, name, pts, ve=1.0, step=1.0, x0=0.0, kind="縦断", parent="", station=0.0, fid=None):
        self.id = sec_id
        self.name = name
        self.pts = [tuple(p[:2]) for p in pts]
        self.ve = float(ve or 1.0)
        self.step = float(step or 1.0)
        self.x0 = float(x0 or 0.0)
        self.kind = kind
        self.parent = parent or ""
        self.station = float(station or 0.0)
        self.fid = fid

    @property
    def length(self):
        return G.poly_length(self.pts)

    # 平面 ⇔ 断面
    def to_section(self, chain, z):
        return (chain + self.x0, z * self.ve)

    def from_section(self, x, y):
        s = x - self.x0
        p, a = G.point_at(self.pts, max(0.0, min(self.length, s)))
        return p[0], p[1], y / self.ve

    def project(self, p):
        """平面上の点 → (追加距離, 断面線からの離れ)"""
        return G.chainage_of(self.pts, p)


# ================================================================ 管理
class SectionManager(object):
    def __init__(self, plugin):
        self.plugin = plugin
        self.sections = {}
        self.stores = {}
        self.imp_stores = {}     # 断面ID → [取込データ（CadStore）]
        self.retired = []        # 使い終わったデータ単位（キャンバスが参照している間に消さないよう、しばらく持っておく）
        self.layer = None

    @property
    def gpkg(self):
        return self.plugin.gpkg_path()

    def plan_layer(self):
        if self.layer is not None and self.layer.customProperty("fgcad/gpkg") == self.gpkg:
            try:
                self.layer.id()
                return self.layer
            except RuntimeError:
                pass
        prj = QgsProject.instance()
        for lyr in list(prj.mapLayers().values()):
            if lyr.customProperty("fgcad/table") == "cad_sections" and lyr.customProperty("fgcad/gpkg") == self.gpkg:
                if lyr.isValid() and os.path.exists(self.gpkg):
                    self.layer = lyr
                    return lyr
                prj.removeMapLayer(lyr.id())       # GPKG が消された：作り直す
                break
        self.plugin.plan_store()
        lyr = ensure_gpkg_layer(self.gpkg, "cad_sections", SEC_FIELDS, CP.WKB_LINE, self.plugin.target_crs())
        lyr.dataProvider().featureCount()
        lyr.setName("%s_断面線" % self.plugin.plan_title())
        lyr.setCustomProperty("fgcad/table", "cad_sections")
        lyr.setCustomProperty("fgcad/gpkg", self.gpkg)
        sym = QgsLineSymbol.createSimple({"color": "#d4007a", "width": "0.5", "line_style": "dash"})
        lyr.setRenderer(QgsSingleSymbolRenderer(sym))
        pal = QgsPalLayerSettings()
        pal.fieldName = "name"
        pal.placement = CP.LP_LINE
        fmt = QgsTextFormat()
        fmt.setColor(QColor("#d4007a"))
        fmt.setSize(9)
        pal.setFormat(fmt)
        lyr.setLabeling(QgsVectorLayerSimpleLabeling(pal))
        lyr.setLabelsEnabled(True)
        prj.addMapLayer(lyr, False)
        root = prj.layerTreeRoot()
        g = root.findGroup("FG CAD") or root.insertGroup(0, "FG CAD")
        g.insertLayer(0, lyr)
        self.layer = lyr
        return lyr

    def load(self):
        lyr = self.plan_layer()
        self.sections = {}
        for f in lyr.getFeatures():
            parts = geom_parts(f.geometry())
            if not parts:
                continue
            a = dict(zip(lyr.fields().names(), f.attributes()))
            sd = SectionDef(a["sec_id"], a["name"], parts[0][0], a.get("ve"), a.get("step"), a.get("x0"),
                            a.get("kind") or "縦断", a.get("parent"), a.get("station"), f.id())
            self.sections[sd.id] = sd
        return self.sections

    # ---------------------------------------------------- 断面図のファイル（名前で分かるように）
    # 〇〇_sections フォルダに、断面図の作図データ「断面名.gpkg」と、取込データ「断面名_取り込み名.gpkg」を置く。
    # どの断面図のどのファイルかは sections.json に記録する（以前の版の ID の名前のファイルは、名前の付いたファイルに直す）
    def folder(self):
        return os.path.dirname(self.plugin.sub_gpkg("sections", "x"))

    def _reg_path(self):
        return os.path.join(self.folder(), "sections.json")

    def _reg(self):
        try:
            with open(self._reg_path(), encoding="utf-8") as fp:
                d = json.load(fp)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _reg_save(self, d):
        os.makedirs(self.folder(), exist_ok=True)
        with open(self._reg_path(), "w", encoding="utf-8") as fp:
            json.dump(d, fp, ensure_ascii=False, indent=1)

    @staticmethod
    def safe_name(name, default="断面"):
        import re
        n = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", str(name or "")).strip(" ._")
        return n[:80] or default

    def _unique_file(self, base, reg=None):
        """フォルダの中で重ならないファイル名（base は拡張子なし）"""
        reg = self._reg() if reg is None else reg
        used = set()
        for e in reg.values():
            used.add(e.get("file"))
            used.update(it.get("file") for it in e.get("imports", []))
        name, k = base + ".gpkg", 2
        while name in used or os.path.exists(os.path.join(self.folder(), name)):
            name, k = "%s (%d).gpkg" % (base, k), k + 1
        return name

    def _move(self, old, new):
        """GPKG を別の名前にする（書き込み途中のログも本体に入れてから）"""
        if not os.path.exists(old) or os.path.exists(new):
            return False
        try:
            self.plugin.checkpoint(old)
        except Exception:
            pass
        try:
            os.rename(old, new)
        except OSError:
            return False
        for suf in ("-wal", "-shm"):
            if os.path.exists(old + suf):
                try:
                    os.rename(old + suf, new + suf)
                except OSError:
                    pass
        return True

    def _entry(self, sd):
        """sections.json の、この断面図の記録（無ければ作る。以前の版の ID の名前のファイルは名前を付け直す）"""
        reg = self._reg()
        e = reg.get(sd.id)
        if e is not None:
            return e
        e = {"name": sd.name, "file": None, "imports": []}
        reg[sd.id] = e
        folder = self.folder()
        legacy = self.plugin.sub_gpkg("sections", sd.id)
        e["file"] = self._unique_file(self.safe_name(sd.name), reg)
        if os.path.exists(legacy) and not self._move(legacy, os.path.join(folder, e["file"])):
            e["file"] = os.path.basename(legacy)              # 直せなければ、そのまま使う
        old_json = os.path.join(folder, "%s_imports.json" % sd.id)
        try:
            with open(old_json, encoding="utf-8") as fp:
                olds = json.load(fp)
        except (OSError, ValueError):
            olds = []
        for it in olds:
            old = self.plugin.sub_gpkg("sections", "%s_imp_%s" % (sd.id, it["id"]))
            if not os.path.exists(old):
                continue
            fn = self._unique_file("%s_%s" % (self.safe_name(sd.name), self.safe_name(it.get("title"), "取り込み")), reg)
            if not self._move(old, os.path.join(folder, fn)):
                fn = os.path.basename(old)
            e["imports"].append({"id": it["id"], "title": it.get("title") or "取り込み", "file": fn})
        if olds:
            try:
                os.remove(old_json)
            except OSError:
                pass
        self._reg_save(reg)
        return e

    def _update_entry(self, sd, **kw):
        reg = self._reg()
        e = reg.get(sd.id) or self._entry(sd)
        e.update(kw)
        reg[sd.id] = e
        self._reg_save(reg)
        return e

    def section_path(self, sd):
        return os.path.join(self.folder(), self._entry(sd)["file"])

    def store(self, sd):
        if sd.id not in self.stores:
            self.stores[sd.id] = CadStore(self.section_path(sd), space=sd.id, title="断面 %s" % sd.name,
                                          crs=section_crs(), kinds=KINDS_2D, add_to_legend=False,
                                          prefix="sec_%s" % sd.id)
        return self.stores[sd.id]

    # ---------------------------------------------------- 取込データ（断面図ごと）
    # 断面図に取り込んだCAD・外部データは、断面図の作図データとは別のファイル（データ単位）に入れる。
    # 位置合わせなどが済んで納得したら「作図データへ移す」で断面図の作図データに移す。
    def _imp_store(self, sd, iid, title, fname):
        st = CadStore(os.path.join(self.folder(), fname), space="secimp_" + iid,
                      title=title, crs=section_crs(), kinds=KINDS_2D, add_to_legend=False,
                      prefix="secimp_%s" % iid)
        st.container = "import"
        st.imp_id = iid
        return st

    def imports(self, sd):
        """この断面図の取込データ（古い順）"""
        if sd is None:
            return []
        if sd.id not in self.imp_stores:
            out = []
            for it in self._entry(sd).get("imports", []):
                if os.path.exists(os.path.join(self.folder(), it["file"])):
                    out.append(self._imp_store(sd, it["id"], it.get("title") or "取り込み", it["file"]))
            self.imp_stores[sd.id] = out
        return self.imp_stores[sd.id]

    def new_import(self, sd, title):
        """取込データを新しく作る。ファイルは「断面名_取り込み名.gpkg」（同じ名前があれば (2) などを付ける）"""
        have = {st.title for st in self.imports(sd)}
        t, k = title, 2
        while t in have:
            t, k = "%s (%d)" % (title, k), k + 1
        iid = uuid.uuid4().hex[:6]
        reg = self._reg()
        e = reg.get(sd.id) or self._entry(sd)
        fname = self._unique_file("%s_%s" % (self.safe_name(sd.name), self.safe_name(t, "取り込み")), reg)
        e.setdefault("imports", []).append({"id": iid, "title": t, "file": fname})
        reg[sd.id] = e
        self._reg_save(reg)
        st = self._imp_store(sd, iid, t, fname)
        self.imp_stores[sd.id].append(st)
        return st

    def _imp_id(self, st):
        return getattr(st, "imp_id", None) or st.prefix.replace("secimp_", "")

    def remove_import(self, sd, st):
        """データ単位をファイルごと削除"""
        iid = self._imp_id(st)
        self.retire(st)
        lst = self.imp_stores.get(sd.id, [])
        if st in lst:
            lst.remove(st)
        e = self._entry(sd)
        self._update_entry(sd, imports=[it for it in e.get("imports", []) if it["id"] != iid])
        for suf in ("", "-wal", "-shm"):
            try:
                if os.path.exists(st.gpkg + suf):
                    os.remove(st.gpkg + suf)
            except OSError:
                pass

    def retire(self, st):
        """データ単位のレイヤを使い終わる（プロジェクトに登録していないので、ここで持ち続けてから手放す）"""
        if st is None:
            return
        ids = []
        for l in st.layers.values():
            try:
                ids.append(l.id())
            except RuntimeError:
                pass
        prj = QgsProject.instance()
        reg = [i for i in ids if prj.mapLayer(i) is not None]      # 以前の版で登録したもの
        if reg:
            prj.removeMapLayers(reg)
        self.retired.append(st)
        del self.retired[:-30]

    def rename_import(self, sd, st, title):
        iid = self._imp_id(st)
        st.title = title
        e = self._entry(sd)
        self._update_entry(sd, imports=[dict(it, title=title) if it["id"] == iid else it for it in e.get("imports", [])])

    def remove_all_imports(self, sd):
        for st in list(self.imports(sd)):
            self.remove_import(sd, st)
        self.imp_stores.pop(sd.id, None)

    def forget(self, sd):
        """sections.json から断面図の記録を消す（断面図を削除したとき）"""
        reg = self._reg()
        if reg.pop(sd.id, None) is not None:
            self._reg_save(reg)

    def canvas_layers(self, sd):
        st = self.store(sd)
        from . import layer_order as LO
        saved = LO.load(self.plugin, sd)
        if saved:
            # CADレイヤの表示順（上ほど手前）：レイヤの中の描画順と、レイヤの重ね順
            rk = LO.ranks(saved)
            pairs = []
            for s_ in [st] + list(self.imports(sd)):
                for k in ("text", "point", "line", "fill"):
                    if k in s_.layers:
                        LO.apply_renderer(s_.layers[k], s_, rk)
                        pairs.append((s_.layers[k], s_))
            return LO.sort_layers(pairs, rk)
        out = [st.layers["text"], st.layers["point"], st.layers["line"]]
        for im in self.imports(sd):
            out += [im.layers["text"], im.layers["point"], im.layers["line"]]
        # 面（塗りつぶし・ハッチ着色）はいちばん下に描く
        for s_ in [st] + list(self.imports(sd)):
            if "fill" in s_.layers:
                out.append(s_.layers["fill"])
        return out

    def create(self, pts, name=None, ve=1.0, step=None, x0=0.0, kind="縦断", parent="", station=0.0):
        lyr = self.plan_layer()
        sid = uuid.uuid4().hex[:8]
        name = name or "断面%d" % (len(self.sections) + 1)
        step = step or max(0.5, min(5.0, G.poly_length(pts) / 400.0))
        sd = SectionDef(sid, name, pts, ve, step, x0, kind, parent, station)
        f_attrs = {"sec_id": sid, "name": name, "ve": ve, "step": step, "x0": x0, "kind": kind,
                   "parent": parent, "station": station}
        from qgis.core import QgsFeature
        f = QgsFeature(lyr.fields())
        f.setGeometry(pts_to_geom(pts))
        for k, v in f_attrs.items():
            f.setAttribute(lyr.fields().indexOf(k), v)
        ok, added = lyr.dataProvider().addFeatures([f])
        sd.fid = added[0].id() if ok else None
        lyr.triggerRepaint()
        self.sections[sid] = sd
        return sd

    def update_attr(self, sd, **kw):
        lyr = self.plan_layer()
        m = {}
        for k, v in kw.items():
            setattr(sd, k if k != "sec_id" else "id", v)
            idx = lyr.fields().indexOf(k)
            if idx >= 0:
                m[idx] = v
        if sd.fid is not None:
            lyr.dataProvider().changeAttributeValues({sd.fid: m})

    def delete(self, sd):
        lyr = self.plan_layer()
        if sd.fid is not None:
            lyr.dataProvider().deleteFeatures([sd.fid])
            lyr.triggerRepaint()
        st = self.stores.pop(sd.id, None)
        if st:
            self.retire(st)
        try:
            self.remove_all_imports(sd)
        except Exception:
            pass
        self.sections.pop(sd.id, None)

    # ---------------------------------------------------- 地表線
    def ground(self, sd, dem, name="地表", color="#7a4a1e", width=0.35, replace=True):
        prof = dem.profile(sd.pts, sd.step)
        st = self.store(sd)
        lyr = st.layers["line"]
        if replace:
            ids = [f.id() for f in lyr.getFeatures() if f["kind"] == "ground" and f["cad_layer"] == name]
            if ids:
                lyr.dataProvider().deleteFeatures(ids)
        segs, cur = [], []
        for s, x, y, z in prof:
            if z is None:
                if len(cur) >= 2:
                    segs.append(cur)
                cur = []
            else:
                cur.append(sd.to_section(s, z))
        if len(cur) >= 2:
            segs.append(cur)
        attrs = {"cad_layer": name, "color": color, "linetype": "continuous", "width": width, "kind": "ground",
                 "params": json.dumps({"type": "ground", "source": dem.name()}, ensure_ascii=False)}
        if segs:
            st.add_features("line", [(pts_to_geom(sg), dict(attrs)) for sg in segs])
        zs = [p[3] for p in prof if p[3] is not None]
        return prof, (min(zs), max(zs)) if zs else None

    def grid(self, sd, zmin, zmax, xstep=None, zstep=None, text_h=None, label_every=1):
        st = self.store(sd)
        for k in ("line", "text"):
            lyr = st.layers[k]
            ids = [f.id() for f in lyr.getFeatures() if f["cad_layer"] == "方眼" and
                   (k == "text" or f["kind"] == "grid")]      # 方眼紙（sheet_grid）は消さない
            if ids:
                lyr.dataProvider().deleteFeatures(ids)
        L = sd.length
        xstep = xstep or nice_step(L, 10)
        zstep = zstep or nice_step(zmax - zmin, 6)
        z0 = math.floor(zmin / zstep) * zstep
        z1 = math.ceil(zmax / zstep) * zstep
        x_a, x_b = sd.x0, sd.x0 + L
        st_ = self.plugin.settings
        th = text_h or max(0.01, st_.text_mm * st_.sec_scale / 1000.0)
        lines, texts = [], []
        attrs = {"cad_layer": "方眼", "color": "#9a9a9a", "linetype": "continuous", "width": 0.13, "kind": "grid"}
        z = z0
        while z <= z1 + 1e-9:
            y = z * sd.ve
            lines.append((pts_to_geom([(x_a, y), (x_b, y)]), dict(attrs)))
            texts.append((QgsGeometry.fromPointXY(QgsPointXY(x_a - th * 0.8, y)),
                          {"cad_layer": "方眼", "color": "#555555", "text": "%g" % round(z, 3), "height": th,
                           "angle": 0.0, "anchor": 6, "font": "MS ゴシック"}))
            z += zstep
        k = math.ceil(0 / xstep)
        x = 0.0
        while x <= L + 1e-9:
            X = x + sd.x0
            lines.append((pts_to_geom([(X, z0 * sd.ve), (X, z1 * sd.ve)]), dict(attrs)))
            texts.append((QgsGeometry.fromPointXY(QgsPointXY(X, z0 * sd.ve - th * 0.9)),
                          {"cad_layer": "方眼", "color": "#555555", "text": "%g" % round(X, 3), "height": th,
                           "angle": 0.0, "anchor": 8, "font": "MS ゴシック"}))
            x += xstep
        st.add_features("line", lines)
        st.add_features("text", texts)
        return xstep, zstep

    def auto_grid(self, sd):
        """方眼以外の全要素の標高範囲で方眼を作り直す"""
        st = self.store(sd)
        ys = []
        for k in ("line", "point"):
            for f in st.layers[k].getFeatures():
                if f["cad_layer"] == "方眼":
                    continue
                for pts, _ in geom_parts(f.geometry()):
                    ys += [p[1] / sd.ve for p in pts]
        if ys:
            self.grid(sd, min(ys), max(ys))

    # ---------------------------------------------------- 3D 化
    def to_3d(self, sd, plan_store, kinds=None, selected_only=False):
        from qgis.core import QgsPoint
        st = self.store(sd)
        n = 0
        items = []
        for f in st.layers["line"].getFeatures():
            if f["kind"] == "grid":
                continue
            if kinds and f["kind"] not in kinds:
                continue
            if selected_only and f.id() not in st.layers["line"].selectedFeatureIds():
                continue
            for pts, closed in geom_parts(f.geometry()):
                # 断面線の折れ点で分割しないよう細かく補間
                dense = []
                for i in range(len(pts) - 1):
                    a, b = pts[i], pts[i + 1]
                    k = max(1, int(abs(b[0] - a[0]) / max(sd.step, 0.5)))
                    for j in range(k):
                        dense.append(G.lerp(a, b, j / float(k)))
                dense.append(pts[-1])
                p3 = [sd.from_section(x, y) for x, y in dense]
                attrs = {"cad_layer": "%s_%s" % (sd.name, f["cad_layer"]), "color": f["color"],
                         "linetype": f["linetype"], "width": f["width"], "kind": "section3d",
                         "params": json.dumps({"type": "section3d", "section": sd.name}, ensure_ascii=False)}
                items.append((pts_to_geom(p3, z=True), attrs))
        ops = []
        if items and "line3d" in plan_store.layers:
            fids = plan_store.add_features("line3d", items)
            ops.append(("added", plan_store.layers["line3d"], fids))
            n = len(fids)
        # 点（ボーリングの層境・投影した点など）も XYZ の3D点に
        pitems = []
        if (kinds is None or "point" in kinds) and "point3d" in plan_store.layers:
            pl = st.layers["point"]
            sel_ids = set(pl.selectedFeatureIds())
            for f in pl.getFeatures():
                if selected_only and f.id() not in sel_ids:
                    continue
                if f.geometry().isEmpty():
                    continue
                q = f.geometry().asPoint()
                x, y, z = sd.from_section(q.x(), q.y())
                pitems.append((QgsGeometry(QgsPoint(x, y, z)),
                               {"cad_layer": "%s_%s" % (sd.name, f["cad_layer"]), "color": f["color"],
                                "marker": f["marker"], "size": f["size"], "note": "section3d:%s" % sd.name}))
        if pitems:
            fids = plan_store.add_features("point3d", pitems)
            ops.append(("added", plan_store.layers["point3d"], fids))
            self.last_points = len(fids)
        else:
            self.last_points = 0
        # 面（塗りつぶし・ハッチ着色）→ 3D面：断面線に沿った細い短冊（下端の標高に置き、上端まで押し出す）の集まり。
        # 鉛直な面そのものは QGIS の標高断面図で描けないため、短冊にして、標高断面図でも 3D でも色付きの面に見せる
        self.last_faces = 0
        if (kinds is None or "fill" in kinds) and "poly3d" in plan_store.layers and "fill" in st.layers:
            from qgis.core import QgsLineString, QgsPolygon, QgsRectangle as _R
            import uuid as _uuid
            fl = st.layers["fill"]
            sel_f = set(fl.selectedFeatureIds())
            fitems = []
            half = 0.1                                   # 短冊の厚みの半分（m）。小さすぎると QGIS が面を描かないため 0.2 m 厚にする
            for f in fl.getFeatures():
                if selected_only and f.id() not in sel_f:
                    continue
                g = f.geometry()
                if g is None or g.isEmpty():
                    continue
                bb = g.boundingBox()
                width = bb.width()
                if width <= 0:
                    continue
                dx = max(0.1, min(0.5, width / 300.0))    # 短冊の幅（追加距離の方向）。0.1 m 未満は QGIS が描かないことがある
                n = max(1, int(math.ceil(width / dx)))
                dx = width / n
                grp = _uuid.uuid4().hex[:10]
                attrs0 = {"cad_layer": "%s_%s" % (sd.name, f["cad_layer"]), "color": f["color"],
                          "linetype": f["linetype"], "width": f["width"], "kind": f["kind"],
                          "params": f["params"], "note": "section3d:%s" % sd.name, "grp": grp}
                for i in range(n):
                    xa, xb = bb.xMinimum() + i * dx, bb.xMinimum() + (i + 1) * dx
                    xm = (xa + xb) / 2.0
                    cut = g.intersection(QgsGeometry.fromPolylineXY([QgsPointXY(xm, bb.yMinimum() - 1),
                                                                     QgsPointXY(xm, bb.yMaximum() + 1)]))
                    if cut is None or cut.isEmpty():
                        continue
                    segs = []
                    for part in (cut.asGeometryCollection() if cut.isMultipart() else [cut]):
                        ys_ = [v.y() for v in part.vertices()]
                        if len(ys_) >= 2:
                            segs.append((min(ys_), max(ys_)))
                    pa = sd.from_section(xa, 0.0)
                    pb = sd.from_section(xb, 0.0)
                    ux, uy = pb[0] - pa[0], pb[1] - pa[1]
                    L = math.hypot(ux, uy) or 1.0
                    nx, ny = -uy / L * half, ux / L * half
                    for y0, y1 in segs:
                        zb, zt = y0 / sd.ve, y1 / sd.ve
                        if zt - zb <= 1e-9:
                            continue
                        ring = [QgsPoint(pa[0] + nx, pa[1] + ny, zb), QgsPoint(pb[0] + nx, pb[1] + ny, zb),
                                QgsPoint(pb[0] - nx, pb[1] - ny, zb), QgsPoint(pa[0] - nx, pa[1] - ny, zb),
                                QgsPoint(pa[0] + nx, pa[1] + ny, zb)]
                        pg = QgsPolygon()
                        pg.setExteriorRing(QgsLineString(ring))
                        fitems.append((QgsGeometry(pg), dict(attrs0, z_bottom=zb, z_top=zt, ext_h=zt - zb)))
                self.last_faces += 1
            if fitems:
                fids = plan_store.add_features("poly3d", fitems)
                ops.append(("added", plan_store.layers["poly3d"], fids))
                plan_store.layers["poly3d"].updateExtents()
        from .store import set_3d_renderer
        for k3 in ("line3d", "point3d", "poly3d"):          # 新しい色の分も 3D マップビューに出す
            if k3 in plan_store.layers:
                set_3d_renderer(plan_store.layers[k3])
        plan_store.push_undo(ops)
        return n


# ================================================================ 断面を作るコマンド（地図上）
class NewSectionCmd(Command):
    key, label, group = "new_section", "断面線を引く", "断面"
    steps = [(PT, "断面線の始点"), (PT, "次の点（右クリックで確定）")]
    repeat = True
    params = [("ve", "鉛直表示倍率", 1.0, "float", None), ("name", "断面名", "", "str", None)]

    def __init__(self, cb):
        self.cb = cb

    def preview(self, ctx, pts, picks, cur):
        return [list(pts) + [cur]]

    def finish(self, ctx, pts, picks):
        return self.cb(pts, ctx.param("name") or None, ctx.param("ve"))


class PickSectionCmd(Command):
    key, label, group = "pick_section", "線を選んで断面", "断面"
    steps = [(PK, "断面にする線を選択（始点側をクリック）")]
    params = [("ve", "鉛直表示倍率", 1.0, "float", None), ("name", "断面名", "", "str", None)]

    def __init__(self, cb):
        self.cb = cb

    def finish(self, ctx, pts, picks):
        pl = picks[0].pts
        if G.dist(picks[0].click, pl[-1]) < G.dist(picks[0].click, pl[0]):
            pl = G.reverse(pl)
        return self.cb(pl, ctx.param("name") or None, ctx.param("ve"))


class CrossBatchCmd(Command):
    key, label, group = "cross_batch", "横断一括作成", "断面"
    tip = "中心線を選ぶと、測点ごとに直交する横断面をまとめて作る"
    steps = [(PK, "中心線を選択（始点側をクリック）")]
    params = [("step", "測点間隔", 20.0, "float", None), ("left", "左幅", 15.0, "float", None),
              ("right", "右幅", 15.0, "float", None), ("station", "No.の単位", 20.0, "float", None),
              ("long", "縦断面も作る", True, "bool", None), ("ve_long", "縦断の鉛直表示倍率", 5.0, "float", None)]

    def __init__(self, cb):
        self.cb = cb

    def preview(self, ctx, pts, picks, cur):
        return []

    def finish(self, ctx, pts, picks):
        pl = picks[0].pts
        if G.dist(picks[0].click, pl[-1]) < G.dist(picks[0].click, pl[0]):
            pl = G.reverse(pl)
        return self.cb(pl, ctx.param("step"), ctx.param("left"), ctx.param("right"), ctx.param("station"),
                       ctx.param("long"), ctx.param("ve_long"))


# ================================================================ 断面ウィンドウ
class SectionWindow(QMainWindow):
    def __init__(self, plugin, parent=None):
        super(SectionWindow, self).__init__(parent)
        self.plugin = plugin
        self.mgr = plugin.sections
        self.sd = None
        self.setWindowTitle("FG CAD Studio - 断面図ウィンドウ")
        from .theme import apply as _theme
        _theme(self)
        self.resize(1200, 720)
        self.canvas = QgsMapCanvas(self)
        self.canvas.setCanvasColor(QColor("white"))
        self.canvas.setDestinationCrs(section_crs())
        self.canvas.enableAntiAliasing(True)
        self.setCentralWidget(self.canvas)
        self.snap_utils = QgsMapCanvasSnappingUtils(self.canvas, self)
        configure_snapping(self.snap_utils, True)
        self.canvas.setSnappingUtils(self.snap_utils)
        self.pan = QgsMapToolPan(self.canvas)
        self.canvas.setMapTool(self.pan)
        self._build_toolbar()
        self.setStatusBar(QStatusBar(self))
        self.coord_lbl = QLabel("")
        self.statusBar().addPermanentWidget(self.coord_lbl)
        self.canvas.xyCoordinates.connect(self._xy)
        # 左側に作図パネル
        from .panel import DrawWidget, FgCadPanel
        self.draw = DrawWidget(plugin, self, lambda: self.canvas, self._ctx_for, space="section",
                               external_common="all")
        # 上のタブ：基本設定・CADレイヤ・作図・作図補助（平面図パネルと同じ考え方）
        from qgis.PyQt.QtWidgets import QTabWidget
        self.tabs = QTabWidget()
        self.tabs.setObjectName("main")
        self.tabs.addTab(FgCadPanel._scroll(self.draw.units_page), "基本設定")
        self.tabs.addTab(self.draw.layer_page, "CADレイヤ")
        self.tabs.addTab(self.draw, "作図")
        self.tabs.addTab(FgCadPanel._scroll(self.draw.aid_page), "作図補助")
        # 方眼紙（平面図の「方眼紙」タブと同じ：用紙・縮尺・方眼間隔・基準の角を決めて置く）
        from .sheet_panel import SheetPanel
        self.sheet_panel = SheetPanel(self.plugin, lambda: self.canvas,
                                      lambda: self.mgr.store(self.sd) if self.sd is not None else None,
                                      space="section", draw=self.draw, section_getter=lambda: self.sd)
        self.tabs.addTab(self.sheet_panel.scroll, "方眼紙")
        self.tabs.setCurrentIndex(2)
        self.tabs.currentChanged.connect(lambda i: self.draw.layer_tbl.refresh() if i == 1 else None)
        dock = QDockWidget("断面図の作図", self)
        dock.setObjectName("fgcad_section_draw")
        dock.setWidget(self.tabs)
        self.tabs.setMinimumWidth(400)
        dock.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable)
        self.addDockWidget(Qt.LeftDockWidgetArea, dock)
        self.refresh_list()

    def _ctx_for(self):
        if self.sd is None:
            return None
        ctx = self.plugin.make_ctx(self.canvas, self.mgr.store(self.sd), space="section",
                                   status=self.statusBar().showMessage)
        ctx.sec_ve = self.sd.ve          # 距離・角度は鉛直表示倍率を外して扱う
        sd = self.sd
        ctx.extra_stores = lambda: self.mgr.imports(sd)     # 取込データも選択・編集の対象
        ctx.section = sd
        return ctx

    def _build_toolbar(self):
        # 横1列のツールバー（白いボタンを淡緑の帯に並べる）
        # 外部データ取込 保存 名前変更 ｜ 断面 鉛直表示倍率 ｜ 3Dデータ出力 QGIS標高断面図を確認 CAD出力 ｜ この断面図を削除
        tb = QToolBar("断面", self)
        tb.setObjectName("fgcad_section_tb")
        tb.setMovable(False)
        self.addToolBar(tb)
        mb = QToolButton()
        mb.setText("外部データ取込 ▼")
        mb.setPopupMode(QToolButton.InstantPopup)
        m = QMenu(mb)
        m.addAction("平面図レイヤの点を断面線に投影…").triggered.connect(lambda: self.import_data("points"))
        m.addAction("平面図レイヤの線と断面線の交点を描写…").triggered.connect(lambda: self.import_data("cross"))
        m.addAction("平面図の3D線・点を断面線に投影…").triggered.connect(lambda: self.import_data("lines3d"))
        m.addSeparator()
        m.addAction("CSV を取り込む…").triggered.connect(lambda: self.import_data("csv"))
        m.addAction("CADデータを追加…").triggered.connect(self.import_cad)
        m.addAction("CADデータを位置合わせして追加…").triggered.connect(self.import_cad_georef)
        m.addSeparator()
        m.addAction("地表線を DEM から取り直す").triggered.connect(self.update_ground)
        mb.setMenu(m)
        tb.addWidget(mb)
        # 保存（作図データのファイルをまとめ、QGISのプロジェクトも保存する）。Ctrl+S でも
        from qgis.core import QgsApplication
        a_save = tb.addAction(QgsApplication.getThemeIcon("/mActionFileSave.svg"), "保存")
        a_save.setToolTip("保存（Ctrl+S）：断面図・作図データのファイルを書き込み、QGISのプロジェクトも保存します")
        a_save.setShortcut("Ctrl+S")
        a_save.setShortcutContext(Qt.WindowShortcut)
        a_save.triggered.connect(self.save)
        w = tb.widgetForAction(a_save)
        if w is not None:
            w.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        tb.addAction("名前変更").triggered.connect(self.rename)
        tb.addSeparator()
        tb.addWidget(QLabel(" 断面 "))
        self.combo = QComboBox()
        self.combo.setMinimumWidth(110)
        self.combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.combo.currentIndexChanged.connect(self._on_combo)
        tb.addWidget(self.combo)
        tb.addWidget(QLabel("  鉛直表示倍率 "))
        self.ve = QDoubleSpinBox()
        self.ve.setRange(0.1, 100)
        self.ve.setDecimals(2)
        self.ve.setValue(1.0)
        self.ve.setKeyboardTracking(False)
        self.ve.setToolTip("見た目の高さ方向の倍率。値を変えると、そのまま断面図の要素の高さ方向も伸縮します"
                           "（距離・角度は実際の値のまま）")
        tb.addWidget(self.ve)
        from qgis.PyQt.QtCore import QTimer
        self._ve_timer = QTimer(self)
        self._ve_timer.setSingleShot(True)
        self._ve_timer.setInterval(500)             # 矢印を続けて押したときは、止まってからまとめて適用
        self._ve_timer.timeout.connect(self.apply_ve)
        self.ve.valueChanged.connect(lambda _v: self._ve_timer.start())
        tb.addSeparator()
        a3 = tb.addAction("3Dデータ出力")
        a3.setToolTip("断面に描いた線・点・面を、地図（QGIS）の 3D線・3D点・3D面にします")
        a3.triggered.connect(self.export_3d)
        a_pf = tb.addAction("QGIS標高断面図を確認")
        a_pf.setToolTip("この断面線を QGIS の「標高断面図」（表示→標高断面図）の断面にして、地図の3D線・3D点・3D面を表示します")
        a_pf.triggered.connect(self.show_profile)
        tb.addAction("CAD出力").triggered.connect(self.export_cad)
        tb.addSeparator()
        a = tb.addAction("この断面図を削除")
        a.triggered.connect(self.delete_section)
        w = tb.widgetForAction(a)
        if w is not None:
            w.setObjectName("danger")

    def _xy(self, p):
        if self.sd:
            self.coord_lbl.setText("追加距離 %.3f m   標高 %.3f m" % (p.x() - self.sd.x0, p.y() / self.sd.ve))

    def refresh_list(self, select_id=None):
        self.mgr.load()
        cur = select_id or (self.sd.id if self.sd else None)
        self.combo.blockSignals(True)
        self.combo.clear()
        secs = sorted(self.mgr.sections.values(), key=lambda s: (s.parent, s.station, s.name))
        for sd in secs:
            self.combo.addItem(sd.name, sd.id)
            self.combo.setItemData(self.combo.count() - 1, "%s（%s, L=%.1f m）" % (sd.name, sd.kind, sd.length),
                                   Qt.ToolTipRole)
        self.combo.blockSignals(False)
        if secs:
            idx = max(0, self.combo.findData(cur)) if cur else 0
            self.combo.setCurrentIndex(idx)
            self._on_combo(idx)
        else:
            self.sd = None
            self.canvas.setLayers([])
        if self.plugin.panel is not None:
            self.plugin.panel.refresh_section_list()

    def _on_combo(self, idx):
        sid = self.combo.itemData(idx)
        if not sid or sid not in self.mgr.sections:
            return
        self.sd = self.mgr.sections[sid]
        self.ve.blockSignals(True)               # 断面を切り替えただけでは倍率を適用しない
        self.ve.setValue(self.sd.ve)
        self.ve.blockSignals(False)
        self.canvas.setLayers(self.mgr.canvas_layers(self.sd))
        self.draw.rebind()
        try:
            self.sheet_panel.sheet_refresh_list()
        except Exception:
            pass
        self.zoom_full()

    def zoom_full(self):
        if not self.sd:
            return
        ext = QgsRectangle()
        for l in self.mgr.canvas_layers(self.sd):
            l.updateExtents()
            e = l.extent()
            if not e.isEmpty() and e.isFinite():
                if ext.isEmpty():
                    ext = QgsRectangle(e)
                else:
                    ext.combineExtentWith(e)
        if ext.isEmpty():
            ext = QgsRectangle(self.sd.x0, 0, self.sd.x0 + self.sd.length, max(10.0, self.sd.length / 3))
        ext.scale(1.06)
        th = self.plugin.settings.text_mm * self.plugin.settings.sec_scale / 1000.0
        ext.setXMinimum(ext.xMinimum() - th * 4)
        ext.setYMinimum(ext.yMinimum() - th * 2)
        self.canvas.setExtent(ext)
        self.canvas.refresh()

    def _need(self):
        if not self.sd:
            QMessageBox.information(self, "断面", "断面がありません。地図上で断面線を引いてください")
            return False
        return True

    def update_ground(self):
        if not self._need():
            return
        dem = self.plugin.settings.dem
        if dem is None:
            QMessageBox.warning(self, "断面", "標高データ（DEM）が未設定です。メインパネル「断面」タブで選んでください")
            return
        self.statusBar().showMessage("標高を取得中…")
        prof, rng = self.mgr.ground(self.sd, dem)
        if rng:
            self.mgr.grid(self.sd, rng[0], rng[1])
        self.zoom_full()
        self.statusBar().showMessage("地表線を更新しました（%d 点）" % len(prof), 5000)

    def show_sheet(self):
        """左の「方眼紙」タブを開く"""
        if not self._need():
            return
        self.tabs.setCurrentWidget(self.sheet_panel.scroll)
        self.sheet_panel.sheet_refresh_list()

    def make_grid(self):
        if not self._need():
            return
        st = self.mgr.store(self.sd)
        ys = []
        for f in st.layers["line"].getFeatures():
            if f["cad_layer"] == "方眼":
                continue
            for pts, _ in geom_parts(f.geometry()):
                ys += [p[1] / self.sd.ve for p in pts]
        if not ys:
            ys = [0.0, 10.0]
        zstep, ok = QInputDialog.getDouble(self, "方眼", "標高の間隔（m）", nice_step(max(ys) - min(ys), 6), 0.01, 1e5, 2)
        if not ok:
            return
        xstep, ok = QInputDialog.getDouble(self, "方眼", "距離の間隔（m）", nice_step(self.sd.length, 10), 0.01, 1e6, 2)
        if not ok:
            return
        self.mgr.grid(self.sd, min(ys), max(ys), xstep, zstep)
        self.canvas.refresh()

    def apply_ve(self):
        if not self._need():
            return
        new = self.ve.value()
        old = self.sd.ve
        if abs(new - old) < 1e-12:
            return
        k = new / old
        from qgis.PyQt.QtGui import QTransform
        st = self.mgr.store(self.sd)
        lyrs = list(st.all_layers())
        for ist in self.mgr.imports(self.sd):
            lyrs.extend(ist.all_layers())        # 取込データも一緒に伸縮する
        for lyr in lyrs:
            ch = {}
            for f in lyr.getFeatures():
                g = QgsGeometry(f.geometry())
                g.transform(QTransform(1, 0, 0, k, 0, 0))
                ch[f.id()] = g
            lyr.dataProvider().changeGeometryValues(ch)
            lyr.triggerRepaint()
        self.mgr.update_attr(self.sd, ve=new)
        if self.draw.ctx is not None:
            self.draw.ctx.sec_ve = new
        self.zoom_full()

    def import_data(self, kind):
        if not self._need():
            return
        if kind == "csv":
            # 開いたまま断面図をクリックできるよう、閉じるまで待たない
            from .section_csv import CsvSectionDialog
            old = getattr(self, "_csv_dlg", None)
            if old is not None:
                try:
                    old.close()
                except RuntimeError:
                    pass
            dlg = CsvSectionDialog(self.plugin, self, self.sd)
            self._csv_dlg = dlg

            def _done(r, d=dlg):
                if r:
                    self.refresh_layers()
                    self.statusBar().showMessage(getattr(d, "result_msg", ""), 15000)
            dlg.finished.connect(_done)
            dlg.show()
            return
        from .section_import import SectionImportDialog
        dlg = SectionImportDialog(self.plugin, self, self.sd, kind)
        if dlg.exec_():
            self.refresh_layers()
            self.zoom_full()

    def import_cad(self):
        if not self._need():
            return
        sd = self.sd
        st = self.plugin.open_import(target_store=lambda name: self.mgr.new_import(sd, name), parent=self)
        self.refresh_layers()
        if st is not None:
            self.zoom_full()

    def save(self):
        msg = self.plugin.save_all(parent=self)
        if msg:
            self.statusBar().showMessage(msg, 15000)
        return msg

    def refresh_layers(self):
        """取込データが増減したら、キャンバスとCADレイヤ一覧を更新"""
        if self.sd is None:
            return
        self.canvas.setLayers(self.mgr.canvas_layers(self.sd))
        self.canvas.refresh()
        try:
            self.draw.layer_tbl.refresh()
        except Exception:
            pass

    def import_cad_georef(self):
        """この断面図に、地図の2点に合わせて断面図CADを取り込む（地図で2点をクリック）"""
        if not self._need():
            return
        self.plugin.iface.mainWindow().activateWindow()
        self.plugin.open_section_georef(target=self.sd, parent=self)

    def show_profile(self):
        if not self._need():
            return
        cv = self.plugin.show_in_profile(self.sd)
        if cv is None:
            QMessageBox.information(self, "標高断面図",
                                    "QGIS の標高断面図を開けませんでした。QGIS の「表示 → 標高断面図」を開き、"
                                    "「地物から断面を取得」で地図の断面線（%s_断面線）をクリックし、許容範囲（Tolerance）を"
                                    "1 m ほどにしてください。" % self.plugin.plan_title())
            return
        self.plugin.iface.mainWindow().raise_()
        self.statusBar().showMessage("QGIS の標高断面図に、この断面線と地図の3D線・3D点を表示しました"
                                     "（許容範囲 1 m。断面線から 1 m 以内の 3D 線・3D 点が見えます）", 15000)

    def export_3d(self):
        if not self._need():
            return
        st = self.mgr.store(self.sd)
        sel = st.layers["line"].selectedFeatureCount() + st.layers["point"].selectedFeatureCount() + \
            (st.layers["fill"].selectedFeatureCount() if "fill" in st.layers else 0) > 0
        n = self.mgr.to_3d(self.sd, self.plugin.plan_store(), selected_only=sel)
        QMessageBox.information(self, "3D化", "線 %d 本を地図の「3D線」、点 %d 個を「3D点」、面 %d 個を「3D面」レイヤへ出力しました%s\n"
                                "（断面に描いたものは、この操作をするまで地図のレイヤには入りません）\n\n"
                                "QGIS の標高断面図で見るには、上の「QGIS標高断面図を確認」を押します"
                                "（3D線・3D点・3D面が、色付きで見えます）" %
                                (n, getattr(self.mgr, "last_points", 0), getattr(self.mgr, "last_faces", 0),
                                 "（選択地物のみ）" if sel else ""))

    def export_cad(self):
        if not self._need():
            return
        self.plugin.open_export(store=self.mgr.store(self.sd), parent=self, section=self.sd)

    def rename(self):
        if not self._need():
            return
        nm, ok = QInputDialog.getText(self, "断面名", "新しい名前", text=self.sd.name)
        if ok and nm:
            self.mgr.update_attr(self.sd, name=nm)
            self.mgr.plan_layer().triggerRepaint()
            self.refresh_list(self.sd.id)

    def delete_section(self):
        if not self._need():
            return
        if QMessageBox.question(self, "断面の削除", "断面「%s」を削除しますか？断面図に描いた線・文字も消えます（元に戻せません）"
                                % self.sd.name) != QMessageBox.Yes:
            return
        self.plugin.delete_sections([self.sd.id])
        self.sd = None
        self.refresh_list()

    def show_section(self, sid):
        self.refresh_list(sid)
        self.refresh_layers()
        self.show()
        self.raise_()
        self.activateWindow()
