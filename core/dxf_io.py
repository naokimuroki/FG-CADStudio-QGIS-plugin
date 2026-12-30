# -*- coding: utf-8 -*-
"""
FG CAD Studio - DXF 読み書き（純Python）

読込: R12〜R2018 ASCII DXF（LINE, LWPOLYLINE, POLYLINE(2D/3D), CIRCLE, ARC, ELLIPSE,
      SPLINE, TEXT, MTEXT, POINT, INSERT/MINSERT(ブロック展開), DIMENSION(ブロック展開),
      HATCH境界, SOLID/TRACE/3DFACE, LEADER）
書出: DXF R12 (AC1009)・Shift_JIS（Jw_cad 等の国産CADで開きやすい形式）
"""
import math
import re

from . import geom as G
from .cadmodel import (Entity, Drawing, aci_to_rgb, rgb_to_aci, LINETYPE_PITCH,
                       dxf_ltype_name, sxf_ltype_from_dxf)


# ================================================================ 読込
def _decode(raw):
    head = raw[:20000]
    m = re.search(rb"\$ACADVER\s*\r?\n\s*1\s*\r?\n\s*(AC\d+)", head)
    ver = m.group(1).decode() if m else "AC1009"
    m2 = re.search(rb"\$DWGCODEPAGE\s*\r?\n\s*3\s*\r?\n\s*(\S+)", head)
    cp = m2.group(1).decode(errors="ignore").upper() if m2 else ""
    if raw[:3] == b"\xef\xbb\xbf":
        return raw[3:].decode("utf-8", errors="replace"), ver
    if ver >= "AC1021":
        enc_order = ["utf-8", "cp932"]
    elif "932" in cp:
        enc_order = ["cp932", "utf-8"]
    else:
        enc_order = ["utf-8", "cp932", "latin-1"]
    for enc in enc_order:
        try:
            return raw.decode(enc), ver
        except UnicodeDecodeError:
            continue
    return raw.decode("cp932", errors="replace"), ver


