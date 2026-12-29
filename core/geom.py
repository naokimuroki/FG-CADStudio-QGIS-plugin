# -*- coding: utf-8 -*-
"""
FG CAD Studio - 幾何計算コア（QGIS非依存・純Python）

座標は (x, y) または (x, y, z) のタプル。角度は度（反時計回り正、+X軸=0°）。
"""
import math

EPS = 1e-9


# ---------------------------------------------------------------- 基本
def P(x, y, z=None):
    return (float(x), float(y)) if z is None else (float(x), float(y), float(z))


def xy(p):
    return (p[0], p[1])


def add(a, b):
    return (a[0] + b[0], a[1] + b[1])


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def mul(a, k):
    return (a[0] * k, a[1] * k)


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def norm(a):
    return math.hypot(a[0], a[1])


def unit(a):
    n = norm(a)
    return (a[0] / n, a[1] / n) if n > EPS else (1.0, 0.0)


def perp(a):
    """左90°回転"""
    return (-a[1], a[0])


def dist(a, b):
    return math.hypot(b[0] - a[0], b[1] - a[1])


def angle_deg(a, b):
    """a→b の方向角（度, 反時計回り, +X=0）"""
    return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))


def norm_deg(a):
    a = math.fmod(a, 360.0)
    return a + 360.0 if a < 0 else a


def polar(p, d, ang_deg):
    r = math.radians(ang_deg)
    return (p[0] + d * math.cos(r), p[1] + d * math.sin(r))


def lerp(a, b, t):
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def midpoint(a, b):
    return lerp(a, b, 0.5)


def snap_angle(base, p, step_deg):
    """base→p の角度を step_deg 刻みに丸めた点（距離は維持）"""
    d = dist(base, p)
    a = angle_deg(base, p)
    a = round(a / step_deg) * step_deg
    return polar(base, d, a)


# ---------------------------------------------------------------- 直線
def line_intersect(p1, p2, p3, p4, seg1=False, seg2=False):
    """2直線 p1p2, p3p4 の交点。seg1/seg2=True でその線分範囲に限定。平行なら None"""
    d1 = sub(p2, p1)
    d2 = sub(p4, p3)
    den = cross(d1, d2)
    if abs(den) < EPS:
        return None
    w = sub(p3, p1)
    t = cross(w, d2) / den
    u = cross(w, d1) / den
    if seg1 and (t < -1e-9 or t > 1 + 1e-9):
        return None
    if seg2 and (u < -1e-9 or u > 1 + 1e-9):
        return None
    return add(p1, mul(d1, t))


def line_intersect_t(p1, p2, p3, p4):
    d1 = sub(p2, p1)
    d2 = sub(p4, p3)
    den = cross(d1, d2)
    if abs(den) < EPS:
        return None
    w = sub(p3, p1)
    return cross(w, d2) / den, cross(w, d1) / den


def perp_foot(p, a, b):
    """点 p から直線 ab への垂線の足"""
    d = sub(b, a)
    L2 = dot(d, d)
    if L2 < EPS:
        return xy(a)
    t = dot(sub(p, a), d) / L2
    return add(a, mul(d, t))


def perp_foot_t(p, a, b):
    d = sub(b, a)
    L2 = dot(d, d)
    if L2 < EPS:
        return 0.0
    return dot(sub(p, a), d) / L2


def side_of(p, a, b):
    """直線 ab に対し p が左なら +1, 右なら -1"""
    c = cross(sub(b, a), sub(p, a))
    return 1 if c >= 0 else -1


def nearest_segment(pts, p):
    """折線 pts 上で p に最も近い線分 index, 足, 距離"""
    best = (None, None, 1e300)
    for i in range(len(pts) - 1):
        a, b = pts[i], pts[i + 1]
        t = max(0.0, min(1.0, perp_foot_t(p, a, b)))
        f = lerp(a, b, t)
        d = dist(f, p)
        if d < best[2]:
            best = (i, f, d)
    return best


def line_at_angle(base_a, base_b, through, ang_deg, length):
    """基準線 ab に対して ang_deg（反時計回り）傾けた線を through から length 引く"""
    a0 = angle_deg(base_a, base_b)
    return [xy(through), polar(through, length, a0 + ang_deg)]


