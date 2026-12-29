# -*- coding: utf-8 -*-
"""
FG CAD Studio - CAD中立モデル（DXF / SFC / P21 / QGISレイヤ間の受け渡し用）
"""
import colorsys
import math
from . import geom as G

# ---------------------------------------------------------------- SXF 既定義テーブル
SXF_COLOURS = [  # code 1..16
    ("black", (0, 0, 0)), ("red", (255, 0, 0)), ("green", (0, 255, 0)), ("blue", (0, 0, 255)),
    ("yellow", (255, 255, 0)), ("magenta", (255, 0, 255)), ("cyan", (0, 255, 255)),
    ("white", (255, 255, 255)), ("deeppink", (192, 0, 128)), ("brown", (192, 128, 64)),
    ("orange", (255, 128, 0)), ("lightgreen", (128, 192, 128)), ("lightblue", (0, 128, 255)),
    ("lavender", (128, 64, 255)), ("lightgray", (192, 192, 192)), ("darkgray", (128, 128, 128)),
]
SXF_COLOUR_JA = ["黒", "赤", "緑", "青", "黄", "マゼンタ", "シアン", "白", "牡丹", "茶",
                 "橙", "薄緑", "明青", "青紫", "明灰", "暗灰"]

SXF_LINETYPES = [  # code 1..15, ピッチ(mm)
    ("continuous", []), ("dashed", [6, 1.5]), ("dashed spaced", [6, 6]),
    ("long dashed dotted", [12, 1.5, 0.25, 1.5]),
    ("long dashed double-dotted", [12, 1.5, 0.25, 1.5, 0.25, 1.5]),
    ("long dashed triplicate-dotted", [12, 1.5, 0.25, 1.5, 0.25, 1.5, 0.25, 1.5]),
    ("dotted", [0.25, 1.5]), ("chain", [12, 1.5, 3.5, 1.5]),
    ("chain double dash", [12, 1.5, 3.5, 1.5, 3.5, 1.5]),
    ("dashed dotted", [6, 1.5, 0.25, 1.5]),
    ("double-dashed dotted", [6, 1.5, 6, 1.5, 0.25, 1.5]),
    ("dashed double-dotted", [6, 1.5, 0.25, 1.5, 0.25, 1.5]),
    ("double-dashed double-dotted", [6, 1.5, 6, 1.5, 0.25, 1.5, 0.25, 1.5]),
    ("dashed triplicate-dotted", [6, 1.5, 0.25, 1.5, 0.25, 1.5, 0.25, 1.5]),
    ("double-dashed triplicate-dotted", [6, 1.5, 6, 1.5, 0.25, 1.5, 0.25, 1.5, 0.25, 1.5]),
]
SXF_LINETYPE_JA = ["実線", "破線", "跳び破線", "一点長鎖線", "二点長鎖線", "三点長鎖線", "点線",
                   "一点鎖線", "二点鎖線", "一点短鎖線", "一点二短鎖線", "二点短鎖線",
                   "二点二短鎖線", "三点短鎖線", "三点二短鎖線"]
LINETYPE_PITCH = dict(SXF_LINETYPES)
SXF_WIDTHS = [0.13, 0.18, 0.25, 0.35, 0.5, 0.7, 1.0, 1.4, 2.0]  # code 1..9


def dxf_ltype_name(sxf_name):
    return "CONTINUOUS" if sxf_name in ("", "continuous", None) else sxf_name.upper().replace(" ", "_").replace("-", "_")


def sxf_ltype_from_dxf(name):
    n = (name or "").lower().replace("_", " ")
    for k, _ in SXF_LINETYPES:
        if k.replace("-", " ") == n:
            return k
    # 一般的な DXF 名の近似対応
    up = (name or "").upper()
    if "CENTER" in up or "CHAIN" in up:
        return "chain"
    if "PHANTOM" in up or "DIVIDE" in up:
        return "chain double dash"
    if "DOT" in up and "DASH" in up:
        return "dashed dotted"
    if "DOT" in up:
        return "dotted"
    if "DASH" in up or "HIDDEN" in up:
        return "dashed"
    return "continuous"


