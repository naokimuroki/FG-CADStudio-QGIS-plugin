# -*- coding: utf-8 -*-
"""
FG CAD Studio - QGIS プラグイン本体
"""
import json
import re
import os

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction, QMessageBox
from qgis.core import QgsProject, QgsSettings, Qgis, QgsRasterLayer, QgsFeature, QgsGeometry

from . import commands as C
from .core import geom as G
from .ctx import Settings, CadContext
from .store import CadStore, default_gpkg_path, KINDS_2D
from .section import SectionManager, NewSectionCmd, PickSectionCmd, CrossBatchCmd
from .tools import CadTool
from . import compat as CP

S = "fg_cad_studio/"


class FgCadStudio(object):
    def __init__(self, iface):
        self.iface = iface
        # 同梱の Noto Sans JP を QGIS の中だけに登録（プロジェクトを開く前に。画面と地図の文字の基本フォント）
        try:
            from .fontreg import register_fonts
            register_fonts()
        except Exception:
            pass
        self.settings = Settings()
        self.load_settings()
        self.actions = []
        self.panel = None
        self.section_win = None
        self.import_stores = []
        self.sections = SectionManager(self)
        self._plan_store = None
        self._map_ctx = None
        self._dlgs = []
        self._setting_crs = False
        self._crs_warn_open = False
        self._dxf_hinted = set()
        self.section_batches = []        # 作った断面のグループ [(説明, [断面ID])]（「元に戻す」用）
        self._crs_declined = None      # 座標系を合わせるのを断られたときの、プロジェクトの座標系

    # ------------------------------------------------ GUI
    def initGui(self):
        icon = QIcon(os.path.join(os.path.dirname(__file__), "icon.png"))
        self.act_main = QAction(icon, "FG CAD Studio", self.iface.mainWindow())
        self.act_main.setToolTip("FG CAD Studio（CAD作図・断面・DXF/SFC/P21）")
        self.act_main.triggered.connect(self.toggle_panel)
        self.iface.addToolBarIcon(self.act_main)
        self.iface.addPluginToMenu("FG CAD Studio", self.act_main)
        self.actions.append(self.act_main)
        for text, fn in (("断面ウィンドウ", lambda: self.open_section_window()),
                         ("CADファイルを読み込む…", lambda: self.open_import()),
                         ("CADファイルに書き出す…", lambda: self.open_export()),
                         ("印刷レイアウトをCADで出力…", self.open_layout_export),
                         ("CAD図面のジオリファレンス…", self.open_georef)):
            a = QAction(text, self.iface.mainWindow())
            a.triggered.connect(fn)
            self.iface.addPluginToMenu("FG CAD Studio", a)
            self.actions.append(a)
        QgsProject.instance().cleared.connect(self._reset)
        QgsProject.instance().readProject.connect(self._on_read)
        try:
            self._remove_legacy_section_layers()       # プラグインを入れ替えたとき（同じ QGIS のまま）にも外す
        except Exception:
            pass
        QgsProject.instance().crsChanged.connect(self._on_crs_changed)
        QgsProject.instance().layersAdded.connect(self._on_layers_added)

    def unload(self):
        for a in self.actions:
            self.iface.removePluginMenu("FG CAD Studio", a)
        self.iface.removeToolBarIcon(self.act_main)
        try:
            QgsProject.instance().cleared.disconnect(self._reset)
            QgsProject.instance().readProject.disconnect(self._on_read)
            QgsProject.instance().crsChanged.disconnect(self._on_crs_changed)
            QgsProject.instance().layersAdded.disconnect(self._on_layers_added)
        except Exception:
            pass
        if self.panel:
            st = getattr(getattr(self.panel, "sheet_panel", None), "sheet_tool", None)
            if st is not None:
                try:
                    st.remove_items()
                    self.iface.mapCanvas().unsetMapTool(st)
                except Exception:
                    pass
            self.iface.removeDockWidget(self.panel)
            self.panel.deleteLater()
            self.panel = None
        if self.section_win:
            self.section_win.close()
            self.section_win.deleteLater()
            self.section_win = None
        for rb in getattr(self, "_ucs_rb", []):
            self.iface.mapCanvas().scene().removeItem(rb)
        if hasattr(self, "_ucs_rb"):
            try:
                self.iface.mapCanvas().extentsChanged.disconnect(self.update_ucs_marker)
            except Exception:
                pass

    def toggle_panel(self):
        if self.panel is None or not self.panel.isVisible():
            # 最初に作業する座標系を決める（決めるまで作図データは作らない）
            if not self.ensure_work_crs():
                return
        if self.panel is None:
            from .panel import FgCadPanel
            self.panel = FgCadPanel(self)
            self.iface.addDockWidget(Qt.RightDockWidgetArea, self.panel)
            return
        self.panel.setVisible(not self.panel.isVisible())

    def _reset(self):
        # 断面図ウィンドウのキャンバスを先に空にしてから、断面図のレイヤ（プロジェクト未登録）を手放す
        if self.section_win:
            try:
                self.section_win.canvas.setLayers([])
                self.section_win.sd = None
            except RuntimeError:
                pass
            self.section_win.close()
            self.section_win = None
        self._plan_store = None
        self._map_ctx = None
        self.import_stores = []
        self.sections.retired += list(self.sections.stores.values())
        for lst in self.sections.imp_stores.values():
            self.sections.retired += lst
        self.sections.stores = {}
        self.sections.imp_stores = {}
        self.sections.sections = {}
        self.sections.layer = None

    def _on_read(self, *a):
        self._reset()
        self._load_ucs()
        self._scan_imports()
        if self.panel:
            self.panel.update_path()
            self.panel.fill_dem()
            try:
                self.panel.refresh_section_list()
            except Exception:
                pass
            if self.panel.isVisible() and self.work_crs() is None:
                from qgis.PyQt.QtCore import QTimer
                QTimer.singleShot(0, self.ensure_work_crs)

    def _remove_legacy_section_layers(self):
        """以前の版で断面図のレイヤをプロジェクトに登録していたもの → 外す（「…の間に可能な変換がありません」の原因）"""
        prj = QgsProject.instance()
        legacy = []
        for lyr in list(prj.mapLayers().values()):
            sp = lyr.customProperty("fgcad/space") or ""
            if lyr.customProperty("fgcad/kind") and sp and sp != "plan" and not sp.startswith(("import_", "geo_")):
                legacy.append(lyr.id())
        if legacy:
            prj.removeMapLayers(legacy)
        return len(legacy)

    # ------------------------------------------------ QGIS の標高断面図（Elevation Profile）で見る
    def show_in_profile(self, sd, tolerance=1.0, parent=None):
        """断面線を QGIS の「標高断面図」の断面にして、3D線・3D点（と DEM）を表示する → メッセージ"""
        from qgis.PyQt.QtWidgets import QAction
        from qgis.core import QgsLineString, QgsPoint
        mw = self.iface.mainWindow()
        act = mw.findChild(QAction, "mActionElevationProfile") if mw is not None else None
        if act is not None:
            act.trigger()
        try:
            from qgis.gui import QgsElevationProfileCanvas
        except ImportError:
            return None
        cvs = mw.findChildren(QgsElevationProfileCanvas) if mw is not None else []
        if not cvs:
            return None
        cv = cvs[-1]
        st = self.plan_store()
        curve = QgsLineString([QgsPoint(p[0], p[1]) for p in sd.pts])
        cv.setProject(QgsProject.instance())
        cv.setCrs(self.target_crs())
        cv.setTolerance(float(tolerance))
        cv.setProfileCurve(curve)
        lyrs = [l for l in cv.layers() if l is not None]
        for k in ("poly3d", "line3d", "point3d"):
            l = st.layers.get(k)
            if l is not None and l not in lyrs:
                lyrs.insert(0, l)
        cv.setLayers(lyrs)
        cv.refresh()
        try:
            cv.zoomFull()
        except Exception:
            pass
        return cv

    def _scan_imports(self):
        seen = {}
        prj = QgsProject.instance()
        gone = {}
        self._remove_legacy_section_layers()
        for lyr in list(prj.mapLayers().values()):
            sp = lyr.customProperty("fgcad/space") or ""
            gp = lyr.customProperty("fgcad/gpkg") or ""
            if sp.startswith(("import_", "geo_")) and gp and not os.path.exists(gp):
                gone.setdefault(gp, []).append(lyr)
        for gp, lyrs in gone.items():
            # ファイルが消された取り込み図面は、レイヤ一覧から外す（空のファイルを作り直さない）
            names = sorted(set(l.name().rsplit("_", 1)[0] for l in lyrs))
            prj.removeMapLayers([l.id() for l in lyrs])
            self.msg("取り込んだ図面「%s」のファイルが見つからないため、レイヤ一覧から外しました" % "、".join(names),
                     CP.MSG_WARNING)
        root = prj.layerTreeRoot()
        for g in list(root.findGroups(True)):
            if g.parent() is not None and not g.children() and g.parent().name() == "FG CAD":
                g.parent().removeChildNode(g)
        for lyr in prj.mapLayers().values():
            sp = lyr.customProperty("fgcad/space") or ""
            if sp.startswith(("import_", "geo_")):
                tb = lyr.customProperty("fgcad/table")
                prefix = tb.rsplit("_", 1)[0]
                seen.setdefault((lyr.customProperty("fgcad/gpkg"), prefix, sp), lyr.name().rsplit("_", 1)[0])
        for (gp, prefix, sp), title in seen.items():
            try:
                self.import_stores.append(CadStore(gp, space=sp, title=title, kinds=KINDS_2D,
                                                   prefix=prefix, group_path=["FG CAD", title]))
            except Exception:
                pass

    # ------------------------------------------------ 作業座標系
    def work_crs(self):
        from .crs_setup import read_work_crs
        return read_work_crs()

    def target_crs(self):
        """作図データを作る座標系（作業座標系。未設定ならプロジェクトの座標系）"""
        return self.work_crs() or QgsProject.instance().crs()

    def ensure_work_crs(self, parent=None):
        """作業座標系が決まっていなければ選んでもらう。戻り値: 決まっていれば True"""
        if self.work_crs() is not None:
            return True
        return self.choose_work_crs(parent)

    def choose_work_crs(self, parent=None):
        from .crs_setup import WorkCrsDialog
        dlg = WorkCrsDialog(self, parent or self.iface.mainWindow(), current=self.work_crs())
        if not dlg.exec_() or dlg.crs is None:
            return False
        gp = getattr(dlg, "gpkg", None)
        if gp and os.path.normpath(gp) != os.path.normpath(self.gpkg_path()):
            os.makedirs(os.path.dirname(gp) or ".", exist_ok=True)
            self.set_gpkg_path(gp)
        if getattr(dlg, "title", None):
            self.set_plan_title(dlg.title)
        self.set_work_crs(dlg.crs, jump=getattr(dlg, "jump_chk", None) is None or dlg.jump_chk.isChecked())
        return True

    def switch_canvas_crs(self, crs, jump=True):
        """プロジェクト・地図の座標系を crs にする。表示が範囲外・広すぎるなら、先にその座標系の範囲を決めてから切り替える
        （地球全体のまま平面直角座標系にすると、描画が重く固まることがあるため）"""
        from .crs_setup import zone_extent, needs_jump
        cv = self.iface.mapCanvas()
        prj = QgsProject.instance()
        target = zone_extent(crs) if (jump and needs_jump(cv, crs)) else None
        self._setting_crs = True
        try:
            cv.freeze(True)
            try:
                if prj.crs() != crs:
                    prj.setCrs(crs)
                if cv.mapSettings().destinationCrs() != crs:
                    cv.setDestinationCrs(crs)
                if target is not None:
                    cv.setExtent(target)
            finally:
                cv.freeze(False)
            cv.refresh()
        finally:
            self._setting_crs = False
        return target is not None

    def set_work_crs(self, crs, jump=True):
        """作業座標系を決めて固定し、プロジェクトの座標系と作図データをそろえる"""
        from .crs_setup import write_work_crs, crs_text
        write_work_crs(crs)
        jumped = self.switch_canvas_crs(crs, jump)
        # 既にある作図データ（前の版で作ったものなど）は作業座標系に直す
        self.check_crs(ask=True, create_plan=os.path.exists(self.gpkg_path()))
        if self.panel:
            self.panel.update_path()
        self.msg("作業座標系: %s%s" % (crs_text(crs), "（その範囲へ地図を移動しました）" if jumped else ""), CP.MSG_INFO)

    def restore_work_crs(self):
        wc = self.work_crs()
        if wc is None:
            return
        self.switch_canvas_crs(wc, jump=True)

    def crs_ok_for_drawing(self, parent=None):
        """作図を始める前に、プロジェクトの座標系が作業座標系か確かめる。違えば戻すか聞く"""
        from .crs_setup import crs_text
        if not self.ensure_work_crs(parent):
            return False
        wc = self.work_crs()
        prj = QgsProject.instance()
        if prj.crs() != wc:
            r = QMessageBox.question(
                parent or self.iface.mainWindow(), "FG CAD Studio",
                "作図は作業座標系（%s）で行います。\n今のプロジェクトの座標系は %s です。\n\n"
                "プロジェクトの座標系を作業座標系に戻して作図しますか？" % (crs_text(wc), crs_text(prj.crs())))
            if r != QMessageBox.Yes:
                return False
            self.restore_work_crs()
        self.check_crs(ask=True, create_plan=True)
        return True

    def _on_crs_changed(self):
        if getattr(self, "_setting_crs", False) or getattr(self, "_crs_warn_open", False):
            return
        wc = self.work_crs()
        if wc is None or QgsProject.instance().crs() == wc:
            return
        from qgis.PyQt.QtCore import QTimer
        QTimer.singleShot(0, self._warn_crs_changed)

    def _warn_crs_changed(self):
        """QGIS の機能でプロジェクトの座標系を変えたときの注意（変更そのものは止めない）"""
        from .crs_setup import crs_text
        wc = self.work_crs()
        prj = QgsProject.instance()
        if wc is None or prj.crs() == wc or getattr(self, "_crs_warn_open", False):
            return
        self._crs_warn_open = True
        try:
            box = QMessageBox(QMessageBox.Warning, "FG CAD Studio",
                              "FG CAD Studio の作業座標系は %s に固定しています。\n"
                              "プロジェクトの座標系が %s に変わりました。\n\n"
                              "このままでも地図は見られますが、作図・CAD読込・ジオリファレンスは作業座標系で行います"
                              "（作図を始めるときに、作業座標系に戻すか確認します）。" % (crs_text(wc), crs_text(prj.crs())),
                              parent=self.iface.mainWindow())
            back = box.addButton("作業座標系に戻す", QMessageBox.AcceptRole)
            box.addButton("このまま変更する", QMessageBox.RejectRole)
            box.setDefaultButton(back)
            box.exec_()
            if box.clickedButton() is back:
                self.restore_work_crs()
        finally:
            self._crs_warn_open = False

    def _alive_stores(self, create_plan=False):
        out = []
        st = self.plan_store() if create_plan else self._plan_store
        if st is not None:
            out.append(st)
        for st in self.import_stores:
            try:
                st.layers["line"].id()
                out.append(st)
            except (RuntimeError, KeyError):
                continue
        return out

    def check_crs(self, ask=True, create_plan=False):
        """作図データ（平面のCADレイヤ・取り込んだ図面・断面線）の座標系を、プロジェクトの座標系にそろえる。
        地図上で作図した座標はプロジェクトの座標系で保存するため、ずれていると線が別の場所に保存されて見えなくなる。
        戻り値: そろっていれば True"""
        from qgis.PyQt.QtWidgets import QMessageBox
        prj = QgsProject.instance()
        target = self.target_crs()
        if not target.isValid():
            return True
        try:
            stores = [st for st in self._alive_stores(create_plan) if st.crs_mismatch(target)]
        except Exception:
            stores = []
        sec = None
        try:
            lyr = self.sections.layer
            if lyr is not None and lyr.crs() != target:
                sec = lyr
        except RuntimeError:
            sec = None
        if not stores and sec is None:
            return True
        n = sum(st.feature_count() for st in stores) + (sec.featureCount() if sec is not None else 0)
        if n and ask:
            if self._crs_declined == target.authid():
                return False
            olds = sorted(set(l.crs().authid() for st in stores for _k, l in st.crs_mismatch(target)) |
                          ({sec.crs().authid()} if sec is not None else set()))
            names = [st.title for st in stores] + (["断面線"] if sec is not None else [])
            r = QMessageBox.question(
                self.iface.mainWindow(), "FG CAD Studio",
                "作図データの座標系が、作業座標系と違います。\n\n"
                "・作図データ（%s）: %s\n・作業座標系: %s（%s）\n\n"
                "このままでは、地図上で作図した線が別の場所に保存され、表示されません。\n"
                "作図データを作業座標系に合わせますか？（地図上の位置は変わりません）"
                % ("、".join(names), "、".join(olds), target.authid(), target.description()))
            if r != QMessageBox.Yes:
                self._crs_declined = target.authid()
                return False
        elif n and not ask:
            return False
        self._crs_declined = None
        n_tr = n_keep = 0
        for st in stores:
            a, b = st.adopt_crs(target)
            n_tr += a
            n_keep += b
        if sec is not None:
            a, b = self._adopt_section_crs(sec, target)
            n_tr += a
            n_keep += b
        self._map_ctx = None
        self.iface.mapCanvas().refresh()
        if n:
            msg = "作図データの座標系を %s に合わせました（座標変換 %d 件" % (target.authid(), n_tr)
            if n_keep:
                msg += "、別の場所に保存されていた %d 件を地図上の正しい位置に直しました" % n_keep
            self.msg(msg + "）", CP.MSG_SUCCESS)
            if self.panel:
                try:
                    self.panel.draw.layer_tbl.refresh()
                except Exception:
                    pass
        return True

    def _adopt_section_crs(self, lyr, target):
        from .store import convert_features, _create_table
        from .section import SEC_FIELDS
        feats, n_tr, n_keep = convert_features(lyr, target)
        prj = QgsProject.instance()
        prj.removeMapLayer(lyr.id())
        self.sections.layer = None
        _create_table(self.gpkg_path(), "cad_sections", SEC_FIELDS, CP.WKB_LINE, target)
        new = self.sections.plan_layer()
        new.extent()
        out = []
        for g, attrs in feats:
            f = QgsFeature(new.fields())
            f.setGeometry(g)
            for k, v in attrs.items():
                i = new.fields().indexOf(k)
                if i >= 0:
                    f.setAttribute(i, v)
            out.append(f)
        if out:
            new.dataProvider().addFeatures(out)
        new.updateExtents()
        try:
            self.sections.load()
        except Exception:
            pass
        return n_tr, n_keep

    # ------------------------------------------------ 設定
    def load_settings(self):
        q = QgsSettings()
        s = self.settings
        s.layer = q.value(S + "layer", s.layer)
        s.color = q.value(S + "color", s.color)
        s.linetype = q.value(S + "linetype", s.linetype)
        s.width = float(q.value(S + "width", s.width))
        s.text_mm = float(q.value(S + "text_mm", s.text_mm))
        s.scale = float(q.value(S + "scale", s.scale))
        s.angle_step = float(q.value(S + "angle_step", s.angle_step))
        # v0.1.39：測量座標が初期値。数学座標（x横, y縦）はチェックで入れ替える（新しいキー math_xy）
        s.survey_xy = str(q.value(S + "math_xy", "false")).lower() != "true"
        try:
            s.params = json.loads(q.value(S + "params", "{}") or "{}")
        except Exception:
            s.params = {}
        for k in ("angle_fmt", "dist_mode", "dist_unit", "coord_fmt"):
            s.__dict__[k] = q.value(S + k, getattr(s, k))
        # 角度の基準は v0.1.13 から「座標北」が既定（以前の設定は引き継がない）
        s.angle_ref = q.value(S + "angle_ref2", "grid")
        s.sec_angle_ref = q.value(S + "sec_angle_ref", "horiz")
        try:
            s.sec_scale = float(q.value(S + "sec_scale", 200.0))
        except (TypeError, ValueError):
            s.sec_scale = 200.0
        if s.angle_ref not in ("grid", "drawing"):
            s.angle_ref = "grid"        # 真北は廃止（座標北に読み替え）
        if s.dist_mode not in ("plane", "paper"):
            s.dist_mode = "plane"       # 地球上は廃止
        s.dist_prec = int(q.value(S + "dist_prec", s.dist_prec))
        for k in ("ang_prec_dms", "ang_prec_dec"):
            try:
                setattr(s, k, int(q.value(S + k, getattr(s, k))))
            except (TypeError, ValueError):
                pass
        s.confirm_layer = str(q.value(S + "confirm_layer", "true")).lower() in ("true", "1")
        s.snap_on = False  # 作図補助（吸着）は起動時は毎回オフ。吸着の種類（端点・交点…）の選択は記憶する
        try:
            s.snap_flags = json.loads(q.value(S + "snap_flags", "{}") or "{}")
        except Exception:
            s.snap_flags = {}
        s.grid_step = float(q.value(S + "grid_step", s.grid_step))
        self._load_ucs()

    def save_settings(self):
        q = QgsSettings()
        s = self.settings
        for k in ("layer", "color", "linetype", "width", "text_mm", "scale", "angle_step"):
            q.setValue(S + k, getattr(s, k))
        q.setValue(S + "math_xy", "false" if s.survey_xy else "true")
        for k in ("angle_fmt", "dist_mode", "dist_unit", "coord_fmt", "dist_prec", "grid_step", "ang_prec_dms",
                  "ang_prec_dec"):
            q.setValue(S + k, getattr(s, k))
        q.setValue(S + "angle_ref2", s.angle_ref)
        q.setValue(S + "sec_angle_ref", s.sec_angle_ref)
        q.setValue(S + "sec_scale", float(s.sec_scale))
        q.setValue(S + "snap_on", "true" if s.snap_on else "false")
        q.setValue(S + "confirm_layer", "true" if getattr(s, "confirm_layer", True) else "false")
        q.setValue(S + "snap_flags", json.dumps(s.snap_flags or {}))
        # 図面の向き・原点は図面（プロジェクト）ごとに保存
        prj = QgsProject.instance()
        prj.writeEntry("fg_cad_studio", "ucs_angle", "%.12f" % float(s.ucs_angle or 0.0))
        prj.writeEntry("fg_cad_studio", "ucs_origin", "" if not s.ucs_origin else "%.6f,%.6f" % tuple(s.ucs_origin))
        prj.writeEntry("fg_cad_studio", "ucs_set", "1" if s.ucs_set else "0")
        prj.writeEntry("fg_cad_studio", "ucs_ver", "2")      # 2: 図面X軸＝縦軸（北から時計回りで表示）
        try:
            q.setValue(S + "params", json.dumps(s.params, ensure_ascii=False, default=str))
        except Exception:
            pass

    def _load_ucs(self):
        prj = QgsProject.instance()
        a, ok = prj.readEntry("fg_cad_studio", "ucs_angle", "")
        o, ok2 = prj.readEntry("fg_cad_studio", "ucs_origin", "")
        ver, okv = prj.readEntry("fg_cad_studio", "ucs_ver", "")
        try:
            self.settings.ucs_angle = float(a) if a != "" else 90.0
        except ValueError:
            self.settings.ucs_angle = 90.0
        if a != "" and ver != "2":
            # 以前の版の図面X軸は「横」の軸（東から反時計回り）→ 縦の軸（そこから反時計回り90°）に直す
            self.settings.ucs_angle = (self.settings.ucs_angle + 90.0) % 360.0
            old_a = float(a) if a else 0.0
        else:
            old_a = None
        try:
            self.settings.ucs_origin = [float(v) for v in o.split(",")] if o else None
        except ValueError:
            self.settings.ucs_origin = None
        f, ok3 = prj.readEntry("fg_cad_studio", "ucs_set", "")
        if f:
            self.settings.ucs_set = f == "1"
        else:   # 以前の版で向きを決めていたプロジェクト
            self.settings.ucs_set = bool((old_a is not None and abs(old_a) > 1e-12) or self.settings.ucs_origin)

    # ------------------------------------------------ CADレイヤごとのスタイル（プロジェクトに保存）
    def layer_styles(self):
        v, ok = QgsProject.instance().readEntry("fg_cad_studio", "layer_styles", "")
        try:
            d = json.loads(v) if v else {}
            return d if isinstance(d, dict) else {}
        except ValueError:
            return {}

    def set_layer_style(self, name, color, linetype, width):
        if not name:
            return
        d = self.layer_styles()
        new = {"color": color, "linetype": linetype, "width": float(width)}
        if d.get(name) != new:
            d[name] = new
            QgsProject.instance().writeEntry("fg_cad_studio", "layer_styles", json.dumps(d, ensure_ascii=False))

    def layer_style(self, name, store=None):
        """CADレイヤのスタイル：覚えているもの → そのレイヤの地物のもの → None"""
        d = self.layer_styles().get(name)
        if d:
            return d
        if store is None:
            return None
        from qgis.core import QgsFeatureRequest
        for lyr in store.all_layers():
            if lyr.fields().indexOf("linetype") < 0:
                continue
            req = QgsFeatureRequest().setFilterExpression('"cad_layer" = \'%s\'' % name.replace("'", "''"))
            req.setFlags(CP.FR_NOGEOM)
            req.setLimit(1)
            for f in lyr.getFeatures(req):
                return {"color": f["color"] or "#000000", "linetype": f["linetype"] or "continuous",
                        "width": float(f["width"] or 0.25)}
        return None

    def refresh_unit_widgets(self, origin=None):
        ws = []
        if self.panel:
            ws.append(self.panel.draw)
        if self.section_win:
            ws.append(self.section_win.draw)
        for w in ws:
            if w is not origin:
                w._units_from_settings()

    def refresh_aid_widgets(self, origin=None):
        for w in ([self.panel.draw] if self.panel else []) + ([self.section_win.draw] if self.section_win else []):
            if w is not origin:
                w._aid_from_settings()

    def update_ucs_marker(self):
        """図面X軸が地図の東と違うとき、原点（未設定なら画面の左下寄り）に軸記号を表示"""
        from qgis.core import QgsWkbTypes, QgsPointXY
        from qgis.gui import QgsRubberBand
        from qgis.PyQt.QtGui import QColor
        cv = self.iface.mapCanvas()
        if not hasattr(self, "_ucs_rb"):
            self._ucs_rb = []
            cv.extentsChanged.connect(self.update_ucs_marker)
        for rb in self._ucs_rb:
            cv.scene().removeItem(rb)
        self._ucs_rb = []
        s = self.settings
        if not s.ucs_set and not s.ucs_origin:
            return
        mupp = cv.mapUnitsPerPixel()
        L = 48 * mupp
        if s.ucs_origin:
            o = tuple(s.ucs_origin)
        else:
            e = cv.extent()
            o = (e.xMinimum() + 70 * mupp, e.yMinimum() + 70 * mupp)
        a = float(s.ucs_angle if s.ucs_angle is not None else 90.0)
        # 図面X軸＝縦軸（赤）、図面Y軸＝X軸から時計回り90°（緑）
        for ang, col, lab in ((a, "#d62728", "X"), (a - 90, "#2e7d32", "Y")):
            rb = QgsRubberBand(cv, CP.GT_LINE)
            rb.setColor(QColor(col))
            rb.setWidth(3)
            tip = G.polar(o, L, ang)
            for q in (o, tip):
                rb.addPoint(QgsPointXY(*q), False)
            rb.addPoint(QgsPointXY(*G.polar(tip, 10 * mupp, ang + 150)), False)
            rb.addPoint(QgsPointXY(*tip), False)
            rb.addPoint(QgsPointXY(*G.polar(tip, 10 * mupp, ang - 150)), True)
            self._ucs_rb.append(rb)

    def gpkg_path(self):
        p, ok = QgsProject.instance().readEntry("fg_cad_studio", "gpkg", "")
        return p or default_gpkg_path()

    def plan_title(self):
        """作図データのレイヤ名の頭（XX → XX_線・XX_点・XX_文字・XX_3D線・XX_3D点・XX_断面線）"""
        t, ok = QgsProject.instance().readEntry("fg_cad_studio", "title", "")
        return t.strip() or "FG CAD"

    def set_plan_title(self, t):
        t = (t or "").strip() or "FG CAD"
        QgsProject.instance().writeEntry("fg_cad_studio", "title", t)
        st = self._plan_store
        if st is not None:
            st.title = t
            from .store import KINDS
            for k, lyr in st.layers.items():
                try:
                    lyr.setName("%s_%s" % (t, KINDS[k][0]))
                except RuntimeError:
                    pass
        try:
            if self.sections.layer is not None:
                self.sections.layer.setName("%s_断面線" % t)
        except RuntimeError:
            pass
        if self.panel:
            self.panel.update_path()

    def set_gpkg_path(self, p):
        QgsProject.instance().writeEntry("fg_cad_studio", "gpkg", p)
        self._plan_store = None
        self._map_ctx = None
        self.sections.stores = {}
        self.sections.layer = None

    def import_gpkg(self, name):
        """取り込んだ図面の保存先（<作図データ>_imports/<図面のファイル名>.gpkg。同名があれば _2, _3 …）"""
        import re as _re
        base = os.path.splitext(self.gpkg_path())[0] + "_imports"
        stem = _re.sub(r'[\\/:*?"<>|]+', "_", name).strip() or "drawing"
        p = os.path.join(base, stem + ".gpkg")
        k = 2
        while os.path.exists(p) or any(getattr(st, "gpkg", None) == p for st in self.import_stores):
            p = os.path.join(base, "%s_%d.gpkg" % (stem, k))
            k += 1
        return p

    def unique_title(self, name):
        """取り込んだ図面の名前（レイヤ名の頭）。同じ名前の図面があれば (2), (3) …"""
        titles = set()
        for st in self.import_stores:
            try:
                st.layers["line"].id()
                titles.add(st.title)
            except (RuntimeError, KeyError):
                continue
        t, k = name, 2
        while t in titles:
            t = "%s (%d)" % (name, k)
            k += 1
        return t

    def remove_store(self, st):
        """取り込んだ図面を、プロジェクトのレイヤとファイルから削除する。戻り値: ファイルを消せたか"""
        prj = QgsProject.instance()
        ids = []
        for l in st.all_layers():
            try:
                ids.append(l.id())
            except RuntimeError:
                pass
        if ids:
            prj.removeMapLayers(ids)
        # 空になったグループを片づける
        root = prj.layerTreeRoot()
        g = root
        chain = []
        for nm in st.group_path:
            g = g.findGroup(nm) if g is not None else None
            if g is None:
                break
            chain.append(g)
        for g in reversed(chain[1:]):
            if not g.children():
                g.parent().removeChildNode(g)
        if st in self.import_stores:
            self.import_stores.remove(st)
        ok = True
        for suf in ("", "-wal", "-shm"):
            f = st.gpkg + suf
            if os.path.exists(f):
                try:
                    os.remove(f)
                except OSError:
                    ok = False
        return ok

    # ------------------------------------------------ 保存
    def data_files(self):
        """作図データの GPKG（平面図・取り込み・断面図・断面図の取り込み）"""
        paths = []
        try:
            paths.append(self.gpkg_path())
        except Exception:
            pass
        stores = list(self._alive_stores()) + list(self.sections.stores.values())
        for lst in self.sections.imp_stores.values():
            stores += lst
        for st in stores:
            paths.append(st.gpkg)
        out = []
        for p in paths:
            if p and p not in out and os.path.exists(p):
                out.append(p)
        return out

    @staticmethod
    def checkpoint(path):
        """GPKG の書き込み途中のログ（-wal）を本体に書き込む → 成功したか"""
        import sqlite3
        try:
            con = sqlite3.connect(path, timeout=5)
            try:
                r = con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            finally:
                con.close()
            return r is None or r[0] == 0
        except Exception:
            return False

    def save_all(self, parent=None):
        """断面図・作図データのファイルを書き込み、QGIS のプロジェクトも保存する → メッセージ"""
        import time
        from qgis.PyQt.QtWidgets import QFileDialog, QMessageBox
        files = self.data_files()
        prj = QgsProject.instance()
        path = prj.fileName()
        if not path:
            path, _ = QFileDialog.getSaveFileName(parent or self.iface.mainWindow(), "QGISプロジェクトを保存",
                                                  os.path.dirname(self.gpkg_path()) if files else "",
                                                  "QGIS プロジェクト (*.qgz *.qgs)")
            if path and not path.lower().endswith((".qgz", ".qgs")):
                path += ".qgz"
        if path:
            self.save_settings()
            ok = prj.write(path)
        else:
            ok = False
        # プロジェクトの保存のあとで、作図データの書き込み途中のログ（-wal）を本体へ
        busy = [os.path.basename(p) for p in files if not self.checkpoint(p)]
        t = time.strftime("%H:%M:%S")
        if path and ok:
            msg = "保存しました（%s）：作図データのファイル %d 個とプロジェクト「%s」" % (t, len(files), os.path.basename(path))
        elif path:
            msg = "作図データのファイルは書き込みましたが、プロジェクトを保存できませんでした（%s）" % t
            QMessageBox.warning(parent, "保存", msg + "\n" + (prj.error() or ""))
        else:
            msg = "作図データのファイル %d 個を書き込みました（%s）。プロジェクトは保存していません" % (len(files), t)
        if busy:
            msg += "（使用中のため一部はQGISを閉じるときに書き込みます）"
        self.msg(msg)
        return msg

    # ------------------------------------------------ データ単位（作図データ・取込データ）
    def _section_of_import(self, st):
        for sid, lst in self.sections.imp_stores.items():
            if st in lst:
                return self.sections.sections.get(sid) or self.sections.load().get(sid)
        return None

    def _forget_layers(self, layers):
        """消すデータ単位のレイヤを参照している「ひとつ戻す／進む」の記録を捨てる"""
        ids = set(id(l) for l in layers)
        stores = list(self._alive_stores()) + list(self.sections.stores.values())
        for lst in self.sections.imp_stores.values():
            stores += lst
        for st in stores:
            for name in ("undo_stack", "redo_stack"):
                stack = getattr(st, name, [])
                new = []
                for ops in stack:
                    ops = [op for op in ops if id(op[1]) not in ids]
                    if ops:
                        new.append(ops)
                stack[:] = new

    def remove_container(self, ctx, st):
        """取込データをデータ単位（ファイル）ごと削除"""
        self._forget_layers(list(st.layers.values()))
        sd = self._section_of_import(st)
        if sd is not None:
            self.sections.remove_import(sd, st)
            if self.section_win is not None:
                self.section_win.refresh_layers()
        else:
            self.remove_store(st)

    def rename_container(self, ctx, st, title):
        sd = self._section_of_import(st)
        if sd is not None:
            self.sections.rename_import(sd, st, title)
            return
        old = st.title
        st.title = title
        for kind, lyr in st.layers.items():
            jname = lyr.name()[len(old) + 1:] if lyr.name().startswith(old + "_") else lyr.name().rsplit("_", 1)[-1]
            lyr.setName("%s_%s" % (title, jname))
        root = QgsProject.instance().layerTreeRoot()
        g = root.findGroup(st.group_path[0]) if st.group_path else None
        if g is not None and len(st.group_path) > 1:
            sub = g.findGroup(st.group_path[-1])
            if sub is not None:
                sub.setName(title)
        st.group_path = list(st.group_path[:-1]) + [title]

    def move_container(self, ctx, src, dest, prefix="", skip=()):
        """取込データの地物を作図データ dest へ移し、取込データを削除する → 移した件数。
        CADレイヤ名の頭に prefix を付ける。skip のCADレイヤは移さない。
        取り込み1回分のグループ（src）は残すので、移したあとも「データ単位」で選べる"""
        import uuid
        from .layer_table import all_features
        tag = "%s|%s" % (uuid.uuid4().hex[:10], src.title)
        n = 0
        for kind, lyr in src.layers.items():
            k2 = kind if kind in dest.layers else kind.replace("3d", "")
            if k2 not in dest.layers:
                continue
            names = lyr.fields().names()
            items = []
            for f in all_features(lyr):
                a = dict(zip(names, f.attributes()))
                a.pop("fid", None)
                a = {k: v for k, v in a.items() if not (v is None or (hasattr(v, "isNull") and v.isNull()))}
                nm = str(a.get("cad_layer") or "0")
                if nm in skip:
                    continue
                a["cad_layer"] = prefix + nm
                if not a.get("src"):
                    a["src"] = tag
                items.append((QgsGeometry(f.geometry()), a))
            if items:
                dest.add_to_layer(dest.layers[k2], items)
                dest.layers[k2].updateExtents()
                n += len(items)
        self.remove_container(ctx, src)
        return n

    def sub_gpkg(self, kind, sid):
        """断面・取込は別ファイルに保存（開いている GPKG にテーブルを追加しない）"""
        base = os.path.splitext(self.gpkg_path())[0]
        return os.path.join(base + "_" + kind, "%s.gpkg" % sid)

    def set_dem(self, d):
        from .dem import DemSampler
        if not d:
            self.settings.dem = None
            return
        cache = os.path.join(os.path.dirname(self.gpkg_path()), "fg_cad_gsi_cache")
        if d == "gsi":
            self.settings.dem = DemSampler("gsi", QgsProject.instance().crs(), cache_dir=cache)
        else:
            lyr = QgsProject.instance().mapLayer(d)
            self.settings.dem = DemSampler(lyr, QgsProject.instance().crs()) if isinstance(lyr, QgsRasterLayer) else None

    # ------------------------------------------------ ストア・コンテキスト
    def plan_store(self):
        if self._plan_store is not None:
            try:
                self._plan_store.layers["line"].id()
                return self._plan_store
            except RuntimeError:
                self._plan_store = None
        from .section import SEC_FIELDS
        from qgis.core import QgsWkbTypes
        crs = self.target_crs()
        self._plan_store = CadStore(self.gpkg_path(), space="plan", title=self.plan_title(), crs=crs,
                                    kinds=("line", "point", "text", "line3d", "point3d", "fill", "poly3d"),
                                    extra_tables=[("cad_sections", SEC_FIELDS, CP.WKB_LINE, crs)])
        if self._plan_store.recreated:
            self.msg("作図データ（%s）が見つからなかったため、新しく作りました（中身は空です）。"
                     "基本設定（図面の向き・縮尺・単位など）はプロジェクトに保存されているので、そのまま使えます"
                     % os.path.basename(self.gpkg_path()), CP.MSG_WARNING)
        return self._plan_store

    def msg(self, text, level=CP.MSG_INFO):
        self.iface.messageBar().pushMessage("FG CAD Studio", text, level, 6)

    def make_ctx(self, canvas, store, space="plan", status=None):
        ctx = CadContext(canvas, store, self.settings, self.iface, status, self.msg, space)
        if space == "plan":
            # 平面図の選択・編集は、作図データに加えて取り込んだ図面も対象にする
            ctx.extra_stores = lambda: [st for st in self._alive_stores() if st is not store]
        return ctx

    def map_ctx(self):
        st = self.plan_store()
        if self._map_ctx is None or self._map_ctx.store is not st:
            self._map_ctx = self.make_ctx(self.iface.mapCanvas(), st, "plan")
        return self._map_ctx

    # ------------------------------------------------ 断面
    def start_section_tool(self, mode, ve, step):
        self.sections.plan_layer()
        self._sec_step = step
        ctx = self.map_ctx()
        if mode == "draw":
            cmd = NewSectionCmd(self._cb_new_section)
        elif mode == "pick":
            cmd = PickSectionCmd(self._cb_new_section)
        else:
            cmd = CrossBatchCmd(self._cb_cross)
        self.settings.params.setdefault(cmd.key, {})["ve"] = ve
        ctx.cmd = cmd
        ctx.status_cb = lambda m: self.iface.mainWindow().statusBar().showMessage(m, 8000)
        self._sec_tool = CadTool(self.iface.mapCanvas(), cmd, ctx)
        self.iface.mapCanvas().setMapTool(self._sec_tool)
        self.iface.mapCanvas().setFocus()

    def remember_batch(self, sds, label):
        """作った断面のグループを覚える（「元に戻す」で消せるように）"""
        ids = [sd.id for sd in sds if sd is not None]
        if ids:
            self.section_batches.append((label, ids))
            del self.section_batches[:-30]
        if self.panel:
            self.panel.refresh_section_list()

    def delete_sections(self, sids):
        """断面を削除（断面線・断面図に描いたもの・断面図のファイル）→ 削除した数"""
        n = 0
        mgr = self.sections
        secs = mgr.load()
        for sid in sids:
            sd = secs.get(sid)
            if sd is None:
                continue
            st = mgr.stores.get(sid)
            try:
                path = st.gpkg if st is not None else mgr.section_path(sd)
            except Exception:
                path = None
            if self.section_win is not None and self.section_win.sd is not None and self.section_win.sd.id == sid:
                self.section_win.sd = None
                self.section_win.canvas.setLayers([])
            mgr.delete(sd)
            try:
                mgr.forget(sd)
            except Exception:
                pass
            for suf in ("", "-wal", "-shm"):
                try:
                    if path and os.path.exists(path + suf):
                        os.remove(path + suf)
                except OSError:
                    pass
            n += 1
        self.section_batches = [(l, [i for i in ids if i not in sids]) for l, ids in self.section_batches]
        self.section_batches = [(l, ids) for l, ids in self.section_batches if ids]
        if self.section_win is not None:
            self.section_win.refresh_list()
        if self.panel:
            self.panel.refresh_section_list()
        return n

    def _cb_new_section(self, pts, name, ve):
        sd = self.sections.create(pts, name=name, ve=ve, step=self._sec_step, kind="縦断")
        self.remember_batch([sd], "断面「%s」" % sd.name)
        self._fill_ground(sd)
        self.iface.mapCanvas().unsetMapTool(self._sec_tool)
        self.open_section_window(sd.id)
        return "断面「%s」を作成（L=%.1f m）" % (sd.name, sd.length)

    def _cb_cross(self, pl, step, left, right, station, make_long, ve_long):
        from .commands import fmt_station
        n_long = len([s for s in self.sections.load().values() if s.kind == "縦断"]) + 1
        # 横断面の名前の頭（例「A測線_No.」→ A測線_No.0, A測線_No.1 …）。空なら「中心線n_No.」
        head = (self.settings.params.get("cross_batch", {}).get("prefix") or "").strip() or ("中心線%d_No." % n_long)
        head = head.replace("{n}", str(n_long))
        base = re.sub(r"[_\s]*No\.?$", "", head) or head          # 縦断面・グループの名前（「_No.」を除いた部分）
        made = []
        first = None
        if make_long:
            sd = self.sections.create(pl, name=base + "_縦断", ve=ve_long, step=self._sec_step, kind="縦断")
            self._fill_ground(sd)
            first = sd
            made.append(sd)
        n = 0
        for s, p, a in G.measure_points(pl, step, 0.0, include_end=True):
            le, re_ = G.polar(p, left, a + 90), G.polar(p, right, a - 90)
            st_txt = fmt_station(s, station)
            if head.endswith(("No.", "No")) and st_txt.startswith("No."):
                st_txt = st_txt[3:]
            sd = self.sections.create([le, re_], name=head + st_txt if head.endswith(("No.", "No", "_", "-")) else
                                      "%s_%s" % (head, st_txt), ve=1.0,
                                      step=min(self._sec_step, max(0.2, (left + right) / 100.0)), x0=-left,
                                      kind="横断", parent=base, station=s)
            self._fill_ground(sd)
            first = first or sd
            made.append(sd)
            n += 1
        self.remember_batch(made, "%s（横断 %d%s）" % (base, n, "＋縦断" if make_long else ""))
        self.iface.mapCanvas().unsetMapTool(self._sec_tool)
        if first:
            self.open_section_window(first.id)
        return "横断 %d 断面%s を作成しました" % (n, "＋縦断" if make_long else "")

    def _fill_ground(self, sd):
        dem = self.settings.dem
        if dem is None:
            self.msg("DEMが未設定のため地表線は作成していません（断面図タブで標高の取得元を選び、断面図ウィンドウの「外部データ取込」→「地表線を DEM から取り直す」）", CP.MSG_WARNING)
            return
        prof, rng = self.sections.ground(sd, dem)
        if rng:
            self.sections.grid(sd, rng[0], rng[1])

    def open_section_georef(self, target=None, parent=None):
        """地図で2点を選んで、断面図CADをその2点に合わせて取り込む"""
        if not self.ensure_work_crs():
            return None
        if not self.crs_ok_for_drawing(parent):
            return None
        from . import section_georef
        return section_georef.start(self, target, parent)

    def open_section_window(self, sid=None):
        if not self.ensure_work_crs():
            return None
        from .section import SectionWindow
        if self.section_win is None:
            # 親を持たない独立したウィンドウにする。QGIS のウィンドウの子にすると、macOS では子のほうが
            # 常に手前に出て、QGIS のウィンドウに戻れなくなる（隠れたように見える）
            self.section_win = SectionWindow(self, None)
            self.section_win.setWindowFlags(Qt.Window)
        self.section_win.show_section(sid)
        self.section_win.raise_()
        self.section_win.activateWindow()

    # ------------------------------------------------ ダイアログ
    def _on_layers_added(self, layers):
        """QGIS の標準機能で DXF を開いたら、FG CAD Studio での読み込みを案内する（標準の読込は文字が点になる等）"""
        paths = []
        for lyr in layers:
            try:
                if lyr.customProperty("fgcad/kind") is not None or lyr.providerType() != "ogr":
                    continue
                src = lyr.source().split("|")[0]
            except Exception:
                continue
            if src.lower().endswith(".dxf") and src not in paths and src not in self._dxf_hinted:
                paths.append(src)
        for src in paths:
            self._dxf_hinted.add(src)
            from qgis.PyQt.QtWidgets import QPushButton
            bar = self.iface.messageBar()
            w = bar.createMessage("FG CAD Studio",
                                  "「%s」を QGIS の標準機能で開きました。標準の読み込みでは、文字が点（まる）になったり、"
                                  "ブロック・円弧・寸法が崩れたりすることがあります。FG CAD Studio で読み込むと、"
                                  "文字・円弧・ブロックを保ったまま取り込めます。" % os.path.basename(src))
            b = QPushButton("FG CAD Studio で読み込む")
            b.clicked.connect(lambda chk=False, p=src: self.open_import(path=p))
            w.layout().addWidget(b)
            bar.pushWidget(w, CP.MSG_INFO, 20)

    def open_import(self, target_store=None, parent=None, path=None):
        if not self.ensure_work_crs():
            return None
        from .io_dialogs import ImportDialog
        dlg = ImportDialog(self, parent or self.iface.mainWindow(), target_store)
        if path:
            dlg.path.setText(path)
        dlg.exec_()
        return dlg.result_store

    def open_export(self, store=None, parent=None, section=None):
        if not self.ensure_work_crs():
            return None
        from .io_dialogs import ExportDialog
        dlg = ExportDialog(self, parent or self.iface.mainWindow(), store, section)
        dlg.exec_()

    def open_layout_export(self):
        if not self.ensure_work_crs():
            return None
        from .layout_export import LayoutExportDialog
        if not QgsProject.instance().layoutManager().printLayouts():
            QMessageBox.information(self.iface.mainWindow(), "FG CAD Studio",
                                    "印刷レイアウトがありません。先にレイアウトで用紙・縮尺を整えてください")
            return
        LayoutExportDialog(self, self.iface.mainWindow()).exec_()

    def open_georef(self):
        if not self.ensure_work_crs():
            return None
        from .georef import GeorefDialog
        dlg = GeorefDialog(self, self.iface.mainWindow())
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        self._dlgs.append(dlg)
        dlg.show()