def bisector(p_vertex, p_a, p_b, length):
    """角 a-v-b の二等分線"""
    ua = unit(sub(p_a, p_vertex))
    ub = unit(sub(p_b, p_vertex))
    s = add(ua, ub)
    if norm(s) < EPS:
        s = perp(ua)
    return [xy(p_vertex), add(p_vertex, mul(unit(s), length))]


def center_line(a1, a2, b1, b2):
    """2線分の中心線（端点を対応させて中点を結ぶ。向きは自動で揃える）"""
    if dot(sub(a2, a1), sub(b2, b1)) < 0:
        b1, b2 = b2, b1
    return [midpoint(a1, b1), midpoint(a2, b2)]


# ---------------------------------------------------------------- 折線
def poly_length(pts):
    return sum(dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def cumulative(pts):
    c = [0.0]
    for i in range(len(pts) - 1):
        c.append(c[-1] + dist(pts[i], pts[i + 1]))
    return c


def point_at(pts, s):
    """折線上の距離 s の点と接線方向角(度)"""
    if len(pts) < 2:
        return xy(pts[0]), 0.0
    acc = 0.0
    for i in range(len(pts) - 1):
        L = dist(pts[i], pts[i + 1])
        if acc + L >= s - 1e-12 or i == len(pts) - 2:
            t = 0.0 if L < EPS else (s - acc) / L
            t = max(0.0, min(1.0, t)) if i < len(pts) - 2 else max(0.0, t)
            return lerp(pts[i], pts[i + 1], t), angle_deg(pts[i], pts[i + 1])
        acc += L
    return xy(pts[-1]), angle_deg(pts[-2], pts[-1])


def chainage_of(pts, p):
    """点 p を折線に投影したときの追加距離と、折線からの符号付きオフセット（左+）"""
    cum = cumulative(pts)
    best = (0.0, 0.0, 1e300)
    for i in range(len(pts) - 1):
        a, b = pts[i], pts[i + 1]
        t = max(0.0, min(1.0, perp_foot_t(p, a, b)))
        f = lerp(a, b, t)
        d = dist(f, p)
        if d < best[2]:
            off = d * side_of(p, a, b)
            best = (cum[i] + t * dist(a, b), off, d)
    return best[0], best[1]


def divide_points(pts, n):
    """折線を n 等分する点（端点を含む n+1 点）"""
    L = poly_length(pts)
    return [point_at(pts, L * i / n)[0] for i in range(n + 1)]


def measure_points(pts, step, start=0.0, include_end=False):
    """折線上に step 間隔の点（追加距離, 点, 方向角）"""
    L = poly_length(pts)
    out = []
    s = start
    while s <= L + 1e-9:
        p, a = point_at(pts, s)
        out.append((s, p, a))
        s += step
    if include_end and (not out or abs(out[-1][0] - L) > 1e-6):
        p, a = point_at(pts, L)
        out.append((L, p, a))
    return out


def offset_polyline(pts, d):
    """折線のオフセット（左が正）。角はマイター接続"""
    pts = [xy(p) for p in pts]
    n = len(pts)
    if n < 2:
        return pts
    segs = []
    for i in range(n - 1):
        nv = perp(unit(sub(pts[i + 1], pts[i])))
        segs.append((add(pts[i], mul(nv, d)), add(pts[i + 1], mul(nv, d))))
    out = [segs[0][0]]
    for i in range(len(segs) - 1):
        q = line_intersect(segs[i][0], segs[i][1], segs[i + 1][0], segs[i + 1][1])
        out.append(q if q is not None else segs[i][1])
    out.append(segs[-1][1])
    return out


def reverse(pts):
    return list(reversed(pts))


# ---------------------------------------------------------------- 円・円弧
def circle_3pts(a, b, c):
    ax, ay = a[0], a[1]
    bx, by = b[0], b[1]
    cx, cy = c[0], c[1]
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < EPS:
        return None
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay) + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx) + (cx * cx + cy * cy) * (bx - ax)) / d
    return (ux, uy), dist((ux, uy), a)


