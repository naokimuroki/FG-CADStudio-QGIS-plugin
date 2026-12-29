# -*- coding: utf-8 -*-
"""
FG CAD Studio - 作図ツールのアイコン（QPainter で描画。画像ファイル不要）

座標は 24×24 の格子。要素:
  ("l", [(x,y),...])  線            ("d", [...]) 破線（補助線）
  ("g", [...])        強調線（緑）   ("ar", [...]) 終点に矢印の強調線
  ("c", cx, cy, r)    円            ("gc", cx, cy, r) 強調円
  ("a", cx, cy, r, 始角, 角度)  円弧（度, 反時計回り）  ("ga", ...) 強調円弧
  ("e", cx, cy, rx, ry, 回転)   楕円
  ("p", x, y)         点（緑の丸）   ("x", x, y) ×印
  ("t", x, y, "文字", 大きさ)  文字   ("q", [...]) 塗りつぶし（淡緑）
"""
import math

from qgis.PyQt.QtCore import Qt, QPointF, QRectF
from qgis.PyQt.QtGui import QIcon, QPixmap, QPainter, QPen, QColor, QBrush, QPainterPath, QFont, QPolygonF

from .theme import DEEP, TEXT, SUB, LIGHT, MID

_ICONS = {
    # 線
    "polyline": [("l", [(3, 19), (9, 7), (15, 15), (21, 5)]), ("p", 3, 19), ("p", 9, 7), ("p", 15, 15), ("p", 21, 5)],
    "line": [("l", [(4, 20), (20, 4)]), ("p", 4, 20), ("p", 20, 4)],
    "angle_line": [("l", [(3, 20), (21, 20)]), ("g", [(7, 20), (16, 4)]), ("a", 7, 20, 6, 0, 60), ("t", 13, 17, "°", 8)],
    "perp": [("l", [(3, 19), (21, 19)]), ("g", [(12, 19), (12, 3)]), ("l", [(12, 15), (16, 15), (16, 19)]), ("p", 12, 3)],
    "parallel": [("l", [(3, 13), (21, 4)]), ("g", [(3, 18), (21, 9)]), ("g", [(3, 23), (21, 14)])],
    "bisector": [("l", [(3, 20), (21, 20)]), ("l", [(3, 20), (13, 3)]), ("d", [(3, 20), (21, 9)]), ("g", [(3, 20), (17, 11.5)])],
    "centerline": [("l", [(3, 5), (21, 5)]), ("l", [(3, 19), (21, 19)]), ("g", [(3, 12), (9, 12)]), ("g", [(11, 12), (12, 12)]),
                   ("g", [(14, 12), (21, 12)])],
    "rect": [("l", [(4, 6), (20, 6), (20, 18), (4, 18), (4, 6)]), ("p", 4, 18), ("p", 20, 6)],
    "polygon": [("l", [(12, 3), (20, 8), (20, 16), (12, 21), (4, 16), (4, 8), (12, 3)]), ("p", 12, 12)],
    # 円
    "circle_cr": [("c", 12, 12, 8), ("g", [(12, 12), (20, 12)]), ("p", 12, 12)],
    "circle_2p": [("c", 12, 12, 8), ("d", [(4, 12), (20, 12)]), ("p", 4, 12), ("p", 20, 12)],
    "circle_3p": [("c", 12, 12, 8), ("p", 4, 12), ("p", 12, 4), ("p", 19.5, 15)],
    "arc_3p": [("a", 12, 15, 9, 0, 180), ("p", 3, 15), ("p", 12, 6), ("p", 21, 15)],
    "arc_cse": [("a", 6, 18, 13, 0, 90), ("d", [(6, 18), (19, 18)]), ("d", [(6, 18), (6, 5)]), ("p", 6, 18), ("p", 19, 18), ("p", 6, 5)],
    "semicircle": [("a", 12, 16, 9, 0, 180), ("d", [(3, 16), (21, 16)]), ("p", 3, 16), ("p", 21, 16)],
    "ellipse": [("e", 12, 12, 10, 6, -25), ("p", 12, 12)],
    "tangent": [("c", 8, 15, 6), ("g", [(22, 3), (11.6, 10.2)]), ("p", 22, 3), ("p", 11.6, 10.2)],
    # 曲線
    "bend": [("d", [(3, 19), (12, 3), (21, 19)]), ("bz", (3, 19), (12, 3), (21, 19)), ("p", 3, 19), ("p", 21, 19), ("x", 12, 9)],
    "spline": [("sp", [(3, 18), (8, 7), (15, 16), (21, 5)]), ("p", 3, 18), ("p", 8, 7), ("p", 15, 16), ("p", 21, 5)],
    "clothoid": [("l", [(2, 20), (8, 20)]), ("cl",), ("p", 8, 20)],
    # 編集
    "fillet": [("l", [(3, 20), (13, 20)]), ("l", [(20, 3), (20, 13)]), ("ga", 13, 13, 7, 270, 90), ("d", [(13, 20), (20, 20), (20, 13)])],
    "chamfer": [("l", [(3, 20), (14, 20)]), ("l", [(20, 3), (20, 14)]), ("g", [(14, 20), (20, 14)]), ("d", [(14, 20), (20, 20), (20, 14)])],
    "trim": [("l", [(14, 3), (14, 21)]), ("l", [(3, 12), (14, 12)]), ("d", [(14, 12), (22, 12)]), ("x", 18, 12)],
    "extend": [("l", [(20, 3), (20, 21)]), ("l", [(3, 12), (11, 12)]), ("ar", [(11, 12), (20, 12)])],
    "break": [("l", [(3, 12), (10, 12)]), ("l", [(14, 12), (21, 12)]), ("g", [(12, 6), (12, 18)]), ("p", 10, 12), ("p", 14, 12)],
    # 等分
    "divide": [("l", [(3, 12), (21, 12)]), ("p", 3, 12), ("p", 7.5, 12), ("p", 12, 12), ("p", 16.5, 12), ("p", 21, 12)],
    "measure_pts": [("l", [(3, 16), (21, 16)]), ("p", 3, 16), ("p", 9, 16), ("p", 15, 16), ("p", 21, 16),
                    ("t", 3, 9, "No", 7)],
    "measure_lines": [("l", [(3, 12), (21, 12)]), ("g", [(5, 5), (5, 19)]), ("g", [(12, 5), (12, 19)]), ("g", [(19, 5), (19, 19)])],
    "par_array": [("l", [(3, 5), (21, 5)]), ("g", [(3, 9), (21, 9)]), ("g", [(3, 13), (21, 13)]), ("g", [(3, 17), (21, 17)]),
                  ("g", [(3, 21), (21, 21)])],
    # 移動・複写
    "sel_pick": [("d", [(9, 9), (21, 9), (21, 21), (9, 21), (9, 9)]), ("q", [(3, 3), (3, 17), (7, 13), (10, 19), (12, 18), (9, 12), (14, 12), (3, 3)]),
                 ("l", [(3, 3), (3, 17), (7, 13), (10, 19), (12, 18), (9, 12), (14, 12), (3, 3)])],
    "sel_erase": [("l", [(3, 18), (21, 6)]), ("x", 12, 12), ("t", 14, 22, "", 6)],
    "sel_vdel": [("l", [(3, 19), (9, 9), (21, 15)]), ("p", 3, 19), ("p", 21, 15), ("d", [(6, 6), (12, 12)]), ("d", [(12, 6), (6, 12)])],
    "sel_vadd": [("l", [(3, 19), (21, 9)]), ("p", 3, 19), ("p", 21, 9), ("g", [(12, 8), (12, 20)]), ("g", [(6, 14), (18, 14)])],
    "sel_vertex": [("l", [(3, 19), (9, 9), (21, 15)]), ("d", [(9, 9), (14, 4)]), ("p", 3, 19), ("p", 21, 15), ("gc", 14, 4, 2.2)],
    "sel_text": [("t", 3, 18, "A", 14), ("g", [(13, 20), (21, 6)]), ("l", [(19, 4), (23, 6)])],
    "sel_style": [("l", [(3, 7), (21, 7)]), ("d", [(3, 12), (21, 12)]), ("g", [(3, 18), (21, 18)]), ("p", 12, 18)],
    "move": [("d", [(3, 13), (11, 13), (11, 21), (3, 21), (3, 13)]), ("l", [(13, 3), (21, 3), (21, 11), (13, 11), (13, 3)]),
             ("ar", [(7, 17), (16, 8)])],
    "copy": [("l", [(3, 13), (11, 13), (11, 21), (3, 21), (3, 13)]), ("g", [(13, 3), (21, 3), (21, 11), (13, 11), (13, 3)]),
             ("ar", [(8, 12), (14, 7)])],
    "rotate": [("d", [(5, 14), (15, 14), (15, 20), (5, 20), (5, 14)]), ("g", [(8, 2), (16, 7), (13, 12), (5, 7), (8, 2)]),
               ("a", 10, 15, 9, 20, 60)],
    "mirror": [("l", [(3, 18), (9, 6), (9, 18), (3, 18)]), ("g", [(21, 18), (15, 6), (15, 18), (21, 18)]),
               ("d", [(12, 2), (12, 22)])],
    "scale": [("l", [(3, 15), (9, 15), (9, 21), (3, 21), (3, 15)]), ("g", [(3, 3), (21, 3), (21, 21), (3, 21), (3, 3)]),
              ("ar", [(9, 15), (17, 7)])],
    "array_rect": [("l", [(3, 3), (9, 3), (9, 9), (3, 9), (3, 3)]), ("g", [(14, 3), (20, 3), (20, 9), (14, 9), (14, 3)]),
                   ("g", [(3, 14), (9, 14), (9, 20), (3, 20), (3, 14)]), ("g", [(14, 14), (20, 14), (20, 20), (14, 20), (14, 14)])],
    "array_polar": [("d", [])] + [("p", 12 + 8 * math.cos(math.radians(a)), 12 + 8 * math.sin(math.radians(a))) for a in range(0, 360, 60)]
                   + [("c", 12, 12, 8)],
    # 注記
    "dim": [("l", [(4, 21), (4, 10)]), ("l", [(20, 21), (20, 10)]), ("ar2", [(4, 13), (20, 13)]), ("t", 7, 9, "10", 8)],
    "dim_angle": [("l", [(3, 21), (21, 21)]), ("l", [(3, 21), (15, 6)]), ("aar", 3, 21, 13, 0, 51), ("t", 15, 15, "°", 8)],
    "measure_note": [("ar2", [(3, 19), (21, 8)]), ("t", 5, 10, "L=", 8)],
    "leader": [("ar", [(14, 6), (4, 20)]), ("l", [(14, 6), (22, 6)]), ("t", 14, 4, "文", 8)],
    "balloon": [("gc", 16, 8, 6), ("t", 14, 12, "1", 9), ("ar", [(12, 12.5), (3, 21)])],
    "arrow": [("ar", [(3, 19), (12, 9), (21, 9)])],
    "text": [("t", 4, 19, "A", 17), ("l", [(3, 21), (21, 21)])],
    "point": [("x", 12, 12), ("c", 12, 12, 4)],
    "measure": [("l", [(2, 16), (22, 6), (22, 10), (2, 20), (2, 16)]), ("l", [(6, 18), (5, 16)]), ("l", [(10, 16), (9, 14)]),
                ("l", [(14, 14), (13, 12)]), ("l", [(18, 12), (17, 10)])],
    # 模様・3D
    "hatch": [("q", [(3, 3), (21, 3), (21, 21), (3, 21)]), ("l", [(3, 3), (21, 3), (21, 21), (3, 21), (3, 3)]),
              ("c", 8, 9, 2), ("c", 15, 8, 1.6), ("c", 11, 15, 2.2), ("c", 18, 16, 1.6), ("p", 6, 16), ("p", 16, 12)],
    "hatch_user": [("l", [(3, 3), (21, 3), (21, 21), (3, 21), (3, 3)]), ("g", [(3, 9), (9, 3)]), ("g", [(3, 15), (15, 3)]),
                   ("g", [(9, 21), (21, 9)]), ("g", [(15, 21), (21, 15)]), ("sq", 12, 12, 4), ("t", 14, 21, "U", 8)],
    "fill_solid": [("q", [(3, 6), (12, 3), (21, 8), (18, 20), (6, 19)]), ("l", [(3, 6), (12, 3), (21, 8), (18, 20), (6, 19), (3, 6)])],
    "fill_hatch": [("l", [(3, 6), (12, 3), (21, 8), (18, 20), (6, 19), (3, 6)]), ("g", [(4, 12), (10, 4)]), ("g", [(5, 18), (16, 5)]),
                   ("g", [(10, 19), (20, 9)]), ("g", [(16, 20), (20, 15)])],
    "slope_line": [("l", [(2, 21), (22, 21)]), ("g", [(3, 20), (21, 8)]), ("d", [(21, 8), (21, 21)]), ("t", 9, 10, "%", 9)],
    "grade_line": [("d", [(2, 6), (8, 9), (14, 7), (22, 10)]), ("d", [(2, 14), (8, 17), (14, 15), (22, 18)]),
                   ("g", [(3, 20), (7, 15), (11, 12), (15, 9), (20, 5)]), ("p", 3, 20)],
    "freehand": [("sp", [(3, 17), (7, 9), (11, 15), (15, 6), (19, 13), (22, 8)]), ("p", 3, 17)],
    # 作図補助
    "aid_snap": [("l", [(4, 20), (12, 8), (20, 20)]), ("sq", 12, 8, 4), ("t", 2, 7, "S", 8)],
    "snap_end": [("l", [(3, 20), (12, 12), (21, 17)]), ("sq", 12, 12, 4)],
    "snap_int": [("l", [(3, 4), (21, 20)]), ("l", [(3, 20), (21, 4)]), ("xo", 12, 12)],
    "snap_cen": [("c", 12, 12, 8), ("po", 12, 12)],
    "snap_qua": [("c", 12, 14, 8), ("dm", 12, 6)],
    "snap_mid": [("l", [(3, 17), (21, 17)]), ("tri", 12, 17)],
    "snap_tan": [("c", 10, 14, 6), ("l", [(2, 8), (22, 8)]), ("po", 10, 8)],
    "snap_perp": [("l", [(3, 19), (21, 19)]), ("d", [(12, 4), (12, 19)]), ("l", [(12, 15), (16, 15), (16, 19)]), ("po", 12, 19)],
    "snap_near": [("l", [(3, 19), (21, 7)]), ("hg", 13, 12.3)],
    "snap_grid": [("d", [(4, 2), (4, 22)]), ("d", [(12, 2), (12, 22)]), ("d", [(20, 2), (20, 22)]),
                  ("d", [(2, 4), (22, 4)]), ("d", [(2, 12), (22, 12)]), ("d", [(2, 20), (22, 20)]), ("po", 12, 12)],
    "aid_ortho": [("ar", [(5, 19), (21, 19)]), ("ar", [(5, 19), (5, 3)]), ("p", 5, 19)],
    "aid_polar": [("l", [(4, 20), (21, 20)]), ("l", [(4, 20), (19, 11)]), ("l", [(4, 20), (13, 5)]), ("d", [(4, 20), (4, 3)]),
                  ("a", 4, 20, 8, 0, 90)],
    "aid_par": [("l", [(3, 9), (21, 3)]), ("g", [(3, 21), (21, 15)]), ("t", 9, 15, "//", 8)],
    "aid_perp": [("l", [(3, 20), (21, 20)]), ("g", [(12, 20), (12, 3)]), ("l", [(12, 15), (17, 15), (17, 20)])],
    # 断面
    "new_section": [("l", [(2, 16), (7, 10), (12, 13), (17, 6), (22, 9)]), ("d", [(2, 21), (22, 21)])],
}


