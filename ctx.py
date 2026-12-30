# -*- coding: utf-8 -*-
"""
FG CAD Studio - 作図コンテキスト（現在のスタイル・パラメータ・CADレイヤへの書込み・元に戻す）
"""
import json
import math

from qgis.PyQt.QtGui import QTransform
from qgis.core import QgsGeometry, QgsPointXY, QgsFeature, QgsFeatureRequest, QgsWkbTypes, Qgis

from .core import geom as G
from .core import units as U
from .tools import pts_to_geom, polygon_at, geom_parts
from . import compat as CP


class Settings(object):
    def __init__(self):
        self.layer = "0"
        self.color = "#000000"
        self.linetype = "continuous"
        self.width = 0.25
        self.text_mm = 2.5
        self.scale = 500.0
        self.angle_step = 15.0
        self.survey_xy = True        # 測量座標（X＝縦・北, Y＝横・東）が初期値。数学座標はチェックで入れ替え
        self.lock_angle = None
        self.lock_dist = None
        self.dem = None
        self.params = {}        # cmd_key -> {param: value}
        # 図面の座標系（図面X軸の向き・原点）と表示
        self.ucs_angle = 90.0         # 図面X軸（縦軸）の向き（地図の東から反時計回りの数学角, 度）。90 = 北
        #   図面X軸は測量座標と同じく「縦」の軸。図面Y軸はX軸から時計回り90°（＝図面の横）
        self.ucs_origin = None        # 図面座標の原点（地図座標）。None なら地図原点
        self.ucs_set = False          # 図面X軸の向きを決めたか（未設定なら水平・垂直などの前に確認する）
        self.sec_angle_ref = "horiz"  # 断面図の角度の基準：horiz=水平から反時計回り / zenith=Z軸（天頂）から時計回り
        self.sec_scale = 200.0        # 断面図の作図縮尺（横）
        self.angle_ref = "grid"       # grid=方位角(座標北から時計回り, 既定) / drawing=図面の横（Y軸）から反時計回り（CADと同じ）
        self.angle_fmt = "dms"        # dms / dec
        self.dist_mode = "plane"      # plane=図面上(座標平面) / paper=用紙上 / earth=地球上(楕円体面)
        self.dist_unit = "m"          # mm / m / km
        self.dist_prec = 3            # 距離の小数点以下の桁
        self.ang_prec_dms = 1         # 角度（度分秒）の秒の小数点以下の桁
        self.ang_prec_dec = 4         # 角度（10進）の度の小数点以下の桁
        self.confirm_layer = True     # ツールを選ぶたびに、書き込む CAD レイヤを確認する
        self.coord_fmt = "map"        # map=地図座標 / ucs=図面座標 / dec=緯度経度10進 / dms=緯度経度度分秒
        # 作図補助
        self.snap_on = False          # 作図補助は最初オフ
        self.snap_flags = {}
        self.grid_step = 1.0
        self.ortho = False            # 直交（図面X軸・Y軸方向のみ）
        self.polar = False            # 角度刻み（Shift と同じ）を常時
        self.ref_mode = None          # par=基準線に平行 / perp=基準線に直角
        self.ref_angle = None


