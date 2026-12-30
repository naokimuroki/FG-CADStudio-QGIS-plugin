# -*- coding: utf-8 -*-
"""
FG CAD Studio - QGISレイヤ ⇔ CAD中立モデル（Drawing）の変換
"""
import json
import math

from qgis.core import (QgsGeometry, QgsPointXY, QgsPoint, QgsLineString, QgsWkbTypes, QgsVectorLayer,
                       QgsCoordinateTransform, QgsProject, QgsFeatureRequest, QgsRenderContext,
                       QgsExpressionContext, QgsExpressionContextUtils, QgsUnitTypes, QgsRectangle)

from .core import geom as G
from .core.cadmodel import Entity, Drawing, hex_to_rgb, rgb_to_hex
from .tools import geom_parts, geom_z_points, pts_to_geom
from . import compat as CP


def _parse_params(v):
    try:
        return json.loads(v) if v else {}
    except Exception:
        return {}


def _symbol_style(lyr, feat, rctx, renderer):
    """一般レイヤの描画色・線幅(mm)"""
    try:
        sym = renderer.symbolForFeature(feat, rctx)
    except Exception:
        sym = None
    if sym is None:
        return None
    col = sym.color()
    width = 0.25
    try:
        sl = sym.symbolLayer(0)
        if hasattr(sl, "strokeColor") and lyr.geometryType() == CP.GT_POLY:
            if sl.strokeColor().alpha() > 0:
                col = sl.strokeColor()
        if hasattr(sl, "strokeWidth") and lyr.geometryType() == CP.GT_POLY:
            width = sl.strokeWidth() or 0.25
        elif hasattr(sym, "width"):
            width = sym.width()
    except Exception:
        pass
    return (col.red(), col.green(), col.blue()), width