def _pen(color, w=1.6, dash=False):
    p = QPen(QColor(color))
    p.setWidthF(w)
    p.setCapStyle(Qt.RoundCap)
    p.setJoinStyle(Qt.RoundJoin)
    if dash:
        p.setDashPattern([2.5, 2.0])
    return p


def _arrowhead(painter, a, b, color, s=4.0):
    ang = math.atan2(b[1] - a[1], b[0] - a[0])
    pts = [QPointF(*b),
           QPointF(b[0] - s * math.cos(ang - 0.45), b[1] - s * math.sin(ang - 0.45)),
           QPointF(b[0] - s * math.cos(ang + 0.45), b[1] - s * math.sin(ang + 0.45))]
    painter.setBrush(QBrush(QColor(color)))
    painter.drawPolygon(QPolygonF(pts))
    painter.setBrush(Qt.NoBrush)


def _poly(painter, pts):
    painter.drawPolyline(QPolygonF([QPointF(*p) for p in pts]))


def draw(painter, key):
    items = _ICONS.get(key)
    if items is None:
        painter.setPen(_pen(TEXT))
        painter.drawRect(QRectF(4, 4, 16, 16))
        return
    for it in items:
        k = it[0]
        if k in ("l", "g", "d"):
            if not it[1]:
                continue
            painter.setPen(_pen(DEEP if k == "g" else (SUB if k == "d" else TEXT), 1.2 if k == "d" else 1.7, k == "d"))
            _poly(painter, it[1])
        elif k in ("ar", "ar2"):
            painter.setPen(_pen(DEEP, 1.7))
            _poly(painter, it[1])
            _arrowhead(painter, it[1][-2], it[1][-1], DEEP)
            if k == "ar2":
                _arrowhead(painter, it[1][1], it[1][0], DEEP)
        elif k in ("c", "gc"):
            painter.setPen(_pen(DEEP if k == "gc" else TEXT, 1.7))
            painter.drawEllipse(QPointF(it[1], it[2]), it[3], it[3])
        elif k in ("a", "ga", "aar"):
            cx, cy, r, a0, sw = it[1:6]
            painter.setPen(_pen(DEEP if k != "a" else TEXT, 1.7))
            # Qt の角度は 1/16 度・反時計回り（画面上向き）
            painter.drawArc(QRectF(cx - r, cy - r, 2 * r, 2 * r), int(a0 * 16), int(sw * 16))
            if k == "aar":
                for ang, sg in ((a0, -1), (a0 + sw, 1)):
                    t = math.radians(ang)
                    p = (cx + r * math.cos(t), cy - r * math.sin(t))
                    q = (p[0] - sg * 3 * math.sin(t), p[1] - sg * 3 * math.cos(t))
                    _arrowhead(painter, q, p, DEEP, 3.5)
        elif k == "e":
            cx, cy, rx, ry, rot = it[1:6]
            painter.save()
            painter.translate(cx, cy)
            painter.rotate(rot)
            painter.setPen(_pen(TEXT, 1.7))
            painter.drawEllipse(QPointF(0, 0), rx, ry)
            painter.restore()
        elif k == "p":
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(QColor(DEEP)))
            painter.drawEllipse(QPointF(it[1], it[2]), 1.9, 1.9)
            painter.setBrush(Qt.NoBrush)
        elif k == "x":
            painter.setPen(_pen("#c0392b", 1.6))
            x, y = it[1], it[2]
            painter.drawLine(QPointF(x - 2.5, y - 2.5), QPointF(x + 2.5, y + 2.5))
            painter.drawLine(QPointF(x - 2.5, y + 2.5), QPointF(x + 2.5, y - 2.5))
        elif k == "t":
            f = QFont("Noto Sans JP")
            f.setPixelSize(int(it[4]))
            f.setBold(True)
            painter.setFont(f)
            painter.setPen(QColor(TEXT))
            painter.drawText(QPointF(it[1], it[2]), it[3])
        elif k == "sq":
            painter.setPen(_pen("#e67e00", 1.8))
            r = it[3]
            painter.drawRect(QRectF(it[1] - r, it[2] - r, 2 * r, 2 * r))
        elif k == "xo":
            painter.setPen(_pen("#e67e00", 2.0))
            x, y = it[1], it[2]
            painter.drawLine(QPointF(x - 4, y - 4), QPointF(x + 4, y + 4))
            painter.drawLine(QPointF(x - 4, y + 4), QPointF(x + 4, y - 4))
        elif k == "po":
            painter.setPen(_pen("#e67e00", 1.8))
            painter.drawEllipse(QPointF(it[1], it[2]), 3.2, 3.2)
        elif k == "dm":
            painter.setPen(_pen("#e67e00", 1.8))
            x, y = it[1], it[2]
            painter.drawPolygon(QPolygonF([QPointF(x, y - 4), QPointF(x + 4, y), QPointF(x, y + 4), QPointF(x - 4, y)]))
        elif k == "tri":
            painter.setPen(_pen("#e67e00", 1.8))
            x, y = it[1], it[2]
            painter.drawPolygon(QPolygonF([QPointF(x, y - 6), QPointF(x + 5, y + 2), QPointF(x - 5, y + 2)]))
        elif k == "hg":
            painter.setPen(_pen("#e67e00", 1.8))
            x, y = it[1], it[2]
            painter.drawPolygon(QPolygonF([QPointF(x - 4, y - 4), QPointF(x + 4, y - 4), QPointF(x - 4, y + 4), QPointF(x + 4, y + 4)]))
        elif k == "q":
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(QColor(LIGHT)))
            painter.drawPolygon(QPolygonF([QPointF(*p) for p in it[1]]))
            painter.setBrush(Qt.NoBrush)
        elif k == "bz":
            p0, c, p2 = it[1], it[2], it[3]
            path = QPainterPath(QPointF(*p0))
            path.quadTo(QPointF(2 * c[0] - (p0[0] + p2[0]) / 2, 2 * c[1] - (p0[1] + p2[1]) / 2), QPointF(*p2))
            painter.setPen(_pen(DEEP, 1.8))
            painter.drawPath(path)
        elif k == "sp":
            pts = it[1]
            path = QPainterPath(QPointF(*pts[0]))
            for i in range(len(pts) - 1):
                p0 = pts[max(0, i - 1)]
                p1, p2 = pts[i], pts[i + 1]
                p3 = pts[min(len(pts) - 1, i + 2)]
                c1 = QPointF(p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6)
                c2 = QPointF(p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6)
                path.cubicTo(c1, c2, QPointF(*p2))
            painter.setPen(_pen(DEEP, 1.8))
            painter.drawPath(path)
        elif k == "cl":
            from .core import geom as G
            pts = G.clothoid_points((8, 20), 0, 9.0, 0, 18, True)
            pts = [(x, 40 - y) for x, y in pts]  # 画面座標へ（上向き）
            painter.setPen(_pen(DEEP, 1.8))
            _poly(painter, pts)


_cache = {}


def icon(key):
    if key in _cache:
        return _cache[key]
    ic = QIcon()
    for sz in (24, 48):
        pm = QPixmap(sz, sz)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        p.scale(sz / 24.0, sz / 24.0)
        draw(p, key)
        p.end()
        ic.addPixmap(pm)
    _cache[key] = ic
    return ic
