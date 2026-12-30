# -*- coding: utf-8 -*-
"""
FG CAD Studio - SXF（SFC / P21）読み書き（純Python）

SFC: SXF Ver.3.1 フィーチャコメント形式の読込・書出し
P21: ISO 10303-21 (STEP AP202) の汎用読込、および試験的な書出し

座標: SXF の座標はすべて mm。用紙は左下原点・数学座標系。
部分図（複合図形 flag=1/2）は実寸 mm で描かれ、配置時に尺度（ratio）が掛かる。
"""
import datetime
import math
import re

from . import geom as G
from .cadmodel import (Entity, Drawing, SXF_COLOURS, SXF_LINETYPES, SXF_WIDTHS,
                       nearest_sxf_colour)

PAPER_SIZES = {0: ("A0", 1189, 841), 1: ("A1", 841, 594), 2: ("A2", 594, 420),
               3: ("A3", 420, 297), 4: ("A4", 297, 210)}
PAPER_CODE = {"A0": 0, "A1": 1, "A2": 2, "A3": 3, "A4": 4, "FREE": 9}


# ================================================================ 共通トークナイザ（SFC 引数）
def _sfc_args(s, i):
    """s[i] は '(' の直後。引数リストと終了位置を返す"""
    args = []
    n = len(s)
    while i < n:
        c = s[i]
        if c in " \t\r\n,":
            i += 1
            continue
        if c == ")":
            return args, i + 1
        if c == "\\" and i + 1 < n and s[i + 1] == "'":
            j = s.find("\\'", i + 2)
            if j < 0:
                j = n
            args.append(s[i + 2:j])
            i = j + 2
            continue
        if c == "'":
            j = s.find("'", i + 1)
            if j < 0:
                j = n
            args.append(s[i + 1:j])
            i = j + 1
            continue
        # 予期しない文字
        j = i
        while j < n and s[j] not in ",)":
            j += 1
        args.append(s[i:j].strip())
        i = j
    return args, i


def _nums(s):
    s = s.strip().strip("()")
    return [float(v) for v in s.split(",") if v.strip()] if s else []