class CadContext(object):
    def __init__(self, canvas, store, settings, iface=None, status_cb=None, msg_cb=None, space="plan"):
        self.canvas = canvas
        self.store = store
        self.s = settings
        self.iface = iface
        self.status_cb = status_cb
        self.msg_cb = msg_cb
        self.space = space
        self.active_tool = None
        self.cmd = None
        self._ops = None
        self.on_lock_changed = None
        self.on_aid_changed = None
        self.section = None           # 断面図の作図では、その断面（表示順の記録先）
        self.extra_stores = None      # 選択・編集の対象にするほかの作図データ（平面図では取り込んだ図面）

    def edit_stores(self):
        out = [self.store]
        if self.extra_stores:
            try:
                out += list(self.extra_stores())
            except Exception:
                pass
        return out

    def edit_layers(self):
        out = []
        for st in self.edit_stores():
            try:
                out += [l for l in st.all_layers() if l.isValid()]
            except RuntimeError:
                pass
        return out

    def store_of(self, lyr):
        for st in self.edit_stores():
            try:
                if lyr in st.layers.values():
                    return st
            except RuntimeError:
                pass
        return self.store

    # ------------------------------------------------ 表示
    def status(self, msg):
        if self.status_cb:
            self.status_cb(msg)

    def info(self, msg):
        if self.msg_cb:
            self.msg_cb(msg, CP.MSG_INFO)

    def warn(self, msg):
        if self.msg_cb:
            self.msg_cb(msg, CP.MSG_WARNING)

    def message(self, msg):
        if self.msg_cb:
            self.msg_cb(msg, CP.MSG_SUCCESS)

    # ------------------------------------------------ パラメータ
    def param(self, key):
        cmd = self.cmd
        vals = self.s.params.get(cmd.key, {}) if cmd else {}
        if key in vals:
            return vals[key]
        for p in (cmd.params if cmd else []):
            if p[0] == key:
                return p[2]
        return None

    def set_param(self, key, v):
        self.s.params.setdefault(self.cmd.key, {})[key] = v
        if self.on_lock_changed:
            self.on_lock_changed()

    def lock_angle(self):
        return self.s.lock_angle

    def lock_dist(self):
        return self.s.lock_dist

    def set_lock_angle_map(self, a_map):
        """地図角で受け取り、現在の基準の角度として固定欄へ"""
        last = self.active_tool.last_point() if self.active_tool else None
        if self.space != "plan":
            t = self.real_angle(a_map)
            self.set_lock_angle(G.norm_deg(90.0 - t) if self.ref() == "zenith" else G.norm_deg(t))
            return
        if self.ref() == "grid":
            v = G.norm_deg(90.0 - a_map)
        elif self.ref() == "true":
            v = G.norm_deg(self.true_north_angle(last or (0, 0)) - a_map)
        else:
            v = G.norm_deg(a_map - self.ucs())
        self.set_lock_angle(v)

    def input_dist_to_plane(self, v):
        """入力された距離（表示単位・距離モード）→ 図面（座標平面）上の距離"""
        m = v / U.UNIT_FACTOR.get(self.s.dist_unit, 1.0)
        if self.s.dist_mode == "paper":
            return m * self.drawing_scale()
        return m

    def set_lock_angle(self, v):
        self.s.lock_angle = v
        if self.on_lock_changed:
            self.on_lock_changed()

    def angle_step(self):
        return self.s.angle_step or 15.0

    def angle_base(self, tool, last):
        """Shift の角度刻みの基準＝図面X軸"""
        return self.ucs()

    def survey_xy(self):
        """座標を X（縦・北）, Y（横・東）の順で読み書きするか（平面図のみ。断面図は 横, 縦）"""
        return self.space == "plan" and bool(self.s.survey_xy)

    # ------------------------------------------------ 図面座標系・角度・距離・座標の表記
    def ucs(self):
        """図面の横（図面Y軸）の向き（地図の数学角）＝ 水平・Shift刻み・水平寸法・2点長方形の基準。
        平面図では図面X軸（縦軸, s.ucs_angle）から時計回り90°。断面図では横（0°）"""
        if self.space != "plan":
            return 0.0
        a = self.s.ucs_angle
        return G.norm_deg((90.0 if a is None else float(a)) - 90.0)

    def xaxis(self):
        """図面X軸（縦軸）の向き（地図の数学角）"""
        return G.norm_deg(self.ucs() + 90.0)

    def ucs_origin(self):
        o = self.s.ucs_origin if self.space == "plan" else None
        return tuple(o) if o else (0.0, 0.0)

    def _crs(self):
        try:
            return self.canvas.mapSettings().destinationCrs()
        except Exception:
            from qgis.core import QgsProject
            return QgsProject.instance().crs()

    def _geo_ok(self):
        c = self._crs()
        return self.space == "plan" and c is not None and c.isValid()

    def true_north_angle(self, p):
        """点 p における真北の方向（地図座標上の数学角, 度）。子午線収差を含む"""
        if not self._geo_ok():
            return 90.0
        from qgis.core import QgsCoordinateTransform, QgsCoordinateReferenceSystem, QgsProject, QgsPointXY
        try:
            tr = QgsCoordinateTransform(self._crs(), QgsCoordinateReferenceSystem("EPSG:4326"), QgsProject.instance())
            ll = tr.transform(QgsPointXY(p[0], p[1]))
            q = tr.transform(QgsPointXY(ll.x(), ll.y() + 1e-4), CP.TR_REVERSE)
            return G.angle_deg(p, (q.x(), q.y()))
        except Exception:
            return 90.0

    def screen_angle(self):
        """地図表示の右向き（水平）が地図座標でどの向きか（度）。断面では 0"""
        if self.space != "plan":
            return 0.0
        try:
            m2p = self.canvas.getCoordinateTransform()
            w, h = self.canvas.width(), self.canvas.height()
            a = m2p.toMapCoordinates(int(w / 2), int(h / 2))
            b = m2p.toMapCoordinates(int(w / 2) + 100, int(h / 2))
            return G.norm_deg(math.degrees(math.atan2(b.y() - a.y(), b.x() - a.x())))
        except Exception:
            return 0.0

    def ref(self):
        if self.space != "plan":
            return "zenith" if getattr(self.s, "sec_angle_ref", "horiz") == "zenith" else "horiz"
        return self.s.angle_ref or "grid"

    def dir_value(self, p1, p2):
        """方向角を現在の基準で（度, 0〜360）"""
        a = G.angle_deg(p1, p2)
        r = self.ref()
        if r in ("horiz", "zenith"):
            t = self.real_angle(a)
            return G.norm_deg(90.0 - t) if r == "zenith" else G.norm_deg(t)
        if r == "grid":
            return G.norm_deg(90.0 - a)
        if r == "true":
            return G.norm_deg(self.true_north_angle(p1) - a)
        return G.norm_deg(a - self.ucs())

    def angle_to_map(self, v, at=None):
        """現在の基準で入力された角度 → 地図の数学角"""
        r = self.ref()
        if r == "horiz":
            return self.canvas_angle(v)
        if r == "zenith":
            return self.canvas_angle(90.0 - v)
        if r == "grid":
            return 90.0 - v
        if r == "true":
            return self.true_north_angle(at or (0, 0)) - v
        return v + self.ucs()

    def fmt_ang(self, deg):
        return U.fmt_angle(deg, self.s.angle_fmt, int(getattr(self.s, "ang_prec_dms", 1)),
                           int(getattr(self.s, "ang_prec_dec", 4)))

    def fmt_dir(self, p1, p2):
        r = self.ref()
        pre = {"grid": "方位(座標北) ", "true": "方位(真北) ", "horiz": "水平から ", "zenith": "天頂角 "}.get(r, "θ=")
        return pre + self.fmt_ang(self.dir_value(p1, p2))

    def _da(self):
        from qgis.core import QgsDistanceArea, QgsProject
        da = QgsDistanceArea()
        da.setSourceCrs(self._crs(), QgsProject.instance().transformContext())
        ell = QgsProject.instance().ellipsoid()
        da.setEllipsoid(ell if ell and ell.upper() != "NONE" else "EPSG:7019")
        return da

    def dist_value(self, p1, p2):
        """現在の距離モードで p1-p2 の距離（m。用紙上は mm→m 換算した値）"""
        m = self.s.dist_mode
        ve = self.vex()
        if ve != 1.0:                       # 断面図：鉛直表示倍率を外した実際の距離
            d = math.hypot(p2[0] - p1[0], (p2[1] - p1[1]) / ve)
            return d / self.drawing_scale() if m == "paper" else d
        if m == "paper":
            return G.dist(p1, p2) / self.drawing_scale()
        if m == "earth" and self._geo_ok():
            try:
                from qgis.core import QgsPointXY
                return self._da().measureLine(QgsPointXY(p1[0], p1[1]), QgsPointXY(p2[0], p2[1]))
            except Exception:
                pass
        return G.dist(p1, p2)

    def poly_dist(self, pts):
        return sum(self.dist_value(pts[i], pts[i + 1]) for i in range(len(pts) - 1))

    def fmt_len_value(self, v_m, with_unit=True):
        return U.fmt_len(v_m, self.s.dist_unit, self.s.dist_prec, with_unit)

    def fmt_dist(self, p1, p2, with_unit=True):
        return self.fmt_len_value(self.dist_value(p1, p2), with_unit)

    def area_value(self, pts):
        m = self.s.dist_mode
        plane = 0.5 * abs(sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1]
                              for i in range(len(pts))))
        plane /= self.vex()
        if m == "paper":
            return plane / self.drawing_scale() ** 2
        if m == "earth" and self._geo_ok():
            try:
                from qgis.core import QgsGeometry, QgsPointXY
                g = QgsGeometry.fromPolygonXY([[QgsPointXY(p[0], p[1]) for p in list(pts) + [pts[0]]]])
                return self._da().measureArea(g)
            except Exception:
                pass
        return plane

    def dist_mode_label(self):
        return {"plane": "地球上", "paper": "図面上", "earth": "楕円体面上"}.get(self.s.dist_mode, "")

    def to_ucs(self, p):
        o = self.ucs_origin()
        d = G.sub(p, o)
        return G.rotate_pts([d], (0, 0), -self.ucs())[0]

    def from_ucs(self, q):
        o = self.ucs_origin()
        r = G.rotate_pts([q], (0, 0), self.ucs())[0]
        return (r[0] + o[0], r[1] + o[1])

    def fmt_coord(self, p, prec=None, multiline=True):
        f = self.s.coord_fmt if self.space == "plan" else "map"
        pr = self.s.dist_prec if prec is None else prec
        sep = "\n" if multiline else "  "
        nf = "%." + str(int(pr)) + "f"
        if f in ("dec", "dms") and self._geo_ok():
            from qgis.core import QgsCoordinateTransform, QgsCoordinateReferenceSystem, QgsProject, QgsPointXY
            tr = QgsCoordinateTransform(self._crs(), QgsCoordinateReferenceSystem("EPSG:4326"), QgsProject.instance())
            ll = tr.transform(QgsPointXY(p[0], p[1]))
            if f == "dec":
                return ("緯度 %.8f°" + sep + "経度 %.8f°") % (ll.y(), ll.x())
            return "緯度 " + U.fmt_angle(ll.y(), "dms", 3) + sep + "経度 " + U.fmt_angle(ll.x(), "dms", 3)
        if f == "ucs" and self.space == "plan":
            q = self.to_ucs(p)                       # (図面Y＝横, 図面X＝縦)
            if self.survey_xy():
                return ("X=" + nf + sep + "Y=" + nf) % (q[1], q[0])
            return ("x=" + nf + sep + "y=" + nf) % q
        if self.survey_xy():
            return ("X=" + nf + sep + "Y=" + nf) % (p[1], p[0])
        return ("x=" + nf + sep + "y=" + nf) % (p[0], p[1])

    def parse_input(self, text, last, cur):
        """キーボード入力 → ("point", p) / ("dist", d) / ("angle", 地図角) / None

        角度・相対座標は「図面の座標系（または方位）」の基準で解釈する。
        座標は座標の表記設定（地図/図面/緯度経度10進・度分秒）で解釈する。
        """
        s = text.strip().replace("，", ",").replace("＜", "<").replace("＠", "@")
        if not s:
            return None
        num = r"[-+]?\d+(?:\.\d*)?(?:[eE][-+]?\d+)?|[-+]?\.\d+"
        import re
        m = re.fullmatch(r"@\s*(\S+?)\s*<\s*(.+)", s)
        if m and last is not None:
            a = self.angle_to_map(U.parse_angle(m.group(2)), last)
            return "point", self.polar_real(last, float(m.group(1)), a)
        m = re.fullmatch(r"@\s*(%s)\s*,\s*(%s)" % (num, num), s)
        if m and last is not None:
            a, b = float(m.group(1)), float(m.group(2))
            if self.s.coord_fmt in ("map", "ucs") and self.survey_xy():
                a, b = b, a                           # X（北・縦）, Y（東・横）の順 → (横, 縦)
            d = G.rotate_pts([(a, b)], (0, 0), self.ucs() if self.ref() == "drawing" else 0.0)[0]
            return "point", (last[0] + d[0], last[1] + d[1])
        m = re.fullmatch(r"<\s*(.+)", s)
        if m:
            return "angle", self.angle_to_map(U.parse_angle(m.group(1)), last)
        if re.fullmatch(num, s):
            return "dist", float(s)
        if "," in s:
            a_s, b_s = [t.strip() for t in s.split(",", 1)]
            f = self.s.coord_fmt if self.space == "plan" else "map"
            if f in ("dec", "dms") or U.looks_dms(a_s) or U.looks_dms(b_s):
                if not self._geo_ok():
                    return None
                lat, lon = U.parse_angle(a_s), U.parse_angle(b_s)
                if abs(lat) > 90 and abs(lon) <= 90:
                    lat, lon = lon, lat
                from qgis.core import QgsCoordinateTransform, QgsCoordinateReferenceSystem, QgsProject, QgsPointXY
                tr = QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:4326"), self._crs(), QgsProject.instance())
                q = tr.transform(QgsPointXY(lon, lat))
                return "point", (q.x(), q.y())
            try:
                a, b = float(a_s), float(b_s)
            except ValueError:
                return None
            if f == "ucs":
                if self.survey_xy():                 # X（縦）, Y（横）の順
                    a, b = b, a
                return "point", self.from_ucs((a, b))
            if self.survey_xy():
                a, b = b, a
            return "point", (a, b)
        return None

    def tol(self):
        return 3 * self.canvas.mapUnitsPerPixel()

    def drawing_scale(self):
        return float(self.s.scale if self.space == "plan" else (self.s.sec_scale or self.s.scale))

    def mm(self, v):
        """用紙上 v mm を地図単位へ（作図縮尺 1:scale, 地図単位 m 前提）"""
        return v * self.drawing_scale() / 1000.0

    # ------------------------------------------------ 断面図の鉛直表示倍率（距離・角度は倍率を外した実際の値で扱う）
    def vex(self):
        return float(getattr(self, "sec_ve", 1.0) or 1.0) if self.space != "plan" else 1.0

    def real_angle(self, a):
        """画面（作図座標）上の向き → 実際の向き（鉛直表示倍率を外す）"""
        ve = self.vex()
        if ve == 1.0:
            return a
        r = math.radians(a)
        return G.norm_deg(math.degrees(math.atan2(math.sin(r) / ve, math.cos(r))))

    def canvas_angle(self, t):
        """実際の向き → 画面（作図座標）上の向き"""
        ve = self.vex()
        if ve == 1.0:
            return t
        r = math.radians(t)
        return G.norm_deg(math.degrees(math.atan2(math.sin(r) * ve, math.cos(r))))

    def canvas_len(self, d, a):
        """実際の長さ d を、画面上の向き a の作図座標の長さへ"""
        ve = self.vex()
        if ve == 1.0:
            return d
        r = math.radians(a)
        k = math.sqrt(math.cos(r) ** 2 + (math.sin(r) / ve) ** 2)
        return d / k if k > 1e-12 else d

    def polar_real(self, last, v_input, a):
        """入力された距離（表示単位）だけ、画面上の向き a へ進んだ点"""
        return G.polar(last, self.canvas_len(self.input_dist_to_plane(v_input), a), a)

    # ------------------------------------------------ 書込み（取消の記録つき）
    def begin(self):
        """1回の作図（確定）の始まり。できた線・矢印・文字に同じ grp を付け、まとめて選べるようにする"""
        import uuid
        self._ops = []
        self._grp = uuid.uuid4().hex[:10]

    def end(self):
        if self._ops:
            self.store.push_undo(self._ops)
        self._ops = None
        self._grp = None

    def _with_grp(self, attrs):
        g = getattr(self, "_grp", None)
        if g:
            attrs["grp"] = g
        return attrs

    def _rec(self, op):
        if self._ops is not None:
            self._ops.append(op)
        else:
            self.store.push_undo([op])

    def _style(self, layer=None):
        return {"cad_layer": layer or self.s.layer, "color": self.s.color,
                "linetype": self.s.linetype, "width": float(self.s.width)}

    def add_line(self, pts, kind="line", params=None, z=False, copy_from=None, layer=None):
        k = "line3d" if z else "line"
        if k not in self.store.layers:
            k = "line"
            z = False
        attrs = self._style(layer)
        if copy_from is not None and copy_from.attrs:
            for f in ("cad_layer", "color", "linetype", "width", "kind"):
                if copy_from.attrs.get(f) is not None:
                    attrs[f] = copy_from.attrs.get(f)
        else:
            attrs["kind"] = kind
        if params is not None:
            attrs["params"] = json.dumps(params, ensure_ascii=False)
        fids = self.store.add_features(k, [(pts_to_geom(pts, z=z), self._with_grp(attrs))])
        self._rec(("added", self.store.layers[k], fids))
        return fids

    def layer_style(self, name):
        """覚えている CAD レイヤのスタイル（色・線種・線幅）。無ければ None"""
        if not name:
            return None
        try:
            from qgis.core import QgsProject
            v, ok = QgsProject.instance().readEntry("fg_cad_studio", "layer_styles", "")
            d = json.loads(v) if v else {}
            st = d.get(name) if isinstance(d, dict) else None
            return st if isinstance(st, dict) else None
        except Exception:
            return None

    def add_lines_bulk(self, lines, kind="line", layer=None, params=None, style=None):
        attrs = self._style(layer)
        if style:                                    # その CAD レイヤのスタイルで描く（模様など）
            for k in ("color", "linetype", "width"):
                if style.get(k) is not None:
                    attrs[k] = float(style[k]) if k == "width" else style[k]
        attrs["kind"] = kind
        if params is not None:
            attrs["params"] = json.dumps(params, ensure_ascii=False)
        items = [(pts_to_geom(l), self._with_grp(dict(attrs))) for l in lines if len(l) >= 2]
        if not items:
            return []
        fids = self.store.add_features("line", items)
        self._rec(("added", self.store.layers["line"], fids))
        return fids

    # ------------------------------------------------ 面（塗りつぶし・ハッチ着色）と範囲
    def add_fill(self, rings, kind="solid", color=None, params=None, layer=None, width=None):
        """rings（外周＋穴）の面を作る。kind: solid（塗りつぶし）/ hatch（ハッチ着色）"""
        if "fill" not in self.store.layers:
            raise ValueError("この作図データには面を入れられません（古い形式）")
        rings = [r if tuple(r[0]) == tuple(r[-1]) else list(r) + [r[0]] for r in rings if len(r) >= 3]
        g = QgsGeometry.fromPolygonXY([[QgsPointXY(p[0], p[1]) for p in r] for r in rings])
        if g.isEmpty() or g.area() <= 0:
            raise ValueError("面積のある範囲を指定してください")
        if not g.isGeosValid():
            g = g.makeValid()
        attrs = self._style(layer)
        attrs["kind"] = kind
        if color:
            attrs["color"] = color
        if width is not None:
            attrs["width"] = float(width)
        attrs["params"] = json.dumps(dict(params or {}, type="fill"), ensure_ascii=False)
        fids = self.store.add_features("fill", [(g, self._with_grp(attrs))])
        self._rec(("added", self.store.layers["fill"], fids))
        return fids

    def _line_geoms(self, selected_only, near=None):
        """範囲を作る線（CAD の線・3D線と、面の外周）。模様・方眼の線は除く"""
        out = []
        rect = self.canvas.extent() if near is None else near
        for lyr in self.edit_layers():
            kind = lyr.customProperty("fgcad/kind")
            if kind not in ("line", "line3d", "fill"):
                continue
            feats = lyr.selectedFeatures() if selected_only else \
                lyr.getFeatures(QgsFeatureRequest().setFilterRect(rect).setLimit(6000))
            for f in feats:
                if kind != "fill" and f["kind"] in ("hatch", "grid"):
                    continue
                g = QgsGeometry(f.geometry())
                if g.isEmpty():
                    continue
                if kind == "fill":
                    g = QgsGeometry(g.constGet().boundary())
                elif kind == "line3d":
                    g = QgsGeometry.fromPolylineXY([QgsPointXY(p[0], p[1]) for p in geom_parts(g)[0][0]])
                out.append(g)
        return out

    def region_at(self, p, selected_only=False):
        """点 p を囲む範囲（線で囲まれた一番小さい面）→ rings。selected_only=True なら選んだ線だけで作る"""
        geoms = self._line_geoms(selected_only)
        if selected_only and not geoms:
            raise ValueError("先に、範囲を囲む線を選んでください（上の「選択」で線を選んでから、この範囲の内側をクリック）")
        pt = QgsGeometry.fromPointXY(QgsPointXY(p[0], p[1]))
        best = None
        if geoms:
            u = QgsGeometry.unaryUnion(geoms)            # 交点で線を切る
            faces = QgsGeometry.polygonize([u])
            for part in faces.asGeometryCollection():
                if part.contains(pt):
                    a = part.area()
                    if best is None or a < best[0]:
                        best = (a, part)
        if best is None and not selected_only:
            rings = self.polygon_at(p)                  # QGIS のポリゴンレイヤなど
            if rings:
                return rings
        if best is None:
            raise ValueError("クリックした所を囲む線が見つかりません（線の端どうしがつながっているか確かめてください）")
        poly = best[1].asPolygon()
        return [[(q.x(), q.y()) for q in r] for r in poly]

    def range_rings(self, mode, pts):
        """範囲の決め方 → rings。mode: draw（描いた多角形）/ click（線で囲まれた範囲）/ selected（選んだ線で囲まれた範囲）"""
        if mode == "draw":
            if len(pts) < 3:
                raise ValueError("範囲は3点以上クリックしてください（右クリックで確定）")
            return [list(pts) + [pts[0]]]
        return self.region_at(pts[0], selected_only=(mode == "selected"))

    def add_circle(self, c, r):
        return self.add_line(G.circle_points(c, r, 3.0), kind="circle",
                             params={"type": "circle", "c": list(c[:2]), "r": r})

    def add_arc(self, c, r, a0, a1, ccw=True):
        sweep = G.arc_sweep(a0, a1, ccw)
        pts = G.arc_points(c, r, a0, a1, ccw, seg_deg=min(3.0, max(0.5, sweep / 32)))
        return self.add_line(pts, kind="arc", params={"type": "arc", "c": list(c[:2]), "r": r,
                                                      "a0": a0, "a1": a1, "ccw": bool(ccw)})

    def add_ellipse(self, c, rx, ry, rot):
        return self.add_line(G.ellipse_points(c, rx, ry, rot, seg_deg=3.0), kind="ellipse",
                             params={"type": "ellipse", "c": list(c[:2]), "rx": rx, "ry": ry, "rot": rot})

    def add_point(self, p, z=False, marker=1):
        k = "point3d" if (z and "point3d" in self.store.layers) else "point"
        g = QgsGeometry.fromPointXY(QgsPointXY(p[0], p[1]))
        attrs = {"cad_layer": self.s.layer, "color": self.s.color, "marker": marker, "size": 2.5}
        fids = self.store.add_features(k, [(g, self._with_grp(attrs))])
        self._rec(("added", self.store.layers[k], fids))
        return fids

    def add_text(self, p, text, angle=0.0, anchor=1, height=None, style=None):
        h = height if height is not None else self.mm(self.s.text_mm)
        g = QgsGeometry.fromPointXY(QgsPointXY(p[0], p[1]))
        attrs = {"cad_layer": self.s.layer, "color": self.s.color, "text": str(text), "height": h,
                 "angle": float(angle), "anchor": int(anchor), "font": "MS ゴシック"}
        if style:                                    # 太字・斜体・下線
            attrs.update({k: int(bool(style.get(k))) for k in ("bold", "italic", "underline")})
        fids = self.store.add_features("text", [(g, self._with_grp(attrs))])
        self._rec(("added", self.store.layers["text"], fids))
        return fids

    def change_geometry(self, pick, pts):
        z = QgsWkbTypes.hasZ(pick.layer.wkbType())
        old = self.store.change_geometry(pick.layer, pick.fid, pts_to_geom(pts, z=z))
        self._rec(("changed", pick.layer, pick.fid, old))
        # 円弧などのパラメータは形状が変わるので外す
        idx = pick.layer.fields().indexOf("params")
        kidx = pick.layer.fields().indexOf("kind")
        if idx >= 0 and pick.attrs.get("params"):
            pick.layer.dataProvider().changeAttributeValues({pick.fid: {idx: None, kidx: "line"}})

    def delete(self, pick):
        olds = self.store.delete(pick.layer, [pick.fid])
        self._rec(("deleted", pick.layer, olds))

    def polygon_at(self, p):
        return polygon_at(self.canvas, p)

    def sample_z(self, p):
        if self.s.dem is None or self.space != "plan":
            return None
        return self.s.dem.z(p[0], p[1])

    # ------------------------------------------------ 選択地物の変換
    def _selected(self):
        out = []
        for lyr in self.edit_layers():
            for f in lyr.selectedFeatures():
                out.append((lyr, f))
        return out

    def selected_preview(self, trs):
        out = []
        sel = self._selected()[:300]
        for t in trs[:20]:
            a, b, c, d, e, f = t
            for lyr, ft in sel:
                for pts, closed in geom_parts(ft.geometry()):
                    if len(pts) == 1:
                        p = pts[0]
                        q = (a * p[0] + b * p[1] + c, d * p[0] + e * p[1] + f)
                        s = self.mm(1.0)
                        out.append([(q[0] - s, q[1]), (q[0] + s, q[1])])
                        out.append([(q[0], q[1] - s), (q[0], q[1] + s)])
                    else:
                        out.append([(a * p[0] + b * p[1] + c, d * p[0] + e * p[1] + f) for p in pts])
        return out

    def transform_selected(self, trs, copy=False):
        import uuid
        grp_map = {}
        sel = self._selected()
        if not sel:
            raise ValueError("先に地物を選んでください（上の「選択」ボタンでクリック・ドラッグ）")
        n = 0
        for t in trs:
            a, b, c, d, e, f = t
            qt = QTransform(a, d, b, e, c, f)
            det = a * e - b * d
            k = math.sqrt(abs(det))

            by_layer = {}
            for lyr, ft in sel:
                g, attrs, newattrs = xform_feature(lyr, ft, t)
                by_layer.setdefault(lyr, []).append((ft, g, attrs, newattrs))
            for lyr, items in by_layer.items():
                if copy:
                    add = []
                    for ft, g, attrs, na in items:
                        a2 = dict(attrs)
                        a2.update(na)
                        a2.pop("fid", None)
                        for fld in ("grp", "src"):          # 複写したものは別のグループ・別の取り込み扱い
                            og = a2.get(fld)
                            if og and not (hasattr(og, "isNull") and og.isNull()):
                                nv = grp_map.setdefault((id(t), fld, og), uuid.uuid4().hex[:10])
                                a2[fld] = nv if fld == "grp" else "%s|%s（複写）" % (nv, str(og).split("|", 1)[-1])
                        add.append((g, a2))
                    fids = self.store_of(lyr).add_to_layer(lyr, add)
                    self._rec(("added", lyr, fids))
                else:
                    for ft, g, attrs, na in items:
                        old = self.store.change_geometry(lyr, ft.id(), g)
                        self._rec(("changed", lyr, ft.id(), old))
                        if na:
                            idxmap = {}
                            oldmap = {}
                            for kk, vv in na.items():
                                idx = lyr.fields().indexOf(kk)
                                if idx >= 0:
                                    idxmap[idx] = vv
                                    oldmap[idx] = attrs.get(kk)
                            lyr.dataProvider().changeAttributeValues({ft.id(): idxmap})
                            self._rec(("attrs", lyr, ft.id(), oldmap))
                n += len(items)
        return n