def arc_3pts(a, b, c):
    """始点a・通過点b・終点c の円弧 → (中心, 半径, 始角, 終角, ccw)"""
    r = circle_3pts(a, b, c)
    if r is None:
        return None
    cen, rad = r
    a0 = norm_deg(angle_deg(cen, a))
    a1 = norm_deg(angle_deg(cen, c))
    ccw = cross(sub(b, a), sub(c, b)) > 0
    # 3点の回り方向で判定: a→b→c が左回りなら ccw
    ccw = cross(sub(b, a), sub(c, a)) > 0
    return cen, rad, a0, a1, ccw


def arc_sweep(a0, a1, ccw):
    """始角→終角の掃引角（正値, 度）"""
    if ccw:
        s = norm_deg(a1 - a0)
    else:
        s = norm_deg(a0 - a1)
    return 360.0 if s < 1e-12 else s


def arc_points(c, r, a0, a1, ccw=True, seg_deg=5.0, full=False):
    """円弧を折線化"""
    sweep = 360.0 if full else arc_sweep(a0, a1, ccw)
    n = max(2, int(math.ceil(sweep / seg_deg)))
    sgn = 1.0 if ccw else -1.0
    return [polar(c, r, a0 + sgn * sweep * i / n) for i in range(n + 1)]


def circle_points(c, r, seg_deg=5.0):
    n = max(8, int(math.ceil(360.0 / seg_deg)))
    return [polar(c, r, 360.0 * i / n) for i in range(n)] + [polar(c, r, 0.0)]


def semicircle(p1, p2, side_pt=None):
    """p1-p2 を直径とする半円。side_pt 側に膨らむ"""
    c = midpoint(p1, p2)
    r = dist(p1, p2) / 2
    a0 = angle_deg(c, p1)
    left = True if side_pt is None else side_of(side_pt, p1, p2) > 0
    # p1→p2 の左側に膨らむ = p1 から時計回り
    ccw = not left
    return c, r, norm_deg(a0), norm_deg(a0 + 180), ccw


def arc_center_start_end(c, ps, pe, ccw=True):
    r = dist(c, ps)
    return c, r, norm_deg(angle_deg(c, ps)), norm_deg(angle_deg(c, pe)), ccw


def arc_endpoints(c, r, a0, a1):
    return polar(c, r, a0), polar(c, r, a1)


def bulge_to_arc(p1, p2, bulge):
    """DXF bulge → (中心, 半径, 始角, 終角, ccw)"""
    ang = 4 * math.atan(abs(bulge))
    chord = dist(p1, p2)
    if chord < EPS or abs(bulge) < 1e-12:
        return None
    r = chord / (2 * math.sin(ang / 2))
    m = midpoint(p1, p2)
    h = r * math.cos(ang / 2)  # 中点→中心
    u = unit(sub(p2, p1))
    # bulge>0: p1→p2 が反時計回り → 中心は弦の左側
    if bulge > 0:
        cen = add(m, mul(perp(u), h if ang < math.pi else h))
    else:
        cen = add(m, mul(perp(u), -h))
    ccw = bulge > 0
    return cen, abs(r), norm_deg(angle_deg(cen, p1)), norm_deg(angle_deg(cen, p2)), ccw


def arc_to_bulge(a0, a1, ccw):
    sw = arc_sweep(a0, a1, ccw)
    b = math.tan(math.radians(sw) / 4)
    return b if ccw else -b


def bulge_points(p1, p2, bulge, seg_deg=5.0):
    r = bulge_to_arc(p1, p2, bulge)
    if r is None:
        return [xy(p1), xy(p2)]
    c, rad, a0, a1, ccw = r
    pts = arc_points(c, rad, a0, a1, ccw, seg_deg)
    pts[0] = xy(p1)
    pts[-1] = xy(p2)
    return pts


def tangent_points(p, c, r):
    """外部点 p から円(c,r)への接点2つ"""
    d = dist(p, c)
    if d <= r + EPS:
        return []
    a = math.degrees(math.acos(r / d))
    base = angle_deg(c, p)
    return [polar(c, r, base + a), polar(c, r, base - a)]


