# -*- coding: utf-8 -*-
"""
FG CAD Studio - CAD へ渡す前の点検・整形（ソフト間の受け渡しの安全措置）

書き出す直前に、CAD ソフトで開けない・崩れる原因になるものを直す。
- 座標が壊れた要素（NaN・無限大）を除く
- 折線の重複点・長さ 0 の線・半径 0 の円を除く
- 楕円・スプラインは短い線の連続（折線）にする（DXF R12・SXF には無い図形のため）
- 頂点の多すぎる折線を分ける
- 文字：空の文字を除く、制御文字・改行を整える、Shift_JIS にない文字を置き換える、高さ 0 を直す
- レイヤ名：CAD で使えない記号を置き換え、大文字小文字だけ違う名前をまとめる
- 線種：定義の無い線種は実線にする
"""
import math
import re

from . import geom as G
from .cadmodel import LINETYPE_PITCH

MAX_VERTS = 30000
# Shift_JIS（cp932）に無いが、よく使う文字 → 置き換え先
CP932_MAP = {"\u2212": "\uff0d", "\u301c": "\uff5e", "\u2016": "\u2225", "\u00a2": "\uffe0", "\u00a3": "\uffe1",
             "\u00ac": "\uffe2", "\u2014": "\u2015", "\u00a0": " ", "\u2013": "-", "\u2010": "-", "\u2011": "-",
             "\u00b2": "2", "\u00b3": "3", "\u00b9": "1", "\u2070": "0", "\u00bd": "1/2", "\u00bc": "1/4",
             "\u00be": "3/4", "\u2103": "\u2103", "\u33a1": "m2", "\u33a5": "m3", "\u00d8": "\u03c6", "\u2300": "\u03c6"}
BAD_LAYER = re.compile(r'[<>/\\":;?*|=,`\x00-\x1f]')


def _finite(p):
    return all(isinstance(v, (int, float)) and math.isfinite(v) for v in p[:2])


def _fix_text(t, report, encoding="cp932"):
    t = str(t).replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    t = "".join(ch for ch in t if ch == "\n" or ord(ch) >= 32)
    out = []
    for ch in t:
        ch2 = CP932_MAP.get(ch, ch)
        try:
            ch2.encode(encoding)
        except UnicodeEncodeError:
            report["文字を置き換え（Shift_JISに無い文字→?）"] = report.get("文字を置き換え（Shift_JISに無い文字→?）", 0) + 1
            ch2 = "?"
        if ch2 != ch and ch2 != "?":
            report["文字を置き換え（Shift_JISに近い文字へ）"] = report.get("文字を置き換え（Shift_JISに近い文字へ）", 0) + 1
        out.append(ch2)
    return "".join(out).strip("\n")


def layer_name(nm):
    nm = str(nm).strip() if nm not in (None, "") else "0"
    nm = BAD_LAYER.sub("_", nm)
    return nm[:255] or "0"