def xform_feature(lyr, ft, t):
    """地物をアフィン変換 t=(a,b,c,d,e,f) → (新ジオメトリ, 元属性dict, 変更属性dict)。円弧・文字も追従"""
    a, b, c, d, e, f = t
    qt = QTransform(a, d, b, e, c, f)
    det = a * e - b * d
    k = math.sqrt(abs(det))

    def lin_angle(ang):
        v = (math.cos(math.radians(ang)), math.sin(math.radians(ang)))
        return G.norm_deg(math.degrees(math.atan2(d * v[0] + e * v[1], a * v[0] + b * v[1])))

    def tp(p):
        return [a * p[0] + b * p[1] + c, d * p[0] + e * p[1] + f]
    g = QgsGeometry(ft.geometry())
    g.transform(qt)
    attrs = dict(zip(lyr.fields().names(), ft.attributes()))
    newattrs = {}
    if attrs.get("params"):
        try:
            prm = json.loads(attrs["params"])
            if "c" in prm:
                prm["c"] = tp(prm["c"])
            if "r" in prm:
                prm["r"] = prm["r"] * k
            for kk in ("rx", "ry"):
                if kk in prm:
                    prm[kk] *= k
            if "rot" in prm:
                prm["rot"] = lin_angle(prm["rot"])
            if "a0" in prm:
                prm["a0"], prm["a1"] = lin_angle(prm["a0"]), lin_angle(prm["a1"])
                if det < 0:
                    prm["ccw"] = not prm.get("ccw", True)
            for kk in ("through", "p0", "p2", "handle"):
                if kk in prm and prm[kk]:
                    prm[kk] = [tp(p) for p in prm[kk]] if isinstance(prm[kk][0], (list, tuple)) else tp(prm[kk])
            newattrs["params"] = json.dumps(prm, ensure_ascii=False)
        except Exception:
            newattrs["params"] = None
    if lyr.customProperty("fgcad/kind") == "fill" and newattrs.get("params"):
        try:
            prm = json.loads(newattrs["params"])
            if "angle" in prm:
                prm["angle"] = lin_angle(float(prm["angle"]))
            if "dist" in prm:
                prm["dist"] = float(prm["dist"]) * k
            newattrs["params"] = json.dumps(prm, ensure_ascii=False)
        except Exception:
            pass
    if lyr.customProperty("fgcad/kind") == "text":
        newattrs["angle"] = lin_angle(float(attrs.get("angle") or 0.0))
        newattrs["height"] = float(attrs.get("height") or 0.0) * k
    return g, attrs, newattrs