def ellipse_points(c, rx, ry, rot_deg=0.0, a0=0.0, a1=360.0, ccw=True, seg_deg=5.0):
    sweep = arc_sweep(a0, a1, ccw) if abs((a1 - a0) % 360.0) > 1e-9 else 360.0
    n = max(8, int(math.ceil(sweep / seg_deg)))
    sgn = 1.0 if ccw else -1.0
    cr, sr = math.cos(math.radians(rot_deg)), math.sin(math.radians(rot_deg))
    out = []
    for i in range(n + 1):
        t = math.radians(a0 + sgn * sweep * i / n)
        x, y = rx * math.cos(t), ry * math.sin(t)
        out.append((c[0] + x * cr - y * sr, c[1] + x * sr + y * cr))
    return out


# ---------------------------------------------------------------- 自由曲線
def quad_bezier(p0, p1, p2, n=32):
    out = []
    for i in range(n + 1):
        t = i / n
        a = (1 - t) ** 2
        b = 2 * (1 - t) * t
        c = t * t
        out.append((a * p0[0] + b * p1[0] + c * p2[0], a * p0[1] + b * p1[1] + c * p2[1]))
    return out


def cubic_bezier(p0, p1, p2, p3, n=32):
    out = []
    for i in range(n + 1):
        t = i / n
        mt = 1 - t
        a, b, c, d = mt ** 3, 3 * mt * mt * t, 3 * mt * t * t, t ** 3
        out.append((a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0],
                    a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1]))
    return out


def bend_curve(p0, p2, handle, mode="bezier", n=48):
    """2点間を曲げる曲線。handle は曲線が通過する（ベジェは頂点を通る）点"""
    if mode == "arc":
        r = arc_3pts(p0, handle, p2)
        if r is None:
            return [xy(p0), xy(p2)]
        c, rad, a0, a1, ccw = r
        pts = arc_points(c, rad, a0, a1, ccw, seg_deg=max(0.5, arc_sweep(a0, a1, ccw) / n))
        pts[0], pts[-1] = xy(p0), xy(p2)
        return pts
    # 2次ベジェ: t=0.5 で handle を通るよう制御点を決める
    cpt = (2 * handle[0] - 0.5 * (p0[0] + p2[0]), 2 * handle[1] - 0.5 * (p0[1] + p2[1]))
    return quad_bezier(p0, cpt, p2, n)


def catmull_rom(pts, n=16, closed=False, alpha=0.5):
    """通過点スプライン（centripetal Catmull-Rom）"""
    P_ = [xy(p) for p in pts]
    if len(P_) < 3:
        return P_
    if closed:
        P_ = [P_[-1]] + P_ + [P_[0], P_[1]]
    else:
        P_ = [add(P_[0], sub(P_[0], P_[1]))] + P_ + [add(P_[-1], sub(P_[-1], P_[-2]))]
    out = []

    def tj(ti, a, b):
        return ti + max(dist(a, b), 1e-9) ** alpha

    for i in range(len(P_) - 3):
        p0, p1, p2, p3 = P_[i], P_[i + 1], P_[i + 2], P_[i + 3]
        t0 = 0.0
        t1 = tj(t0, p0, p1)
        t2 = tj(t1, p1, p2)
        t3 = tj(t2, p2, p3)
        for k in range(n + (1 if i == len(P_) - 4 else 0)):
            t = t1 + (t2 - t1) * k / n

            def L(pa, pb, ta, tb):
                if abs(tb - ta) < 1e-12:
                    return pa
                return add(mul(pa, (tb - t) / (tb - ta)), mul(pb, (t - ta) / (tb - ta)))
            a1 = L(p0, p1, t0, t1)
            a2 = L(p1, p2, t1, t2)
            a3 = L(p2, p3, t2, t3)
            b1 = L(a1, a2, t0, t2)
            b2 = L(a2, a3, t1, t3)
            out.append(L(b1, b2, t1, t2))
    return out


def catmull_to_beziers(pts):
    """通過点 → 3次ベジェ制御点列（SXF spline 用: 3n+1 点, uniform CR）"""
    P_ = [xy(p) for p in pts]
    if len(P_) < 2:
        return P_
    ext = [add(P_[0], sub(P_[0], P_[1]))] + P_ + [add(P_[-1], sub(P_[-1], P_[-2]))]
    out = [P_[0]]
    for i in range(1, len(ext) - 2):
        p0, p1, p2, p3 = ext[i - 1], ext[i], ext[i + 1], ext[i + 2]
        c1 = add(p1, mul(sub(p2, p0), 1 / 6))
        c2 = sub(p2, mul(sub(p3, p1), 1 / 6))
        out += [c1, c2, p2]
    return out


