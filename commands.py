# -*- coding: utf-8 -*-
"""
FG CAD Studio - 作図コマンド群

各コマンドは steps（入力手順）と params（数値・選択パラメータ）を持ち、
preview() でラバーバンド、finish() で CAD レイヤへ書き込む。
"""
import json
import math

from qgis.PyQt.QtGui import QTransform
from qgis.core import QgsGeometry, QgsFeatureRequest, QgsPointXY
from qgis.PyQt.QtWidgets import QMessageBox

from .core import geom as G
from .core import hatch as H
from . import textstyle as TS

PT = "point"
PK = "pick"


def fmt_station(s, st_len):
    if st_len and st_len > 0:
        n = int(math.floor(s / st_len + 1e-9))
        rem = s - n * st_len
        return "No.%d" % n if rem < 1e-6 else "No.%d+%.2f" % (n, rem)
    return "%.2f" % s


class Command(object):
    key = ""
    label = ""
    group = ""
    tip = ""
    steps = [(PT, "点をクリック")]
    params = []           # (key, label, default, type, options)
    repeat = False
    min_points = 2
    immediate = False
    num_param = None      # 数値キー入力が入るパラメータ

    def reset(self):
        pass

    def ready(self, ctx, pts, picks):
        if self.repeat:
            return False
        return len(pts) + len(picks) >= len(self.steps)

    def preview(self, ctx, pts, picks, cur):
        return []

    def finish(self, ctx, pts, picks):
        return None

    def numeric_input(self, ctx, v):
        if self.num_param:
            ctx.set_param(self.num_param, v)


# ================================================================ 線
class PolylineCmd(Command):
    key, label, group = "polyline", "連続線", "線"
    tip = "クリックで頂点を追加、右クリック/Enterで確定。@距離<角度・@dx,dy・距離のみ（マウス方向）を入力可。Shiftで角度刻み"
    steps = [(PT, "始点"), (PT, "次の点（右クリックで確定）")]
    repeat = True
    params = [("closed", "閉じる", False, "bool", None)]

    def preview(self, ctx, pts, picks, cur):
        p = list(pts) + [cur]
        if ctx.param("closed") and len(p) >= 3:
            p = p + [p[0]]
        return [p]

    def finish(self, ctx, pts, picks):
        p = list(pts)
        if ctx.param("closed") and len(p) >= 3:
            p.append(p[0])
        ctx.add_line(p)
        return "連続線 L=%.3f" % G.poly_length(p)


class FreehandCmd(Command):
    key, label, group = "freehand", "フリーハンド", "線"
    tip = ("左ボタンを押したままドラッグして描き、離すと確定。始点・終点はスナップ（ノード等）に吸着。"
           "手ぶれは簡略化・平滑化で整える")
    steps = [(PT, "ドラッグして描く")]
    freehand = True
    params = [("simplify", "簡略化（用紙mm）", 0.3, "float", None), ("smooth", "滑らかにする", True, "bool", None),
              ("closed", "閉じる", False, "bool", None)]

    def ready(self, ctx, pts, picks):
        return False

    def finish(self, ctx, pts, picks):
        a, b = pts[0], pts[-1]
        p = G.simplify(pts, ctx.mm(ctx.param("simplify")))
        p[0], p[-1] = a, b
        if ctx.param("smooth") and len(p) >= 3:
            p = G.catmull_rom(p, n=5, closed=bool(ctx.param("closed")))
            p[0] = a
            if not ctx.param("closed"):
                p[-1] = b
        if ctx.param("closed") and G.dist(p[0], p[-1]) > 1e-9:
            p.append(p[0])
        ctx.add_line(p, kind="freehand")
        return "フリーハンド %d 点 / L=%s" % (len(p), ctx.fmt_len_value(ctx.poly_dist(p)))


class LineCmd(Command):
    key, label, group = "line", "線分", "線"
    tip = "2点で線分。「距離・角度を指定」欄、または @距離<角度 入力で正確に作図"
    steps = [(PT, "始点"), (PT, "終点")]

    def preview(self, ctx, pts, picks, cur):
        return [[pts[0], cur]] if pts else []

    def finish(self, ctx, pts, picks):
        ctx.add_line(pts)
        return "線分 L=%.3f  角度=%.3f°" % (G.dist(*pts), G.norm_deg(G.angle_deg(*pts)))


class AngleLineCmd(Command):
    key, label, group = "angle_line", "角度指定線（基準線から）", "線"
    tip = "基準線を選び、始点をクリック。基準線に対して指定角度の方向に線を引く（長さはマウス or 数値入力）"
    steps = [(PK, "基準線を選択"), (PT, "始点"), (PT, "終点（長さ）")]
    params = [("angle", "角度（°, 反時計回り）", 90.0, "float", None),
              ("length", "長さ（0=マウス）", 0.0, "float", None)]
    num_param = "length"

    def _dir(self, ctx, picks):
        a, b = picks[0].segment()
        return G.angle_deg(a, b) + ctx.param("angle")

    def _end(self, ctx, pts, picks, cur):
        d = self._dir(ctx, picks)
        L = ctx.param("length")
        if not L:
            L = G.dot(G.sub(cur, pts[0]), (math.cos(math.radians(d)), math.sin(math.radians(d))))
        return G.polar(pts[0], L, d)

    def ready(self, ctx, pts, picks):
        return len(picks) == 1 and (len(pts) == 2 or (len(pts) == 1 and ctx.param("length")))

    def preview(self, ctx, pts, picks, cur):
        if picks and pts:
            return [[pts[0], self._end(ctx, pts, picks, cur)]]
        return []

    def finish(self, ctx, pts, picks):
        end = self._end(ctx, pts, picks, pts[1] if len(pts) > 1 else pts[0])
        ctx.add_line([pts[0], end])
        return "角度指定線 L=%.3f" % G.dist(pts[0], end)


class PerpCmd(Command):
    key, label, group = "perp", "垂線", "線"
    tip = "線を選び、点をクリック。線外の点→垂線の足まで。線上の点→もう1点で長さを決めて垂直に立ち上げる"
    steps = [(PK, "基準線を選択"), (PT, "通る点（線上 or 線外）"), (PT, "長さ（線上から立てる場合）")]
    params = [("length", "長さ（0=マウス）", 0.0, "float", None)]
    num_param = "length"

    def _on_line(self, ctx, picks, p):
        a, b = picks[0].segment()
        return G.dist(G.perp_foot(p, a, b), p) < ctx.tol()

    def ready(self, ctx, pts, picks):
        if len(picks) < 1 or not pts:
            return False
        if not self._on_line(ctx, picks, pts[0]):
            return True
        return len(pts) >= 2 or bool(ctx.param("length"))

    def _up(self, ctx, picks, p, cur):
        a, b = picks[0].segment()
        n = G.perp(G.unit(G.sub(b, a)))
        L = ctx.param("length") or G.dot(G.sub(cur, p), n)
        if ctx.param("length") and G.dot(G.sub(cur, p), n) < 0:
            L = -L
        return [p, G.add(p, G.mul(n, L))]

    def preview(self, ctx, pts, picks, cur):
        if not picks:
            return []
        a, b = picks[0].segment()
        if not pts:
            return [[cur, G.perp_foot(cur, a, b)]]
        if self._on_line(ctx, picks, pts[0]):
            return [self._up(ctx, picks, pts[0], cur)]
        return [[pts[0], G.perp_foot(pts[0], a, b)]]

    def finish(self, ctx, pts, picks):
        a, b = picks[0].segment()
        if self._on_line(ctx, picks, pts[0]):
            seg = self._up(ctx, picks, pts[0], pts[1] if len(pts) > 1 else G.add(pts[0], G.perp(G.unit(G.sub(b, a)))))
        else:
            seg = [pts[0], G.perp_foot(pts[0], a, b)]
        ctx.add_line(seg)
        return "垂線 L=%.3f" % G.dist(*seg)


class ParallelCmd(Command):
    key, label, group = "parallel", "平行線・複線（オフセット）", "線"
    tip = "線を選び、作る側をクリック。間隔0ならクリック位置までの距離。本数で等間隔の複線"
    steps = [(PK, "元の線を選択"), (PT, "作る側をクリック")]
    params = [("dist", "間隔（0=マウス）", 0.0, "float", None), ("count", "本数", 1, "int", None)]
    num_param = "dist"

    def _lines(self, ctx, picks, cur):
        pk = picks[0]
        prm = pk.params
        n = max(1, int(ctx.param("count")))
        out = []
        if prm.get("type") in ("circle", "arc"):
            c, r = tuple(prm["c"]), prm["r"]
            d = ctx.param("dist") or abs(G.dist(c, cur) - r)
            sg = 1 if G.dist(c, cur) > r else -1
            for k in range(1, n + 1):
                rr = r + sg * d * k
                if rr <= 0:
                    break
                if prm["type"] == "circle":
                    out.append(("circle", G.circle_points(c, rr), dict(prm, r=rr)))
                else:
                    out.append(("arc", G.arc_points(c, rr, prm["a0"], prm["a1"], prm["ccw"]), dict(prm, r=rr)))
            return out
        a, b = pk.segment()
        sg = G.side_of(cur, a, b)
        d = ctx.param("dist") or G.dist(cur, G.perp_foot(cur, a, b))
        for k in range(1, n + 1):
            out.append(("line", G.offset_polyline(pk.pts, sg * d * k), None))
        return out

    def preview(self, ctx, pts, picks, cur):
        return [p for _, p, _ in self._lines(ctx, picks, cur)] if picks else []

    def finish(self, ctx, pts, picks):
        for kind, p, prm in self._lines(ctx, picks, pts[0]):
            ctx.add_line(p, kind=kind if kind != "line" else "line", params=prm)
        return "平行線を作成"