def layer_to_entities(lyr, tr=None, fn=None, request=None, clip=None, use_z=False, layer_name=None,
                      scale_factor=1.0, rot_deg=0.0, layer_field=None, keep_attrs=False):
    """QgsVectorLayer → [Entity]

    tr: レイヤCRS→出力CRS の変換, fn: 出力座標への追加変換 (x,y)->(x,y)（相似変換を想定）
    clip: 出力CRSでのクリップ用 QgsGeometry
    scale_factor/rot_deg: fn の縮尺・回転（円弧や文字高さの換算用）
    """
    out = []
    kind = lyr.customProperty("fgcad/kind")
    req = request or QgsFeatureRequest()
    renderer = None
    rctx = None
    if kind is None:
        renderer = lyr.renderer().clone() if lyr.renderer() else None
        rctx = QgsRenderContext()
        ec = QgsExpressionContext()
        ec.appendScopes(QgsExpressionContextUtils.globalProjectLayerScopes(lyr))
        rctx.setExpressionContext(ec)
        if renderer:
            renderer.startRender(rctx, lyr.fields())
    f_ = fn or (lambda p: (p[0], p[1]))
    marks = []
    try:
        for feat in lyr.getFeatures(req):
            g = QgsGeometry(feat.geometry())
            if g.isEmpty():
                continue
            if tr is not None:
                try:
                    g.transform(tr)
                except Exception:
                    continue
            if clip is not None:
                if not g.intersects(clip):
                    continue
                exact_inside = clip.contains(g)
                if not exact_inside and QgsWkbTypes.geometryType(g.wkbType()) != CP.GT_POINT:
                    g = g.intersection(clip)
                    if g.isEmpty():
                        continue
            else:
                exact_inside = True
            attrs = dict(zip(lyr.fields().names(), feat.attributes()))
            if kind is not None:
                st = dict(layer=str(attrs.get("cad_layer") or "0"),
                          color=hex_to_rgb(attrs.get("color") or "#000000"),
                          linetype=attrs.get("linetype") or "continuous",
                          width=float(attrs.get("width") or 0.25))
            else:
                ss = _symbol_style(lyr, feat, rctx, renderer) if renderer else None
                st = dict(layer=layer_name or lyr.name(), color=ss[0] if ss else (0, 0, 0),
                          linetype="continuous", width=float(ss[1]) if ss else 0.25)
            if layer_name:
                st["layer"] = layer_name if kind is None else st["layer"]
            if layer_field and kind is None:
                v = attrs.get(layer_field)
                st["layer"] = _layer_value(v) or st["layer"]
            if keep_attrs and kind is None:
                marks.append((len(out), attrs_note(lyr, attrs)))
            if kind == "text":
                p = g.asPoint()
                q = f_((p.x(), p.y()))
                h = float(attrs.get("height") or 2.5) * scale_factor
                te = Entity("text", pts=[q], text=attrs.get("text") or "", height=h,
                            angle=G.norm_deg(float(attrs.get("angle") or 0.0) + rot_deg),
                            anchor=int(attrs.get("anchor") or 1), font=attrs.get("font") or "MS ゴシック",
                            layer=st["layer"], color=st["color"])
                for k_ in ("bold", "italic", "underline"):          # 太字・斜体・下線
                    if attrs.get(k_) == 1:
                        te.attrs[k_] = True
                out.append(te)
                continue
            gt = QgsWkbTypes.geometryType(g.wkbType())
            if gt == CP.GT_POINT:
                pts = g.asMultiPoint() if g.isMultipart() else [g.asPoint()]
                zs = geom_z_points(g) if use_z else None
                for i, p in enumerate(pts):
                    q = f_((p.x(), p.y()))
                    if use_z and zs and zs[i] and zs[i][0][2] is not None:
                        q = q + (zs[i][0][2],)
                    out.append(Entity("point", pts=[q], marker=int(attrs.get("marker") or 1) if kind else 1,
                                      layer=st["layer"], color=st["color"]))
                continue
            prm = _parse_params(attrs.get("params")) if kind else {}
            if kind == "fill":
                out.extend(fill_entities(g, attrs, prm, st, f_, scale_factor, rot_deg))
                continue
            ptype = prm.get("type")
            if ptype in ("circle", "arc", "ellipse") and exact_inside and tr is None:
                c = f_(tuple(prm["c"]))
                if ptype == "circle":
                    out.append(Entity("circle", center=c, r=prm["r"] * scale_factor, **st))
                    continue
                if ptype == "arc":
                    out.append(Entity("arc", center=c, r=prm["r"] * scale_factor,
                                      a0=G.norm_deg(prm["a0"] + rot_deg), a1=G.norm_deg(prm["a1"] + rot_deg),
                                      ccw=bool(prm.get("ccw", True)), **st))
                    continue
                out.append(Entity("ellipse", center=c, rx=prm["rx"] * scale_factor, ry=prm["ry"] * scale_factor,
                                  rot=prm.get("rot", 0) + rot_deg, a0=0, a1=0, **st))
                continue
            if use_z and QgsWkbTypes.hasZ(g.wkbType()):
                for part in geom_z_points(g):
                    pts = [f_((p[0], p[1])) + ((p[2] if p[2] is not None else 0.0),) for p in part]
                    if len(pts) >= 2:
                        out.append(Entity("line", pts=pts, **st))
                continue
            for pts, closed in geom_parts(g):
                pts = [f_(p) for p in pts]
                if len(pts) >= 2:
                    e = Entity("line", pts=pts, **st)
                    if gt == CP.GT_POLY:
                        e.attrs["closed"] = False
                    out.append(e)
    finally:
        if renderer:
            renderer.stopRender(rctx)
    # 地物ごとの元の属性（note）を、その地物から作った要素に付ける
    for i, (n0, note) in enumerate(marks):
        n1 = marks[i + 1][0] if i + 1 < len(marks) else len(out)
        for e in out[n0:n1]:
            e.attrs["note"] = note
    return out