def bezier_chain_points(ctrl, n=16):
    """3n+1 制御点の連結3次ベジェを折線化"""
    out = []
    for i in range(0, len(ctrl) - 3, 3):
        seg = cubic_bezier(ctrl[i], ctrl[i + 1], ctrl[i + 2], ctrl[i + 3], n)
        out += seg if not out else seg[1:]
    return out or [xy(p) for p in ctrl]


def clothoid_local(A, s):
    """原点・+X方向から始まる単位クロソイド上の点（曲率 = s/A²）"""
    # 数値積分（Simpson）: x=∫cos(t²/2A²), y=∫sin(t²/2A²)
    if abs(s) < EPS:
        return 0.0, 0.0
    n = max(8, int(abs(s) / max(A, 1e-6) * 40) * 2)
    h = s / n
    sx = sy = 0.0
    for i in range(n + 1):
        t = i * h
        th = t * t / (2 * A * A)
        w = 1 if i in (0, n) else (4 if i % 2 else 2)
        sx += w * math.cos(th)
        sy += w * math.sin(th)
    return sx * h / 3, sy * h / 3


def clothoid_points(start, dir_deg, A, L0, L1, ccw=True, step=None):
    """クロソイド曲線: パラメータA, 曲線長 L0→L1（L0=0 で直線から接続）

    start は 曲線長 L0 地点の位置, dir_deg はそこでの接線方向角。
    """
    step = step or max((L1 - L0) / 64.0, 0.05)
    sg = 1.0 if ccw else -1.0
    # 局所での L0 点の位置・方向
    x0, y0 = clothoid_local(A, L0)
    th0 = L0 * L0 / (2 * A * A)
    rot = math.radians(dir_deg) - sg * th0
    cr, sr = math.cos(rot), math.sin(rot)
    out = []
    n = max(2, int(math.ceil(abs(L1 - L0) / step)))
    for i in range(n + 1):
        s = L0 + (L1 - L0) * i / n
        x, y = clothoid_local(A, s)
        dx, dy = x - x0, sg * (y - y0)
        out.append((start[0] + dx * cr - dy * sr, start[1] + dx * sr + dy * cr))
    return out


# ---------------------------------------------------------------- 角処理
def fillet(a1, a2, b1, b2, r):
    """2直線（a1a2, b1b2）の角を半径 r で丸める。
    a2・b1 側が角に近い端とみなし、(線Aの新終点, 線Bの新始点, 円弧(中心,r,a0,a1,ccw)) を返す"""
    v = line_intersect(a1, a2, b1, b2)
    if v is None:
        return None
    ua = unit(sub(a1, v))
    ub = unit(sub(b2, v))
    half = math.acos(max(-1.0, min(1.0, dot(ua, ub)))) / 2
    if half < 1e-6:
        return None
    t = r / math.tan(half)
    ta = add(v, mul(ua, t))
    tb = add(v, mul(ub, t))
    bis = unit(add(ua, ub))
    c = add(v, mul(bis, r / math.sin(half)))
    a0 = norm_deg(angle_deg(c, ta))
    a1_ = norm_deg(angle_deg(c, tb))
    ccw = cross(sub(ta, c), sub(tb, c)) > 0
    return ta, tb, (c, r, a0, a1_, ccw)


def chamfer(a1, a2, b1, b2, d1, d2=None):
    d2 = d1 if d2 is None else d2
    v = line_intersect(a1, a2, b1, b2)
    if v is None:
        return None
    ta = add(v, mul(unit(sub(a1, v)), d1))
    tb = add(v, mul(unit(sub(b2, v)), d2))
    return ta, tb


# ---------------------------------------------------------------- トリム・延長
def poly_intersections(pts, cutter):
    """折線 pts と折線 cutter の交点 [(pts上の追加距離, 点)]"""
    cum = cumulative(pts)
    out = []
    for i in range(len(pts) - 1):
        for j in range(len(cutter) - 1):
            r = line_intersect_t(pts[i], pts[i + 1], cutter[j], cutter[j + 1])
            if r is None:
                continue
            t, u = r
            if -1e-9 <= t <= 1 + 1e-9 and -1e-9 <= u <= 1 + 1e-9:
                out.append((cum[i] + t * dist(pts[i], pts[i + 1]), lerp(pts[i], pts[i + 1], t)))
    out.sort(key=lambda x: x[0])
    return out