def _decode_bytes(raw):
    for enc in ("cp932", "utf-8"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("cp932", errors="replace")


# ================================================================ SFC 読込
class SfcReader(object):
    def __init__(self):
        self.layers = []
        self.layer_flags = []
        self.user_colours = []
        self.user_ltypes = []
        self.widths = []
        self.fonts = []
        self.sfigs = {}        # name -> (flag, [entities / placements])
        self.sheet = None
        self.sheet_items = []
        self.unsupported = {}
        self.ccurves = 0

    def colour(self, code):
        code = int(float(code))
        if 1 <= code <= 16:
            return SXF_COLOURS[code - 1][1]
        k = code - 17
        if 0 <= k < len(self.user_colours):
            return self.user_colours[k]
        return (0, 0, 0)

    def ltype(self, code):
        code = int(float(code))
        if 1 <= code <= 15:
            return SXF_LINETYPES[code - 1][0]
        return "continuous"

    def width(self, code):
        code = int(float(code))
        if 1 <= code <= 9:
            return SXF_WIDTHS[code - 1]
        user = [w for w in self.widths if w not in SXF_WIDTHS]
        k = code - 11
        if 0 <= k < len(user):
            return user[k]
        return 0.25

    def layer(self, code):
        code = int(float(code))
        if 1 <= code <= len(self.layers):
            return self.layers[code - 1]
        return "0"

    def font(self, code):
        code = int(float(code))
        if 1 <= code <= len(self.fonts):
            return self.fonts[code - 1]
        return "MS ゴシック"

    def _style(self, a, has_type=True):
        st = dict(layer=self.layer(a[0]), color=self.colour(a[1]))
        if has_type:
            st["linetype"] = self.ltype(a[2])
            st["width"] = self.width(a[3])
        return st

    def parse_text(self, text):
        pending = []
        for m in re.finditer(r"/\*SXF(.*?)SXF\*/", text, re.S):
            body = m.group(1)
            for fm in re.finditer(r"#\s*\d+\s*=\s*([A-Za-z_0-9]+)\s*\(", body):
                name = fm.group(1).lower()
                args, _ = _sfc_args(body, fm.end())
                try:
                    self._feature(name, args, pending)
                except (ValueError, IndexError) as ex:
                    self.unsupported[name + "(解析失敗)"] = self.unsupported.get(name + "(解析失敗)", 0) + 1
        if self.sheet is None:
            self.sheet = {"name": "sheet", "type": 9, "orient": 1, "w": 0, "h": 0}
            self.sheet_items = pending

    def _feature(self, name, a, pending):
        if name == "layer_feature":
            self.layers.append(a[0])
            self.layer_flags.append(a[1] if len(a) > 1 else "1")
        elif name == "pre_defined_colour_feature" or name == "pre_defined_font_feature":
            pass
        elif name == "userdefined_colour_feature":
            self.user_colours.append(tuple(int(float(v)) for v in a[:3]))
        elif name == "userdefined_font_feature":
            self.user_ltypes.append(a[0])
        elif name == "width_feature":
            self.widths.append(round(float(a[0]), 6))
        elif name == "text_font_feature":
            self.fonts.append(a[0])
        elif name == "line_feature":
            st = self._style(a)
            v = [float(x) for x in a[4:8]]
            pending.append(Entity("line", pts=[(v[0], v[1]), (v[2], v[3])], **st))
        elif name == "polyline_feature":
            st = self._style(a)
            xs, ys = _nums(a[5]), _nums(a[6])
            pending.append(Entity("line", pts=list(zip(xs, ys)), **st))
        elif name == "circle_feature":
            st = self._style(a)
            pending.append(Entity("circle", center=(float(a[4]), float(a[5])), r=float(a[6]), **st))
        elif name == "arc_feature":
            st = self._style(a)
            pending.append(Entity("arc", center=(float(a[4]), float(a[5])), r=float(a[6]),
                                  ccw=(int(float(a[7])) == 0), a0=float(a[8]), a1=float(a[9]), **st))
        elif name == "ellipse_feature":
            st = self._style(a)
            pending.append(Entity("ellipse", center=(float(a[4]), float(a[5])), rx=float(a[6]),
                                  ry=float(a[7]), rot=float(a[8]), a0=0.0, a1=0.0, **st))
        elif name == "ellipse_arc_feature":
            st = self._style(a)
            pending.append(Entity("ellipse", center=(float(a[4]), float(a[5])), rx=float(a[6]),
                                  ry=float(a[7]), rot=float(a[8]), ccw=(int(float(a[9])) == 0),
                                  a0=float(a[10]), a1=float(a[11]), **st))
        elif name == "spline_feature":
            st = self._style(a)
            xs, ys = _nums(a[6]), _nums(a[7])
            pending.append(Entity("spline", pts=list(zip(xs, ys)), **st))
        elif name == "clothoid_feature":
            st = self._style(a)
            bx, by, A = float(a[4]), float(a[5]), float(a[6])
            ccw = int(float(a[7])) == 0
            ang, l0, l1 = float(a[8]), float(a[9]), float(a[10])
            pts = _sxf_clothoid((bx, by), A, ccw, ang, l0, l1)
            e = Entity("line", pts=pts, **st)
            e.attrs["source"] = "clothoid A=%g L=%g-%g" % (A, l0, l1)
            pending.append(e)
        elif name == "point_marker_feature":
            st = dict(layer=self.layer(a[0]), color=self.colour(a[1]))
            pending.append(Entity("point", pts=[(float(a[2]), float(a[3]))],
                                  marker=int(float(a[4])), **st))
        elif name == "text_string_feature":
            st = dict(layer=self.layer(a[0]), color=self.colour(a[1]))
            e = Entity("text", pts=[(float(a[4]), float(a[5]))], text=a[3], height=float(a[6]),
                       angle=float(a[9]), anchor=int(float(a[11])) if len(a) > 11 else 1,
                       font=self.font(a[2]), **st)
            e.attrs["text_width"] = float(a[7])
            try:
                if abs(float(a[10])) > 1e-6:
                    e.attrs["italic"] = True
            except (ValueError, IndexError):
                pass
            if len(a) > 12 and int(float(a[12])) == 2:
                e.attrs["vertical"] = True
            pending.append(e)
        elif name == "sfig_org_feature":
            self.sfigs[a[0]] = (int(float(a[1])), list(pending))
            del pending[:]
        elif name == "sfig_locate_feature":
            pending.append(("locate", dict(layer=a[0], name=a[1], x=float(a[2]), y=float(a[3]),
                                           angle=float(a[4]), rx=float(a[5]), ry=float(a[6]))))
        elif name in ("composite_curve_org_feature", "ccurve_org_feature"):
            self.ccurves += 1
            # 表示フラグ 0 の複合曲線は（ハッチ境界など）非表示
            flag = int(float(a[3])) if len(a) > 3 else 1
            if flag == 0:
                keep = [p for p in pending if isinstance(p, tuple)]
                # 直前の構成要素を非表示扱いにする（未配置の曲線要素のみ）
                del pending[:]
                pending.extend(keep)
        elif name == "drawing_sheet_feature":
            t = int(float(a[1]))
            o = int(float(a[2]))
            if t in PAPER_SIZES:
                _, L, S = PAPER_SIZES[t]
                w, h = (L, S) if o == 1 else (S, L)
            else:
                w, h = float(a[3]), float(a[4])
            self.sheet = {"name": a[0], "type": t, "orient": o, "w": w, "h": h}
            self.sheet_items = list(pending)
            del pending[:]
        else:
            self.unsupported[name] = self.unsupported.get(name, 0) + 1


def _sxf_clothoid(base, A, ccw, ang, l0, l1):
    """SXF クロソイド: 基点(=原点,曲線長0)・回転角・曲線長範囲"""
    sg = 1.0 if ccw else -1.0
    n = max(8, int(abs(l1 - l0) / max(A, 1e-6) * 40))
    out = []
    cr, sr = math.cos(math.radians(ang)), math.sin(math.radians(ang))
    for i in range(n + 1):
        s = l0 + (l1 - l0) * i / n
        x, y = G.clothoid_local(A, s)
        y *= sg
        out.append((base[0] + x * cr - y * sr, base[1] + x * sr + y * cr))
    return out


def _clone(e):
    n = Entity(e.kind)
    for s in Entity.__slots__:
        v = getattr(e, s)
        setattr(n, s, list(v) if isinstance(v, list) else (dict(v) if isinstance(v, dict) else v))
    return n


def _expand(reader, items, tf, depth=0, partial_name=None, out=None, mode="paper", layer_override=None):
    """配置を展開。tf=(x, y, ang, rx, ry)。mode='paper' は用紙座標へ、'local' は変換しない"""
    out = [] if out is None else out
    if depth > 10:
        return out
    x0, y0, ang, rx, ry = tf
    cr, sr = math.cos(math.radians(ang)), math.sin(math.radians(ang))

    def fn(p):
        x, y = p[0] * rx, p[1] * ry
        return (x0 + x * cr - y * sr, y0 + x * sr + y * cr)
    for it in items:
        if isinstance(it, tuple) and it[0] == "locate":
            loc = it[1]
            if loc["name"] not in reader.sfigs:
                continue
            flag, sub = reader.sfigs[loc["name"]]
            lo = reader.layer(loc["layer"]) if loc["layer"] not in ("0", 0) else None
            if mode == "paper":
                # 子配置を親変換に合成
                nx, ny = fn((loc["x"], loc["y"]))
                _expand(reader, sub, (nx, ny, ang + loc["angle"], rx * loc["rx"], ry * loc["ry"]),
                        depth + 1, loc["name"], out, mode, lo)
            else:
                if flag in (1, 2) and depth == 0:
                    _expand(reader, sub, (0, 0, 0, 1, 1), depth + 1, loc["name"], out, mode, lo)
                else:
                    # 部分図内の部品・図形グループは部分図座標系で展開
                    _expand(reader, sub, (loc["x"], loc["y"], loc["angle"], loc["rx"], loc["ry"]) if depth > 0 else tf,
                            depth + 1, partial_name, out, mode, lo)
            continue
        e = _clone(it)
        if layer_override:
            e.layer = layer_override
        uniform = abs(abs(rx) - abs(ry)) < 1e-12
        mirror = rx * ry < 0
        if not uniform and e.kind in ("circle", "arc", "ellipse"):
            e = e.to_polyline_entity()
        e.transform(fn, scale=abs(rx), rot_deg=ang + (180.0 if (mirror and rx > 0) else 0.0), mirror=mirror)
        if partial_name:
            e.attrs["sxf_partial"] = partial_name
        out.append(e)
    return out


def read_sfc(path, mode="paper", include_sheet=True):
    """mode='paper': 用紙座標(mm)。mode='real': 部分図のローカル座標(mm)を m に換算（実座標）"""
    with open(path, "rb") as f:
        text = _decode_bytes(f.read())
    rd = SfcReader()
    rd.parse_text(text)
    return _to_drawing(rd, mode, include_sheet)


def _to_drawing(rd, mode, include_sheet):
    dw = Drawing()
    dw.layers = list(rd.layers)
    if mode == "paper":
        ents = _expand(rd, rd.sheet_items, (0, 0, 0, 1, 1), mode="paper")
    else:
        ents = []
        sheet_only = []
        for it in rd.sheet_items:
            if isinstance(it, tuple):
                ents += _expand(rd, [it], (0, 0, 0, 1, 1), mode="local")
            else:
                sheet_only.append(it)
        for e in ents:
            e.transform(lambda p: (p[0] / 1000.0, p[1] / 1000.0), scale=0.001)
        if include_sheet and sheet_only:
            # 用紙 mm → 最初の部分図のローカル座標（実寸 mm）→ m。部分図が無ければ用紙 mm のまま
            loc = None
            for it in rd.sheet_items:
                if isinstance(it, tuple) and it[1]["name"] in rd.sfigs and rd.sfigs[it[1]["name"]][0] in (1, 2) \
                        and it[1]["rx"]:
                    loc = it[1]
                    break
            for e in sheet_only:
                e2 = _clone(e)
                e2.attrs["sxf_sheet"] = True
                if loc is not None:
                    a = math.radians(-loc["angle"])
                    ca, sa = math.cos(a), math.sin(a)
                    k = 1.0 / loc["rx"] / 1000.0

                    def inv(p, x0=loc["x"], y0=loc["y"], ca=ca, sa=sa, k=k):
                        dx, dy = p[0] - x0, p[1] - y0
                        return ((dx * ca - dy * sa) * k, (dx * sa + dy * ca) * k)
                    e2.transform(inv, scale=k, rot_deg=-loc["angle"])
                ents.append(e2)
        dw.meta["no_partial"] = not any(isinstance(it, tuple) for it in rd.sheet_items)
    for e in ents:
        dw.add(e)
    dw.meta.update({"sheet": rd.sheet, "unsupported": rd.unsupported,
                    "sfigs": {k: v[0] for k, v in rd.sfigs.items()}, "mode": mode})
    # 部分図の尺度
    scales = []
    for it in rd.sheet_items:
        if isinstance(it, tuple) and it[1]["name"] in rd.sfigs and rd.sfigs[it[1]["name"]][0] in (1, 2):
            if it[1]["rx"]:
                scales.append(round(1.0 / it[1]["rx"], 3))
    dw.meta["partial_scales"] = scales
    return dw


# ================================================================ SFC 書出し
class SxfTables(object):
    """レイヤ・色・線種・線幅・フォントのコード割当"""

    def __init__(self):
        self.layers = []
        self.user_colours = []
        self.pre_colours = set()
        self.pre_ltypes = set()
        self.user_widths = []
        self.pre_widths = set()
        self.fonts = []

    def layer_code(self, name):
        name = str(name or "0")
        if name not in self.layers:
            if len(self.layers) >= 256:
                return 256
            self.layers.append(name)
        return self.layers.index(name) + 1

    def colour_code(self, rgb):
        rgb = tuple(int(v) for v in rgb[:3])
        c = nearest_sxf_colour(rgb)
        if c:
            self.pre_colours.add(c)
            return c
        if rgb not in self.user_colours:
            if len(self.user_colours) >= 240:
                # 最も近い既存色
                best = min(range(len(self.user_colours)),
                           key=lambda i: sum((a - b) ** 2 for a, b in zip(self.user_colours[i], rgb)))
                return 17 + best
            self.user_colours.append(rgb)
        return 17 + self.user_colours.index(rgb)

    def ltype_code(self, name):
        for i, (n, _) in enumerate(SXF_LINETYPES):
            if n == (name or "continuous"):
                self.pre_ltypes.add(i + 1)
                return i + 1
        self.pre_ltypes.add(1)
        return 1

    def width_code(self, w):
        w = round(float(w or 0.25), 6)
        for i, v in enumerate(SXF_WIDTHS):
            if abs(v - w) < 1e-6:
                self.pre_widths.add(i + 1)
                return i + 1
        if w not in self.user_widths:
            if len(self.user_widths) >= 6:
                i = min(range(9), key=lambda k: abs(SXF_WIDTHS[k] - w))
                self.pre_widths.add(i + 1)
                return i + 1
            self.user_widths.append(w)
        return 11 + self.user_widths.index(w)

    def font_code(self, name):
        name = name or "MS ゴシック"
        if name not in self.fonts:
            self.fonts.append(name)
        return self.fonts.index(name) + 1


def _q(v):
    if isinstance(v, float):
        return "'%.6f'" % v
    return "'%s'" % v


def _qs(s):
    s = str(s).replace("\\", "￥").replace("'", "’").replace("\r", "").replace("\n", " ")
    return "\\'%s\\'" % s


def _text_width(s, h):
    w = 0.0
    for ch in str(s):
        w += h * (0.5 if ord(ch) < 0x2000 or 0xFF61 <= ord(ch) <= 0xFF9F else 1.0)
    return max(w, h * 0.5)


def _feature_lines(e, T, fn=None, seg_deg=5.0):
    """エンティティ → フィーチャ文字列のリスト（座標は fn で mm へ変換済みとする）"""
    fn = fn or (lambda p: p)
    out = []
    if e.kind == "text":
        if not e.text:
            return out
        p = fn(e.pts[0])
        lines = str(e.text).split("\n")
        for li, line in enumerate(lines):
            off = G.polar((0, 0), li * e.height * 1.5, e.angle - 90)
            # 斜体は文字の傾き（slant）15°。太字・下線は SFC の文字要素では表せない
            out.append("text_string_feature(%s,%s,%s,%s,%s,%s,%s,%s,'0.000000',%s,%s,'%d','1')" % (
                _q(T.layer_code(e.layer)), _q(T.colour_code(e.color)), _q(T.font_code(e.font)), _qs(line),
                _q(p[0] + off[0]), _q(p[1] + off[1]), _q(float(e.height)),
                _q(_text_width(line, e.height)), _q(G.norm_deg(e.angle)),
                _q(15.0 if e.attrs.get("italic") else 0.0), int(e.anchor or 1)))
        return out
    if e.kind in ("solid", "fill"):      # SFC/P21 には塗りつぶしを書かない（呼び出し側で密なハッチ線にする）
        return out
    lc, cc = T.layer_code(e.layer), T.colour_code(e.color)
    if e.kind == "point":
        p = fn(e.pts[0])
        out.append("point_marker_feature(%s,%s,%s,%s,'%d','0.000000','1.000000')" % (
            _q(lc), _q(cc), _q(p[0]), _q(p[1]), int(e.marker or 1)))
        return out
    tc, wc = T.ltype_code(e.linetype), T.width_code(e.width)
    head = "%s,%s,%s,%s" % (_q(lc), _q(cc), _q(tc), _q(wc))
    if e.kind == "circle":
        c = fn(e.center)
        out.append("circle_feature(%s,%s,%s,%s)" % (head, _q(c[0]), _q(c[1]), _q(float(e.r) * e.attrs.get("_k", 1.0))))
        return out
    if e.kind == "arc":
        c = fn(e.center)
        out.append("arc_feature(%s,%s,%s,%s,'%d',%s,%s)" % (
            head, _q(c[0]), _q(c[1]), _q(float(e.r) * e.attrs.get("_k", 1.0)), 0 if e.ccw else 1,
            _q(G.norm_deg(e.a0)), _q(G.norm_deg(e.a1))))
        return out
    if e.kind == "ellipse":
        c = fn(e.center)
        k = e.attrs.get("_k", 1.0)
        full = abs(((e.a1 - e.a0) % 360.0)) < 1e-9
        if full:
            out.append("ellipse_feature(%s,%s,%s,%s,%s,%s)" % (
                head, _q(c[0]), _q(c[1]), _q(e.rx * k), _q(e.ry * k), _q(G.norm_deg(e.rot))))
        else:
            out.append("ellipse_arc_feature(%s,%s,%s,%s,%s,%s,'%d',%s,%s)" % (
                head, _q(c[0]), _q(c[1]), _q(e.rx * k), _q(e.ry * k), _q(G.norm_deg(e.rot)),
                0 if e.ccw else 1, _q(G.norm_deg(e.a0)), _q(G.norm_deg(e.a1))))
        return out
    pts = [fn(p) for p in e.polyline(seg_deg)]
    if (e.closed or e.attrs.get("closed")) and pts and G.dist(pts[0], pts[-1]) > 1e-9:
        pts.append(pts[0])
    if len(pts) < 2:
        return out
    if len(pts) == 2:
        out.append("line_feature(%s,%s,%s,%s,%s)" % (head, _q(pts[0][0]), _q(pts[0][1]), _q(pts[1][0]), _q(pts[1][1])))
        return out
    xs = ",".join("%.6f" % p[0] for p in pts)
    ys = ",".join("%.6f" % p[1] for p in pts)
    out.append("polyline_feature(%s,'%d','(%s)','(%s)')" % (head, len(pts), xs, ys))
    return out


def write_sfc(path, sheet_entities=None, partials=None, sheet=None, file_name=None,
              author="", org="", seg_deg=5.0):
    """SFC を書き出す。

    sheet_entities: 用紙座標(mm) のエンティティ
    partials: [{name, flag(1=数学座標系部分図), entities(ローカル座標mm), x, y, angle, ratio, layer}]
    sheet: {name, paper('A1'等 or 'FREE'), orient(0縦/1横), w, h}
    """
    sheet = sheet or {"name": "sheet1", "paper": "A1", "orient": 1}
    sheet_entities = sheet_entities or []
    partials = partials or []
    T = SxfTables()
    body = []   # (feature_text)
    # 事前にコード割当のため、まず全要素を文字列化
    part_blocks = []
    for pt in partials:
        lines = []
        for e in pt["entities"]:
            lines += _feature_lines(e, T, None, seg_deg)
        part_blocks.append((pt, lines))
    sheet_lines = []
    for pt in partials:
        # 配置レイヤ 0 = 各要素のレイヤを保持
        lc = T.layer_code(pt["layer"]) if pt.get("layer") else 0
        sheet_lines.append("sfig_locate_feature(%s,%s,%s,%s,%s,%s,%s)" % (
            _q(lc), _qs(pt["name"]), _q(float(pt.get("x", 0.0))), _q(float(pt.get("y", 0.0))),
            _q(G.norm_deg(float(pt.get("angle", 0.0)))), _q(float(pt["ratio"])), _q(float(pt["ratio"]))))
    for e in sheet_entities:
        sheet_lines += _feature_lines(e, T, None, seg_deg)
    # テーブル
    tables = []
    for nm in T.layers:
        tables.append("layer_feature(%s,'1')" % _qs(nm))
    for c in sorted(T.pre_colours):
        tables.append("pre_defined_colour_feature(%s)" % _qs(SXF_COLOURS[c - 1][0]))
    for c in T.user_colours:
        tables.append("userdefined_colour_feature('%d','%d','%d')" % c)
    for c in sorted(T.pre_ltypes):
        tables.append("pre_defined_font_feature(%s)" % _qs(SXF_LINETYPES[c - 1][0]))
    for c in sorted(T.pre_widths):
        tables.append("width_feature('%.6f')" % SXF_WIDTHS[c - 1])
    for w in T.user_widths:
        tables.append("width_feature('%.6f')" % w)
    for f_ in T.fonts:
        tables.append("text_font_feature(%s)" % _qs(f_))
    paper = (sheet.get("paper") or "A1").upper()
    ptype = PAPER_CODE.get(paper, 9)
    orient = int(sheet.get("orient", 1))
    if ptype == 9:
        sw, sh = float(sheet.get("w", 841)), float(sheet.get("h", 594))
    else:
        sw = sh = 0.0
    feats = tables
    for pt, lines in part_blocks:
        feats += lines
        feats.append("sfig_org_feature(%s,'%d')" % (_qs(pt["name"]), int(pt.get("flag", 1))))
    feats += sheet_lines
    feats.append("drawing_sheet_feature(%s,'%d','%d','%d','%d')" % (
        _qs(sheet.get("name", "sheet1")), ptype, orient, int(round(sw)), int(round(sh))))
    now = datetime.datetime.now()
    fname = file_name or path.replace("\\", "/").split("/")[-1]
    out = ["ISO-10303-21;", "HEADER;",
           "FILE_DESCRIPTION(('SCADEC level2 feature_mode'),'2;1');",
           "FILE_NAME('%s','%d-%d-%dT%d:%d:%d',('%s'),('%s'),'SCADEC_API_Ver3.30$$3.1','FG CAD Studio','');" % (
               fname, now.year, now.month, now.day, now.hour, now.minute, now.second, author, org),
           "FILE_SCHEMA(('ASSOCIATIVE_DRAUGHTING'));", "ENDSEC;", "DATA;"]
    for i, f_ in enumerate(feats):
        out.append("/*SXF")
        out.append("#%d = %s" % ((i + 1) * 10, f_))
        out.append("SXF*/")
    out += ["ENDSEC;", "END-ISO-10303-21;", ""]
    with open(path, "wb") as fo:
        fo.write("\r\n".join(out).encode("cp932", errors="replace"))
    return path


def prepare_partial(drawing, scale, paper="A1", orient=1, margin=20.0, name="部分図1",
                    origin=None, place=None, unit_m=True):
    """実座標(m)の Drawing を、尺度 1/scale の部分図として用紙中央に配置するための設定を返す"""
    k = 1000.0 if unit_m else 1.0
    ents = []
    for e in drawing.entities:
        e2 = _clone(e)
        e2.transform(lambda p: (p[0] * k, p[1] * k), scale=k)
        ents.append(e2)
    ratio = 1.0 / float(scale)
    if paper.upper() in PAPER_CODE and paper.upper() != "FREE":
        _, L, S = PAPER_SIZES[PAPER_CODE[paper.upper()]]
        sw, sh = (L, S) if orient == 1 else (S, L)
    else:
        sw, sh = 841, 594
    bb = drawing.bbox() or (0, 0, 1, 1)
    if place is None:
        cx, cy = (bb[0] + bb[2]) / 2 * k, (bb[1] + bb[3]) / 2 * k
        place = (sw / 2 - cx * ratio, sh / 2 - cy * ratio)
    return {"name": name, "flag": 1, "entities": ents, "x": place[0], "y": place[1],
            "angle": 0.0, "ratio": ratio}, {"paper": paper, "orient": orient, "w": sw, "h": sh}


# ================================================================ P21 読込
_TOKEN = re.compile(r"""
    (?P<str>'(?:[^']|'')*') |
    (?P<ref>\#\d+) |
    (?P<enum>\.[A-Za-z_0-9]+\.) |
    (?P<num>[+-]?(?:\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)) |
    (?P<kw>[A-Za-z_][A-Za-z_0-9]*) |
    (?P<sym>[(),$*=;])
""", re.X)


def _p21_string(s):
    s = s[1:-1].replace("''", "'")

    def x2(m):
        h = m.group(1)
        try:
            return bytes.fromhex(h).decode("utf-16-be")
        except Exception:
            return ""
    s = re.sub(r"\\X2\\([0-9A-Fa-f]*)\\X0\\", x2, s)
    s = re.sub(r"\\X4\\([0-9A-Fa-f]*)\\X0\\", lambda m: bytes.fromhex(m.group(1)).decode("utf-32-be", "ignore"), s)
    s = re.sub(r"\\X\\([0-9A-Fa-f]{2})", lambda m: bytes([int(m.group(1), 16)]).decode("latin-1"), s)
    s = s.replace("\\\\", "\\")
    return s


class _Ref(int):
    pass


class _Typed(object):
    __slots__ = ("name", "args")

    def __init__(self, n, a):
        self.name, self.args = n, a


def _parse_value(toks, i):
    kind, val = toks[i]
    if kind == "sym" and val == "(":
        lst = []
        i += 1
        while not (toks[i][0] == "sym" and toks[i][1] == ")"):
            if toks[i][0] == "sym" and toks[i][1] == ",":
                i += 1
                continue
            v, i = _parse_value(toks, i)
            lst.append(v)
        return lst, i + 1
    if kind == "str":
        return _p21_string(val), i + 1
    if kind == "ref":
        return _Ref(int(val[1:])), i + 1
    if kind == "enum":
        return val, i + 1
    if kind == "num":
        return float(val), i + 1
    if kind == "kw":  # typed parameter
        if i + 1 < len(toks) and toks[i + 1] == ("sym", "("):
            args, j = _parse_value(toks, i + 1)
            return _Typed(val.upper(), args), j
        return val, i + 1
    if kind == "sym" and val in ("$", "*"):
        return None, i + 1
    return None, i + 1


def _split_statements(data):
    """'#id = ... ;' を文字列・コメントを考慮して切り出す"""
    i, n = 0, len(data)
    start = None
    while i < n:
        c = data[i]
        if c == "'":
            j = i + 1
            while j < n:
                if data[j] == "'":
                    if j + 1 < n and data[j + 1] == "'":
                        j += 2
                        continue
                    break
                j += 1
            i = j + 1
            continue
        if c == "/" and i + 1 < n and data[i + 1] == "*":
            j = data.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        if c == "#" and start is None:
            start = i
        elif c == ";" and start is not None:
            stm = data[start:i]
            m = re.match(r"#(\d+)\s*=\s*(.*)$", stm, re.S)
            if m:
                yield int(m.group(1)), m.group(2)
            start = None
        i += 1


def parse_p21(text):
    """DATA セクションを解析し {id: [(TYPE, args), ...]} を返す"""
    m = re.search(r"\bDATA\s*;(.*?)\bENDSEC\s*;", text, re.S)
    data = m.group(1) if m else text
    ents = {}
    for eid, body in _split_statements(data):
        toks = [(mm.lastgroup, mm.group(mm.lastgroup)) for mm in _TOKEN.finditer(body)]
        try:
            if toks and toks[0] == ("sym", "("):
                parts = []
                i = 1
                while i < len(toks):
                    if toks[i][0] == "kw":
                        nm = toks[i][1].upper()
                        args, i = _parse_value(toks, i + 1)
                        parts.append((nm, args))
                    else:
                        i += 1
                ents[eid] = parts
            elif toks and toks[0][0] == "kw":
                args, _ = _parse_value(toks, 1)
                ents[eid] = [(toks[0][1].upper(), args)]
        except (IndexError, ValueError):
            continue
    return ents


class P21Reader(object):
    def __init__(self, ents, seg_deg=5.0):
        self.E = ents
        self.seg_deg = seg_deg
        self.angle_rad = True
        self.layer_of = {}
        self.warnings = []
        self._detect_units()
        for eid, parts in ents.items():
            for nm, a in parts:
                if nm == "PRESENTATION_LAYER_ASSIGNMENT":
                    for r in a[2] or []:
                        self.layer_of[int(r)] = a[0]

    def _detect_units(self):
        for eid, parts in self.E.items():
            names = [p[0] for p in parts]
            if "PLANE_ANGLE_UNIT" in names:
                for nm, a in parts:
                    if nm == "SI_UNIT" and a and len(a) > 1 and str(a[1]).upper() == ".RADIAN.":
                        self.angle_rad = True
                    if nm == "CONVERSION_BASED_UNIT":
                        self.angle_rad = False

    def ent(self, r):
        return self.E.get(int(r), [])

    def first(self, r, name=None):
        for nm, a in self.ent(r):
            if name is None or nm == name:
                return nm, a
        return None, None

    def has(self, r, name):
        return any(nm == name for nm, _ in self.ent(r))

    # ---- 幾何
    def point(self, r):
        nm, a = self.first(r, "CARTESIAN_POINT")
        if a is None:
            return None
        c = a[1]
        return (c[0], c[1]) if len(c) < 3 else (c[0], c[1], c[2])

    def direction(self, r):
        nm, a = self.first(r, "DIRECTION")
        if a is None:
            return (1.0, 0.0)
        return G.unit((a[1][0], a[1][1]))

    def placement(self, r):
        """AXIS2_PLACEMENT_2D/3D → (原点, x軸方向角度)"""
        nm, a = self.first(r)
        if a is None:
            return (0.0, 0.0), 0.0
        if nm == "AXIS2_PLACEMENT_2D":
            o = self.point(a[1]) or (0, 0)
            d = self.direction(a[2]) if a[2] is not None else (1.0, 0.0)
            return G.xy(o), math.degrees(math.atan2(d[1], d[0]))
        if nm == "AXIS2_PLACEMENT_3D":
            o = self.point(a[1]) or (0, 0)
            d = self.direction(a[3]) if len(a) > 3 and a[3] is not None else (1.0, 0.0)
            return G.xy(o), math.degrees(math.atan2(d[1], d[0]))
        return (0.0, 0.0), 0.0

    def _trim_angle(self, trims, center, rot):
        for t in trims or []:
            if isinstance(t, _Ref):
                p = self.point(t)
                if p is not None:
                    return G.norm_deg(G.angle_deg(center, p)), p
        for t in trims or []:
            if isinstance(t, _Typed) and t.name == "PARAMETER_VALUE":
                v = float(t.args[0])
                return G.norm_deg((math.degrees(v) if self.angle_rad else v) + rot), None
            if isinstance(t, float):
                return G.norm_deg((math.degrees(t) if self.angle_rad else t) + rot), None
        return None, None

    def curve(self, r, st):
        nm, a = self.first(r)
        if nm is None:
            return []
        if nm == "POLYLINE":
            pts = [self.point(p) for p in a[1]]
            pts = [p for p in pts if p is not None]
            return [Entity("line", pts=pts, **st)] if len(pts) >= 2 else []
        if nm == "TRIMMED_CURVE":
            basis = a[1]
            bnm, ba = self.first(basis)
            sense = str(a[4]).upper() != ".F."
            if bnm == "LINE":
                p1 = self._trim_pt(a[2]) or self.point(ba[1])
                p2 = self._trim_pt(a[3])
                if p2 is None:
                    vnm, va = self.first(ba[2], "VECTOR")
                    d = self.direction(va[1]) if va else (1, 0)
                    p2 = G.add(p1, G.mul(d, va[2] if va else 1.0))
                return [Entity("line", pts=[G.xy(p1), G.xy(p2)], **st)]
            if bnm in ("CIRCLE", "ELLIPSE"):
                c, rot = self.placement(ba[1])
                aa, pa = self._trim_angle(a[2], c, rot)
                ab, pb = self._trim_angle(a[3], c, rot)
                if bnm == "CIRCLE":
                    if aa is None or ab is None:
                        return [Entity("circle", center=c, r=float(ba[2]), **st)]
                    return [Entity("arc", center=c, r=float(ba[2]), a0=aa, a1=ab, ccw=sense, **st)]
                rx, ry = float(ba[2]), float(ba[3])
                # 楕円のトリムは媒介変数角
                return [Entity("ellipse", center=c, rx=rx, ry=ry, rot=rot,
                               a0=G.norm_deg((aa or 0) - rot), a1=G.norm_deg((ab or 0) - rot), ccw=sense, **st)]
            return self.curve(basis, st)
        if nm == "CIRCLE":
            c, rot = self.placement(a[1])
            return [Entity("circle", center=c, r=float(a[2]), **st)]
        if nm == "ELLIPSE":
            c, rot = self.placement(a[1])
            return [Entity("ellipse", center=c, rx=float(a[2]), ry=float(a[3]), rot=rot, a0=0, a1=0, **st)]
        if nm == "LINE":
            p1 = self.point(a[1])
            vnm, va = self.first(a[2], "VECTOR")
            d = self.direction(va[1]) if va else (1, 0)
            return [Entity("line", pts=[G.xy(p1), G.add(p1, G.mul(d, va[2] if va else 1.0))], **st)]
        if nm in ("B_SPLINE_CURVE_WITH_KNOTS", "BEZIER_CURVE", "B_SPLINE_CURVE",
                  "UNIFORM_CURVE", "QUASI_UNIFORM_CURVE", "RATIONAL_B_SPLINE_CURVE"):
            for n2, a2 in self.ent(r):
                if n2 in ("B_SPLINE_CURVE", "B_SPLINE_CURVE_WITH_KNOTS", "BEZIER_CURVE"):
                    if len(a2) > 2 and isinstance(a2[2], list):
                        pts = [self.point(p) for p in a2[2]]
                        pts = [G.xy(p) for p in pts if p]
                        if len(pts) >= 4 and (len(pts) - 1) % 3 == 0:
                            return [Entity("spline", pts=pts, **st)]
                        return [Entity("line", pts=pts, **st)]
            return []
        if nm in ("COMPOSITE_CURVE",):
            out = []
            for seg in a[1]:
                snm, sa = self.first(seg, "COMPOSITE_CURVE_SEGMENT")
                if sa:
                    out += self.curve(sa[2], st)
            return out
        if nm in ("GEOMETRIC_CURVE_SET", "GEOMETRIC_SET"):
            out = []
            for it in a[1]:
                out += self.curve(it, st)
            return out
        if nm == "CARTESIAN_POINT":
            return [Entity("point", pts=[self.point(r)], **st)]
        return []

    def _trim_pt(self, trims):
        for t in trims or []:
            if isinstance(t, _Ref):
                p = self.point(t)
                if p is not None:
                    return p
        return None

    # ---- スタイル
    def colour(self, r):
        nm, a = self.first(r)
        if nm == "DRAUGHTING_PRE_DEFINED_COLOUR" or nm == "PRE_DEFINED_COLOUR":
            for n_, c in SXF_COLOURS:
                if n_ == str(a[0]).lower():
                    return c
            return (0, 0, 0)
        if nm == "COLOUR_RGB":
            return tuple(int(round(float(v) * 255)) for v in a[1:4])
        return (0, 0, 0)

    def style_of(self, styles):
        st = {"color": (0, 0, 0), "linetype": "continuous", "width": 0.25}
        for psa in styles or []:
            nm, a = self.first(psa)
            if nm != "PRESENTATION_STYLE_ASSIGNMENT":
                continue
            for s in a[0]:
                snm, sa = self.first(s)
                if snm == "CURVE_STYLE":
                    fnm, fa = self.first(sa[1])
                    if fnm == "DRAUGHTING_PRE_DEFINED_CURVE_FONT":
                        st["linetype"] = str(fa[0])
                    w = sa[2]
                    if isinstance(w, _Ref):
                        wnm, wa = self.first(w)
                        if wa:
                            v = wa[0]
                            st["width"] = float(v.args[0]) if isinstance(v, _Typed) else float(v)
                    elif isinstance(w, _Typed):
                        st["width"] = float(w.args[0])
                    elif isinstance(w, float):
                        st["width"] = w
                    st["color"] = self.colour(sa[3])
                elif snm in ("TEXT_STYLE", "TEXT_STYLE_WITH_BOX_CHARACTERISTICS"):
                    cnm, ca = self.first(sa[1])
                    if ca:
                        st["color"] = self.colour(ca[0])
                elif snm == "POINT_STYLE":
                    st["color"] = self.colour(sa[3]) if len(sa) > 3 else st["color"]
        return st

    # ---- 文字
    def text(self, r, st):
        out = []
        for nm, a in self.ent(r):
            if nm in ("TEXT_LITERAL", "TEXT_LITERAL_WITH_EXTENT", "TEXT_LITERAL_WITH_DELINEATION",
                      "TEXT_LITERAL_WITH_BLANKING_BOX", "TEXT_LITERAL_WITH_ASSOCIATED_CURVES"):
                lit = a[1]
                p, rot = self.placement(a[2])
                align = str(a[3]).lower()
                h = 2.5
                for n2, a2 in self.ent(r):
                    if n2 == "TEXT_LITERAL_WITH_EXTENT" and len(a2) > 6:
                        enm, ea = self.first(a2[6], "PLANAR_EXTENT")
                        if ea:
                            h = float(ea[2])
                    if n2 == "TEXT_LITERAL_WITH_EXTENT" and len(a2) == 1:
                        enm, ea = self.first(a2[0], "PLANAR_EXTENT")
                        if ea:
                            h = float(ea[2])
                anchor = 1
                col = 0 if "left" in align else (1 if "centre" in align or "center" in align else (2 if "right" in align else 0))
                row = 2 if "top" in align else (1 if "middle" in align or "center" in align and "centre" not in align else 0)
                anchor = row * 3 + col + 1
                out.append(Entity("text", pts=[p], text=lit, height=h, angle=rot, anchor=anchor, **st))
                break
        return out

    # ---- 走査
    def occurrence(self, r):
        """STYLED_ITEM を含む実体 → エンティティ"""
        styled = None
        for nm, a in self.ent(r):
            if nm in ("STYLED_ITEM", "ANNOTATION_OCCURRENCE", "ANNOTATION_CURVE_OCCURRENCE",
                      "ANNOTATION_TEXT_OCCURRENCE", "ANNOTATION_SYMBOL_OCCURRENCE",
                      "ANNOTATION_FILL_AREA_OCCURRENCE", "OVER_RIDING_STYLED_ITEM") and len(a) >= 2 and isinstance(a[-1], _Ref):
                styled = a
        if styled is None:
            return []
        st = self.style_of(styled[-2] if len(styled) >= 2 else [])
        st["layer"] = self.layer_of.get(int(r), "0")
        item = styled[-1]
        inm, _ = self.first(item)
        if inm and inm.startswith("TEXT_LITERAL"):
            return self.text(item, st)
        if inm in ("COMPOSITE_TEXT", "COMPOSITE_TEXT_WITH_EXTENT"):
            out = []
            nm2, a2 = self.first(item)
            for t in a2[1]:
                out += self.text(t, st)
            return out
        if inm == "ANNOTATION_FILL_AREA":
            out = []
            nm2, a2 = self.first(item)
            for b in a2[1]:
                out += self.curve(b, st)
            return out
        return self.curve(item, st)

    def walk(self, items, tf, depth=0, out=None):
        out = [] if out is None else out
        if depth > 12:
            return out
        for it in items or []:
            if not isinstance(it, _Ref):
                continue
            names = [nm for nm, _ in self.ent(it)]
            if "MAPPED_ITEM" in names:
                nm, a = self.first(it, "MAPPED_ITEM")
                mnm, ma = self.first(a[1], "REPRESENTATION_MAP")
                if not ma:
                    continue
                org, orot = self.placement(ma[0])
                rep = ma[1]
                rnm, ra = self.first(rep)
                sub_items = ra[1] if ra else []
                tnm, ta = self.first(a[2])
                sx = sy = 1.0
                if tnm in ("AXIS2_PLACEMENT_2D", "AXIS2_PLACEMENT_3D"):
                    tp, trot = self.placement(a[2])
                elif tnm == "SYMBOL_TARGET":
                    tp, trot = self.placement(ta[1])
                    sx, sy = float(ta[2]), float(ta[3])
                elif tnm and tnm.startswith("CARTESIAN_TRANSFORMATION_OPERATOR"):
                    tp = G.xy(self.point(ta[4]) or (0, 0)) if len(ta) > 4 and ta[4] is not None else (0, 0)
                    d = self.direction(ta[2]) if len(ta) > 2 and ta[2] is not None else (1, 0)
                    trot = math.degrees(math.atan2(d[1], d[0]))
                    sx = sy = float(ta[5]) if len(ta) > 5 and ta[5] is not None else 1.0
                else:
                    tp, trot = (0.0, 0.0), 0.0
                # 合成: 親 tf ∘ (tp, trot, s) ∘ (-org)
                ptf = tf

                def make(ptf=ptf, tp=tp, trot=trot, sx=sx, sy=sy, org=org, orot=orot):
                    cr, sr = math.cos(math.radians(trot - orot)), math.sin(math.radians(trot - orot))

                    def f(p):
                        x, y = (p[0] - org[0]) * sx, (p[1] - org[1]) * sy
                        q = (tp[0] + x * cr - y * sr, tp[1] + x * sr + y * cr)
                        return ptf[0](q)
                    return (f, ptf[1] * sx, ptf[2] + trot - orot)
                ntf = make()
                sub = self.walk(sub_items, ntf, depth + 1)
                out += sub
                continue
            occ = self.occurrence(it)
            if occ:
                for e in occ:
                    e.transform(tf[0], scale=tf[1], rot_deg=tf[2])
                    out.append(e)
                continue
            nm, a = self.first(it)
            if nm and nm.endswith("REPRESENTATION") and a and isinstance(a[1], list):
                self.walk(a[1], tf, depth + 1, out)
        return out

    def run(self):
        ident = (lambda p: G.xy(p), 1.0, 0.0)
        # ルート: DRAWING_SHEET_REVISION 等、他から mapped_representation として参照されない表現
        mapped = set()
        for eid, parts in self.E.items():
            for nm, a in parts:
                if nm == "REPRESENTATION_MAP":
                    mapped.add(int(a[1]))
        roots = []
        for eid, parts in self.E.items():
            for nm, a in parts:
                if nm in ("DRAWING_SHEET_REVISION", "DRAUGHTING_DRAWING_SHEET", "PRESENTATION_VIEW",
                          "DRAWING_SHEET") or (nm.endswith("REPRESENTATION") and eid not in mapped and
                                               a and len(a) > 1 and isinstance(a[1], list)):
                    if eid not in mapped:
                        roots.append(eid)
        seen = set()
        out = []
        for r in roots:
            if r in seen:
                continue
            seen.add(r)
            nm, a = self.first(r)
            if a and len(a) > 1 and isinstance(a[1], list):
                out += self.walk(a[1], ident)
        if not out:
            # 構造が読めない場合: スタイル付き要素を素のまま全部
            self.warnings.append("図面構造を解釈できなかったため、全要素を変換なしで読み込みました")
            for eid in self.E:
                out += self.occurrence(eid)
        return out


def read_p21(path, mode="paper"):
    with open(path, "rb") as f:
        raw = f.read()
    text = raw.decode("latin-1")
    ents = parse_p21(text)
    rd = P21Reader(ents)
    items = rd.run()
    dw = Drawing()
    for e in items:
        dw.add(e)
    dw.meta["warnings"] = rd.warnings
    dw.meta["mode"] = "paper"
    dw.meta["no_partial"] = True          # P21 は用紙座標（mm）で読む。実寸にするには縮尺が要る
    m = re.search(r"FG_SCALE\s*1:([0-9.]+)", text[:4000])
    if m:
        dw.meta["file_scale"] = float(m.group(1))
    m = re.search(r"FG_PAPER\s*(A[0-4])", text[:4000])
    if m:
        dw.meta["sheet"] = {"paper": m.group(1)}
    return dw


# ================================================================ P21 書出し（試験的）
def _p21_str(s):
    s = str(s)
    out = []
    buf = []
    for ch in s:
        if ord(ch) < 128 and ch != "\\" and ch != "'":
            if buf:
                out.append("\\X2\\" + "".join("%04X" % ord(c) for c in buf) + "\\X0\\")
                buf = []
            out.append(ch)
        elif ch == "'":
            if buf:
                out.append("\\X2\\" + "".join("%04X" % ord(c) for c in buf) + "\\X0\\")
                buf = []
            out.append("''")
        elif ch == "\\":
            out.append("\\\\")
        else:
            buf.append(ch)
    if buf:
        out.append("\\X2\\" + "".join("%04X" % ord(c) for c in buf) + "\\X0\\")
    return "'" + "".join(out) + "'"


class _P21W(object):
    def __init__(self):
        self.lines = []
        self.n = 0

    def add(self, body):
        self.n += 10
        self.lines.append("#%d=%s;" % (self.n, body))
        return "#%d" % self.n


def write_p21(path, entities, sheet=None, seg_deg=5.0):
    """用紙座標(mm)のエンティティを AP202 構造で書き出す（試験的）"""
    sheet = sheet or {"name": "sheet1", "paper": "A1", "orient": 1}
    W = _P21W()
    mm = W.add("(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.))")
    rad = W.add("(NAMED_UNIT(*)PLANE_ANGLE_UNIT()SI_UNIT($,.RADIAN.))")
    ctx = W.add("(GEOMETRIC_REPRESENTATION_CONTEXT(2)GLOBAL_UNIT_ASSIGNED_CONTEXT((%s,%s))"
                "REPRESENTATION_CONTEXT('',''))" % (mm, rad))
    cache = {}

    def colour(rgb):
        key = ("c",) + tuple(rgb)
        if key not in cache:
            c = nearest_sxf_colour(rgb)
            if c:
                cache[key] = W.add("DRAUGHTING_PRE_DEFINED_COLOUR('%s')" % SXF_COLOURS[c - 1][0])
            else:
                cache[key] = W.add("COLOUR_RGB('',%.6f,%.6f,%.6f)" % tuple(v / 255.0 for v in rgb[:3]))
        return cache[key]

    def cstyle(e):
        key = ("s", tuple(e.color), e.linetype, round(e.width, 4))
        if key not in cache:
            lt = e.linetype if any(n == e.linetype for n, _ in SXF_LINETYPES) else "continuous"
            fk = ("f", lt)
            if fk not in cache:
                cache[fk] = W.add("DRAUGHTING_PRE_DEFINED_CURVE_FONT('%s')" % lt)
            wk = ("w", round(e.width, 4))
            if wk not in cache:
                cache[wk] = W.add("LENGTH_MEASURE_WITH_UNIT(POSITIVE_LENGTH_MEASURE(%.6f),%s)" % (e.width, mm))
            cs = W.add("CURVE_STYLE('',%s,%s,%s)" % (cache[fk], cache[wk], colour(e.color)))
            cache[key] = W.add("PRESENTATION_STYLE_ASSIGNMENT((%s))" % cs)
        return cache[key]

    def tstyle(e):
        key = ("t", tuple(e.color))
        if key not in cache:
            tsf = W.add("TEXT_STYLE_FOR_DEFINED_FONT(%s)" % colour(e.color))
            ts = W.add("TEXT_STYLE('',%s)" % tsf)
            cache[key] = W.add("PRESENTATION_STYLE_ASSIGNMENT((%s))" % ts)
        return cache[key]

    def cp(p):
        return W.add("CARTESIAN_POINT('',(%.6f,%.6f))" % (p[0], p[1]))

    def ax(p, ang=0.0):
        d = W.add("DIRECTION('',(%.9f,%.9f))" % (math.cos(math.radians(ang)), math.sin(math.radians(ang))))
        return W.add("AXIS2_PLACEMENT_2D('',%s,%s)" % (cp(p), d))

    font_ref = None
    layer_items = {}
    items = []
    for e in entities:
        geo = None
        if e.kind == "text":
            if not e.text:
                continue
            if font_ref is None:
                src = W.add("EXTERNAL_SOURCE(IDENTIFIER('scadec'))")
                font_ref = W.add("EXTERNALLY_DEFINED_TEXT_FONT(IDENTIFIER(%s),%s)" % (_p21_str(e.font), src))
            ext = W.add("PLANAR_EXTENT('',%.6f,%.6f)" % (_text_width(e.text, e.height), e.height))
            col = (e.anchor - 1) % 3
            row = (e.anchor - 1) // 3
            align = ["bottom", "middle", "top"][row] + " " + ["left", "centre", "right"][col]
            geo = W.add("TEXT_LITERAL_WITH_EXTENT('',%s,%s,'%s',.RIGHT.,%s,%s)" % (
                _p21_str(e.text.replace("\n", " ")), ax(e.pts[0], e.angle), align, font_ref, ext))
            occ = W.add("(ANNOTATION_OCCURRENCE()ANNOTATION_TEXT_OCCURRENCE()DRAUGHTING_ANNOTATION_OCCURRENCE()"
                        "GEOMETRIC_REPRESENTATION_ITEM()REPRESENTATION_ITEM('')STYLED_ITEM((%s),%s))" % (tstyle(e), geo))
        else:
            if e.kind == "point":
                geo = cp(e.pts[0])
            elif e.kind == "circle":
                c = W.add("CIRCLE('',%s,%.6f)" % (ax(e.center), e.r))
                geo = c
            elif e.kind == "arc":
                c = W.add("CIRCLE('',%s,%.6f)" % (ax(e.center), e.r))
                p0, p1 = G.arc_endpoints(e.center, e.r, e.a0, e.a1)
                geo = W.add("TRIMMED_CURVE('',%s,(%s,PARAMETER_VALUE(%.9f)),(%s,PARAMETER_VALUE(%.9f)),%s,.CARTESIAN.)" % (
                    c, cp(p0), math.radians(e.a0), cp(p1), math.radians(e.a1), ".T." if e.ccw else ".F."))
            elif e.kind == "ellipse" and abs(((e.a1 - e.a0) % 360.0)) < 1e-9:
                geo = W.add("ELLIPSE('',%s,%.6f,%.6f)" % (ax(e.center, e.rot), e.rx, e.ry))
            else:
                pts = e.polyline(seg_deg)
                if (e.closed or e.attrs.get("closed")) and pts and G.dist(pts[0], pts[-1]) > 1e-9:
                    pts = pts + [pts[0]]
                if len(pts) < 2:
                    continue
                refs = ",".join(cp(p) for p in pts)
                geo = W.add("POLYLINE('',(%s))" % refs)
            occ = W.add("(ANNOTATION_CURVE_OCCURRENCE()ANNOTATION_OCCURRENCE()DRAUGHTING_ANNOTATION_OCCURRENCE()"
                        "GEOMETRIC_REPRESENTATION_ITEM()REPRESENTATION_ITEM('')STYLED_ITEM((%s),%s))" % (cstyle(e), geo))
        items.append(occ)
        layer_items.setdefault(str(e.layer or "0"), []).append(occ)
    paper = (sheet.get("paper") or "A1").upper()
    if paper in PAPER_CODE and paper != "FREE":
        _, L, S = PAPER_SIZES[PAPER_CODE[paper]]
        sw, sh = (L, S) if int(sheet.get("orient", 1)) == 1 else (S, L)
    else:
        sw, sh = float(sheet.get("w", 841)), float(sheet.get("h", 594))
    dsr = W.add("DRAWING_SHEET_REVISION(%s,(%s),%s,'0')" % (
        _p21_str(sheet.get("name", "sheet1")), ",".join(items) or ax((0, 0)), ctx))
    box = W.add("PLANAR_BOX('',%.6f,%.6f,%s)" % (sw, sh, ax((0, 0))))
    W.add("PRESENTATION_SIZE(%s,%s)" % (dsr, box))
    dd = W.add("DRAWING_DEFINITION('1',$)")
    ddr = W.add("DRAUGHTING_DRAWING_REVISION('0',%s,$)" % dd)
    W.add("DRAWING_SHEET_REVISION_USAGE(%s,%s,'1')" % (dsr, ddr))
    for nm, occs in layer_items.items():
        pla = W.add("PRESENTATION_LAYER_ASSIGNMENT(%s,'',(%s))" % (_p21_str(nm), ",".join(occs)))
        W.add("PRESENTATION_LAYER_USAGE(%s,%s)" % (pla, dsr))
    now = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    fname = path.replace("\\", "/").split("/")[-1]
    out = ["ISO-10303-21;", "HEADER;",
           "FILE_DESCRIPTION(('SCADEC level2'%s),'2;1');" % (
               ((",'FG_SCALE 1:%g'" % float(sheet["scale"])) if sheet.get("scale") else "") +
               ((",'FG_PAPER %s'" % paper) if paper in PAPER_CODE and paper != "FREE" else "")),
           "FILE_NAME(%s,'%s',(''),(''),'FG CAD Studio$$3.1','FG CAD Studio','');" % (_p21_str(fname), now),
           "FILE_SCHEMA(('ASSOCIATIVE_DRAUGHTING'));", "ENDSEC;", "DATA;"] + W.lines + \
          ["ENDSEC;", "END-ISO-10303-21;", ""]
    with open(path, "w", encoding="ascii", newline="\r\n") as f:
        f.write("\n".join(out))
    return path


def read_sxf(path, mode="paper", include_sheet=True):
    if path.lower().endswith((".sfc", ".sfz")):
        return read_sfc(path, mode, include_sheet)
    return read_p21(path, mode)