def _hole_free_parts(g):
    """穴のある多角形を、縦の帯で切って穴の無い多角形に分ける → [外周の点列]"""
    out = []
    polys = g.asMultiPolygon() if g.isMultipart() else [g.asPolygon()]
    for poly in polys:
        if not poly:
            continue
        if len(poly) == 1:
            out.append([(q.x(), q.y()) for q in poly[0]])
            continue
        pg = QgsGeometry.fromPolygonXY(poly)
        bb = pg.boundingBox()
        xs = sorted(set([bb.xMinimum(), bb.xMaximum()] + [q.x() for r in poly[1:] for q in r]))
        for x0, x1 in zip(xs, xs[1:]):
            if x1 - x0 <= 1e-12:
                continue
            strip = QgsGeometry.fromRect(QgsRectangle(x0, bb.yMinimum() - 1, x1, bb.yMaximum() + 1))
            piece = pg.intersection(strip)
            if piece.isEmpty():
                continue
            for part in (piece.asGeometryCollection() if piece.isMultipart() or
                         QgsWkbTypes.geometryType(piece.wkbType()) != CP.GT_POLY else [piece]):
                if QgsWkbTypes.geometryType(part.wkbType()) != CP.GT_POLY:
                    continue
                for pp in (part.asMultiPolygon() if part.isMultipart() else [part.asPolygon()]):
                    if pp:
                        out.append([(q.x(), q.y()) for q in pp[0]])
    return out


def fill_entities(g, attrs, prm, st, f_=None, scale_factor=1.0, rot_deg=0.0):
    """面 → CAD の要素。ハッチ着色は平行線、塗りつぶしは三角形の塗りつぶし（DXF の SOLID）"""
    from .core.fillgeom import hatch_lines
    f_ = f_ or (lambda p: (p[0], p[1]))
    out = []
    kind = attrs.get("kind") or "hatch"
    polys = g.asMultiPolygon() if g.isMultipart() else [g.asPolygon()]
    sty = dict(st)
    if kind == "hatch":
        dist = float(prm.get("dist") or 1.0)
        ang = float(prm.get("angle") or 45.0)
        for poly in polys:
            rings = [[(q.x(), q.y()) for q in r] for r in poly]
            for ln in hatch_lines(rings, dist, ang):
                out.append(Entity("line", pts=[f_(p) for p in ln], **sty))
        return out
    sty["width"] = 0.0
    for poly in polys:
        if not poly:
            continue
        pg = QgsGeometry.fromPolygonXY(poly)
        rings = [[f_((q.x(), q.y())) for q in r] for r in poly]
        parts = [[f_(p) for p in r] for r in _hole_free_parts(pg)]
        e = Entity("fill", pts=list(rings[0]), **sty)
        e.attrs["rings"] = rings          # 外周＋穴（SFC/P21 で密なハッチ線にするとき）
        e.attrs["parts"] = parts          # 穴の無い多角形に分けたもの（DXF で三角形の SOLID にするとき）
        out.append(e)
    return out


def _layer_value(v):
    if v is None or (hasattr(v, "isNull") and v.isNull()):
        return ""
    return str(v).strip()


def attrs_note(lyr, attrs):
    """元のレイヤの属性 → 作図データの note に入れる JSON（{"_src": レイヤ名, 属性名: 値}）"""
    d = {"_src": lyr.name()}
    for k, v in attrs.items():
        if k in ("fid",):
            continue
        if v is None or (hasattr(v, "isNull") and v.isNull()):
            d[k] = None
        elif isinstance(v, (int, float, str, bool)):
            d[k] = v
        else:
            d[k] = str(v.toString(Qt_ISO) if hasattr(v, "toString") else v)
    return json.dumps(d, ensure_ascii=False, default=str)


try:
    from qgis.PyQt.QtCore import Qt as _Qt
    Qt_ISO = _Qt.ISODate
except Exception:     # pragma: no cover
    Qt_ISO = 1


def label_spec(lyr):
    """表示中のラベルの (式, フォントの大きさ) 。ラベルが無ければ None"""
    try:
        if not lyr.labelsEnabled() or lyr.labeling() is None:
            return None
        pal = lyr.labeling().settings()
        expr = pal.fieldName if pal.isExpression else '"%s"' % pal.fieldName.replace('"', '""')
        return expr if pal.fieldName else None
    except Exception:
        return None