def sub_polyline(pts, s0, s1):
    """折線の追加距離 s0〜s1 の部分"""
    if s1 < s0:
        s0, s1 = s1, s0
    cum = cumulative(pts)
    out = [point_at(pts, s0)[0]]
    for i in range(1, len(pts) - 1):
        if s0 < cum[i] < s1:
            out.append(xy(pts[i]))
    out.append(point_at(pts, s1)[0])
    return out


def trim_polyline(pts, cutters, pick):
    """cutters（折線のリスト）で切り、pick に近い区間を削除した残りの折線リスト"""
    xs = []
    for c in cutters:
        xs += [s for s, _ in poly_intersections(pts, c)]
    L = poly_length(pts)
    xs = sorted(set([0.0] + [s for s in xs if 1e-7 < s < L - 1e-7] + [L]))
    sp, _ = chainage_of(pts, pick)
    out = []
    for i in range(len(xs) - 1):
        if xs[i] <= sp <= xs[i + 1]:
            continue
        seg = sub_polyline(pts, xs[i], xs[i + 1])
        if poly_length(seg) > 1e-9:
            out.append(seg)
    return out


def extend_polyline(pts, boundary, pick, max_len=1e7):
    """pick に近い側の端を boundary（折線）まで延長"""
    pts = [xy(p) for p in pts]
    at_end = dist(pick, pts[-1]) < dist(pick, pts[0])
    if at_end:
        a, b = pts[-2], pts[-1]
    else:
        a, b = pts[1], pts[0]
    far = add(b, mul(unit(sub(b, a)), max_len))
    hits = poly_intersections([b, far], boundary)
    hits = [h for h in hits if h[0] > 1e-7]
    if not hits:
        return None
    q = hits[0][1]
    if at_end:
        return pts[:-1] + [q]
    return [q] + pts[1:]


# ---------------------------------------------------------------- 変換
def rotate_pts(pts, c, ang_deg):
    r = math.radians(ang_deg)
    cr, sr = math.cos(r), math.sin(r)
    out = []
    for p in pts:
        dx, dy = p[0] - c[0], p[1] - c[1]
        q = (c[0] + dx * cr - dy * sr, c[1] + dx * sr + dy * cr)
        out.append(q + tuple(p[2:]))
    return out


def scale_pts(pts, c, k):
    return [(c[0] + (p[0] - c[0]) * k, c[1] + (p[1] - c[1]) * k) + tuple(p[2:]) for p in pts]


def move_pts(pts, d):
    return [(p[0] + d[0], p[1] + d[1]) + tuple(p[2:]) for p in pts]


def mirror_pts(pts, a, b):
    out = []
    for p in pts:
        f = perp_foot(p, a, b)
        out.append((2 * f[0] - p[0], 2 * f[1] - p[1]) + tuple(p[2:]))
    return out


def rect_2pt(a, b):
    return [xy(a), (b[0], a[1]), xy(b), (a[0], b[1]), xy(a)]


def rect_3pt(a, b, c):
    """a-b を1辺、c 側に幅を取る長方形"""
    u = unit(sub(b, a))
    n = perp(u)
    w = dot(sub(c, a), n)
    return [xy(a), xy(b), add(b, mul(n, w)), add(a, mul(n, w)), xy(a)]


def regular_polygon(c, p, n):
    r = dist(c, p)
    a0 = angle_deg(c, p)
    return [polar(c, r, a0 + 360.0 * i / n) for i in range(n)] + [xy(p)]


# ---------------------------------------------------------------- 座標変換推定
def _solve(A, b):
    """最小二乗 (AᵀA)x = Aᵀb をガウス消去で解く"""
    n = len(A[0])
    M = [[sum(A[k][i] * A[k][j] for k in range(len(A))) for j in range(n)] +
         [sum(A[k][i] * b[k] for k in range(len(A)))] for i in range(n)]
    for i in range(n):
        piv = max(range(i, n), key=lambda r: abs(M[r][i]))
        if abs(M[piv][i]) < 1e-15:
            raise ValueError("連立方程式が解けません（点配置が一直線上など）")
        M[i], M[piv] = M[piv], M[i]
        for r in range(n):
            if r != i:
                f = M[r][i] / M[i][i]
                for c in range(i, n + 1):
                    M[r][c] -= f * M[i][c]
    return [M[i][n] / M[i][i] for i in range(n)]


