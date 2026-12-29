# -*- coding: utf-8 -*-
"""
FG CAD Studio - CADレイヤの表示順（上ほど手前）

表示順は「データ単位（作図データ・取込データ）× CADレイヤ」の並び。同じデータ単位のCADレイヤも、
ほかのデータ単位のCADレイヤをはさんで分けて並べられる（書き込み先 → 取り込み → 書き込み など）。

・CAD出力：表示順どおりに要素を書く（下のものから先に書き、上のものほど後＝手前）
・キャンバス：QGIS はレイヤ（データ単位 × 線・点・文字・面）ごとに描くので、
  　1つのレイヤの中は表示順どおり（描画順の指定）、レイヤどうしはいちばん上のCADレイヤの順に並べる。
  　1つのレイヤのCADレイヤが、別のデータ単位のCADレイヤをはさんで分かれているときは、キャンバスでは近い形になる。
・文字は QGIS のラベルなので、キャンバスではいつも線・面の上に出る（CAD出力では表示順どおり）

記録：平面図はプロジェクト（fg_cad_studio/layer_order）、断面図は _sections/sections.json の order
"""
from qgis.core import QgsProject, QgsFeatureRequest

SEP = "\t"
# 同じ順位のときのレイヤの重ね方（小さいほど上）
KIND_TIE = {"text": 0, "point": 1, "point3d": 1, "line3d": 2, "line": 3, "poly3d": 4, "fill": 5}
BOTTOM = 10 ** 6


def okey(st, name):
    return "%s%s%s" % (st.prefix, SEP, name)


def split_key(k):
    p, _, n = k.partition(SEP)
    return p, n


def _q(name):
    return "'%s'" % str(name).replace("'", "''")


# ------------------------------------------------ 記録
def load(plugin, section=None):
    if section is None:
        v, _ok = QgsProject.instance().readEntry("fg_cad_studio", "layer_order", "")
        return [x for x in (v or "").split("\n") if x]
    try:
        return [x for x in plugin.sections._entry(section).get("order", []) if x]
    except Exception:
        return []


def save(plugin, keys, section=None):
    keys = [k for k in keys if k]
    if section is None:
        QgsProject.instance().writeEntry("fg_cad_studio", "layer_order", "\n".join(keys))
    else:
        plugin.sections._update_entry(section, order=keys)


def full_order(saved, present):
    """保存した並び ＋ まだ並びに無いCADレイヤ（いちばん上に足す）→ 表示する並び"""
    ps = set(present)
    ss = set(saved)
    return [k for k in present if k not in ss] + [k for k in saved if k in ps]


def ranks(order):
    return dict((k, i) for i, k in enumerate(order))


def rename_key(plugin, section, st, old, new, dest=None):
    """CADレイヤ名の変更・作図データへの移動を並びに反映する"""
    keys = load(plugin, section)
    if not keys:
        return
    ok = okey(st, old)
    nk = okey(dest if dest is not None else st, new)
    if ok not in keys:
        return
    if nk in keys:
        keys = [k for k in keys if k != ok]
    else:
        keys = [nk if k == ok else k for k in keys]
    save(plugin, keys, section)


# ------------------------------------------------ キャンバス
def layer_names(lyr):
    i = lyr.fields().indexOf("cad_layer")
    if i < 0:
        return []
    try:
        return [str(v) for v in lyr.dataProvider().uniqueValues(i) if v is not None and str(v) != "NULL"]
    except Exception:
        return []


def apply_renderer(lyr, st, rk):
    """1つのレイヤの中の描画順を表示順に（下のCADレイヤから先に描く。並びに無いものはいちばん上）"""
    try:
        rend = lyr.renderer()
        if rend is None:
            return
        pre = st.prefix + SEP
        pairs = [(split_key(k)[1], r) for k, r in rk.items() if k.startswith(pre)]
        if not pairs:
            if rend.orderByEnabled():
                rend.setOrderByEnabled(False)
                lyr.triggerRepaint()
            return
        expr = "CASE " + " ".join('WHEN "cad_layer" = %s THEN %d' % (_q(n), r) for n, r in pairs) + " ELSE -1 END"
        ob = QgsFeatureRequest.OrderBy([QgsFeatureRequest.OrderByClause(expr, False)])
        rend.setOrderBy(ob)
        rend.setOrderByEnabled(True)
        lyr.triggerRepaint()
    except Exception:
        pass


def layer_key(lyr, st, rk):
    """レイヤの重ね順のキー（小さいほど上）：レイヤにあるCADレイヤのいちばん上の順位"""
    rs = [rk.get(okey(st, n), -1) for n in layer_names(lyr)]
    top = min(rs) if rs else BOTTOM
    return (top, KIND_TIE.get(lyr.customProperty("fgcad/kind") or "", 9))


def sort_layers(pairs, rk):
    """[(レイヤ, データ単位)] → 上から順のレイヤ"""
    keyed = [(layer_key(l, st, rk), i, l) for i, (l, st) in enumerate(pairs)]
    keyed.sort(key=lambda x: (x[0], x[1]))
    return [l for _k, _i, l in keyed]


def apply_plan(stores, rk):
    """平面図：各レイヤの描画順と、レイヤパネル（FG CAD グループ）の並びを表示順に"""
    pairs = []
    for st in stores:
        try:
            for l in st.all_layers():
                pairs.append((l, st))
        except RuntimeError:
            continue
    for l, st in pairs:
        apply_renderer(l, st, rk)
    keys = dict((l.id(), layer_key(l, st, rk)) for l, st in pairs)
    root = QgsProject.instance().layerTreeRoot()
    groups = []
    for st in stores:
        nm = (getattr(st, "group_path", None) or ["FG CAD"])[0]
        g = root.findGroup(nm)
        if g is not None and g not in groups:
            groups.append(g)
    for g in groups:
        _order_group(g, keys)


def _order_group(g, keys):
    """グループの子の並びを keys の順に（並びに関係しないものは元の位置のまま）→ 子のいちばん上のキー"""
    from qgis.core import QgsLayerTree
    children = list(g.children())
    ck = []
    for c in children:
        if QgsLayerTree.isGroup(c):
            ck.append(_order_group(c, keys))
        elif QgsLayerTree.isLayer(c):
            ck.append(keys.get(c.layerId()))
        else:
            ck.append(None)
    slots = [i for i, k in enumerate(ck) if k is not None]
    if len(slots) > 1:
        ranked = sorted(slots, key=lambda i: (ck[i], i))
        if ranked != slots:
            new = list(children)
            for s, i in zip(slots, ranked):
                new[s] = children[i]
            # 複製を後ろに足してから元を外す（レイヤはプロジェクトに残る）
            n = len(children)
            for c in new:
                g.addChildNode(c.clone())
            g.removeChildren(0, n)
    vals = [k for k in ck if k is not None]
    return min(vals) if vals else None