def _unescape(s):
    s = re.sub(r"\\U\+([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), s)
    s = s.replace("%%d", "°").replace("%%D", "°").replace("%%p", "±").replace("%%P", "±") \
         .replace("%%c", "φ").replace("%%C", "φ").replace("%%%", "%")
    s = re.sub(r"%%[uUoOkK]", "", s)                       # 下線・上線・取消線の切替
    s = re.sub(r"%%(\d{3})", lambda m: chr(int(m.group(1))), s)   # %%nnn（文字コード）
    return s


def _strip_mtext(s):
    s = _unescape(s)
    s = s.replace("\\P", "\n").replace("\\~", " ")
    s = re.sub(r"\\[ACcFfHhQqTtWwp][^;]*;", "", s)
    s = re.sub(r"\\S([^;]*?)[\^/#]([^;]*);", r"\1/\2", s)
    s = re.sub(r"\\[LlOoKk]", "", s)
    s = s.replace("{", "").replace("}", "")
    return s


def _tags(text):
    lines = text.splitlines()
    n = len(lines) - 1
    i = 0
    while i < n:
        try:
            code = int(lines[i].strip())
        except ValueError:
            i += 1
            continue
        yield code, lines[i + 1].rstrip("\r")
        i += 2


class _Ent(object):
    __slots__ = ("type", "tags")

    def __init__(self, t):
        self.type = t
        self.tags = []

    def get(self, code, default=None, cast=None):
        for c, v in self.tags:
            if c == code:
                try:
                    return cast(v) if cast else v.strip() if code not in (1, 3) else v
                except ValueError:
                    return default
        return default

    def all(self, code, cast=float):
        out = []
        for c, v in self.tags:
            if c == code:
                try:
                    out.append(cast(v))
                except ValueError:
                    pass
        return out


def _parse_sections(text):
    sections = {}
    cur_sec = None
    cur_list = None
    cur = None
    expect_name = False
    for code, val in _tags(text):
        v = val.strip()
        if code == 0 and v == "SECTION":
            expect_name = True
            continue
        if expect_name and code == 2:
            cur_sec = v
            cur_list = sections.setdefault(cur_sec, [])
            expect_name = False
            cur = None
            continue
        if code == 0 and v == "ENDSEC":
            cur_sec = None
            cur = None
            continue
        if code == 0 and v == "EOF":
            break
        if cur_sec is None:
            continue
        if code == 0:
            cur = _Ent(v)
            cur_list.append(cur)
        elif cur is not None:
            cur.tags.append((code, val))
        else:  # HEADER 変数
            cur = _Ent("_HEADER")
            cur_list.append(cur)
            cur.tags.append((code, val))
    return sections


class DxfReader(object):
    def __init__(self, seg_deg=5.0, include_hidden=False):
        self.seg_deg = seg_deg
        self.include_hidden = include_hidden
        self.layer_info = {}
        self.blocks = {}
        self.styles = {}
        self.header = {}
        self.warnings = []
        self.report = {}

    def read(self, path):
        with open(path, "rb") as f:
            raw = f.read()
        if raw[:18] == b"AutoCAD Binary DXF":
            raise ValueError("バイナリ形式の DXF には対応していません。CAD で「ASCII 形式の DXF」として保存し直してください")
        if raw[:4] == b"AC10" and b"SECTION" not in raw[:2000]:
            raise ValueError("このファイルは DXF ではなく DWG のようです（拡張子だけが .dxf）。CAD で DXF として保存し直してください")
        text, ver = _decode(raw)
        return self.read_text(text, ver)

    def _style_height(self, name):
        return self.styles.get(str(name).upper(), 0.0)

    def read_text(self, text, ver="AC1009"):
        secs = _parse_sections(text)
        dw = Drawing()
        dw.meta["dxf_version"] = ver
        # HEADER
        for h in secs.get("HEADER", []):
            name = None
            for c, v in h.tags:
                if c == 9:
                    name = v.strip()
                elif name:
                    self.header.setdefault(name, v.strip())
        dw.meta["insunits"] = self.header.get("$INSUNITS")
        # TABLES
        for t in secs.get("TABLES", []):
            if t.type == "LAYER":
                nm = t.get(2)
                if nm is None:
                    continue
                col = t.get(62, 7, int)
                lt = t.get(6, "CONTINUOUS")
                tc = t.get(420, None, int)
                rgb = ((tc >> 16) & 255, (tc >> 8) & 255, tc & 255) if tc is not None else aci_to_rgb(col)
                self.layer_info[nm] = {"color": rgb or (0, 0, 0), "ltype": lt, "on": col >= 0,
                                       "frozen": bool(t.get(70, 0, int) & 1)}
                dw.ensure_layer(nm, rgb)
            elif t.type == "STYLE":
                nm = t.get(2)
                if nm:
                    self.styles[nm.upper()] = t.get(40, 0.0, float) or 0.0
        # BLOCKS
        cur_name, cur_base, cur = None, (0, 0), None
        for e in secs.get("BLOCKS", []):
            if e.type == "BLOCK":
                cur_name = e.get(2)
                cur_base = (e.get(10, 0.0, float), e.get(20, 0.0, float))
                cur = []
            elif e.type == "ENDBLK":
                if cur_name is not None:
                    self.blocks[cur_name] = (cur_base, cur)
                cur_name, cur = None, None
            elif cur is not None:
                cur.append(e)
        # ENTITIES
        ents = secs.get("ENTITIES", [])
        got = []
        for ent in self._iter_entities(ents):
            got.extend(self._convert(ent, None, depth=0))
        for out in _drop_strays(got, self):
            dw.add(out)
        for nm, inf in self.layer_info.items():
            dw.layer_color.setdefault(nm, inf["color"])
        if not secs.get("ENTITIES") and not secs.get("HEADER"):
            raise ValueError("DXF の内容を読み取れませんでした（ファイルが壊れているか、DXF ではありません）")
        self.report["warnings"] = len(self.warnings)
        dw.meta["report"] = self.report
        return dw

    # POLYLINE + VERTEX + SEQEND をまとめる
    def _iter_entities(self, ents):
        i = 0
        while i < len(ents):
            e = ents[i]
            if e.type == "POLYLINE":
                verts = []
                j = i + 1
                while j < len(ents) and ents[j].type == "VERTEX":
                    verts.append(ents[j])
                    j += 1
                if j < len(ents) and ents[j].type == "SEQEND":
                    j += 1
                e.tags.append((-999, verts))
                yield e
                i = j
                continue
            yield e
            i += 1

    # 共通スタイル
    def _style(self, e, parent):
        layer = e.get(8, "0")
        color = None
        tc = e.get(420, None, int)
        aci = e.get(62, 256, int)
        if tc is not None:
            color = ((tc >> 16) & 255, (tc >> 8) & 255, tc & 255)
        elif aci == 0 and parent is not None:     # BYBLOCK
            color = parent["color"]
        elif aci in (256, None) or aci < 0:       # BYLAYER
            color = None
        else:
            color = aci_to_rgb(aci)
        if layer == "0" and parent is not None:
            layer = parent["layer"]
        if color is None:
            if parent is not None and parent.get("color") is not None and e.get(8, "0") == "0":
                color = parent["color"]
            else:
                color = self.layer_info.get(layer, {}).get("color", (0, 0, 0))
        lt = e.get(6, None)
        if lt is None or lt.upper() == "BYLAYER":
            lt = self.layer_info.get(layer, {}).get("ltype", "CONTINUOUS")
        if lt.upper() == "BYBLOCK" and parent is not None:
            lt = parent.get("ltype", "CONTINUOUS")
        lw = e.get(370, None, int)
        width = (lw / 100.0) if (lw is not None and lw > 0) else 0.25
        return dict(layer=layer, color=tuple(color), linetype=sxf_ltype_from_dxf(lt), width=width,
                    _ltype_raw=lt)

    OCS_TYPES = ("CIRCLE", "ARC", "LWPOLYLINE", "POLYLINE", "TEXT", "ATTRIB", "INSERT", "SOLID", "TRACE", "HATCH")

    def _ocs_map(self, e, outs):
        """物体座標系（OCS・押出し方向 210/220/230）→ ワールド座標。任意軸アルゴリズム（AutoCAD の仕様）。
        押出しが (0,0,-1) の図形（ミラーした円弧・文字・ブロックなど）が左右反転して取り込まれるのを防ぐ"""
        if e.type not in self.OCS_TYPES or not outs:
            return outs
        if e.type == "POLYLINE" and (e.get(70, 0, int) & (8 | 16 | 64)):
            return outs          # 3Dポリライン・メッシュはワールド座標
        nx, ny, nz = e.get(210, 0.0, float), e.get(220, 0.0, float), e.get(230, 1.0, float)
        ln = math.sqrt(nx * nx + ny * ny + nz * nz)
        if ln < 1e-12:
            return outs
        nx, ny, nz = nx / ln, ny / ln, nz / ln
        if abs(nx) < 1e-9 and abs(ny) < 1e-9 and nz > 0:
            return outs
        self.report["ocs"] = self.report.get("ocs", 0) + 1
        if abs(nx) < 1e-9 and abs(ny) < 1e-9 and nz < 0:
            # (0,0,-1)：X を反転（円弧の向きも反転）。文字は読める向きのまま位置を合わせる
            res = []
            for o in outs:
                if o.kind == "text":
                    o.pts = [(-p[0],) + tuple(p[1:]) for p in o.pts]
                    o.angle = G.norm_deg(-o.angle)
                    col = (o.anchor - 1) % 3
                    o.anchor = o.anchor - col + (2 - col)
                    res.append(o)
                    continue
                o.transform(lambda p: (-p[0], p[1]), scale=1.0, rot_deg=0.0, mirror=True)
                res.append(o)
            return res
        # 傾いた押出し：任意軸アルゴリズムで軸を求め、XY に投影（円・円弧は折線にして）
        if abs(nx) < 1.0 / 64 and abs(ny) < 1.0 / 64:
            ax = (nz, 0.0, -nx)                    # Wy × N
        else:
            ax = (-ny, nx, 0.0)                    # Wz × N
        la = math.sqrt(sum(v * v for v in ax))
        ax = tuple(v / la for v in ax)
        ay = (ny * ax[2] - nz * ax[1], nz * ax[0] - nx * ax[2], nx * ax[1] - ny * ax[0])

        def m(p):
            z = p[2] if len(p) > 2 and p[2] is not None else 0.0
            return (p[0] * ax[0] + p[1] * ay[0] + z * nx, p[0] * ax[1] + p[1] * ay[1] + z * ny)
        res = []
        for o in outs:
            if o.kind in ("circle", "arc", "ellipse"):
                o = o.to_polyline_entity(self.seg_deg)
            if o.kind == "text":
                a = math.radians(o.angle)
                d = m((math.cos(a), math.sin(a)))
                o.angle = G.norm_deg(math.degrees(math.atan2(d[1], d[0])))
            o.pts = [m(p) for p in o.pts]
            res.append(o)
        return res

    def _mk(self, kind, st, **kw):
        s = dict(st)
        s.pop("_ltype_raw", None)
        kw.update(s)
        return Entity(kind, **kw)

    def _convert(self, e, parent, depth):
        """1要素 → [Entity]。取り込めない要素は数えて報告（全体は止めない）"""
        t = e.type
        if depth == 0 and e.get(67, 0, int) == 1:      # ペーパー空間（レイアウト）の要素
            self._skip("ペーパー空間（レイアウト）の要素")
            return []
        lay = e.get(8, "0")
        inf = self.layer_info.get(lay)
        if (depth == 0 or lay != "0") and inf is not None and not self.include_hidden \
                and (inf.get("frozen") or not inf.get("on", True)):
            self._skip("非表示・フリーズのレイヤ（%s）" % lay)
            return []
        if t in IGNORED_TYPES:
            return []
        if t not in SUPPORTED_TYPES:
            self._skip("対応していない要素 %s" % t)
            return []
        outs = self._convert_raw(e, parent, depth)
        try:
            return self._ocs_map(e, outs)
        except Exception as ex:
            self.warnings.append("%s(OCS): %s" % (t, ex))
            return outs

    def _skip(self, why):
        self.report.setdefault("skipped", {})
        self.report["skipped"][why] = self.report["skipped"].get(why, 0) + 1

    def _convert_raw(self, e, parent, depth):
        t = e.type
        if depth > 12:
            self._skip("入れ子が深すぎるブロック")
            return []
        try:
            st = self._style(e, parent)
            flip = False
            fx = (lambda x: x)
            if t == "LINE":
                z1 = e.get(30, 0.0, float)
                z2 = e.get(31, 0.0, float)
                p1 = (e.get(10, 0.0, float), e.get(20, 0.0, float))
                p2 = (e.get(11, 0.0, float), e.get(21, 0.0, float))
                if z1 or z2:
                    p1, p2 = p1 + (z1,), p2 + (z2,)
                return [self._mk("line", st, pts=[p1, p2])]
            if t == "POINT":
                p = (e.get(10, 0.0, float), e.get(20, 0.0, float))
                z = e.get(30, 0.0, float)
                return [self._mk("point", st, pts=[p + ((z,) if z else ())])]
            if t == "CIRCLE":
                c = (fx(e.get(10, 0.0, float)), e.get(20, 0.0, float))
                return [self._mk("circle", st, center=c, r=e.get(40, 0.0, float))]
            if t == "ARC":
                c = (fx(e.get(10, 0.0, float)), e.get(20, 0.0, float))
                a0, a1 = e.get(50, 0.0, float), e.get(51, 0.0, float)
                if flip:
                    return [self._mk("arc", st, center=c, r=e.get(40, 0.0, float),
                                     a0=G.norm_deg(180 - a0), a1=G.norm_deg(180 - a1), ccw=False)]
                return [self._mk("arc", st, center=c, r=e.get(40, 0.0, float), a0=a0, a1=a1, ccw=True)]
            if t == "ELLIPSE":
                c = (e.get(10, 0.0, float), e.get(20, 0.0, float))
                mx, my = e.get(11, 1.0, float), e.get(21, 0.0, float)
                ratio = e.get(40, 1.0, float)
                s0, s1 = e.get(41, 0.0, float), e.get(42, 2 * math.pi, float)
                rx = math.hypot(mx, my)
                rot = math.degrees(math.atan2(my, mx))
                full = abs(s1 - s0 - 2 * math.pi) < 1e-6
                return [self._mk("ellipse", st, center=c, rx=rx, ry=rx * ratio, rot=rot,
                                 a0=math.degrees(s0), a1=math.degrees(s0) if full else math.degrees(s1), ccw=True)]
            if t == "LWPOLYLINE":
                pts, bul = [], []
                for c_, v in e.tags:
                    if c_ == 10:
                        pts.append([float(v), 0.0])
                        bul.append(0.0)
                    elif c_ == 20 and pts:
                        pts[-1][1] = float(v)
                    elif c_ == 42 and pts:
                        bul[-1] = float(v)
                closed = bool(e.get(70, 0, int) & 1)
                elev = e.get(38, 0.0, float)
                pts = [(fx(p[0]), p[1]) for p in pts]
                if flip:
                    bul = [-b for b in bul]
                o = self._poly_with_bulge(pts, bul, closed, st, elev)
                pw = max([e.get(43, 0.0, float)] + e.all(40) + e.all(41))
                if pw > 0:
                    o.attrs["pwidth"] = pw      # 図面の単位の幅（取り込むときに mm の線幅に直す）
                return [o]
            if t == "POLYLINE":
                verts = [v for c_, v in e.tags if c_ == -999]
                verts = verts[0] if verts else []
                flag = e.get(70, 0, int)
                if flag & (16 | 64):  # メッシュ・ポリフェースは辺として
                    out = []
                    vs = [(v.get(10, 0.0, float), v.get(20, 0.0, float), v.get(30, 0.0, float)) for v in verts
                          if not (v.get(70, 0, int) & 128 and not v.get(70, 0, int) & 64)]
                    for i in range(len(vs) - 1):
                        out.append(self._mk("line", st, pts=[vs[i], vs[i + 1]]))
                    return out
                is3d = bool(flag & 8)
                closed = bool(flag & 1)
                pts, bul = [], []
                for v in verts:
                    x, y = fx(v.get(10, 0.0, float)), v.get(20, 0.0, float)
                    if is3d:
                        pts.append((x, y, v.get(30, 0.0, float)))
                    else:
                        pts.append((x, y))
                    bul.append(v.get(42, 0.0, float) * (-1 if flip else 1))
                if is3d:
                    if closed and pts:
                        pts.append(pts[0])
                    return [self._mk("line", st, pts=pts)]
                o = self._poly_with_bulge(pts, bul, closed, st, e.get(30, 0.0, float))
                pw = max([e.get(40, 0.0, float), e.get(41, 0.0, float)] +
                         [max(v.get(40, 0.0, float), v.get(41, 0.0, float)) for v in verts])
                if pw > 0:
                    o.attrs["pwidth"] = pw      # 図面の単位の幅（取り込むときに mm の線幅に直す）
                return [o]
            if t == "SPLINE":
                return [self._spline(e, st)]
            if t in ("TEXT", "ATTRIB"):
                if t == "ATTRIB" and (e.get(70, 0, int) & 1):
                    return []
                raw_t = e.get(1, "") or ""
                txt = _unescape(raw_t)
                h = e.get(40, 0.0, float) or self._style_height(e.get(7, "STANDARD")) or 2.5
                ang = e.get(50, 0.0, float)
                deco = {}
                if re.search(r"%%[uU]", raw_t):
                    deco["underline"] = True
                if abs(e.get(51, 0.0, float)) > 1e-6:
                    deco["italic"] = True
                hj, vj = e.get(72, 0, int), e.get(74 if t == "ATTRIB" else 73, 0, int)
                p = (e.get(10, 0.0, float), e.get(20, 0.0, float))
                if hj or vj:
                    p2 = e.get(11, None, float)
                    if p2 is not None:
                        p = (p2, e.get(21, 0.0, float))
                col = {0: 0, 1: 1, 2: 2, 3: 0, 4: 1, 5: 0}.get(hj, 0)
                row = {0: 0, 1: 0, 2: 1, 3: 2}.get(vj, 0)
                if hj == 4:
                    row = 1
                anchor = row * 3 + col + 1
                o = self._mk("text", st, pts=[p], text=txt, height=h, angle=ang, anchor=anchor)
                o.attrs.update(deco)
                return [o]
            if t == "MTEXT":
                body = "".join(v for c_, v in e.tags if c_ == 3) + (e.get(1, "") or "")
                txt = _strip_mtext(body)
                h = e.get(40, 0.0, float) or self._style_height(e.get(7, "STANDARD")) or 2.5
                ang = e.get(50, None, float)
                if ang is None:
                    dx, dy = e.get(11, None, float), e.get(21, 0.0, float)
                    ang = math.degrees(math.atan2(dy, dx)) if dx is not None else 0.0
                att = e.get(71, 1, int)
                anchor = {1: 7, 2: 8, 3: 9, 4: 4, 5: 5, 6: 6, 7: 1, 8: 2, 9: 3}.get(att, 7)
                p = (e.get(10, 0.0, float), e.get(20, 0.0, float))
                return [self._mk("text", st, pts=[p], text=txt, height=h, angle=ang, anchor=anchor)]
            if t in ("SOLID", "TRACE", "3DFACE"):
                ps = []
                for k in range(4):
                    x = e.get(10 + k, None, float)
                    if x is not None:
                        ps.append((x, e.get(20 + k, 0.0, float)))
                if t != "3DFACE" and len(ps) == 4:
                    ps = [ps[0], ps[1], ps[3], ps[2]]
                return [self._mk("line", st, pts=ps + [ps[0]])] if len(ps) >= 3 else []
            if t == "LEADER":
                xs = e.all(10)
                ys = e.all(20)
                return [self._mk("line", st, pts=list(zip(xs, ys)))] if len(xs) >= 2 else []
            if t == "HATCH":
                return self._hatch(e, st)
            if t in ("INSERT", "DIMENSION", "ACAD_TABLE"):
                return self._insert(e, st, depth)
        except Exception as ex:  # 1要素の失敗で全体を止めない
            self.warnings.append("%s: %s" % (t, ex))
        return []

    def _poly_with_bulge(self, pts, bul, closed, st, elev=0.0):
        """bulge 付き折線。単一の円弧のみなら arc として保持、混在は折線化"""
        n = len(pts)
        if n == 2 and abs(bul[0]) > 1e-12 and not closed:
            r = G.bulge_to_arc(pts[0], pts[1], bul[0])
            if r:
                c, rad, a0, a1, ccw = r
                return self._mk("arc", st, center=c, r=rad, a0=a0, a1=a1, ccw=ccw)
        out = []
        m = n if closed else n - 1
        for i in range(m):
            a, b = pts[i], pts[(i + 1) % n]
            if abs(bul[i]) > 1e-12:
                seg = G.bulge_points(a, b, bul[i], self.seg_deg)
            else:
                seg = [tuple(a), tuple(b)]
            out += seg if not out else seg[1:]
        if not out:
            out = [tuple(p) for p in pts]
        if elev:
            out = [(p[0], p[1], elev) for p in out]
        e = self._mk("line", st, pts=out)
        if closed:
            e.attrs["closed"] = True
        return e

    def _spline(self, e, st):
        deg = e.get(71, 3, int)
        knots = e.all(40)
        cx, cy = e.all(10), e.all(20)
        fxp, fyp = e.all(11), e.all(21)
        weights = e.all(41)
        ctrl = list(zip(cx, cy))
        if ctrl and len(knots) >= len(ctrl) + deg + 1:
            pts = _bspline_eval(ctrl, knots, deg, weights if len(weights) == len(ctrl) else None)
        elif len(fxp) >= 2:
            pts = G.catmull_rom(list(zip(fxp, fyp)))
        else:
            pts = ctrl
        return self._mk("line", st, pts=pts, attrs={"source": "SPLINE"})

    def _hatch(self, e, st):
        out = []
        tags = e.tags
        # 境界パスを順に読む（簡易）
        i = 0
        st = dict(st)
        name = e.get(2, "")
        while i < len(tags):
            c, v = tags[i]
            if c == 92:
                ptype = int(v)
                i += 1
                pts = []
                if ptype & 2:  # ポリライン
                    has_b = closed = False
                    nv = 0
                    bl = []
                    while i < len(tags) and tags[i][0] in (72, 73, 93):
                        if tags[i][0] == 72:
                            has_b = int(tags[i][1]) == 1
                        elif tags[i][0] == 73:
                            closed = int(tags[i][1]) == 1
                        else:
                            nv = int(tags[i][1])
                        i += 1
                    vs = []
                    while len(vs) < nv and i < len(tags):
                        c2, v2 = tags[i]
                        if c2 == 10:
                            vs.append([float(v2), 0.0])
                            bl.append(0.0)
                        elif c2 == 20 and vs:
                            vs[-1][1] = float(v2)
                        elif c2 == 42 and vs:
                            bl[-1] = float(v2)
                        i += 1
                    if i < len(tags) and tags[i][0] == 42 and bl:
                        bl[-1] = float(tags[i][1]); i += 1
                    if vs:
                        out.append(self._poly_with_bulge([tuple(p) for p in vs], bl, True, st))
                else:
                    ne = 0
                    if i < len(tags) and tags[i][0] == 93:
                        ne = int(tags[i][1]); i += 1
                    for _ in range(ne):
                        if i >= len(tags) or tags[i][0] != 72:
                            break
                        et = int(tags[i][1]); i += 1
                        vals = {}
                        while i < len(tags) and tags[i][0] not in (72, 97, 92, 75):
                            vals.setdefault(tags[i][0], []).append(tags[i][1]); i += 1
                        f = lambda k, n=0: float(vals[k][n]) if k in vals and len(vals[k]) > n else 0.0
                        if et == 1:
                            seg = [(f(10), f(20)), (f(11), f(21))]
                        elif et == 2:
                            ccw = int(f(73)) == 1
                            a0, a1 = f(50), f(51)
                            if not ccw:
                                a0, a1 = -a0, -a1
                            seg = G.arc_points((f(10), f(20)), f(40), a0, a1, ccw, self.seg_deg)
                        elif et == 3:
                            rx = math.hypot(f(11), f(21))
                            seg = G.ellipse_points((f(10), f(20)), rx, rx * f(40),
                                                   math.degrees(math.atan2(f(21), f(11))), f(50), f(51),
                                                   int(f(73)) == 1, self.seg_deg)
                        else:
                            xs = [float(x) for x in vals.get(10, [])]
                            ys = [float(y) for y in vals.get(20, [])]
                            seg = list(zip(xs, ys))
                        pts += seg if not pts else seg[1:] if G.dist(pts[-1], seg[0]) < 1e-9 else seg
                    if pts:
                        out.append(self._mk("line", st, pts=pts + [pts[0]]))
                continue
            i += 1
        for o in out:
            o.attrs["hatch"] = name
        return out

    def _insert(self, e, st, depth):
        name = e.get(2)
        if name not in self.blocks:
            return []
        base, ents = self.blocks[name]
        ix, iy = e.get(10, 0.0, float), e.get(20, 0.0, float)
        sx, sy = e.get(41, 1.0, float), e.get(42, 1.0, float)
        rot = e.get(50, 0.0, float)
        if e.type in ("DIMENSION", "ACAD_TABLE"):
            ix = iy = 0.0
            sx = sy = 1.0
            rot = 0.0
        ncol, nrow = e.get(70, 1, int) or 1, e.get(71, 1, int) or 1
        dc, dr = e.get(44, 0.0, float), e.get(45, 0.0, float)
        if e.type in ("DIMENSION", "ACAD_TABLE"):
            ncol = nrow = 1
        parent = {"layer": st["layer"], "color": st["color"], "ltype": st["_ltype_raw"]}
        out = []
        children = []
        for ch in self._iter_entities(ents):
            children += self._convert(ch, parent, depth + 1)
        uniform = abs(abs(sx) - abs(sy)) < 1e-9
        mirror = (sx * sy) < 0
        cr, sr = math.cos(math.radians(rot)), math.sin(math.radians(rot))
        for r_ in range(nrow):
            for c_ in range(ncol):
                ox = c_ * dc
                oy = r_ * dr

                def fn(p, ox=ox, oy=oy):
                    x = (p[0] - base[0]) * sx + ox
                    y = (p[1] - base[1]) * sy + oy
                    return (ix + x * cr - y * sr, iy + x * sr + y * cr)
                for ch in children:
                    cp = _clone(ch)
                    if not uniform and cp.kind in ("circle", "arc", "ellipse"):
                        cp = cp.to_polyline_entity(self.seg_deg)
                    rr = rot + (180.0 if (sx < 0 and sy < 0) else 0.0)
                    if mirror:
                        rr = rot + (0.0 if sx < 0 else 180.0)
                    cp.transform(fn, scale=abs(sx), rot_deg=rr, mirror=mirror)
                    out.append(cp)
        return out


SUPPORTED_TYPES = {"LINE", "POINT", "CIRCLE", "ARC", "ELLIPSE", "LWPOLYLINE", "POLYLINE", "SPLINE", "TEXT", "ATTRIB",
                   "MTEXT", "SOLID", "TRACE", "3DFACE", "LEADER", "HATCH", "INSERT", "DIMENSION", "ACAD_TABLE"}
# 図形ではない・表示に関係しない要素（数えない）
IGNORED_TYPES = {"VERTEX", "SEQEND", "ATTDEF", "VIEWPORT", "_HEADER", "ENDBLK", "BLOCK", "DICTIONARY", "XRECORD",
                 "LAYER_INDEX", "SPATIAL_FILTER", "IDBUFFER"}


def _ent_points(e):
    k = e.kind
    if k in ("circle", "arc", "ellipse") and e.center is not None:
        return [e.center]
    return list(e.pts or [])


def _drop_strays(ents, reader):
    """座標が壊れた要素（NaN・無限大・桁外れ）と、図面本体から極端に離れた要素を除く。
    壊れた DXF では、0,0 や 1e20 の位置に紛れ込んだ要素のせいで図面が点のように小さく見えることがあるため"""
    ok = []
    for e in ents:
        pts = _ent_points(e)
        good = all(all(isinstance(v, (int, float)) and math.isfinite(v) and abs(v) < 1e10 for v in p[:2]) for p in pts)
        if e.kind in ("circle", "arc") and not (math.isfinite(e.r or 0.0) and 0 <= (e.r or 0.0) < 1e10):
            good = False
        if not good or (e.kind != "text" and e.kind != "point" and not pts):
            if pts or e.kind in ("circle", "arc"):
                reader._skip("座標が壊れている要素")
            continue
        ok.append(e)
    if len(ok) < 20:
        return ok
    xs = sorted(_ent_points(e)[0][0] for e in ok if _ent_points(e))
    ys = sorted(_ent_points(e)[0][1] for e in ok if _ent_points(e))
    n = len(xs)
    q1x, q3x, q1y, q3y = xs[n // 20], xs[(19 * n) // 20], ys[n // 20], ys[(19 * n) // 20]
    mx, my = xs[n // 2], ys[n // 2]
    span = max(q3x - q1x, q3y - q1y, 1e-6)
    lim = span * 1000.0                      # 本体（中央90%）の大きさの1000倍より遠いものは迷子とみなす
    far = [e for e in ok if _ent_points(e) and all(abs(p[0] - mx) > lim or abs(p[1] - my) > lim for p in _ent_points(e))]
    if not far or len(far) > max(3, 0.02 * len(ok)):     # 迷子が多いときは図面の一部とみなして残す
        return ok
    fs = set(id(e) for e in far)
    for _ in far:
        reader._skip("図面本体から極端に離れた要素")
    return [e for e in ok if id(e) not in fs]


def _clone(e):
    n = Entity(e.kind)
    for s in Entity.__slots__:
        v = getattr(e, s)
        setattr(n, s, list(v) if isinstance(v, list) else (dict(v) if isinstance(v, dict) else v))
    return n


def _bspline_eval(ctrl, knots, deg, weights=None, n=None):
    n = n or max(16, len(ctrl) * 8)
    k0, k1 = knots[deg], knots[len(ctrl)]
    w = weights or [1.0] * len(ctrl)
    out = []
    for i in range(n + 1):
        u = k0 + (k1 - k0) * i / n
        if u >= k1:
            u = k1 - 1e-10
        # span
        s = deg
        while s < len(ctrl) - 1 and knots[s + 1] <= u:
            s += 1
        d = [(ctrl[j][0] * w[j], ctrl[j][1] * w[j], w[j]) for j in range(s - deg, s + 1)]
        for r in range(1, deg + 1):
            for j in range(deg, r - 1, -1):
                ii = j + s - deg
                den = knots[ii + deg - r + 1] - knots[ii]
                a = 0.0 if den == 0 else (u - knots[ii]) / den
                d[j] = tuple((1 - a) * d[j - 1][q] + a * d[j][q] for q in range(3))
        x, y, ww = d[deg]
        out.append((x / ww, y / ww))
    return out


def read_dxf(path, seg_deg=5.0, include_hidden=False):
    r = DxfReader(seg_deg, include_hidden)
    dw = r.read(path)
    dw.meta["warnings"] = r.warnings
    return dw


def report_text(dw):
    """読み込みの報告（飛ばした要素など）を1行ずつ"""
    rep = dw.meta.get("report") or {}
    lines = []
    for why, n in sorted((rep.get("skipped") or {}).items(), key=lambda x: -x[1]):
        lines.append("取り込まなかった要素: %s %d件" % (why, n))
    if rep.get("ocs"):
        lines.append("押出し方向（OCS）を補正した要素: %d件" % rep["ocs"])
    if rep.get("white"):
        lines.append("白（色番号7＝前景色）の要素 %d件を黒にしました（白い地図の上で見えるように）" % rep["white"])
    if dw.meta.get("warnings"):
        lines.append("読めなかった要素: %d件（%s など）" % (len(dw.meta["warnings"]), dw.meta["warnings"][0][:60]))
    return lines


# ================================================================ 書出し (R12)
class _W(object):
    def __init__(self):
        self.buf = []

    def g(self, code, val):
        if isinstance(val, float):
            val = ("%.6f" % val).rstrip("0").rstrip(".") if abs(val) < 1e15 else repr(val)
            if val in ("-0", ""):
                val = "0"
        self.buf.append("%3d\n%s\n" % (code, val))


def write_dxf(drawing, path, text_style_font="msgothic.ttc", encoding="cp932", seg_deg=5.0):
    w = _W()
    bb = drawing.bbox() or (0, 0, 100, 100)
    # HEADER
    w.g(0, "SECTION"); w.g(2, "HEADER")
    w.g(9, "$ACADVER"); w.g(1, "AC1009")
    w.g(9, "$DWGCODEPAGE"); w.g(3, "ANSI_932" if encoding == "cp932" else "ANSI_1252")
    w.g(9, "$INSBASE"); w.g(10, 0.0); w.g(20, 0.0); w.g(30, 0.0)
    w.g(9, "$EXTMIN"); w.g(10, float(bb[0])); w.g(20, float(bb[1])); w.g(30, 0.0)
    w.g(9, "$EXTMAX"); w.g(10, float(bb[2])); w.g(20, float(bb[3])); w.g(30, 0.0)
    w.g(9, "$LIMMIN"); w.g(10, float(bb[0])); w.g(20, float(bb[1]))
    w.g(9, "$LIMMAX"); w.g(10, float(bb[2])); w.g(20, float(bb[3]))
    w.g(9, "$LTSCALE"); w.g(40, float(drawing.meta.get("ltscale", 1.0)))
    w.g(9, "$PDMODE"); w.g(70, 3)       # 点を × で表示（既定の「点」は CAD で見えにくいため）
    w.g(9, "$PDSIZE"); w.g(40, 0.0)
    if drawing.meta.get("insunits") not in (None, ""):
        w.g(9, "$INSUNITS"); w.g(70, int(drawing.meta["insunits"]))   # 4=mm, 6=m（読み込み時の単位判定に使う）
    w.g(0, "ENDSEC")
    # TABLES
    used_lt = ["continuous"]
    for e in drawing.entities:
        if e.linetype and e.linetype not in used_lt and e.linetype in LINETYPE_PITCH:
            used_lt.append(e.linetype)
    layers, seen = [], set()
    for nm in ["0"] + list(drawing.layers) + [e.layer for e in drawing.entities]:
        k = _sanitize_layer(nm).upper()
        if k not in seen:
            seen.add(k)
            layers.append(nm)
    w.g(0, "SECTION"); w.g(2, "TABLES")
    w.g(0, "TABLE"); w.g(2, "LTYPE"); w.g(70, len(used_lt))
    for lt in used_lt:
        pitch = LINETYPE_PITCH.get(lt, [])
        w.g(0, "LTYPE"); w.g(2, dxf_ltype_name(lt)); w.g(70, 0)
        w.g(3, lt); w.g(72, 65); w.g(73, len(pitch)); w.g(40, float(sum(pitch)))
        for k, v in enumerate(pitch):
            w.g(49, float(v if k % 2 == 0 else -v))
    w.g(0, "ENDTAB")
    w.g(0, "TABLE"); w.g(2, "LAYER"); w.g(70, len(layers))
    for nm in layers:
        col = drawing.layer_color.get(nm)
        w.g(0, "LAYER"); w.g(2, _sanitize_layer(nm)); w.g(70, 0)
        w.g(62, _aci(col) if col else 7); w.g(6, "CONTINUOUS")
    w.g(0, "ENDTAB")
    w.g(0, "TABLE"); w.g(2, "STYLE"); w.g(70, 1)
    w.g(0, "STYLE"); w.g(2, "STANDARD"); w.g(70, 0); w.g(40, 0.0); w.g(41, 1.0); w.g(50, 0.0)
    w.g(71, 0); w.g(42, 2.5); w.g(3, text_style_font); w.g(4, "")
    w.g(0, "ENDTAB")
    w.g(0, "ENDSEC")
    # BLOCKS（空）
    w.g(0, "SECTION"); w.g(2, "BLOCKS"); w.g(0, "ENDSEC")
    # ENTITIES
    w.g(0, "SECTION"); w.g(2, "ENTITIES")
    for e in drawing.entities:
        _write_entity(w, e, seg_deg)
    w.g(0, "ENDSEC")
    w.g(0, "EOF")
    data = "".join(w.buf)
    with open(path, "wb") as f:
        f.write(data.encode(encoding, errors="replace"))
    return path


def _aci(rgb):
    """色 → AutoCAD の色番号。黒と白は 7（背景が白なら黒、黒なら白で表示される色）にする。
    黒を近い灰色（250番など）にすると、黒背景の CAD で見えなくなるため"""
    if rgb is None:
        return 7
    r, g, b = rgb[:3]
    if max(r, g, b) <= 40 or min(r, g, b) >= 235:
        return 7
    return rgb_to_aci(rgb)


def _sanitize_layer(nm):
    nm = str(nm) if nm not in (None, "") else "0"
    return re.sub(r'[<>/\\":;?*|=,`]', "_", nm)


def _common(w, e):
    w.g(8, _sanitize_layer(e.layer))
    if e.linetype and e.linetype != "continuous" and e.linetype in LINETYPE_PITCH:
        w.g(6, dxf_ltype_name(e.linetype))
    w.g(62, _aci(e.color))


def _write_entity(w, e, seg_deg):
    k = e.kind
    if k == "fill":           # 塗りつぶしの面 → 三角形の SOLID
        from .fillgeom import triangulate
        for part in (e.attrs.get("parts") or [e.pts]):
            for tri in triangulate(part):
                t = Entity("solid", pts=list(tri), layer=e.layer, color=e.color, width=0.0)
                _write_entity(w, t, seg_deg)
        return
    if k == "solid":          # 塗りつぶし（三角形・四角形）。R12 の SOLID は 1,2,4,3 の順
        pts = list(e.pts)[:4]
        if len(pts) < 3:
            return
        p1, p2, p3 = pts[0], pts[1], pts[2]
        p4 = pts[3] if len(pts) > 3 else p3
        w.g(0, "SOLID"); _common(w, e)
        for code, p in ((10, p1), (11, p2), (12, p4), (13, p3)):
            w.g(code, float(p[0])); w.g(code + 10, float(p[1])); w.g(code + 20, 0.0)
        return
    if k == "line":
        pts = e.pts
        if len(pts) < 2:
            return
        closed = bool(e.attrs.get("closed")) or e.closed
        is3d = any(len(p) > 2 and p[2] not in (None, 0.0) for p in pts)
        if len(pts) == 2 and not closed:
            w.g(0, "LINE"); _common(w, e)
            p1, p2 = pts
            w.g(10, float(p1[0])); w.g(20, float(p1[1])); w.g(30, float(p1[2]) if len(p1) > 2 and p1[2] is not None else 0.0)
            w.g(11, float(p2[0])); w.g(21, float(p2[1])); w.g(31, float(p2[2]) if len(p2) > 2 and p2[2] is not None else 0.0)
            return
        if closed and G.dist(pts[0], pts[-1]) < 1e-9:
            pts = pts[:-1]
        w.g(0, "POLYLINE"); _common(w, e); w.g(66, 1)
        w.g(10, 0.0); w.g(20, 0.0); w.g(30, 0.0)
        w.g(70, (1 if closed else 0) | (8 if is3d else 0))
        for p in pts:
            w.g(0, "VERTEX"); w.g(8, _sanitize_layer(e.layer))
            w.g(10, float(p[0])); w.g(20, float(p[1]))
            w.g(30, float(p[2]) if is3d and len(p) > 2 and p[2] is not None else 0.0)
            if is3d:
                w.g(70, 32)
        w.g(0, "SEQEND"); w.g(8, _sanitize_layer(e.layer))
        return
    if k == "circle":
        w.g(0, "CIRCLE"); _common(w, e)
        w.g(10, float(e.center[0])); w.g(20, float(e.center[1])); w.g(30, 0.0); w.g(40, float(e.r))
        return
    if k == "arc":
        a0, a1 = (e.a0, e.a1) if e.ccw else (e.a1, e.a0)
        w.g(0, "ARC"); _common(w, e)
        w.g(10, float(e.center[0])); w.g(20, float(e.center[1])); w.g(30, 0.0); w.g(40, float(e.r))
        w.g(50, float(G.norm_deg(a0))); w.g(51, float(G.norm_deg(a1)))
        return
    if k in ("ellipse", "spline"):
        _write_entity(w, e.to_polyline_entity(seg_deg), seg_deg)
        return
    if k == "text":
        if not e.text:
            return
        p = e.pts[0]
        lines = str(e.text).split("\n")
        for li, line in enumerate(lines):
            # 複数行は下方向へずらす
            off = G.polar((0, 0), li * e.height * 1.5, e.angle - 90)
            q = (p[0] + off[0], p[1] + off[1])
            w.g(0, "TEXT"); _common(w, e)
            w.g(10, float(q[0])); w.g(20, float(q[1])); w.g(30, 0.0)
            # 下線は %%u（AutoCAD の TEXT の制御コード）、斜体は傾斜角 15°。太字は TEXT では表せない
            w.g(40, float(e.height)); w.g(1, ("%%u" + line) if e.attrs.get("underline") else line)
            if e.angle:
                w.g(50, float(e.angle))
            if e.attrs.get("italic"):
                w.g(51, 15.0)
            col = (e.anchor - 1) % 3
            row = (e.anchor - 1) // 3
            if col or row:
                w.g(72, col)
                w.g(11, float(q[0])); w.g(21, float(q[1])); w.g(31, 0.0)
                w.g(73, {0: 1, 1: 2, 2: 3}[row])
        return
    if k == "point":
        p = e.pts[0]
        w.g(0, "POINT"); _common(w, e)
        w.g(10, float(p[0])); w.g(20, float(p[1])); w.g(30, float(p[2]) if len(p) > 2 and p[2] is not None else 0.0)
