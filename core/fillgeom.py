# -*- coding: utf-8 -*-
"""
FG CAD Studio - 面（塗りつぶし・ハッチ着色）の幾何（QGIS に依存しない部分）

- hatch_lines: 多角形の内側に平行線を引く（ハッチ着色・CAD出力用）
- triangulate: 穴の無い単純多角形を三角形に分ける（耳切り法。DXF の SOLID 出力用）
- tile_lines: ユーザシンボルの模様（1枚の模様）を敷き詰めて、多角形で切り抜く
"""
import math

from .hatch import clip_polyline


def _area2(poly):
    s = 0.0
    for i in range(len(poly)):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % len(poly)]
        s += x1 * y2 - x2 * y1
    return s


def _open(ring):
    r = [(float(p[0]), float(p[1])) for p in ring]
    if len(r) > 1 and abs(r[0][0] - r[-1][0]) < 1e-12 and abs(r[0][1] - r[-1][1]) < 1e-12:
        r = r[:-1]
    return r


def _closed(ring):
    r = _open(ring)
    return r + [r[0]] if r else r


def _rot(p, ca, sa):
    return (p[0] * ca - p[1] * sa, p[0] * sa + p[1] * ca)


def hatch_lines(rings, spacing, angle_deg):
    """rings（外周＋穴）の内側に、angle_deg の向き・spacing 間隔の平行線 → 折線のリスト"""
    rings = [_closed(r) for r in rings if len(_open(r)) >= 3]
    if not rings or not (spacing and spacing > 0):
        return []
    a = math.radians(angle_deg)
    ca, sa = math.cos(-a), math.sin(-a)
    loc = [[_rot(p, ca, sa) for p in r] for r in rings]
    xs = [p[0] for r in loc for p in r]
    ys = [p[1] for r in loc for p in r]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    n = int((y1 - y0) / spacing) + 2
    if n > 20000:
        raise ValueError("ハッチの間隔が細かすぎます（線が %d 本を超えます）" % 20000)
    cb, sb = math.cos(a), math.sin(a)
    out = []
    y = math.floor(y0 / spacing) * spacing
    while y <= y1 + 1e-9:
        for piece in clip_polyline([(x0 - 1.0, y), (x1 + 1.0, y)], loc):
            out.append([_rot(p, cb, sb) for p in piece])
        y += spacing
    return out


def _in_tri(p, a, b, c):
    def s(p1, p2, p3):
        return (p1[0] - p3[0]) * (p2[1] - p3[1]) - (p2[0] - p3[0]) * (p1[1] - p3[1])
    d1, d2, d3 = s(p, a, b), s(p, b, c), s(p, c, a)
    neg = d1 < -1e-12 or d2 < -1e-12 or d3 < -1e-12
    pos = d1 > 1e-12 or d2 > 1e-12 or d3 > 1e-12
    return not (neg and pos)


def triangulate(ring):
    """穴の無い単純多角形 → 三角形 [(a,b,c), …]（耳切り法）"""
    poly = _open(ring)
    if len(poly) < 3:
        return []
    if _area2(poly) < 0:
        poly = poly[::-1]
    idx = list(range(len(poly)))
    tris = []
    guard = 0
    while len(idx) > 3 and guard < 10 * len(poly) * len(poly):
        guard += 1
        found = False
        for k in range(len(idx)):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % len(idx)]
            a, b, c = poly[i0], poly[i1], poly[i2]
            cross = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            if cross <= 1e-14:
                continue      # 凹の頂点
            if any(_in_tri(poly[j], a, b, c) for j in idx if j not in (i0, i1, i2)):
                continue
            tris.append((a, b, c))
            del idx[k]
            found = True
            break
        if not found:
            # 一直線上の頂点などで耳が見つからない：その頂点を外して続ける
            del idx[0]
    if len(idx) == 3:
        a, b, c = (poly[i] for i in idx)
        if abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) > 1e-14:
            tris.append((a, b, c))
    return tris


def tile_lines(pattern, rings, k=1.0, angle_deg=0.0, origin=None):
    """ユーザシンボルの模様を敷き詰める。

    pattern: {"w": 幅, "h": 高さ, "shift": 段ごとのずらし（幅に対する比）, "lines": [[(x,y),…], …]}（模様の座標＝用紙上の mm）
    k: 用紙 1mm あたりの実座標（作図縮尺）
    """
    rings = [_closed(r) for r in rings if len(_open(r)) >= 3]
    lines = pattern.get("lines") or []
    w, h = float(pattern.get("w") or 0), float(pattern.get("h") or 0)
    if not rings or not lines or w <= 0 or h <= 0:
        return []
    shift = float(pattern.get("shift") or 0.0)
    xs = [p[0] for r in rings for p in r]
    ys = [p[1] for r in rings for p in r]
    ox, oy = origin if origin else (min(xs), min(ys))
    a = math.radians(angle_deg)
    ca, sa = math.cos(-a), math.sin(-a)
    loc = [[(((x - ox) * ca - (y - oy) * sa) / k, ((x - ox) * sa + (y - oy) * ca) / k) for x, y in r] for r in rings]
    lx = [p[0] for r in loc for p in r]
    ly = [p[1] for r in loc for p in r]
    j0, j1 = int(math.floor(min(ly) / h)) - 1, int(math.ceil(max(ly) / h)) + 1
    i0, i1 = int(math.floor(min(lx) / w)) - 2, int(math.ceil(max(lx) / w)) + 2
    if (j1 - j0) * (i1 - i0) > 40000:
        raise ValueError("範囲に対して模様が細かすぎます（%d 枚を超えます）。大きさ倍率を上げてください" % 40000)
    cb, sb = math.cos(a), math.sin(a)

    def back(p):
        x, y = p[0] * k, p[1] * k
        return (ox + x * cb - y * sb, oy + x * sb + y * cb)
    out = []
    for j in range(j0, j1 + 1):
        dx = (shift * w * j) % w
        for i in range(i0, i1 + 1):
            tx, ty = i * w + dx, j * h
            for ln in lines:
                pts = [(p[0] + tx, p[1] + ty) for p in ln]
                if max(p[0] for p in pts) < min(lx) or min(p[0] for p in pts) > max(lx) or \
                        max(p[1] for p in pts) < min(ly) or min(p[1] for p in pts) > max(ly):
                    continue
                for piece in clip_polyline(pts, loc):
                    if len(piece) >= 2:
                        out.append([back(q) for q in piece])
    return out


DENSE_MM = 0.25        # 塗りつぶしの代わりのハッチ線の間隔（用紙上 mm）
DENSE_WIDTH = 0.35     # その線幅（mm）。間隔より太くして、塗ったように見せる


def fills_to_lines(entities, spacing, width=DENSE_WIDTH, angle=45.0):
    """塗りつぶしの要素（kind="fill"）を、密なハッチ線に置き換える（SFC/P21 用）→ (新しい要素のリスト, 置き換えた数)。
    spacing は要素の座標での線の間隔"""
    from .cadmodel import Entity
    out, n = [], 0
    for e in entities:
        if e.kind != "fill":
            out.append(e)
            continue
        n += 1
        rings = e.attrs.get("rings") or [e.pts]
        for ln in hatch_lines(rings, spacing, angle):
            le = Entity("line", pts=ln, layer=e.layer, color=e.color, linetype="continuous", width=width)
            out.append(le)
    return out, n


def drop_fills(entities):
    out = [e for e in entities if e.kind != "fill"]
    return out, len(entities) - len(out)