class BisectorCmd(Command):
    key, label, group = "bisector", "角の二等分線", "線"
    tip = "2本の線を選ぶと交点から二等分線を引く（クリックした側の角）"
    steps = [(PK, "1本目の線"), (PK, "2本目の線")]
    params = [("length", "長さ", 10.0, "float", None)]
    num_param = "length"

    def finish(self, ctx, pts, picks):
        a1, a2 = picks[0].segment()
        b1, b2 = picks[1].segment()
        v = G.line_intersect(a1, a2, b1, b2)
        if v is None:
            raise ValueError("2線が平行です（中心線を使ってください）")
        ln = G.bisector(v, picks[0].click, picks[1].click, ctx.param("length"))
        ctx.add_line(ln)
        return "二等分線"


class CenterLineCmd(Command):
    key, label, group = "centerline", "中心線（2線の中間）", "線"
    steps = [(PK, "1本目の線"), (PK, "2本目の線")]

    def finish(self, ctx, pts, picks):
        a1, a2 = picks[0].segment()
        b1, b2 = picks[1].segment()
        if len(picks[0].pts) == 2 and len(picks[1].pts) == 2:
            a1, a2 = picks[0].pts
            b1, b2 = picks[1].pts
        ctx.add_line(G.center_line(a1, a2, b1, b2))
        return "中心線"


class RectCmd(Command):
    key, label, group = "rect", "長方形（2点/3点）", "線"
    steps = [(PT, "1点目"), (PT, "2点目"), (PT, "幅（3点指定時）")]
    params = [("mode", "指定方法", "対角2点", "choice", ["対角2点", "辺+幅（3点）"])]

    def ready(self, ctx, pts, picks):
        return len(pts) >= (2 if ctx.param("mode") == "対角2点" else 3)

    def _r(self, ctx, pts, cur):
        if ctx.param("mode") == "対角2点":
            b = cur if len(pts) < 2 else pts[1]
            u = ctx.ucs()
            if abs(u) < 1e-12:
                return G.rect_2pt(pts[0], b)
            a0 = pts[0]
            lb = G.rotate_pts([b], a0, -u)[0]
            return G.rotate_pts(G.rect_2pt(a0, lb), a0, u)
        if len(pts) < 2:
            return [pts[0], cur]
        return G.rect_3pt(pts[0], pts[1], cur if len(pts) < 3 else pts[2])

    def preview(self, ctx, pts, picks, cur):
        return [self._r(ctx, pts, cur)] if pts else []

    def finish(self, ctx, pts, picks):
        ctx.add_line(self._r(ctx, pts, pts[-1]))
        return "長方形"


class PolygonCmd(Command):
    key, label, group = "polygon", "正多角形", "線"
    steps = [(PT, "中心"), (PT, "頂点")]
    params = [("n", "角数", 6, "int", None)]

    def preview(self, ctx, pts, picks, cur):
        return [G.regular_polygon(pts[0], cur, max(3, int(ctx.param("n"))))] if pts else []

    def finish(self, ctx, pts, picks):
        ctx.add_line(G.regular_polygon(pts[0], pts[1], max(3, int(ctx.param("n")))))
        return "正多角形"


# ================================================================ 円・円弧
class CircleCRCmd(Command):
    key, label, group = "circle_cr", "円（中心・半径）", "円・円弧"
    steps = [(PT, "中心"), (PT, "半径（点 or 数値入力）")]
    params = [("r", "半径（0=マウス）", 0.0, "float", None)]
    num_param = "r"

    def ready(self, ctx, pts, picks):
        return len(pts) >= 2 or (len(pts) == 1 and ctx.param("r") > 0)

    def _r(self, ctx, pts, cur):
        return ctx.param("r") or G.dist(pts[0], cur)

    def preview(self, ctx, pts, picks, cur):
        return [G.circle_points(pts[0], self._r(ctx, pts, cur))] if pts else []

    def finish(self, ctx, pts, picks):
        r = self._r(ctx, pts, pts[-1])
        ctx.add_circle(pts[0], r)
        return "円 R=%.3f" % r


class Circle2PCmd(Command):
    key, label, group = "circle_2p", "円（2点＝直径）", "円・円弧"
    steps = [(PT, "1点目"), (PT, "2点目")]

    def preview(self, ctx, pts, picks, cur):
        return [G.circle_points(G.midpoint(pts[0], cur), G.dist(pts[0], cur) / 2)] if pts else []

    def finish(self, ctx, pts, picks):
        ctx.add_circle(G.midpoint(*pts), G.dist(*pts) / 2)
        return "円 R=%.3f" % (G.dist(*pts) / 2)


class Circle3PCmd(Command):
    key, label, group = "circle_3p", "円（3点）", "円・円弧"
    steps = [(PT, "1点目"), (PT, "2点目"), (PT, "3点目")]

    def preview(self, ctx, pts, picks, cur):
        if len(pts) == 2:
            r = G.circle_3pts(pts[0], pts[1], cur)
            return [G.circle_points(*r)] if r else []
        return [[pts[0], cur]] if pts else []

    def finish(self, ctx, pts, picks):
        c, r = G.circle_3pts(*pts)
        ctx.add_circle(c, r)
        return "円 R=%.3f" % r


class Arc3PCmd(Command):
    key, label, group = "arc_3p", "円弧（3点）", "円・円弧"
    steps = [(PT, "始点"), (PT, "通過点"), (PT, "終点")]

    def preview(self, ctx, pts, picks, cur):
        if len(pts) == 2:
            r = G.arc_3pts(pts[0], pts[1], cur)
            return [G.arc_points(*r)] if r else []
        return [[pts[0], cur]] if pts else []

    def finish(self, ctx, pts, picks):
        r = G.arc_3pts(*pts)
        if r is None:
            raise ValueError("3点が一直線上です")
        ctx.add_arc(*r)
        return "円弧 R=%.3f" % r[1]


class ArcCSECmd(Command):
    key, label, group = "arc_cse", "円弧（中心・始点・終点）", "円・円弧"
    steps = [(PT, "中心"), (PT, "始点"), (PT, "終点（方向）")]
    params = [("dir", "回転方向", "反時計回り", "choice", ["反時計回り", "時計回り"])]

    def _arc(self, ctx, c, s, e):
        return G.arc_center_start_end(c, s, e, ctx.param("dir") == "反時計回り")

    def preview(self, ctx, pts, picks, cur):
        if len(pts) == 2:
            return [G.arc_points(*self._arc(ctx, pts[0], pts[1], cur))]
        return [[pts[0], cur]] if pts else []

    def finish(self, ctx, pts, picks):
        a = self._arc(ctx, *pts)
        ctx.add_arc(*a)
        return "円弧 R=%.3f" % a[1]


class SemiCircleCmd(Command):
    key, label, group = "semicircle", "半円（2点＋膨らむ側）", "円・円弧"
    steps = [(PT, "直径の始点"), (PT, "直径の終点"), (PT, "膨らむ側")]

    def preview(self, ctx, pts, picks, cur):
        if len(pts) == 2:
            return [G.arc_points(*G.semicircle(pts[0], pts[1], cur))]
        return [[pts[0], cur]] if pts else []

    def finish(self, ctx, pts, picks):
        a = G.semicircle(*pts)
        ctx.add_arc(*a)
        return "半円 R=%.3f" % a[1]


class EllipseCmd(Command):
    key, label, group = "ellipse", "楕円", "円・円弧"
    steps = [(PT, "中心"), (PT, "長軸の端"), (PT, "短軸の長さ")]

    def _e(self, pts, cur):
        c, a = pts[0], pts[1]
        rx = G.dist(c, a)
        rot = G.angle_deg(c, a)
        ry = abs(G.dot(G.sub(cur, c), G.perp(G.unit(G.sub(a, c)))))
        return c, rx, max(ry, 1e-9), rot

    def preview(self, ctx, pts, picks, cur):
        if len(pts) == 2:
            c, rx, ry, rot = self._e(pts, cur)
            return [G.ellipse_points(c, rx, ry, rot)]
        return [[pts[0], cur]] if pts else []

    def finish(self, ctx, pts, picks):
        c, rx, ry, rot = self._e(pts, pts[2])
        ctx.add_ellipse(c, rx, ry, rot)
        return "楕円"