def text_entities(lyr, expr, height, tr=None, request=None, layer_field=None, selected_only=False):
    """属性の値・ラベルを CAD の文字に → [Entity]。
    点は点の右上に、線は長さの中央に、面は面の内側の点に置く。height は地図単位（m）"""
    from qgis.core import QgsExpression
    out = []
    exp = QgsExpression(expr)
    ec = QgsExpressionContext()
    ec.appendScopes(QgsExpressionContextUtils.globalProjectLayerScopes(lyr))
    exp.prepare(ec)
    req = request or QgsFeatureRequest()
    for feat in lyr.getFeatures(req):
        g = QgsGeometry(feat.geometry())
        if g.isEmpty():
            continue
        ec.setFeature(feat)
        v = exp.evaluate(ec)
        t = _layer_value(v)
        if not t:
            continue
        if tr is not None:
            try:
                g.transform(tr)
            except Exception:
                continue
        gt = QgsWkbTypes.geometryType(g.wkbType())
        if gt == CP.GT_POINT:
            p = g.asMultiPoint()[0] if g.isMultipart() else g.asPoint()
            q, anchor = (p.x() + height * 0.4, p.y() + height * 0.4), 1
        elif gt == CP.GT_LINE:
            m = g.interpolate(g.length() / 2.0)
            p = m.asPoint() if not m.isEmpty() else g.centroid().asPoint()
            q, anchor = (p.x(), p.y()), 5
        else:
            p = g.pointOnSurface().asPoint()
            q, anchor = (p.x(), p.y()), 5
        attrs = dict(zip(lyr.fields().names(), feat.attributes()))
        lay = (_layer_value(attrs.get(layer_field)) if layer_field else "") or lyr.name()
        out.append(Entity("text", pts=[q], text=t, height=height, angle=0.0, anchor=anchor,
                          font="MS ゴシック", layer=lay, color=(0, 0, 0)))
    return out


def extra_to_drawing(items, dest_crs, use_z=False, selected_only=False, text_height=2.5, keep_attrs=False, dw=None,
                     rank=None):
    """書き出しで統合するデータ → Drawing
    items: [dict(layer=QgsVectorLayer, cad=bool, name=("keep"|"layer"|"field"|"drawing", 値), text=None|式, store=データ単位)]
    rank: (item, 元のCADレイヤ名) → 表示順の順位（小さいほど手前）。渡すと、下のものから先に書く（手前のものほど後）"""
    dw = dw or Drawing()
    pend = []                      # (順位, 通し番号, 要素)

    def put(it, e, nm):
        if rank is None:
            dw.add(e)
        else:
            pend.append((rank(it, nm), len(pend), e))
    prj = QgsProject.instance()
    for it in items:
        lyr = it["layer"]
        tr = None
        if dest_crs is not None and lyr.crs().isValid() and dest_crs.isValid() and lyr.crs() != dest_crs:
            tr = QgsCoordinateTransform(lyr.crs(), dest_crs, prj)
        req = QgsFeatureRequest()
        if selected_only and lyr.selectedFeatureCount():
            req.setFilterFids(lyr.selectedFeatureIds())
        mode, val = it.get("name") or ("keep", None)
        field = val if mode == "field" else None
        name = val if mode in ("layer", "drawing") else None
        ents = layer_to_entities(lyr, tr=tr, request=req, use_z=use_z, layer_name=name if not it.get("cad") else None,
                                 layer_field=field, keep_attrs=keep_attrs)
        orig = [e.layer for e in ents]
        if it.get("cad") and mode == "drawing":
            for e in ents:
                e.layer = val
        for e, nm in zip(ents, orig):
            put(it, e, nm)
        if it.get("text"):
            req2 = QgsFeatureRequest()
            if selected_only and lyr.selectedFeatureCount():
                req2.setFilterFids(lyr.selectedFeatureIds())
            for e in text_entities(lyr, it["text"], text_height, tr=tr, request=req2, layer_field=field):
                put(it, e, None)
    if pend:
        pend.sort(key=lambda x: (-x[0], x[1]))
        for _r, _i, e in pend:
            dw.add(e)
    return dw