def prepare(dw, encoding="cp932", seg_deg=5.0, explode=("ellipse", "spline")):
    """Drawing を CAD 向けに整える（その場で書き換える）→ {直したこと: 件数}"""
    rep = {}

    def add(k, n=1):
        rep[k] = rep.get(k, 0) + n
    heights = sorted(e.height for e in dw.entities if e.kind == "text" and e.height and e.height > 0)
    h_def = heights[len(heights) // 2] if heights else 2.5
    # レイヤ名（大文字小文字だけ違う名前は1つに）
    canon = {}
    for nm in list(dw.layers) + [e.layer for e in dw.entities]:
        s = layer_name(nm)
        canon.setdefault(s.upper(), s)
    lmap = {}
    for nm in set(list(dw.layers) + [e.layer for e in dw.entities]):
        s = layer_name(nm)
        lmap[nm] = canon[s.upper()]
        if lmap[nm] != nm:
            add("レイヤ名を直した")
    out = []
    for e in dw.entities:
        e.layer = lmap.get(e.layer, layer_name(e.layer))
        if e.linetype and e.linetype not in LINETYPE_PITCH and e.linetype != "continuous":
            e.linetype = "continuous"
            add("定義の無い線種を実線に")
        k = e.kind
        if k in explode:
            e = e.to_polyline_entity(seg_deg)
            add("楕円・スプラインを折線に")
            k = "line"
        if k in ("circle", "arc"):
            if e.center is None or not _finite(e.center) or not (e.r and math.isfinite(e.r) and e.r > 0):
                add("半径0・座標が壊れた円を除いた")
                continue
            if k == "arc" and abs(G.norm_deg(e.a1 - e.a0)) < 1e-9:
                add("長さ0の円弧を除いた")
                continue
            out.append(e)
            continue
        if k == "text":
            if not e.pts or not _finite(e.pts[0]):
                add("座標が壊れた文字を除いた")
                continue
            t = _fix_text(e.text or "", rep, encoding)
            if not t.strip():
                add("空の文字を除いた")
                continue
            e.text = t
            if not (e.height and math.isfinite(e.height) and e.height > 0):
                e.height = h_def
                add("高さ0の文字を直した")
            if not math.isfinite(e.angle or 0.0):
                e.angle = 0.0
            out.append(e)
            continue
        if k == "fill":
            if len(e.pts or []) >= 3 and all(_finite(p) for r in (e.attrs.get("rings") or [e.pts]) for p in r):
                out.append(e)
            else:
                add("壊れた塗りつぶしを除いた")
            continue
        if k == "solid":
            if len(e.pts or []) >= 3 and all(_finite(p) for p in e.pts):
                out.append(e)
            else:
                add("壊れた塗りつぶしを除いた")
            continue
        if k == "point":
            if e.pts and _finite(e.pts[0]):
                out.append(e)
            else:
                add("座標が壊れた点を除いた")
            continue
        # 折線
        pts = [p for p in (e.pts or []) if _finite(p)]
        if len(pts) != len(e.pts or []):
            add("壊れた頂点を除いた")
        clean = []
        for p in pts:
            if clean and G.dist(clean[-1], p) <= 1e-9 * max(1.0, abs(p[0]), abs(p[1])):
                continue
            clean.append(p)
        if len(clean) < len(pts):
            add("重なった頂点を除いた", len(pts) - len(clean))
        if len(clean) < 2:
            add("長さ0の線を除いた")
            continue
        closed = bool(e.attrs.get("closed")) or e.closed
        if len(clean) == 2 and closed:
            e.attrs["closed"] = False
            e.closed = False
        e.pts = clean
        if len(clean) > MAX_VERTS:
            add("頂点の多すぎる線を分けた")
            for i in range(0, len(clean) - 1, MAX_VERTS - 1):
                part = e.to_polyline_entity(seg_deg)
                part.pts = clean[i:i + MAX_VERTS]
                part.attrs["closed"] = False
                part.closed = False
                if len(part.pts) >= 2:
                    out.append(part)
            continue
        out.append(e)
    dw.entities = out
    # レイヤ表（使っている名前を、重複なく）
    seen, layers = set(), []
    for nm in [lmap.get(n, layer_name(n)) for n in dw.layers] + [e.layer for e in out]:
        if nm.upper() not in seen:
            seen.add(nm.upper())
            layers.append(nm)
    col = {}
    for nm, c in dw.layer_color.items():
        col.setdefault(lmap.get(nm, layer_name(nm)), c)
    dw.layers = layers
    dw.layer_color = col
    return rep


def summary(rep):
    return ["%s: %d件" % (k, v) for k, v in sorted(rep.items(), key=lambda x: -x[1])]


def prepare_list(ents, encoding="cp932", rep=None):
    """要素のリストを整える → (整えたリスト, 直したこと)"""
    from .cadmodel import Drawing
    dw = Drawing()
    for e in ents:
        dw.add(e)
    r = prepare(dw, encoding)
    if rep is not None:
        for k, v in r.items():
            rep[k] = rep.get(k, 0) + v
    return dw.entities, r