class TangentCmd(Command):
    key, label, group = "tangent", "接線（点→円）", "円・円弧"
    tip = "円・円弧（CADで描いたもの）を選び、外部の点をクリック。近い側の接点へ線を引く"
    steps = [(PK, "円・円弧を選択"), (PT, "通る点")]

    def _circle(self, pk):
        prm = pk.params
        if prm.get("type") in ("circle", "arc"):
            return tuple(prm["c"]), prm["r"]
        p = pk.pts
        r = G.circle_3pts(p[0], p[len(p) // 3], p[2 * len(p) // 3])
        if r is None:
            raise ValueError("円として解釈できません")
        return r

    def _line(self, picks, p, hint):
        c, r = self._circle(picks[0])
        tp = G.tangent_points(p, c, r)
        if not tp:
            return None
        t = min(tp, key=lambda q: G.dist(q, hint))
        return [p, t]

    def preview(self, ctx, pts, picks, cur):
        if picks and not pts:
            ln = self._line(picks, cur, picks[0].click)
            return [ln] if ln else []
        return []

    def finish(self, ctx, pts, picks):
        ln = self._line(picks, pts[0], picks[0].click)
        if ln is None:
            raise ValueError("点が円の内側です")
        ctx.add_line(ln)
        return "接線"


# ================================================================ 曲線
class BendCmd(Command):
    key, label, group = "bend", "曲げ線（2点間を曲げる）", "曲線"
    tip = "始点・終点を決め、マウスで膨らませる位置をクリック。ベジェ or 円弧"
    steps = [(PT, "始点"), (PT, "終点"), (PT, "曲げる位置（曲線が通る点）")]
    params = [("mode", "曲線の種類", "ベジェ", "choice", ["ベジェ", "円弧"])]

    def _c(self, ctx, pts, cur):
        return G.bend_curve(pts[0], pts[1], cur, "arc" if ctx.param("mode") == "円弧" else "bezier")

    def preview(self, ctx, pts, picks, cur):
        if len(pts) == 2:
            return [self._c(ctx, pts, cur)]
        return [[pts[0], cur]] if pts else []

    def finish(self, ctx, pts, picks):
        if ctx.param("mode") == "円弧":
            r = G.arc_3pts(pts[0], pts[2], pts[1])
            if r:
                ctx.add_arc(*r)
                return "曲げ線（円弧）R=%.3f" % r[1]
        ctx.add_line(self._c(ctx, pts, pts[2]), kind="bezier",
                     params={"type": "bezier", "p0": pts[0], "p2": pts[1], "handle": pts[2]})
        return "曲げ線"


class SplineCmd(Command):
    key, label, group = "spline", "スプライン（通過点）", "曲線"
    steps = [(PT, "始点"), (PT, "通過点（右クリックで確定）")]
    repeat = True
    params = [("closed", "閉じる", False, "bool", None)]

    def preview(self, ctx, pts, picks, cur):
        p = list(pts) + [cur]
        return [G.catmull_rom(p, closed=bool(ctx.param("closed"))) if len(p) >= 3 else p]

    def finish(self, ctx, pts, picks):
        if len(pts) < 3:
            ctx.add_line(pts)
            return "線分"
        cl = bool(ctx.param("closed"))
        ctx.add_line(G.catmull_rom(pts, closed=cl), kind="spline", params={"type": "spline", "through": pts, "closed": cl})
        return "スプライン"


class ClothoidCmd(Command):
    key, label, group = "clothoid", "クロソイド", "曲線"
    tip = "始点（KA）と接線方向をクリック。A=パラメータ、L=曲線長。直線→円曲線の緩和区間などに"
    steps = [(PT, "始点（曲線長L0の位置）"), (PT, "接線方向")]
    params = [("A", "パラメータA", 60.0, "float", None), ("L", "曲線長 L", 40.0, "float", None),
              ("L0", "開始曲線長 L0", 0.0, "float", None),
              ("turn", "曲がる向き", "左", "choice", ["左", "右"])]

    def _c(self, ctx, p0, p1):
        A = ctx.param("A")
        L0 = ctx.param("L0")
        return G.clothoid_points(p0, G.angle_deg(p0, p1), A, L0, L0 + ctx.param("L"), ctx.param("turn") == "左")

    def preview(self, ctx, pts, picks, cur):
        return [self._c(ctx, pts[0], cur)] if pts else []

    def finish(self, ctx, pts, picks):
        c = self._c(ctx, pts[0], pts[1])
        A, L0, L = ctx.param("A"), ctx.param("L0"), ctx.param("L")
        R = A * A / (L0 + L) if (L0 + L) > 0 else float("inf")
        ctx.add_line(c, kind="clothoid", params={"type": "clothoid", "A": A, "L0": L0, "L": L, "turn": ctx.param("turn")})
        return "クロソイド A=%g L=%g 終点半径R=%.3f" % (A, L, R)


# ================================================================ 角・トリム
def _replace_end(pk, v, newp):
    """折線 pk の、交点 v に近い側の端点を newp に置き換えた頂点列（内部の線分なら None）"""
    pts = list(pk.pts)
    i = pk.seg_index
    a, b = pts[i], pts[i + 1]
    near_end = G.dist(b, v) < G.dist(a, v)
    if near_end and i + 1 == len(pts) - 1:
        return pts[:-1] + [newp]
    if not near_end and i == 0:
        return [newp] + pts[1:]
    return None


class FilletCmd(Command):
    key, label, group = "fillet", "フィレット（角を丸める）", "編集"
    tip = "2本の線を、残したい側をクリックして選ぶ。半径Rの円弧でつなぎ、線を接点まで伸縮"
    steps = [(PK, "1本目（残す側）"), (PK, "2本目（残す側）")]
    params = [("r", "半径R", 5.0, "float", None)]
    num_param = "r"

    def finish(self, ctx, pts, picks):
        A, B = picks
        a1, a2 = A.segment()
        b1, b2 = B.segment()
        v = G.line_intersect(a1, a2, b1, b2)
        if v is None:
            raise ValueError("2線が平行です")
        # クリック側を向く方向
        fa = G.add(v, G.mul(G.unit(G.sub(A.click, v)), 1.0))
        fb = G.add(v, G.mul(G.unit(G.sub(B.click, v)), 1.0))
        r = G.fillet(fa, v, v, fb, ctx.param("r"))
        if r is None:
            raise ValueError("フィレットできません")
        ta, tb, arc = r
        for pk, t in ((A, ta), (B, tb)):
            if pk.is_cad:
                newp = _replace_end(pk, v, t)
                if newp:
                    ctx.change_geometry(pk, newp)
        ctx.add_arc(*arc)
        return "フィレット R=%.3f" % ctx.param("r")


class ChamferCmd(Command):
    key, label, group = "chamfer", "面取り", "編集"
    steps = [(PK, "1本目（残す側）"), (PK, "2本目（残す側）")]
    params = [("d1", "距離1", 2.0, "float", None), ("d2", "距離2", 2.0, "float", None)]

    def finish(self, ctx, pts, picks):
        A, B = picks
        a1, a2 = A.segment()
        b1, b2 = B.segment()
        v = G.line_intersect(a1, a2, b1, b2)
        if v is None:
            raise ValueError("2線が平行です")
        fa = G.add(v, G.unit(G.sub(A.click, v)))
        fb = G.add(v, G.unit(G.sub(B.click, v)))
        ta, tb = G.chamfer(fa, v, v, fb, ctx.param("d1"), ctx.param("d2"))
        for pk, t in ((A, ta), (B, tb)):
            if pk.is_cad:
                newp = _replace_end(pk, v, t)
                if newp:
                    ctx.change_geometry(pk, newp)
        ctx.add_line([ta, tb])
        return "面取り"


class TrimCmd(Command):
    key, label, group = "trim", "トリム（切り取り）", "編集"
    tip = "切り取り境界の線を選び、消したい部分をクリック"
    steps = [(PK, "境界線を選択"), (PK, "消す部分をクリック")]

    def finish(self, ctx, pts, picks):
        cut, tgt = picks
        pieces = G.trim_polyline(tgt.pts, [cut.pts], tgt.click)
        if tgt.is_cad:
            if not pieces:
                ctx.delete(tgt)
            else:
                ctx.change_geometry(tgt, pieces[0])
                for pc in pieces[1:]:
                    ctx.add_line(pc, copy_from=tgt)
        else:
            for pc in pieces:
                ctx.add_line(pc)
            ctx.info("元の地物はCADレイヤではないため、切り取った結果をCADレイヤに作成しました")
        return "トリム"


class ExtendCmd(Command):
    key, label, group = "extend", "延長（境界まで）", "編集"
    steps = [(PK, "境界線を選択"), (PK, "延ばす線（延ばす端の近く）")]

    def finish(self, ctx, pts, picks):
        bnd, tgt = picks
        newp = G.extend_polyline(tgt.pts, bnd.pts, tgt.click)
        if newp is None:
            raise ValueError("延長しても境界と交わりません")
        if tgt.is_cad:
            ctx.change_geometry(tgt, newp)
        else:
            ctx.add_line(newp)
        return "延長"


class BreakCmd(Command):
    key, label, group = "break", "分割（点で切る）", "編集"
    steps = [(PK, "線を選択"), (PT, "切る位置")]

    def finish(self, ctx, pts, picks):
        pk = picks[0]
        s, _ = G.chainage_of(pk.pts, pts[0])
        L = G.poly_length(pk.pts)
        a, b = G.sub_polyline(pk.pts, 0, s), G.sub_polyline(pk.pts, s, L)
        if pk.is_cad:
            ctx.change_geometry(pk, a)
            ctx.add_line(b, copy_from=pk)
        else:
            ctx.add_line(a)
            ctx.add_line(b)
        return "分割"


# ================================================================ 等分・等間隔
class DividePtsCmd(Command):
    key, label, group = "divide", "等分点", "等分・等間隔"
    steps = [(PK, "線を選択")]
    params = [("n", "分割数", 4, "int", None)]

    def finish(self, ctx, pts, picks):
        ps = G.divide_points(picks[0].pts, max(1, int(ctx.param("n"))))
        for p in ps:
            ctx.add_point(p)
        return "等分点 %d 点" % len(ps)


class MeasurePtsCmd(Command):
    key, label, group = "measure_pts", "等間隔点（測点）", "等分・等間隔"
    tip = "線上に一定間隔で点を打つ。測点名（No.）の文字も付けられる"
    steps = [(PK, "線を選択（始点側をクリック）")]
    params = [("step", "間隔", 20.0, "float", None), ("label", "測点名を記入", True, "bool", None),
              ("station", "測点間隔（No.の単位）", 20.0, "float", None), ("start", "開始追加距離", 0.0, "float", None)]

    def finish(self, ctx, pts, picks):
        pl = picks[0].pts
        if G.dist(picks[0].click, pl[-1]) < G.dist(picks[0].click, pl[0]):
            pl = G.reverse(pl)
        ms = G.measure_points(pl, ctx.param("step"), ctx.param("start"), include_end=True)
        for s, p, a in ms:
            ctx.add_point(p)
            if ctx.param("label"):
                ctx.add_text(G.polar(p, ctx.mm(1.5), a + 90), fmt_station(s, ctx.param("station")), angle=a)
        return "等間隔点 %d 点" % len(ms)


class MeasureLinesCmd(Command):
    key, label, group = "measure_lines", "等間隔線（横断線）", "等分・等間隔"
    tip = "線に直交する線を一定間隔で引く（横断線・測点線）"
    steps = [(PK, "基準線を選択（始点側をクリック）")]
    params = [("step", "間隔", 20.0, "float", None), ("left", "左側の長さ", 10.0, "float", None),
              ("right", "右側の長さ", 10.0, "float", None), ("label", "測点名を記入", True, "bool", None),
              ("station", "測点間隔（No.の単位）", 20.0, "float", None)]

    def lines(self, ctx, picks):
        pl = picks[0].pts
        if G.dist(picks[0].click, pl[-1]) < G.dist(picks[0].click, pl[0]):
            pl = G.reverse(pl)
        out = []
        for s, p, a in G.measure_points(pl, ctx.param("step"), 0.0, include_end=True):
            out.append((s, [G.polar(p, ctx.param("left"), a + 90), G.polar(p, ctx.param("right"), a - 90)], a))
        return out

    def finish(self, ctx, pts, picks):
        ls = self.lines(ctx, picks)
        for s, ln, a in ls:
            ctx.add_line(ln)
            if ctx.param("label"):
                ctx.add_text(ln[0], fmt_station(s, ctx.param("station")), angle=a - 90 + 180, anchor=1)
        return "等間隔線 %d 本" % len(ls)


class ParallelArrayCmd(Command):
    key, label, group = "par_array", "等間隔平行線（範囲指定）", "等分・等間隔"
    tip = "線を選び、終わりの位置をクリック。その範囲に指定間隔で平行線を並べる"
    steps = [(PK, "元の線"), (PT, "範囲の終わり")]
    params = [("step", "間隔", 1.0, "float", None)]

    def _ls(self, ctx, picks, cur):
        a, b = picks[0].segment()
        sg = G.side_of(cur, a, b)
        D = G.dist(cur, G.perp_foot(cur, a, b))
        st = max(1e-9, ctx.param("step"))
        n = int(D / st + 1e-9)
        return [G.offset_polyline(picks[0].pts, sg * st * k) for k in range(1, min(n, 2000) + 1)]

    def preview(self, ctx, pts, picks, cur):
        return self._ls(ctx, picks, cur)[:200] if picks else []

    def finish(self, ctx, pts, picks):
        ls = self._ls(ctx, picks, pts[0])
        for l in ls:
            ctx.add_line(l)
        return "平行線 %d 本" % len(ls)


# ================================================================ 移動・複写など（選択地物）
class _XformCmd(Command):
    group = "移動・複写"
    copy = False

    def transform(self, ctx, pts):
        raise NotImplementedError

    def finish(self, ctx, pts, picks):
        t = self.transform(ctx, pts)
        if t is None:
            return None
        trs = t if isinstance(t, list) else [t]
        n = ctx.transform_selected(trs, copy=self.copy)
        return "%s: %d 件" % (self.label, n)

    def preview(self, ctx, pts, picks, cur):
        try:
            t = self.transform(ctx, list(pts) + [cur])
        except Exception:
            return []
        if t is None:
            return []
        trs = t if isinstance(t, list) else [t]
        return ctx.selected_preview(trs)


def _tr(a=1, b=0, c=0, d=0, e=1, f=0):
    return (a, b, c, d, e, f)


def _rot_about(cx, cy, ang, k=1.0):
    r = math.radians(ang)
    ca, sa = math.cos(r) * k, math.sin(r) * k
    return _tr(ca, -sa, cx - ca * cx + sa * cy, sa, ca, cy - sa * cx - ca * cy)


class MoveCmd(_XformCmd):
    key, label = "move", "移動（選択地物）"
    steps = [(PT, "基点"), (PT, "移動先")]

    def transform(self, ctx, pts):
        if len(pts) < 2:
            return None
        d = G.sub(pts[1], pts[0])
        return _tr(1, 0, d[0], 0, 1, d[1])


class CopyCmd(MoveCmd):
    key, label = "copy", "複写（選択地物）"
    copy = True


class RotateCmd(_XformCmd):
    key, label = "rotate", "回転（選択地物）"
    steps = [(PT, "回転の中心"), (PT, "回転後の方向（または角度欄）")]
    params = [("angle", "回転角（0=マウス）", 0.0, "float", None), ("copy", "複写する", False, "bool", None)]
    num_param = "angle"

    def ready(self, ctx, pts, picks):
        return len(pts) >= 2 or (len(pts) == 1 and ctx.param("angle"))

    def transform(self, ctx, pts):
        if len(pts) < 1:
            return None
        ang = ctx.param("angle") or (G.angle_deg(pts[0], pts[1]) if len(pts) > 1 else 0.0)
        return _rot_about(pts[0][0], pts[0][1], ang)

    def finish(self, ctx, pts, picks):
        self.copy = bool(ctx.param("copy"))
        return _XformCmd.finish(self, ctx, pts, picks)


class MirrorCmd(_XformCmd):
    key, label = "mirror", "鏡像（選択地物）"
    steps = [(PT, "対称軸の1点目"), (PT, "対称軸の2点目")]
    params = [("copy", "元を残す", True, "bool", None)]

    def transform(self, ctx, pts):
        if len(pts) < 2 or G.dist(pts[0], pts[1]) < 1e-12:
            return None
        th = math.radians(G.angle_deg(pts[0], pts[1]))
        c2, s2 = math.cos(2 * th), math.sin(2 * th)
        x0, y0 = pts[0]
        return _tr(c2, s2, x0 - c2 * x0 - s2 * y0, s2, -c2, y0 - s2 * x0 + c2 * y0)

    def finish(self, ctx, pts, picks):
        self.copy = bool(ctx.param("copy"))
        return _XformCmd.finish(self, ctx, pts, picks)


class ScaleCmd(_XformCmd):
    key, label = "scale", "拡大・縮小（選択地物）"
    steps = [(PT, "基点")]
    params = [("k", "倍率", 2.0, "float", None), ("copy", "複写する", False, "bool", None)]
    num_param = "k"

    def transform(self, ctx, pts):
        if not pts:
            return None
        k = ctx.param("k")
        x, y = pts[0]
        return _tr(k, 0, x - k * x, 0, k, y - k * y)

    def finish(self, ctx, pts, picks):
        self.copy = bool(ctx.param("copy"))
        return _XformCmd.finish(self, ctx, pts, picks)


class ArrayRectCmd(_XformCmd):
    key, label = "array_rect", "配列複写（矩形）"
    steps = [(PT, "基準点（クリックで実行）")]
    params = [("nx", "列数", 3, "int", None), ("ny", "行数", 1, "int", None),
              ("dx", "列間隔", 10.0, "float", None), ("dy", "行間隔", 10.0, "float", None)]
    copy = True

    def transform(self, ctx, pts):
        out = []
        for j in range(max(1, int(ctx.param("ny")))):
            for i in range(max(1, int(ctx.param("nx")))):
                if i == 0 and j == 0:
                    continue
                out.append(_tr(1, 0, i * ctx.param("dx"), 0, 1, j * ctx.param("dy")))
        return out


class ArrayPolarCmd(_XformCmd):
    key, label = "array_polar", "配列複写（円形）"
    steps = [(PT, "中心")]
    params = [("n", "個数（元を含む）", 6, "int", None), ("total", "全体の角度", 360.0, "float", None)]
    copy = True

    def transform(self, ctx, pts):
        if not pts:
            return None
        n = max(2, int(ctx.param("n")))
        tot = ctx.param("total")
        stp = tot / n if abs(tot - 360.0) < 1e-9 else tot / (n - 1)
        return [_rot_about(pts[0][0], pts[0][1], stp * k) for k in range(1, n)]


# ================================================================ 注記
# ---------------------------------------------------------------- 選択・削除・書き換え（edit_tools.EditTool で動く）
GROUP_PARAM = ("unit", "単位", "作図単位", "choice",
               ["地物1つ", "作図単位", "CADレイヤ単位", "データ単位"])     # 小さい順


class SelectCmd(Command):
    key, label, group = "sel_pick", "選択（クリック・ドラッグ）", "編集"
    edit_mode = "select"
    tip = ("クリックで選択（Shift で追加・外す。重なっているときは同じ所をもう一度クリックで次）。"
           "選択方法：長方形（ドラッグ。左→右は全てを囲んだ地物、右→左は一部でも掛かった地物）／多角形（クリックで頂点、右クリック・Enter で確定）"
           "／フリーハンド（ドラッグで囲む）／円（中心から半径をドラッグ）。Shift を押しながらだと今の選択に加えます。"
           "Delete で削除、Esc で解除。線・点・文字・面をレイヤを問わず選べます")
    params = [GROUP_PARAM,
              ("shape", "選択方法", "長方形（ドラッグ）", "choice",
               ["長方形（ドラッグ）", "多角形（クリック、右クリックで確定）", "フリーハンド（ドラッグで囲む）",
                "円（中心から半径をドラッグ）"]),
              ("hit", "範囲で選ぶもの（長方形以外）", "一部でも掛かった地物を選択", "choice",
               ["一部でも掛かった地物を選択", "全てを囲んだ地物を選択"])]


class EraseCmd(Command):
    key, label, group = "sel_erase", "クリックで削除", "編集"
    edit_mode = "erase"
    tip = "クリックした線・点・文字を削除（レイヤを問わない）。元に戻す で取り消せます"
    params = [GROUP_PARAM]


class VertexCmd(Command):
    key, label, group = "sel_vertex", "頂点を動かす", "編集"
    edit_mode = "vertex"
    tip = "線の頂点・点・文字の位置を押したまま動かし、離した位置へ移す（作図補助の吸着が効きます）。Esc で取りやめ"
    params = []


class VertexDelCmd(Command):
    key, label, group = "sel_vdel", "頂点を削除", "編集"
    edit_mode = "vdel"
    tip = "線・3D線・面の頂点をクリックして消す（消す頂点に赤い×が出ます）。不要に描かれた点を消すときに"
    params = []


class VertexAddCmd(Command):
    key, label, group = "sel_vadd", "頂点を追加", "編集"
    edit_mode = "vadd"
    tip = "線・3D線・面の辺の上をクリックして、そこに頂点を足す（足す位置に緑の＋が出ます）。足した頂点は「頂点を動かす」で動かせます"
    params = []


class TextEditCmd(Command):
    key, label, group = "sel_text", "文字を書き換える", "編集"
    edit_mode = "text"
    tip = "クリックした文字の内容を書き換える"
    params = []


class RestyleCmd(Command):
    key, label, group = "sel_style", "CADレイヤ・スタイルを変える", "編集"
    edit_mode = "restyle"
    tip = "クリックしたものを、今の CADレイヤ・色・線種・線幅にする（CADレイヤタブで選んでいるもの）"
    params = [GROUP_PARAM]


def horizontal_text(ctx):
    return str(ctx.param("text_dir") or "").startswith("水平")


def outward_anchor(ctx, out_deg):
    """水平の文字を、線・円弧から out_deg の向きへ離して置くときの基準位置（1左下〜9右上）。
    文字が線に重ならないよう、外側に向かって文字の角・辺を合わせる"""
    a = math.radians(out_deg - ctx.screen_angle())
    dx, dy = math.cos(a), math.sin(a)
    col = 0 if dx > 0.38 else (2 if dx < -0.38 else 1)
    row = 0 if dy > 0.38 else (2 if dy < -0.38 else 1)
    return row * 3 + col + 1


class DimCmd(Command):
    key, label, group = "dim", "寸法線", "注記"
    tip = "2点と寸法線の位置をクリック。線・矢印・文字に分解して作図（汎用CADでもそのまま表示）"
    steps = [(PT, "1点目"), (PT, "2点目"), (PT, "寸法線の位置")]
    params = [("mode", "種類（水平・垂直は図面X軸基準）", "平行", "choice", ["平行", "水平", "垂直"]),
              ("unit", "単位文字", "", "str", None),
              ("arrow", "矢印", "開き矢印", "choice", ["開き矢印", "塗り矢印", "黒丸", "斜線（建築）", "なし"]),
              ("text_dir", "文字の向き", "線・円弧に沿わせる", "choice", ["線・円弧に沿わせる", "水平（地図の表示に対して）"])]

    def _geom(self, ctx, p1, p2, q):
        mode = ctx.param("mode")
        if mode == "水平":
            ang = ctx.ucs()
        elif mode == "垂直":
            ang = ctx.ucs() + 90.0
        else:
            ang = G.angle_deg(p1, p2)
        u = (math.cos(math.radians(ang)), math.sin(math.radians(ang)))
        n = G.perp(u)
        off = G.dot(G.sub(q, p1), n)
        off2 = G.dot(G.sub(q, p2), n)
        d1 = G.add(p1, G.mul(n, off))
        d2 = G.add(p2, G.mul(n, off2 + G.dot(G.sub(p1, p2), n)))
        d2 = G.add(d1, G.mul(u, G.dot(G.sub(p2, p1), u)))
        L = abs(G.dot(G.sub(p2, p1), u))
        ext = ctx.mm(1.5) * (1 if off >= 0 else -1)
        lines = [[d1, d2],
                 [p1, G.add(d1, G.mul(n, ext))],
                 [p2, G.add(d2, G.mul(n, ext))]]
        if L > 0:
            lines += arrow_lines(ctx, d1, d2, ctx.param("arrow") or "開き矢印")
            lines += arrow_lines(ctx, d2, d1, ctx.param("arrow") or "開き矢印")
        tang = G.angle_deg(d1, d2) if L > 0 else ang
        if 90 < G.norm_deg(tang) <= 270:
            tang += 180
        mid = G.midpoint(d1, d2)
        txt = ctx.fmt_dist(d1, d2, with_unit=False) + (ctx.param("unit") or "")
        side = 1 if off >= 0 else -1
        if horizontal_text(ctx):
            tp = G.polar(mid, ctx.mm(0.8), tang + 90 * side)
            return lines, (tp, txt, ctx.screen_angle(), outward_anchor(ctx, tang + 90 * side))
        tp = G.polar(mid, ctx.mm(0.8), tang + 90)
        return lines, (tp, txt, G.norm_deg(tang), 2)

    def preview(self, ctx, pts, picks, cur):
        if len(pts) == 2:
            return self._geom(ctx, pts[0], pts[1], cur)[0]
        return [[pts[0], cur]] if pts else []

    def finish(self, ctx, pts, picks):
        lines, (tp, txt, ang, anc) = self._geom(ctx, *pts)
        for l in lines:
            ctx.add_line(l, kind="dim")
        ctx.add_text(tp, txt, angle=ang, anchor=anc)
        return "寸法 %s" % txt


class TextCmd(Command):
    key, label, group = "text", "文字", "注記"
    tip = ("クリックした位置に文字を書く。大きさは「文字の高さ（mm）」「フォントサイズ（pt）」「文字列の幅（mm）」の"
           "どれかで指定（いずれも用紙上の大きさで、作図縮尺で実寸にします）。太字・斜体・下線も付けられます")
    steps = [(PT, "文字の位置")]
    params = [("text", "文字列", "文字", "str", None),
              ("size_by", "大きさの指定", TS.SIZE_MODES[0], "choice", TS.SIZE_MODES),
              ("size", "大きさ", 2.5, "float", None),
              ("bold", "太字", False, "bool", None), ("italic", "斜体", False, "bool", None),
              ("underline", "下線", False, "bool", None),
              ("angle", "角度", 0.0, "float", None),
              ("anchor", "基準位置", "左下", "choice", ["左下", "中下", "右下", "左中", "中央", "右中", "左上", "中上", "右上"])]

    def finish(self, ctx, pts, picks):
        anc = ["左下", "中下", "右下", "左中", "中央", "右中", "左上", "中上", "右上"].index(ctx.param("anchor")) + 1
        st = {k: bool(ctx.param(k)) for k in ("bold", "italic", "underline")}
        h_mm = TS.height_mm(ctx.param("size_by"), ctx.param("size"), ctx.param("text"),
                            bold=st["bold"], italic=st["italic"])
        ctx.add_text(pts[0], ctx.param("text"), angle=ctx.param("angle"), anchor=anc,
                     height=ctx.mm(h_mm), style=st)
        return "文字（高さ %.3g mm）" % h_mm


class PointCmd(Command):
    key, label, group = "point", "点（座標記入）", "注記"
    tip = "クリック or 座標入力（100,200）。初期値の測量座標では X(北),Y(東) の順（基本設定タブの「数学座標」にチェックすると x(東),y(北) の順）"
    steps = [(PT, "点の位置")]
    params = [("label", "座標を記入（表記は「座標の表記」設定）", False, "bool", None)]

    def finish(self, ctx, pts, picks):
        p = pts[0]
        ctx.add_point(p)
        s = ctx.fmt_coord(p)
        if ctx.param("label"):
            ctx.add_text(G.add(p, (ctx.mm(1.5), ctx.mm(1.5))), s)
        return "点 " + s.replace("\n", "  ")


class MeasureCmd(Command):
    key, label, group = "measure", "計測（距離・面積）", "注記"
    tip = "クリックで点を追加し、右クリックで延長・面積・角度を表示。「図に記入」で各辺に矢印と寸法を記入"
    steps = [(PT, "始点"), (PT, "次の点（右クリックで結果）")]
    repeat = True
    params = [("draw", "図に記入（各辺に矢印＋距離・方位）", False, "bool", None)]

    def preview(self, ctx, pts, picks, cur):
        p = list(pts) + [cur]
        return [p + ([p[0]] if len(p) >= 3 else [])]

    def finish(self, ctx, pts, picks):
        from .core import units as U
        msg = "（%s）延長 %s" % (ctx.dist_mode_label(), ctx.fmt_len_value(ctx.poly_dist(pts)))
        if len(pts) >= 3:
            msg += "  面積 %s  周長 %s" % (U.fmt_area(ctx.area_value(pts), ctx.s.dist_unit, ctx.s.dist_prec),
                                          ctx.fmt_len_value(ctx.poly_dist(list(pts) + [pts[0]])))
        if len(pts) == 2:
            msg += "  " + ctx.fmt_dir(*pts)
        ctx.message(msg)
        if ctx.param("draw"):
            note = MeasureNoteCmd()      # 設定は「計測記入」ツールのパラメータを使う
            own = ctx.cmd
            ctx.cmd = note
            try:
                for i in range(len(pts) - 1):
                    note.finish(ctx, [pts[i], pts[i + 1]], [])
            finally:
                ctx.cmd = own
        return None


# ================================================================ 矢印・引出線・吹出し・角度寸法・計測記入
ARROW_STYLES = ["開き矢印", "塗り矢印", "黒丸", "斜線（建築）", "なし"]


def arrow_lines(ctx, tip, frm, style="開き矢印", size_mm=2.5):
    """tip に向かう矢じり（線データ）。frm は矢の来る方向の点"""
    if style == "なし" or G.dist(tip, frm) < 1e-12:
        return []
    s = ctx.mm(size_mm)
    a = G.angle_deg(tip, frm)
    if style == "黒丸":
        r = s * 0.3
        out = [G.circle_points(tip, r, 30)]
        out += [[G.polar(tip, r * k / 3.0, 90), G.polar(tip, r * k / 3.0, -90)] for k in (1, 2)]
        out += [[G.polar(tip, r, a + 180 + d), G.polar(tip, r, a - d)] for d in (0, 30, -30, 60, -60)]
        return out
    if style == "斜線（建築）":
        return [[G.polar(tip, s * 0.5, a + 45), G.polar(tip, s * 0.5, a + 225)]]
    p1, p2 = G.polar(tip, s, a + 15), G.polar(tip, s, a - 15)
    if style == "塗り矢印":
        out = [[tip, p1, p2, tip]]
        for k in range(1, 6):
            out.append([tip, G.lerp(p1, p2, k / 6.0)])
        return out
    return [[p1, tip, p2]]


def fmt_angle(deg, mode="度分秒"):
    if mode == "度（小数）":
        return "%.4f°" % deg
    sg = "-" if deg < 0 else ""
    d = abs(deg)
    dd = int(d)
    mm_ = int((d - dd) * 60)
    ss = (d - dd - mm_ / 60.0) * 3600
    if ss >= 59.95:
        ss = 0.0
        mm_ += 1
    if mm_ >= 60:
        mm_ = 0
        dd += 1
    return "%s%d°%02d′%04.1f″" % (sg, dd, mm_, ss)


def _readable(ang):
    a = G.norm_deg(ang)
    return a + 180 if 90 < a <= 270 else a


class MeasureNoteCmd(Command):
    key, label, group = "measure_note", "計測記入（距離・角度＋矢印）", "注記"
    tip = ("2点を測り、矢印線と距離・角度の文字を図に記入。角度・距離・単位の表し方は"
           "「図面の向き・表示単位」の設定に従う（図面X軸基準／方位、図面上／用紙上／地球上、mm/m/km）")
    steps = [(PT, "始点"), (PT, "終点")]
    params = [("show", "記入内容", "距離＋角度", "choice", ["距離", "距離＋角度", "角度"]),
              ("arrow", "矢印", "開き矢印", "choice", ARROW_STYLES), ("ends", "矢印の位置", "両端", "choice", ["両端", "終点"]),
              ("prefix", "距離の頭文字", "L=", "str", None),
              ("text_dir", "文字の向き", "線・円弧に沿わせる", "choice", ["線・円弧に沿わせる", "水平（地図の表示に対して）"])]

    def _geom(self, ctx, a, b):
        lines = [[a, b]]
        lines += arrow_lines(ctx, b, a, ctx.param("arrow"))
        if ctx.param("ends") == "両端":
            lines += arrow_lines(ctx, a, b, ctx.param("arrow"))
        ltxt = (ctx.param("prefix") or "") + ctx.fmt_dist(a, b)
        atxt = ctx.fmt_dir(a, b)
        show = ctx.param("show")
        txt = ltxt if show == "距離" else (atxt if show == "角度" else ltxt + "  " + atxt)
        ta = _readable(G.angle_deg(a, b))
        tp = G.polar(G.midpoint(a, b), ctx.mm(0.8), ta + 90)
        if horizontal_text(ctx):
            return lines, (tp, txt, ctx.screen_angle(), outward_anchor(ctx, ta + 90))
        return lines, (tp, txt, ta, 2)

    def preview(self, ctx, pts, picks, cur):
        return self._geom(ctx, pts[0], cur)[0] if pts else []

    def finish(self, ctx, pts, picks):
        lines, (tp, txt, ang, anc) = self._geom(ctx, *pts)
        for l in lines:
            ctx.add_line(l, kind="note")
        ctx.add_text(tp, txt, angle=ang, anchor=anc)
        return txt


class AngleDimCmd(Command):
    key, label, group = "dim_angle", "角度寸法", "注記"
    tip = "頂点、1本目の方向、2本目の方向、寸法弧の位置の順にクリック（既存線の端点・交点にスナップ可）"
    steps = [(PT, "頂点"), (PT, "1本目の方向"), (PT, "2本目の方向"), (PT, "寸法弧の位置")]
    params = [("arrow", "矢印", "開き矢印", "choice", ARROW_STYLES), ("ext", "補助線を描く", True, "bool", None),
              ("text_dir", "文字の向き", "線・円弧に沿わせる", "choice", ["線・円弧に沿わせる", "水平（地図の表示に対して）"])]

    def _geom(self, ctx, v, p1, p2, q):
        a1, a2 = G.norm_deg(G.angle_deg(v, p1)), G.norm_deg(G.angle_deg(v, p2))
        aq = G.norm_deg(G.angle_deg(v, q))
        r = max(G.dist(v, q), 1e-9)
        # q を含む側の弧を選ぶ
        if G.norm_deg(aq - a1) <= G.norm_deg(a2 - a1):
            s, e = a1, a2
        else:
            s, e = a2, a1
        sweep = G.norm_deg(e - s)
        if G.norm_deg(aq - s) > sweep:
            s, e = e, s
            sweep = G.norm_deg(e - s)
        arc = G.arc_points(v, r, s, e, True, seg_deg=max(0.5, sweep / 48))
        lines = [arc]
        ps, pe = arc[0], arc[-1]
        lines += arrow_lines(ctx, ps, G.polar(ps, 1.0, s + 90), ctx.param("arrow"))
        lines += arrow_lines(ctx, pe, G.polar(pe, 1.0, e - 90), ctx.param("arrow"))
        if ctx.param("ext"):
            for a_, p_ in ((s, ps), (e, pe)):
                far = G.polar(v, r + ctx.mm(1.5), a_)
                lines.append([v, far])
        mid = s + sweep / 2
        tp = G.polar(v, r + ctx.mm(1.2), mid)
        if horizontal_text(ctx):
            return lines, (tp, ctx.fmt_ang(sweep), ctx.screen_angle(), outward_anchor(ctx, mid)), sweep
        ta = _readable(mid - 90)
        return lines, (tp, ctx.fmt_ang(sweep), ta, 2), sweep

    def preview(self, ctx, pts, picks, cur):
        if len(pts) == 3:
            return self._geom(ctx, pts[0], pts[1], pts[2], cur)[0]
        return [[pts[0], cur]] if pts else []

    def finish(self, ctx, pts, picks):
        lines, (tp, txt, ta, anc), sw = self._geom(ctx, *pts)
        for l in lines:
            ctx.add_line(l, kind="dim")
        ctx.add_text(tp, txt, angle=ta, anchor=anc)
        return "角度寸法 %s" % txt


class LeaderCmd(Command):
    key, label, group = "leader", "引出線（矢印＋文字）", "注記"
    tip = "矢印の先をクリック→折れ点（任意）→文字を置く位置で右クリック/Enter。文字の下に水平の棚線を引く"
    steps = [(PT, "矢印の先（指す位置）"), (PT, "折れ点・文字の位置（右クリックで確定）")]
    repeat = True
    params = [("text", "文字（改行は \\n）", "注記", "str", None), ("arrow", "矢印", "塗り矢印", "choice", ARROW_STYLES),
              ("shelf", "棚線を引く", True, "bool", None)]

    def _geom(self, ctx, pts):
        lines = [list(pts)]
        lines += arrow_lines(ctx, pts[0], pts[1], ctx.param("arrow"))
        txt = str(ctx.param("text") or "").replace("\\n", "\n")
        rows = txt.split("\n")
        h = ctx.mm(ctx.s.text_mm)
        from .core.sxf_io import _text_width
        w = max(_text_width(r, h) for r in rows) if rows else h
        end = pts[-1]
        right = end[0] >= pts[-2][0]
        texts = []
        if ctx.param("shelf"):
            shelf_end = (end[0] + (w + h * 0.6) * (1 if right else -1), end[1])
            lines.append([end, shelf_end])
        n = len(rows)
        for i, r in enumerate(rows):
            y = end[1] + h * 0.35 + (n - 1 - i) * h * 1.5
            x = end[0] + (h * 0.3 if right else -h * 0.3)
            texts.append(((x, y), r, 1 if right else 3))
        return lines, texts

    def preview(self, ctx, pts, picks, cur):
        p = list(pts) + [cur]
        if len(p) < 2:
            return []
        return self._geom(ctx, p)[0]

    def finish(self, ctx, pts, picks):
        lines, texts = self._geom(ctx, pts)
        for l in lines:
            ctx.add_line(l, kind="note")
        for tp, t, anc in texts:
            ctx.add_text(tp, t, angle=0.0, anchor=anc)
        return "引出線"


class BalloonCmd(Command):
    key, label, group = "balloon", "吹出し（バルーン）", "注記"
    tip = "指す位置→吹出しの中心の順にクリック。番号や短い文字を円・四角で囲み、引出線でつなぐ"
    steps = [(PT, "指す位置"), (PT, "吹出しの中心")]
    params = [("text", "文字", "1", "str", None), ("shape", "形", "円", "choice", ["円", "四角", "角丸四角"]),
              ("size", "大きさ（用紙mm, 0=自動）", 0.0, "float", None), ("arrow", "矢印", "黒丸", "choice", ARROW_STYLES)]

    def _geom(self, ctx, tip, c):
        txt = str(ctx.param("text") or "")
        h = ctx.mm(ctx.s.text_mm)
        from .core.sxf_io import _text_width
        w = _text_width(txt, h)
        shape = ctx.param("shape")
        sz = ctx.mm(ctx.param("size")) if ctx.param("size") else 0.0
        lines = []
        if shape == "円":
            r = sz / 2 if sz else max(h * 1.1, w / 2 + h * 0.5)
            ring = G.circle_points(c, r, 6)
            edge = G.polar(c, r, G.angle_deg(c, tip))
            lines.append(ring)
        else:
            hw = (sz / 2) if sz else (w / 2 + h * 0.6)
            hh = (sz / 2) if sz else h * 1.0
            if shape == "角丸四角":
                rr = min(hw, hh) * 0.45
                ring = []
                for (cx, cy, a0) in ((c[0] + hw - rr, c[1] + hh - rr, 0), (c[0] - hw + rr, c[1] + hh - rr, 90),
                                     (c[0] - hw + rr, c[1] - hh + rr, 180), (c[0] + hw - rr, c[1] - hh + rr, 270)):
                    ring += G.arc_points((cx, cy), rr, a0, a0 + 90, True, 15)
                ring.append(ring[0])
            else:
                ring = [(c[0] - hw, c[1] - hh), (c[0] + hw, c[1] - hh), (c[0] + hw, c[1] + hh), (c[0] - hw, c[1] + hh),
                        (c[0] - hw, c[1] - hh)]
            lines.append(ring)
            hits = G.poly_intersections([c, tip], ring)
            edge = hits[0][1] if hits else c
        if G.dist(tip, c) > G.dist(edge, c) + 1e-9:
            lines.append([edge, tip])
            lines += arrow_lines(ctx, tip, edge, ctx.param("arrow"))
        return lines, (c, txt)

    def preview(self, ctx, pts, picks, cur):
        return self._geom(ctx, pts[0], cur)[0] if pts else []

    def finish(self, ctx, pts, picks):
        lines, (c, txt) = self._geom(ctx, *pts)
        for l in lines:
            ctx.add_line(l, kind="note")
        if txt:
            ctx.add_text(c, txt, angle=0.0, anchor=5)
        return "吹出し「%s」" % txt


class ArrowCmd(Command):
    key, label, group = "arrow", "矢印線", "注記"
    tip = "クリックで頂点、右クリック/Enterで確定。終点（または両端）に矢じりを付ける"
    steps = [(PT, "始点"), (PT, "次の点（右クリックで確定）")]
    repeat = True
    params = [("arrow", "矢印", "塗り矢印", "choice", ARROW_STYLES), ("ends", "矢印の位置", "終点", "choice", ["終点", "両端", "始点"]),
              ("size", "矢じりの大きさ（用紙mm）", 3.0, "float", None)]

    def _geom(self, ctx, pts):
        lines = [list(pts)]
        e = ctx.param("ends")
        if e in ("終点", "両端"):
            lines += arrow_lines(ctx, pts[-1], pts[-2], ctx.param("arrow"), ctx.param("size"))
        if e in ("始点", "両端"):
            lines += arrow_lines(ctx, pts[0], pts[1], ctx.param("arrow"), ctx.param("size"))
        return lines

    def preview(self, ctx, pts, picks, cur):
        p = list(pts) + [cur]
        return self._geom(ctx, p) if len(p) >= 2 else []

    def finish(self, ctx, pts, picks):
        for l in self._geom(ctx, pts):
            ctx.add_line(l, kind="note")
        return "矢印線"


# ================================================================ 模様
RANGE_OPTS = ["範囲を指定して着色する（クリック、右クリックで確定）", "クリックした周辺の線で囲まれた範囲を着色する",
              "選んだ線で囲んだ範囲を着色する"]
RANGE_PARAM = ("range", "着色範囲の決め方", RANGE_OPTS[0], "choice", RANGE_OPTS)


def range_mode(v):
    v = str(v or "")
    if v.startswith("選んだ"):
        return "selected"
    if v.startswith("線で囲") or v.startswith("クリックした周辺"):     # 旧名「線で囲まれた範囲の内側をクリック」も
        return "click"
    return "draw"


class RangeCmd(Command):
    """範囲を決めて作る（模様・塗りつぶし・ハッチ着色の共通）。範囲は、
    ・描く：クリックで頂点（吸着・座標入力も使える）、右クリック/Enter で確定
    ・線で囲まれた範囲：内側を1回クリック（近くの線から囲む範囲を自動で探す）
    ・選んだ線で囲まれた範囲：先に「選択」で線を選び、内側を1回クリック"""
    steps = [(PT, "範囲の頂点（線で囲まれた範囲なら内側を1回クリック）"), (PT, "次の頂点（右クリックで確定）")]
    repeat = True
    min_points = 3

    def ready(self, ctx, pts, picks):
        return range_mode(ctx.param("range")) != "draw" and len(pts) >= 1

    def preview(self, ctx, pts, picks, cur):
        if range_mode(ctx.param("range")) != "draw" or not pts:
            return []
        p = list(pts) + [cur]
        return [p + [p[0]]] if len(p) >= 3 else [p]

    def rings(self, ctx, pts):
        return ctx.range_rings(range_mode(ctx.param("range")), pts)


# 模様・塗りつぶし・ハッチ着色を記録する CAD レイヤは、作図の確認画面（クリックしたとき）で決める。
# ツールの設定には出さず、決めた名前は params[ツール]["layer"] に覚える（今の CAD レイヤは変えない）


def own_layer(ctx, default):
    """塗りつぶし・ハッチ着色を記録する CAD レイヤ（確認画面で決めたもの。無ければ default）"""
    vals = ctx.s.params.get(ctx.cmd.key, {}) if ctx.cmd is not None else {}
    return (vals.get("layer") or "").strip() or default


def pattern_layer(ctx, name):
    """模様を記録する CAD レイヤ。未設定、または初期値（模様_模様名）のまま選んだときは、今の模様の名前に合わせる"""
    vals = ctx.s.params.get(ctx.cmd.key, {}) if ctx.cmd is not None else {}
    lay = (vals.get("layer") or "").strip()
    if not lay or vals.get("layer_auto"):
        return ("模様_" + name) if name else (lay or None)
    return lay


class HatchCmd(RangeCmd):
    key, label, group = "hatch", "地質模様", "模様"
    tip = ("範囲を決めて模様を入れる（範囲の決め方を選べます。描くときは吸着・座標入力が使えます）。"
           "模様は線データとして作図（DXF/SFCで線として開ける）。"
           "土・岩の模様と文字記号は全地連『ボーリング柱状図作成及びボーリングコア取扱い・保管要領（案）・同解説』(2017)、"
           "（オリジナル）は要領に無い、このプラグイン独自の模様")
    params = [RANGE_PARAM, ("pattern", "模様", H.label("sandy_gravel"), "choice", H.LABELS),
              ("size", "大きさ倍率", 1.0, "float", None), ("angle", "角度", 0.0, "float", None)]

    def pattern_name(self, vals):
        k = H.resolve(vals.get("pattern", self.params[1][2]))
        return H.PATTERN_NAMES.get(k, "") if k else ""

    def finish(self, ctx, pts, picks):
        rings = self.rings(ctx, pts)
        key = H.resolve(ctx.param("pattern")) or "sandy_gravel"
        name = H.PATTERN_NAMES[key]
        lines = H.generate(key, rings, ctx.mm(1.0), ctx.param("size"), ctx.param("angle"),
                           seed=int(abs(pts[0][0] * 7 + pts[0][1] * 13)) % 100000)
        layer = pattern_layer(ctx, name)
        ctx.add_lines_bulk(lines, kind="hatch", layer=layer, params={"type": "hatch", "pattern": key},
                           style=ctx.layer_style(layer))
        return "模様「%s」: %d 本の線" % (name, len(lines))


def _user_pattern_names():
    from .userpat import names
    return names() or ["（まだありません。下の「模様を取り込む…」から）"]


class HatchUserCmd(RangeCmd):
    key, label, group = "hatch_user", "ユーザシンボル", "模様"
    tip = ("CADで描いた模様を取り込んで、決めた範囲に繰り返し並べる。模様は用紙上の mm（図面の1単位＝1mm）で、"
           "作図縮尺に合わせて実寸にします。模様の大きさは「大きさ倍率」で変えます"
           "（例：幅 10mm の模様を幅 100mm の範囲に入れると 10 個。倍率 0.1 なら 100 個）。"
           "取り込んだ模様は、ほかのプロジェクトでも使えます")
    params = [RANGE_PARAM, ("upat", "模様", "", "choice", _user_pattern_names),
              ("import", "模様を取り込む…", None, "action", "import_pattern"),
              ("remove", "選んでいる模様を一覧から消す", None, "action", "remove_pattern"),
              ("size", "大きさ倍率", 1.0, "float", None), ("angle", "角度", 0.0, "float", None)]

    def pattern_name(self, vals):
        return vals.get("upat", "") or ""

    def import_pattern(self, panel):
        """CAD ファイルを選ぶだけで取り込む（設定の画面は出さない。大きさ倍率・角度はツールの設定で）"""
        from .userpat import import_dialog
        pat = import_dialog(panel)
        if pat:
            panel.s.params.setdefault(self.key, {})["upat"] = pat["name"]
            msg = "模様「%s」を取り込みました（1つの大きさ %.3g × %.3g mm、線 %d 本%s）" % (
                pat["name"], pat["w"], pat["h"], len(pat["lines"]),
                "。外側の四角形は区切りとして使い、描きません" if pat.get("frame") else "")
            if pat.get("skipped"):
                msg += "。文字・点 %d 個は使いません" % pat["skipped"]
            panel.status(msg)
            panel.rebind() if hasattr(panel, "rebind") else None

    def remove_pattern(self, panel):
        from .userpat import remove
        name = panel.s.params.get(self.key, {}).get("upat")
        if name and QMessageBox.question(panel, "模様", "模様「%s」を一覧から消しますか？（作図した線は消えません）" % name) \
                == QMessageBox.Yes:
            remove(name)
            panel.s.params.setdefault(self.key, {})["upat"] = ""

    def finish(self, ctx, pts, picks):
        from .userpat import load
        from .core.fillgeom import tile_lines
        name = ctx.param("upat")
        pat = load(name) if name else None
        if pat is None:
            raise ValueError("模様を選んでください（無ければ「模様を取り込む…」で取り込みます）")
        rings = self.rings(ctx, pts)
        lines = tile_lines(pat, rings, ctx.mm(1.0) * float(ctx.param("size") or 1.0), float(ctx.param("angle") or 0.0))
        layer = pattern_layer(ctx, name)
        ctx.add_lines_bulk(lines, kind="hatch", layer=layer, params={"type": "hatch_user", "pattern": name},
                           style=ctx.layer_style(layer))
        return "模様「%s」: %d 本の線" % (name, len(lines))


class FillSolidCmd(RangeCmd):
    key, label, group = "fill_solid", "塗りつぶし", "塗りつぶし・ハッチ着色"
    tip = ("範囲を色で塗る（面として作る。選択・移動・削除・スタイル変更ができます）。"
           "範囲は「描く」か、線で囲まれた範囲の内側をクリック。重なった線は「選択」で同じ所をもう一度クリックすると次の線を選べます")
    params = [RANGE_PARAM, ("color", "塗る色", "#f4d03f", "color", None),
              ("opacity", "不透明度（%）", 55, "int", None)]
    layer_default = "塗りつぶし"          # 記録する CAD レイヤの初期値（確認画面で変えられる）

    def finish(self, ctx, pts, picks):
        rings = self.rings(ctx, pts)
        op = max(0, min(100, int(ctx.param("opacity") or 0)))
        ctx.add_fill(rings, "solid", ctx.param("color"), {"alpha": int(round(op * 2.55))},
                     layer=own_layer(ctx, self.layer_default))
        return "塗りつぶし（不透明度 %d%%）" % op


class FillHatchCmd(RangeCmd):
    key, label, group = "fill_hatch", "ハッチ着色", "塗りつぶし・ハッチ着色"
    tip = ("範囲を色付きの平行線（ハッチ）で塗る（面として作る。CADへは線として書き出します）。"
           "間隔は用紙上の mm（作図縮尺で実寸にします）")
    params = [RANGE_PARAM, ("color", "線の色", "#c0392b", "color", None),
              ("angle", "角度", 45.0, "float", None), ("spacing", "間隔（用紙上 mm）", 2.0, "float", None),
              ("lw", "線幅（mm）", 0.18, "float", None)]
    layer_default = "ハッチ着色"

    def finish(self, ctx, pts, picks):
        rings = self.rings(ctx, pts)
        sp = float(ctx.param("spacing") or 2.0)
        if sp <= 0:
            raise ValueError("間隔は 0 より大きくしてください")
        ang = float(ctx.param("angle") or 0.0)      # 地図（断面）の X 軸から反時計回り
        ctx.add_fill(rings, "hatch", ctx.param("color"),
                     {"angle": ang, "dist": ctx.mm(sp), "spacing_mm": sp}, width=float(ctx.param("lw") or 0.18),
                     layer=own_layer(ctx, self.layer_default))
        return "ハッチ着色（%g° 間隔 %g mm）" % (float(ctx.param("angle") or 0.0), sp)


# ================================================================ 3D・勾配
class SlopeLineCmd(Command):
    key, label, group = "slope_line", "勾配線（3D）", "3D・勾配"
    tip = "始点の標高（DEM or 入力）から指定勾配で3D線を作る。3D線レイヤに出力"
    steps = [(PT, "始点"), (PT, "終点（方向・長さ）")]
    params = [("grade", "勾配（%）", 8.0, "float", None), ("z0", "始点標高（空欄=DEM）", "", "str", None)]

    def finish(self, ctx, pts, picks):
        z0 = ctx.param("z0")
        z0 = float(z0) if str(z0).strip() else ctx.sample_z(pts[0])
        if z0 is None:
            raise ValueError("始点の標高を取得できません（DEMを設定するか標高を入力）")
        L = G.dist(*pts)
        z1 = z0 + L * ctx.param("grade") / 100.0
        ctx.add_line([pts[0] + (z0,), pts[1] + (z1,)], z=True, kind="slope",
                     params={"type": "slope", "grade": ctx.param("grade")})
        return "勾配線 L=%.2f  Z: %.2f → %.2f" % (L, z0, z1)


class GradeLineCmd(Command):
    key, label, group = "grade_line", "等勾配線（コンパス法・DEM）", "3D・勾配"
    tip = ("始点と進む方向をクリック。DEM上で一定勾配となる経路をコンパス法で自動追跡（林道・作業道の予備踏査線）。"
           "3D線レイヤに出力")
    steps = [(PT, "始点"), (PT, "進む方向")]
    params = [("grade", "勾配（%、下りは負）", 8.0, "float", None), ("step", "コンパス半径（m）", 10.0, "float", None),
              ("nmax", "最大ステップ数", 200, "int", None)]

    def finish(self, ctx, pts, picks):
        p = pts[0]
        z = ctx.sample_z(p)
        if z is None:
            raise ValueError("始点の標高を取得できません（DEMを設定してください）")
        heading = G.angle_deg(pts[0], pts[1])
        r = ctx.param("step")
        g = ctx.param("grade") / 100.0
        out = [p + (z,)]
        for _ in range(max(1, int(ctx.param("nmax")))):
            zt = z + g * r
            angs = [heading + d for d in range(-150, 151, 2)]
            vals = []
            for a in angs:
                q = G.polar(p, r, a)
                zz = ctx.sample_z(q)
                vals.append(None if zz is None else zz - zt)
            sols = []
            for i in range(len(angs) - 1):
                v0, v1 = vals[i], vals[i + 1]
                if v0 is None or v1 is None:
                    continue
                if v0 == 0 or (v0 < 0) != (v1 < 0):
                    t = 0.0 if v0 == v1 else v0 / (v0 - v1)
                    sols.append(angs[i] + (angs[i + 1] - angs[i]) * t)
            if not sols:
                break
            a = min(sols, key=lambda s: abs(s - heading))
            p = G.polar(p, r, a)
            z = zt
            heading = a
            out.append(p + (z,))
        if len(out) < 2:
            raise ValueError("指定勾配の経路が見つかりません（勾配・半径を調整）")
        ctx.add_line(out, z=True, kind="grade", params={"type": "grade", "grade": ctx.param("grade"), "step": r})
        return "等勾配線 %d 区間 延長 %.1f m  Z %.2f→%.2f" % (len(out) - 1, G.poly_length(out), out[0][2], out[-1][2])


# ================================================================ 図面の座標系（図面X軸の向き・原点）
class UcsLineCmd(Command):
    key, label, group = "ucs_line", "図面X軸を線に合わせる", "座標系"
    tip = "選んだ線の向きを図面X軸（縦軸）にする（クリックした側が正の向き）。「原点も設定」で線の端点を原点に"
    steps = [(PK, "基準にする線（正の向きの端の近く）を選択")]
    params = [("origin", "原点も設定（線の始点）", False, "bool", None)]

    def __init__(self, cb=None):
        self.cb = cb

    def finish(self, ctx, pts, picks):
        a, b = picks[0].segment()
        if G.dist(picks[0].click, a) < G.dist(picks[0].click, b):
            a, b = b, a
        ctx.s.ucs_angle = G.norm_deg(G.angle_deg(a, b))
        if ctx.param("origin"):
            ctx.s.ucs_origin = [a[0], a[1]]
        if self.cb:
            self.cb()
        return "図面X軸 = 北から " + ctx.fmt_ang(G.norm_deg(90.0 - ctx.s.ucs_angle)) + "（時計回り）"


class Ucs2PCmd(Command):
    key, label, group = "ucs_2p", "図面X軸を2点で指定", "座標系"
    tip = "1点目＝原点、2点目＝X軸の正の向き"
    steps = [(PT, "原点"), (PT, "X軸の正の向き")]

    def __init__(self, cb=None):
        self.cb = cb

    def preview(self, ctx, pts, picks, cur):
        return [[pts[0], cur]] if pts else []

    def finish(self, ctx, pts, picks):
        ctx.s.ucs_angle = G.norm_deg(G.angle_deg(pts[0], pts[1]))
        ctx.s.ucs_origin = [pts[0][0], pts[0][1]]
        if self.cb:
            self.cb()
        return "図面X軸 = 北から " + ctx.fmt_ang(G.norm_deg(90.0 - ctx.s.ucs_angle)) + "（時計回り）、原点 (%.3f, %.3f)" % pts[0]


# ================================================================ 一覧
COMMANDS = [PolylineCmd, LineCmd, FreehandCmd, AngleLineCmd, PerpCmd, ParallelCmd, BisectorCmd, CenterLineCmd, RectCmd, PolygonCmd,
            CircleCRCmd, Circle2PCmd, Circle3PCmd, Arc3PCmd, ArcCSECmd, SemiCircleCmd, EllipseCmd, TangentCmd,
            BendCmd, SplineCmd, ClothoidCmd,
            SelectCmd, EraseCmd, VertexCmd, VertexDelCmd, VertexAddCmd, TextEditCmd, RestyleCmd,
            FilletCmd, ChamferCmd, TrimCmd, ExtendCmd, BreakCmd,
            DividePtsCmd, MeasurePtsCmd, MeasureLinesCmd, ParallelArrayCmd,
            MoveCmd, CopyCmd, RotateCmd, MirrorCmd, ScaleCmd, ArrayRectCmd, ArrayPolarCmd,
            DimCmd, AngleDimCmd, MeasureNoteCmd, LeaderCmd, BalloonCmd, ArrowCmd, TextCmd, PointCmd, MeasureCmd,
            HatchCmd, HatchUserCmd, FillSolidCmd, FillHatchCmd, SlopeLineCmd, GradeLineCmd]
GROUPS = ["線", "円・円弧", "曲線", "編集", "等分・等間隔", "移動・複写", "注記", "模様", "3D・勾配"]


# 作図タブ上部のモード（何をするか）: (表示名, アイコン, [(小見出し, [コマンドkey…]), …])
MODES = [
    ("線", "line", [("直線", ["polyline", "line", "freehand", "angle_line", "perp", "parallel",
                            "bisector", "centerline", "rect", "polygon"]),
                   ("曲線", ["bend", "spline", "clothoid"])]),
    ("円", "circle_cr", [("円・円弧の種類", ["circle_cr", "circle_2p", "circle_3p", "arc_3p", "arc_cse",
                                    "semicircle", "ellipse", "tangent"])]),
    ("測定", "measure_note", [("距離・角度の測定と記入", ["measure", "measure_note", "dim", "dim_angle"]),
                              ("等分・等間隔", ["divide", "measure_pts", "measure_lines", "par_array"])]),
    ("文字", "leader", [("文字・引出線の種類", ["leader", "balloon", "arrow", "text", "point"])]),
    ("編集", "trim", [("選択・削除・書き換え（レイヤを問わない）", ["sel_pick", "sel_erase", "sel_vertex", "sel_vdel", "sel_vadd",
                                                            "sel_text", "sel_style"]),
                      ("線の加工", ["fillet", "chamfer", "trim", "extend", "break"]),
                      ("移動・複写", ["move", "copy", "rotate", "mirror", "scale", "array_rect", "array_polar"])]),
    ("着色", "hatch", [("模様（範囲を決めて入れる）", ["hatch", "hatch_user"]),
                      ("塗りつぶし・ハッチ着色（面）", ["fill_solid", "fill_hatch"])]),
]