def layers_to_drawing(layers, dest_crs=None, use_z=False, selected_only=False):
    dw = Drawing()
    prj = QgsProject.instance()
    for lyr in layers:
        tr = None
        if dest_crs is not None and lyr.crs().isValid() and dest_crs.isValid() and lyr.crs() != dest_crs:
            tr = QgsCoordinateTransform(lyr.crs(), dest_crs, prj)
        req = QgsFeatureRequest()
        if selected_only and lyr.selectedFeatureCount():
            req.setFilterFids(lyr.selectedFeatureIds())
        for e in layer_to_entities(lyr, tr=tr, request=req, use_z=use_z):
            dw.add(e)
        if lyr.customProperty("fgcad/kind") is None:
            dw.ensure_layer(lyr.name())
    return dw


def drawing_to_store(dw, store, fn=None, z=False, layer_prefix="", text_scale=1.0):
    """Drawing → CadStore（円・円弧は params 付きで保持）"""
    f_ = fn or (lambda p: (p[0], p[1]))
    lines, lines3d, points, texts = [], [], [], []
    for e in dw.entities:
        st = {"cad_layer": layer_prefix + str(e.layer), "color": rgb_to_hex(e.color),
              "linetype": e.linetype or "continuous", "width": float(e.width or 0.25)}
        if e.kind == "text":
            p = f_(e.pts[0])
            texts.append((QgsGeometry.fromPointXY(QgsPointXY(p[0], p[1])),
                          {"cad_layer": st["cad_layer"], "color": st["color"], "text": e.text,
                           "height": e.height * text_scale, "angle": e.angle, "anchor": e.anchor, "font": e.font,
                           "note": e.attrs.get("note"),
                           "bold": 1 if e.attrs.get("bold") else None, "italic": 1 if e.attrs.get("italic") else None,
                           "underline": 1 if e.attrs.get("underline") else None}))
            continue
        if e.kind == "point":
            p = e.pts[0]
            q = f_(p)
            points.append((QgsGeometry.fromPointXY(QgsPointXY(q[0], q[1])),
                           {"cad_layer": st["cad_layer"], "color": st["color"], "marker": e.marker, "size": 2.5,
                            "note": e.attrs.get("note")}))
            continue
        attrs = dict(st)
        attrs["kind"] = e.kind if e.kind in ("circle", "arc", "ellipse") else "line"
        if e.attrs.get("note"):
            attrs["note"] = e.attrs["note"]
        if fn is None and e.kind == "circle":
            attrs["params"] = json.dumps({"type": "circle", "c": list(e.center[:2]), "r": e.r})
        elif fn is None and e.kind == "arc":
            attrs["params"] = json.dumps({"type": "arc", "c": list(e.center[:2]), "r": e.r,
                                          "a0": e.a0, "a1": e.a1, "ccw": bool(e.ccw)})
        elif fn is None and e.kind == "ellipse" and abs(((e.a1 - e.a0) % 360.0)) < 1e-9:
            attrs["params"] = json.dumps({"type": "ellipse", "c": list(e.center[:2]), "rx": e.rx, "ry": e.ry,
                                          "rot": e.rot})
        pts = e.polyline(3.0)
        if e.attrs.get("closed") and pts and G.dist(pts[0], pts[-1]) > 1e-12:
            pts = pts + [pts[0]]
        if len(pts) < 2:
            continue
        has_z = any(len(p) > 2 and p[2] not in (None, 0.0) for p in pts)
        q = [f_(p) + tuple(p[2:3]) for p in pts]
        if z and has_z and "line3d" in store.layers:
            lines3d.append((pts_to_geom(q, z=True), attrs))
        else:
            lines.append((pts_to_geom([p[:2] for p in q]), attrs))
    added = {}
    for k, items in (("line", lines), ("line3d", lines3d), ("point", points), ("text", texts)):
        if items and k in store.layers:
            for i in range(0, len(items), 5000):
                added.setdefault(k, []).extend(store.add_features(k, items[i:i + 5000]))
    ops = [("added", store.layers[k], v) for k, v in added.items()]
    store.push_undo(ops)
    return {k: len(v) for k, v in added.items()}