# ---------------------------------------------------------------- DXF ACI
def _build_aci():
    t = [(0, 0, 0)] * 256
    base = {1: (255, 0, 0), 2: (255, 255, 0), 3: (0, 255, 0), 4: (0, 255, 255), 5: (0, 0, 255),
            6: (255, 0, 255), 7: (255, 255, 255), 8: (128, 128, 128), 9: (192, 192, 192)}
    for k, v in base.items():
        t[k] = v
    vals = [255, 255, 165, 165, 127, 127, 76, 76, 38, 38]
    for i in range(10, 250):
        h = ((i - 10) // 10) * 15 / 360.0
        j = i % 10
        v = vals[j] / 255.0
        s = 1.0 if j % 2 == 0 else 0.5
        r, g, b = colorsys.hsv_to_rgb(h, s, v)
        t[i] = (int(round(r * 255)), int(round(g * 255)), int(round(b * 255)))
    for k, g in zip(range(250, 256), (51, 91, 132, 173, 214, 255)):
        t[k] = (g, g, g)
    return t


ACI = _build_aci()


def aci_to_rgb(i):
    if i is None:
        return None
    i = abs(int(i))
    if 1 <= i <= 255:
        return ACI[i]
    return None


def rgb_to_aci(rgb, avoid_white=False):
    best, bd = 7, 1e18
    for i in range(1, 256):
        c = ACI[i]
        d = (c[0] - rgb[0]) ** 2 + (c[1] - rgb[1]) ** 2 + (c[2] - rgb[2]) ** 2
        if d < bd:
            best, bd = i, d
    if best == 7 and avoid_white:
        return 7
    return best


def nearest_sxf_colour(rgb):
    """既定義16色で完全一致すればそのコード、なければ None"""
    for i, (_, c) in enumerate(SXF_COLOURS):
        if tuple(c) == tuple(rgb):
            return i + 1
    return None


def hex_to_rgb(h):
    h = (h or "#000000").lstrip("#")
    if len(h) >= 6:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return 0, 0, 0


def rgb_to_hex(c):
    return "#%02x%02x%02x" % tuple(int(v) for v in c[:3])


# ---------------------------------------------------------------- エンティティ
class Entity(object):
    """kind: line / circle / arc / ellipse / spline / text / point / fill（塗りつぶしの面。attrs に rings・parts）"""

    __slots__ = ("kind", "pts", "closed", "center", "r", "a0", "a1", "ccw", "rx", "ry", "rot",
                 "text", "height", "angle", "anchor", "font", "marker", "layer", "color",
                 "linetype", "width", "attrs", "z")

    def __init__(self, kind, **kw):
        self.kind = kind
        self.pts = kw.get("pts", [])
        self.closed = kw.get("closed", False)
        self.center = kw.get("center")
        self.r = kw.get("r", 0.0)
        self.a0 = kw.get("a0", 0.0)
        self.a1 = kw.get("a1", 360.0)
        self.ccw = kw.get("ccw", True)
        self.rx = kw.get("rx", 0.0)
        self.ry = kw.get("ry", 0.0)
        self.rot = kw.get("rot", 0.0)
        self.text = kw.get("text", "")
        self.height = kw.get("height", 2.5)
        self.angle = kw.get("angle", 0.0)
        self.anchor = kw.get("anchor", 1)  # 1左下 2中下 3右下 4左中 5中中 6右中 7左上 8中上 9右上
        self.font = kw.get("font", "MS ゴシック")
        self.marker = kw.get("marker", 1)
        self.layer = kw.get("layer", "0")
        self.color = tuple(kw.get("color", (0, 0, 0)))
        self.linetype = kw.get("linetype", "continuous")
        self.width = kw.get("width", 0.25)
        self.attrs = kw.get("attrs", {})
        self.z = kw.get("z")

    def copy_style(self, other):
        self.layer, self.color, self.linetype, self.width = other.layer, other.color, other.linetype, other.width
        return self

    # 近似折線
    def polyline(self, seg_deg=5.0):
        k = self.kind
        if k == "line":
            p = list(self.pts)
            if self.closed and p and G.dist(p[0], p[-1]) > 1e-12:
                p = p + [p[0]]
            return p
        if k == "circle":
            return G.circle_points(self.center, self.r, seg_deg)
        if k == "arc":
            return G.arc_points(self.center, self.r, self.a0, self.a1, self.ccw, seg_deg)
        if k == "ellipse":
            full = abs(((self.a1 - self.a0) % 360.0)) < 1e-9
            return G.ellipse_points(self.center, self.rx, self.ry, self.rot,
                                    self.a0, self.a0 + 360 if full else self.a1, self.ccw, seg_deg)
        if k == "spline":
            return G.bezier_chain_points(self.pts, 16)
        if k in ("text", "point"):
            return [self.pts[0]] if self.pts else []
        return list(self.pts)

    def bbox(self):
        pl = self.polyline(15)
        if not pl:
            return None
        xs = [p[0] for p in pl]
        ys = [p[1] for p in pl]
        return min(xs), min(ys), max(xs), max(ys)

    def transform(self, fn, scale=1.0, rot_deg=0.0, mirror=False):
        """座標変換。fn: (x,y)->(x,y)。相似変換なら円・円弧を保持（scale, rot, mirror を指定）"""
        k = self.kind
        if k in ("circle", "arc"):
            self.center = fn(self.center)
            self.r *= abs(scale)
            if k == "arc":
                if mirror:
                    a0, a1 = 180.0 - self.a0 + rot_deg, 180.0 - self.a1 + rot_deg
                    self.a0, self.a1 = G.norm_deg(a0), G.norm_deg(a1)
                    self.ccw = not self.ccw
                else:
                    self.a0 = G.norm_deg(self.a0 + rot_deg)
                    self.a1 = G.norm_deg(self.a1 + rot_deg)
            return self
        if k == "ellipse":
            self.center = fn(self.center)
            self.rx *= abs(scale)
            self.ry *= abs(scale)
            if mirror:
                self.rot = 180.0 - self.rot + rot_deg
                self.a0, self.a1 = -self.a0, -self.a1
                self.ccw = not self.ccw
            else:
                self.rot += rot_deg
            return self
        if k == "text":
            self.pts = [fn(p) + tuple(p[2:]) for p in self.pts]
            self.height *= abs(scale)
            self.angle = G.norm_deg(self.angle + rot_deg)
            return self
        self.pts = [fn(p) + tuple(p[2:]) for p in self.pts]
        if k == "fill":
            for key in ("rings", "parts"):
                if self.attrs.get(key):
                    self.attrs[key] = [[fn(p) for p in r] for r in self.attrs[key]]
        return self

    def to_polyline_entity(self, seg_deg=5.0):
        e = Entity("line", pts=self.polyline(seg_deg), closed=False)
        e.copy_style(self)
        e.attrs = dict(self.attrs)
        return e


class Drawing(object):
    def __init__(self):
        self.entities = []
        self.layers = []           # 順序付きレイヤ名
        self.layer_color = {}      # レイヤ名 → RGB
        self.meta = {}             # sheet, scale など

    def add(self, e):
        self.entities.append(e)
        if e.layer not in self.layers:
            self.layers.append(e.layer)
        return e

    def ensure_layer(self, name, color=None):
        if name not in self.layers:
            self.layers.append(name)
        if color is not None:
            self.layer_color.setdefault(name, color)

    def bbox(self):
        bb = None
        for e in self.entities:
            b = e.bbox()
            if not b:
                continue
            bb = b if bb is None else (min(bb[0], b[0]), min(bb[1], b[1]), max(bb[2], b[2]), max(bb[3], b[3]))
        return bb

    def transform(self, fn, scale=1.0, rot_deg=0.0, mirror=False):
        for e in self.entities:
            e.transform(fn, scale, rot_deg, mirror)
        return self

    def explode_curves(self):
        self.entities = [e if e.kind in ("line", "text", "point") else e.to_polyline_entity()
                         for e in self.entities]
