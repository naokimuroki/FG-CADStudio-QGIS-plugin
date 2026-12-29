# -*- coding: utf-8 -*-
"""
FG CAD Studio - 作図補助（オブジェクトスナップ・直交・角度刻み・平行/直角・グリッド）

QGIS のスナップ設定に依存せず、地図・断面のどちらのキャンバスでも同じ動作をする。
"""
import json
import math

from qgis.PyQt.QtGui import QColor
from qgis.core import (QgsVectorLayer, QgsWkbTypes, QgsRectangle, QgsCoordinateTransform, QgsProject,
                       QgsFeatureRequest, QgsGeometry)
from qgis.gui import QgsVertexMarker

from .core import geom as G
from . import compat as CP

# 種類: (表示名, 優先順位)
SNAP_KINDS = [
    ("end", "ノード（端点・頂点）"), ("int", "交点"), ("cen", "中心"), ("qua", "四分点"), ("mid", "中点"),
    ("tan", "接点"), ("perp", "垂線の足"), ("near", "線上"), ("grid", "グリッド"),
]
SNAP_LABEL = dict(SNAP_KINDS)
PRIORITY = dict((k, i) for i, (k, _) in enumerate(SNAP_KINDS))
DEFAULT_FLAGS = {"end": True, "int": True, "cen": True, "qua": False, "mid": True, "tan": False,
                 "perp": True, "near": False, "grid": False}

ICON = {"end": "ICON_BOX", "int": "ICON_X", "cen": "ICON_CIRCLE", "qua": "ICON_RHOMBUS",
        "mid": "ICON_TRIANGLE", "tan": "ICON_CIRCLE", "perp": "ICON_INVERTED_TRIANGLE", "near": "ICON_DOUBLE_TRIANGLE",
        "grid": "ICON_CROSS"}


def _icon(kind):
    return getattr(QgsVertexMarker, ICON.get(kind, "ICON_BOX"), QgsVertexMarker.ICON_BOX)


class SnapEngine(object):
    def __init__(self, canvas, settings, ctx=None, tol_px=12):
        self.canvas = canvas
        self.s = settings
        self.ctx = ctx
        self.tol_px = tol_px

    def flags(self):
        f = dict(DEFAULT_FLAGS)
        f.update(getattr(self.s, "snap_flags", {}) or {})
        return f

    # ------------------------------------------------ 近傍の図形
    def _nearby(self, p, tol):
        """[(segments[(a,b)], params or None, pts)] をクリック付近から集める"""
        out = []
        dcrs = self.canvas.mapSettings().destinationCrs()
        rect = QgsRectangle(p[0] - tol, p[1] - tol, p[0] + tol, p[1] + tol)
        for lyr in self.canvas.layers():
            if not isinstance(lyr, QgsVectorLayer) or not lyr.isSpatial():
                continue
            if lyr.customProperty("fgcad/kind") == "text":
                continue
            tr = None
            r = rect
            if lyr.crs().isValid() and dcrs.isValid() and lyr.crs() != dcrs:
                tr = QgsCoordinateTransform(lyr.crs(), dcrs, QgsProject.instance())
                try:
                    r = tr.transformBoundingBox(rect, CP.TR_REVERSE)
                except Exception:
                    continue
            req = QgsFeatureRequest().setFilterRect(r).setLimit(80)
            pidx = lyr.fields().indexOf("params")
            for f in lyr.getFeatures(req):
                g = QgsGeometry(f.geometry())
                if g.isEmpty():
                    continue
                if tr:
                    g.transform(tr)
                prm = None
                if pidx >= 0 and f[pidx]:
                    try:
                        prm = json.loads(f[pidx])
                    except Exception:
                        prm = None
                from .tools import geom_parts
                for pts, closed in geom_parts(g):
                    out.append((pts, prm))
        return out

    # ------------------------------------------------ スナップ
    def snap(self, p, last=None):
        """p 付近の作図点 → (点, 種類) / (None, None)"""
        if not getattr(self.s, "snap_on", True):
            return None, None
        fl = self.flags()
        mupp = self.canvas.mapUnitsPerPixel()
        tol = self.tol_px * mupp
        cands = []

        def add(q, kind):
            d = G.dist(q, p)
            if d <= tol:
                cands.append((PRIORITY[kind], d, q, kind))
        geo = self._nearby(p, tol * 1.5)
        segs = []
        for pts, prm in geo:
            t = (prm or {}).get("type")
            if len(pts) == 1:
                if fl["end"]:
                    add(pts[0], "end")
                continue
            curve = t in ("circle", "arc", "ellipse", "spline", "bezier", "clothoid", "grade")
            if fl["end"]:
                if curve:
                    if t != "circle":
                        add(pts[0], "end")
                        add(pts[-1], "end")
                else:
                    for q in pts:
                        add(q, "end")
            if t in ("circle", "arc") and prm.get("c"):
                c, r = tuple(prm["c"]), float(prm["r"])
                if fl["cen"]:
                    # 円周の近く or 中心の近くで中心へ
                    if abs(G.dist(p, c) - r) <= tol * 2 or G.dist(p, c) <= tol:
                        cands.append((PRIORITY["cen"], G.dist(c, p) if G.dist(c, p) <= tol else tol * 0.99, c, "cen"))
                if fl["qua"]:
                    for a in (0, 90, 180, 270):
                        a2 = a + (self.ctx.ucs() if self.ctx else 0.0)
                        if t == "arc":
                            sw = G.arc_sweep(prm["a0"], prm["a1"], prm.get("ccw", True))
                            off = G.norm_deg(a2 - prm["a0"]) if prm.get("ccw", True) else G.norm_deg(prm["a0"] - a2)
                            if off > sw + 1e-9:
                                continue
                        add(G.polar(c, r, a2), "qua")
                if fl["tan"] and last is not None:
                    for q in G.tangent_points(last, c, r):
                        add(q, "tan")
                if fl["mid"] and t == "arc":
                    sw = G.arc_sweep(prm["a0"], prm["a1"], prm.get("ccw", True))
                    add(G.polar(c, r, prm["a0"] + (sw / 2 if prm.get("ccw", True) else -sw / 2)), "mid")
            for i in range(len(pts) - 1):
                a, b = pts[i], pts[i + 1]
                if G.dist(a, b) < 1e-12:
                    continue
                t_ = max(0.0, min(1.0, G.perp_foot_t(p, a, b)))
                f_ = G.lerp(a, b, t_)
                if G.dist(f_, p) > tol * 1.5:
                    continue
                segs.append((a, b))
                if fl["mid"] and not curve:
                    add(G.midpoint(a, b), "mid")
                if fl["near"]:
                    add(f_, "near")
                if fl["perp"] and last is not None:
                    ft = G.perp_foot_t(last, a, b)
                    if -1e-9 <= ft <= 1 + 1e-9:
                        add(G.lerp(a, b, ft), "perp")
        if fl["int"] and len(segs) > 1:
            for i in range(len(segs)):
                for j in range(i + 1, len(segs)):
                    q = G.line_intersect(segs[i][0], segs[i][1], segs[j][0], segs[j][1], True, True)
                    if q is None:
                        continue
                    ei = min(G.dist(q, segs[i][0]), G.dist(q, segs[i][1]))
                    ej = min(G.dist(q, segs[j][0]), G.dist(q, segs[j][1]))
                    if ei < 1e-9 and ej < 1e-9:   # 折線の連続する線分の継ぎ目は交点としない
                        continue
                    add(q, "int")
        if fl["grid"] and not cands:
            q = self.grid_point(p)
            if q is not None:
                cands.append((PRIORITY["grid"], 0.0, q, "grid"))
        if not cands:
            return None, None
        # 「線上」「グリッド」は他の候補が無いときだけ。近いものを優先し、ほぼ同距離（3px以内）なら種類の優先順
        strong = [c for c in cands if c[3] not in ("near", "grid")]
        pool = strong or cands
        dmin = min(c[1] for c in pool)
        band = [c for c in pool if c[1] <= dmin + min(3 * mupp, tol * 0.25)]
        band.sort(key=lambda c: (c[0], c[1]))
        return band[0][2], band[0][3]

    def grid_point(self, p):
        step = float(getattr(self.s, "grid_step", 0) or 0)
        if step <= 0:
            return None
        if self.ctx:
            u = self.ctx.to_ucs(p)
            u = (round(u[0] / step) * step, round(u[1] / step) * step)
            return self.ctx.from_ucs(u)
        return (round(p[0] / step) * step, round(p[1] / step) * step)