class Transform2D(object):
    """X = a*x + b*y + c,  Y = d*x + e*y + f"""

    def __init__(self, a=1, b=0, c=0, d=0, e=1, f=0, kind="identity"):
        self.p = [a, b, c, d, e, f]
        self.kind = kind

    def apply(self, p):
        a, b, c, d, e, f = self.p
        q = (a * p[0] + b * p[1] + c, d * p[0] + e * p[1] + f)
        return q + tuple(p[2:])

    def apply_all(self, pts):
        return [self.apply(p) for p in pts]

    @property
    def scale(self):
        a, b, c, d, e, f = self.p
        return math.sqrt(abs(a * e - b * d))

    @property
    def rotation_deg(self):
        a, b, c, d, e, f = self.p
        return math.degrees(math.atan2(d, a))

    def describe(self):
        if self.kind == "rigid":
            return "剛体（図面を歪めない）: 縮尺 %.6f（固定） / 回転 %.4f° / 移動 (%.3f, %.3f)" % (
                self.scale, self.rotation_deg, self.p[2], self.p[5])
        if self.kind == "shift":
            return "平行移動: 縮尺 %.6f / 移動 (%.3f, %.3f)" % (self.scale, self.p[2], self.p[5])
        if self.kind == "helmert":
            return "相似（図面を歪めない）: 全体縮尺 %.6f / 回転 %.4f° / 移動 (%.3f, %.3f)" % (
                self.scale, self.rotation_deg, self.p[2], self.p[5])
        return "アフィン: a=%.6g b=%.6g c=%.3f d=%.6g e=%.6g f=%.3f" % tuple(self.p)


def fit_helmert(src, dst):
    """相似変換（2点以上）"""
    if len(src) < 2:
        raise ValueError("ヘルマート変換には2点以上必要です")
    A, b = [], []
    for (x, y), (X, Y) in zip([xy(s) for s in src], [xy(d) for d in dst]):
        A.append([x, -y, 1, 0]); b.append(X)
        A.append([y, x, 0, 1]); b.append(Y)
    a_, b_, tx, ty = _solve(A, b)
    return Transform2D(a_, -b_, tx, b_, a_, ty, kind="helmert")


def fit_affine(src, dst):
    if len(src) < 3:
        raise ValueError("アフィン変換には3点以上必要です")
    A, bx, by = [], [], []
    for (x, y), (X, Y) in zip([xy(s) for s in src], [xy(d) for d in dst]):
        A.append([x, y, 1]); bx.append(X); by.append(Y)
    a, b, c = _solve(A, bx)
    d, e, f = _solve(A, by)
    return Transform2D(a, b, c, d, e, f, kind="affine")


def residuals(tr, src, dst):
    out = []
    for s, d in zip(src, dst):
        q = tr.apply(s)
        out.append((q[0] - d[0], q[1] - d[1], dist(q, d)))
    rms = math.sqrt(sum(r[2] ** 2 for r in out) / max(1, len(out)))
    return out, rms


# ---------------------------------------------------------------- 3D
def interp_z(chain, zs, s):
    """追加距離配列 chain と標高 zs から s の標高を線形補間"""
    if not chain:
        return None
    if s <= chain[0]:
        return zs[0]
    for i in range(len(chain) - 1):
        if chain[i] <= s <= chain[i + 1]:
            a, b = zs[i], zs[i + 1]
            if a is None or b is None:
                return a if b is None else b
            t = 0 if chain[i + 1] == chain[i] else (s - chain[i]) / (chain[i + 1] - chain[i])
            return a + (b - a) * t
    return zs[-1]


def _centroids(src, dst):
    n = float(len(src))
    ax = sum(p[0] for p in src) / n
    ay = sum(p[1] for p in src) / n
    bx = sum(p[0] for p in dst) / n
    by = sum(p[1] for p in dst) / n
    return ax, ay, bx, by