def constrain(ctx, last, p, shift=False):
    """直交・角度刻み・平行/直角の拘束 → (点, 拘束方向(地図角) or None, 説明)"""
    s = ctx.s
    base = ctx.ucs()
    ang = G.angle_deg(last, p)
    d = G.dist(last, p)
    rm = getattr(s, "ref_mode", None)
    if rm in ("par", "perp") and getattr(s, "ref_angle", None) is not None:
        ra = float(s.ref_angle) + (90.0 if rm == "perp" else 0.0)
        cands = [ra, ra + 180.0]
        dirv = min(cands, key=lambda a: abs(((ang - a + 180) % 360) - 180))
        u = (math.cos(math.radians(dirv)), math.sin(math.radians(dirv)))
        L = G.dot(G.sub(p, last), u)
        return G.polar(last, abs(L), dirv), dirv, "平行" if rm == "par" else "直角"
    if getattr(s, "ortho", False):
        cands = [base + k * 90.0 for k in range(4)]
        dirv = min(cands, key=lambda a: abs(((ang - a + 180) % 360) - 180))
        u = (math.cos(math.radians(dirv)), math.sin(math.radians(dirv)))
        return G.polar(last, abs(G.dot(G.sub(p, last), u)), dirv), dirv, "直交"
    if getattr(s, "polar", False) or shift:
        stp = ctx.angle_step()
        if hasattr(ctx, "real_angle") and ctx.vex() != 1.0:      # 断面図：実際の角度で刻む
            a = ctx.canvas_angle(round(ctx.real_angle(ang) / stp) * stp)
        else:
            a = round((ang - base) / stp) * stp + base
        u = (math.cos(math.radians(a)), math.sin(math.radians(a)))
        return G.polar(last, max(0.0, G.dot(G.sub(p, last), u)), a), a, "角度刻み"
    return p, None, None


class SnapMarker(object):
    def __init__(self, canvas):
        self.canvas = canvas
        self.m = None

    def show(self, p, kind):
        from qgis.core import QgsPointXY
        if self.m is None:
            self.m = QgsVertexMarker(self.canvas)
            self.m.setColor(QColor("#e67e00"))
            self.m.setIconSize(14)
            self.m.setPenWidth(3)
        self.m.setIconType(_icon(kind))
        self.m.setCenter(QgsPointXY(p[0], p[1]))
        self.m.show()

    def hide(self):
        if self.m is not None:
            self.m.hide()

    def remove(self):
        if self.m is not None:
            self.canvas.scene().removeItem(self.m)
            self.m = None