def fit_rigid(src, dst, scale=None, rotate=True):
    """図面を歪めない当てはめ（最小二乗）。

    scale=None → 回転＋全体縮尺（相似）, scale=値 → その縮尺に固定（1.0 で剛体）
    rotate=False → 回転させない（平行移動＋縮尺のみ）
    """
    src = [xy(p) for p in src]
    dst = [xy(p) for p in dst]
    if len(src) < 1:
        raise ValueError("対応点が必要です")
    ax, ay, bx, by = _centroids(src, dst)
    A = [(p[0] - ax, p[1] - ay) for p in src]
    B = [(p[0] - bx, p[1] - by) for p in dst]
    if rotate and len(src) >= 2:
        sxy = sum(a[0] * b[1] - a[1] * b[0] for a, b in zip(A, B))
        sxx = sum(a[0] * b[0] + a[1] * b[1] for a, b in zip(A, B))
        th = math.atan2(sxy, sxx)
    else:
        th = 0.0
    c, s_ = math.cos(th), math.sin(th)
    if scale is None:
        if len(src) < 2:
            raise ValueError("縮尺を求めるには2点以上必要です")
        num = sum((c * a[0] - s_ * a[1]) * b[0] + (s_ * a[0] + c * a[1]) * b[1] for a, b in zip(A, B))
        den = sum(a[0] ** 2 + a[1] ** 2 for a in A)
        k = num / den if den > 0 else 1.0
    else:
        k = float(scale)
    a_, b_ = k * c, k * s_
    tx = bx - (a_ * ax - b_ * ay)
    ty = by - (b_ * ax + a_ * ay)
    kind = "helmert" if scale is None else ("rigid" if rotate else "shift")
    return Transform2D(a_, -b_, tx, b_, a_, ty, kind=kind)


def fit_anchored(src, dst, anchor, scale=False):
    """優先する地点（src[anchor] → dst[anchor]）をぴったり合わせ、残りの点で回転（と全体の縮尺）を決める。
    図面の形は変えない（scale=False なら縮尺 1）。点が1つだけなら平行移動のみ"""
    src = [xy(p) for p in src]
    dst = [xy(p) for p in dst]
    if not (0 <= anchor < len(src)):
        raise ValueError("優先する地点を選んでください")
    ax, ay = src[anchor]
    bx, by = dst[anchor]
    A = [(p[0] - ax, p[1] - ay) for i, p in enumerate(src) if i != anchor]
    B = [(p[0] - bx, p[1] - by) for i, p in enumerate(dst) if i != anchor]
    if A:
        sxy = sum(a[0] * b[1] - a[1] * b[0] for a, b in zip(A, B))
        sxx = sum(a[0] * b[0] + a[1] * b[1] for a, b in zip(A, B))
        th = math.atan2(sxy, sxx)
    else:
        th = 0.0
    c, s_ = math.cos(th), math.sin(th)
    k = 1.0
    if scale and A:
        num = sum((c * a[0] - s_ * a[1]) * b[0] + (s_ * a[0] + c * a[1]) * b[1] for a, b in zip(A, B))
        den = sum(a[0] ** 2 + a[1] ** 2 for a in A)
        k = num / den if den > 0 else 1.0
    a_, b_ = k * c, k * s_
    tx = bx - (a_ * ax - b_ * ay)
    ty = by - (b_ * ax + a_ * ay)
    return Transform2D(a_, -b_, tx, b_, a_, ty, kind="helmert" if scale else "rigid")


def simplify(pts, tol):
    """Douglas-Peucker 簡略化"""
    pts = [xy(p) for p in pts]
    if len(pts) < 3 or tol <= 0:
        return pts
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        a, b = pts[i], pts[j]
        best, bi = -1.0, -1
        for k in range(i + 1, j):
            t = max(0.0, min(1.0, perp_foot_t(pts[k], a, b))) if dist(a, b) > EPS else 0.0
            d = dist(pts[k], lerp(a, b, t))
            if d > best:
                best, bi = d, k
        if best > tol and bi > 0:
            keep[bi] = True
            stack += [(i, bi), (bi, j)]
    return [p for p, k in zip(pts, keep) if k]
