# -*- coding: utf-8 -*-
"""
FG CAD Studio - CADレイヤ一覧（入れ物 → CADレイヤ の2階層）

入れ物：作図データ（書き込み先）と、取り込みデータ（取り込んだ図面・外部データ。1回の取り込みごとに1つ）。
CADレイヤ：属性 cad_layer。出力するときの CAD のレイヤになる。
取り込みデータは、位置合わせなどが済んで納得したら「作図データへ移す」で作図データに移す。
"""
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor, QFont
from qgis.PyQt.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QPushButton, QLabel, QTreeWidget,
                                 QTreeWidgetItem, QHeaderView, QAbstractItemView, QMessageBox, QDialog, QFormLayout,
                                 QComboBox, QDoubleSpinBox, QLineEdit, QCheckBox, QDialogButtonBox, QInputDialog)
from qgis.PyQt.QtCore import pyqtSignal
from qgis.PyQt.QtWidgets import QRadioButton, QButtonGroup
from qgis.core import QgsProject, QgsFeatureRequest, QgsFeature, QgsSettings
from qgis.gui import QgsColorButton

from .core.cadmodel import SXF_LINETYPES, SXF_LINETYPE_JA
from . import compat as CP

ROLE_STORE = Qt.UserRole + 1     # 行の入れ物（CadStore）
ROLE_NAME = Qt.UserRole + 2      # CADレイヤ名（入れ物の行は None）
ROLE_DATA = Qt.UserRole + 3      # 色・線種の値


def _q(name):
    return "'%s'" % str(name).replace("'", "''")


def _val(v):
    return None if v is None or (hasattr(v, "isNull") and v.isNull()) else v


def is_own(ctx, st):
    return ctx is not None and st is ctx.store


def container_label(ctx, st):
    if is_own(ctx, st):
        return "作図データ（書き込み先）" if ctx.space == "plan" else "断面図の作図データ（書き込み先）"
    return "取り込み：%s" % st.title


def all_features(lyr, expr=None):
    """非表示（絞り込み）にしているCADレイヤも含めて読む"""
    sub = lyr.subsetString()
    if sub:
        lyr.setSubsetString("")
    try:
        req = QgsFeatureRequest()
        if expr:
            req.setFilterExpression(expr)
        return [QgsFeature(f) for f in lyr.getFeatures(req)]
    finally:
        if sub:
            lyr.setSubsetString(sub)


class StyleDialog(QDialog):
    """1つのCADレイヤの色・線種・線幅を変える"""

    def __init__(self, parent, title, color, lt, width, fills=None):
        """fills: このCADレイヤの面 {"solid": 件数, "hatch": 件数, "alpha": 0-255, "angle": 度, "spacing": mm}"""
        super(StyleDialog, self).__init__(parent)
        self.setWindowTitle("スタイルを変える")
        from .theme import apply as _theme
        _theme(self)
        f = QFormLayout(self)
        lb = QLabel(title)
        lb.setWordWrap(True)
        f.addRow(lb)
        self.color = QgsColorButton()
        self.color.setColor(QColor(color or "#000000"))
        f.addRow("色", self.color)
        self.lt = QComboBox()
        for (n, _), ja in zip(SXF_LINETYPES, SXF_LINETYPE_JA):
            self.lt.addItem(ja, n)
        i = self.lt.findData(lt or "continuous")
        self.lt.setCurrentIndex(max(0, i))
        f.addRow("線種", self.lt)
        self.w = QDoubleSpinBox()
        self.w.setRange(0.0, 10.0)
        self.w.setDecimals(2)
        self.w.setSingleStep(0.05)
        self.w.setSuffix(" mm")
        self.w.setValue(float(width) if width not in (None, "") else 0.25)
        f.addRow("線幅", self.w)
        self.fills = fills or {}
        self.op = self.ang = self.sp = None
        if self.fills.get("solid"):
            self.op_chk = QCheckBox("色塗りの不透明度も変える（%d 面）" % self.fills["solid"])
            self.op = QDoubleSpinBox()
            self.op.setRange(0, 100)
            self.op.setDecimals(0)
            self.op.setSuffix(" %")
            self.op.setValue(round(float(self.fills.get("alpha", 140)) / 2.55))
            self.op.setEnabled(False)
            self.op_chk.toggled.connect(self.op.setEnabled)
            f.addRow(self.op_chk, self.op)
        if self.fills.get("hatch"):
            self.h_chk = QCheckBox("ハッチ着色の角度・間隔も変える（%d 面）" % self.fills["hatch"])
            f.addRow(self.h_chk)
            self.ang = QDoubleSpinBox()
            self.ang.setRange(-360, 360)
            self.ang.setDecimals(1)
            self.ang.setSuffix(" °")
            self.ang.setValue(float(self.fills.get("angle", 45.0)))
            self.sp = QDoubleSpinBox()
            self.sp.setRange(0.05, 100)
            self.sp.setDecimals(2)
            self.sp.setSuffix(" mm（用紙上）")
            self.sp.setValue(float(self.fills.get("spacing", 2.0)))
            for w_ in (self.ang, self.sp):
                w_.setEnabled(False)
                self.h_chk.toggled.connect(w_.setEnabled)
            f.addRow("　角度", self.ang)
            f.addRow("　間隔", self.sp)
        if self.fills:
            note = QLabel("色はこのCADレイヤの線・点・文字・面のすべてに、線幅は線とハッチ着色の線に使います。")
            note.setObjectName("tip")
            note.setWordWrap(True)
            f.addRow(note)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def values(self):
        return self.color.color().name(), self.lt.currentData(), float(self.w.value())

    def fill_values(self):
        """面の設定で変えるもの {"alpha": …, "angle": …, "spacing": …}"""
        out = {}
        if self.op is not None and self.op_chk.isChecked():
            out["alpha"] = int(round(self.op.value() * 2.55))
        if self.ang is not None and self.h_chk.isChecked():
            out["angle"] = float(self.ang.value())
            out["spacing"] = float(self.sp.value())
        return out


class MoveDialog(QDialog):
    """取り込みデータ → 作図データへ移す"""

    def __init__(self, parent, src, dest_label, clashes, n, hidden):
        super(MoveDialog, self).__init__(parent)
        self.setWindowTitle("作図データへ移す")
        from .theme import apply as _theme
        _theme(self)
        v = QVBoxLayout(self)
        msg = QLabel("「%s」の %d 件を、%sへ移します。移したあと、この取り込みデータ（入れ物とファイル）は無くなります。\n"
                     "位置合わせなどが済んでから移してください。" % (src.title, n, dest_label))
        msg.setWordWrap(True)
        v.addWidget(msg)
        self.prefix = QCheckBox("CADレイヤ名の頭に「%s_」を付ける" % src.title)
        self.prefix.setChecked(bool(clashes))
        v.addWidget(self.prefix)
        if clashes:
            c = QLabel("作図データに同じ名前のCADレイヤがあります：%s%s\n頭を付けないと、作図データのCADレイヤと1つになります。" %
                       ("、".join(clashes[:6]), " ほか" if len(clashes) > 6 else ""))
            c.setObjectName("tip")
            c.setWordWrap(True)
            v.addWidget(c)
        self.skip_hidden = QCheckBox("非表示にしているCADレイヤ（%s）は移さずに捨てる" % "、".join(hidden[:6]))
        self.skip_hidden.setVisible(bool(hidden))
        v.addWidget(self.skip_hidden)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("移す")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)


class _OrderTree(QTreeWidget):
    """表示順の一覧：行をつまんで離して並べ替える（入れ子にはしない）"""
    dropped = pyqtSignal()

    def dropEvent(self, ev):
        super(_OrderTree, self).dropEvent(ev)
        self.dropped.emit()


class CadLayerTable(QWidget):
    """入れ物（作図データ・取り込みデータ）ごとの CADレイヤ一覧。
    作図データの行をクリック → そのCADレイヤに書き込む。取り込みデータの行は書き込み先にはならない"""
    COLS = ["表示", "CADレイヤ", "色", "線種", "線幅", "件数"]

    def __init__(self, draw):
        super(CadLayerTable, self).__init__(draw)
        self.draw = draw
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        # 並べ方：入れ物ごと（2階層）／表示順（1列。上ほど手前。つまんで離して並べ替え）
        h = QHBoxLayout()
        h.addWidget(QLabel("並べ方"))
        self.view_grp = QButtonGroup(self)
        self.v_cont = QRadioButton("入れ物ごと")
        self.v_order = QRadioButton("表示順（上ほど手前）")
        self.v_order.setToolTip("CADレイヤを、上ほど手前に描く順に並べます。行をつまんで離すと並べ替えられます。\n"
                                "同じ入れ物のCADレイヤも、ほかの入れ物のCADレイヤをはさんで並べられます"
                                "（書き込み先 → 取り込み → 書き込み など）。CAD出力もこの順になります。")
        for b in (self.v_cont, self.v_order):
            self.view_grp.addButton(b)
            h.addWidget(b)
        h.addStretch(1)
        from .ui_info import InfoButton
        self.info_btn = InfoButton(
            "<b>書き込み先</b>：作図データの行をクリックすると、そのCADレイヤに書き込みます（色・線種・線幅もそのレイヤのもの）。<br>"
            "<b>取り込みデータ</b>：位置合わせなどが済んだら「作図データへ移す」で作図データにします。<br>"
            "<b>表示</b>：チェックを外すと非表示（CAD出力にも含めません）。<br>"
            "<b>表示順</b>：「表示順（上ほど手前）」にすると、行をつまんで離して並べ替えられます。"
            "上ほど手前に描き、CAD出力もこの順になります。入れ物をまたいで並べられます。",
            "CADレイヤ一覧の使い方", tooltip="CADレイヤ一覧の使い方")
        h.addWidget(self.info_btn)
        v.addLayout(h)
        self.order_mode = str(QgsSettings().value("fg_cad_studio/layer_view", "cont")) == "order"
        (self.v_order if self.order_mode else self.v_cont).setChecked(True)
        self.v_order.toggled.connect(self._set_mode)
        self.tree = _OrderTree()
        self.tree.setColumnCount(len(self.COLS))
        self.tree.setHeaderLabels(self.COLS)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.setRootIsDecorated(True)
        self.tree.setIndentation(12)
        hd = self.tree.header()
        hd.setSectionResizeMode(QHeaderView.ResizeToContents)
        hd.setSectionResizeMode(1, QHeaderView.Stretch)
        hd.setStretchLastSection(False)
        self.tree.setMinimumHeight(170)
        self.tree.itemChanged.connect(self._vis_changed)
        self.tree.itemClicked.connect(self._clicked)
        self.tree.currentItemChanged.connect(lambda *a: self._update_buttons())
        self.tree.itemDoubleClicked.connect(self._double)
        self.tree.dropped.connect(self._dropped)
        v.addWidget(self.tree)
        g = QGridLayout()
        g.setSpacing(3)
        self.btn = {}
        specs = [("refresh", "更新", self.refresh, "一覧を読み直す"),
                 ("select", "地物を選択", self.select_feats, "選んだCADレイヤ（または入れ物）の地物を選択"),
                 ("style", "スタイルを変える…", self.change_style,
                  "選んだCADレイヤの地物すべての色・線種・線幅を変える（ひとつ戻すで取り消せます）"),
                 ("rename", "名前を変える…", self.rename, "CADレイヤ名（または取り込みデータの名前）を変える"),
                 ("move", "作図データへ移す…", self.move_to_drawing,
                  "位置合わせなどが済んだ取り込みデータを、作図データへ移す"),
                 ("remove", "取り込みを削除…", self.remove_container, "取り込みデータを入れ物ごと削除")]
        for i, (key, t, fn, tip_) in enumerate(specs):
            b = QPushButton(t)
            b.setObjectName("light")
            b.setToolTip(tip_)
            b.clicked.connect(fn)
            g.addWidget(b, i // 3, i % 3)
            self.btn[key] = b
        v.addLayout(g)
        self._update_buttons()

    # ------------------------------------------------ 入れ物
    def ctx(self):
        return self.draw.ctx or self.draw.ctx_getter()

    def store(self):
        c = self.ctx()
        return c.store if c else None

    def containers(self):
        c = self.ctx()
        if c is None:
            return []
        out = []
        for st in c.edit_stores():
            try:
                st.layers["line"].id()
                out.append(st)
            except (RuntimeError, KeyError):
                continue
        return out

    def _hidden_key(self, st):
        return "hidden_" + st.prefix

    def hidden(self, st):
        v, ok = QgsProject.instance().readEntry("fg_cad_studio", self._hidden_key(st), "")
        return [x for x in v.split("\t") if x] if v else []

    def _apply_hidden(self, st, names):
        QgsProject.instance().writeEntry("fg_cad_studio", self._hidden_key(st), "\t".join(names))
        expr = ""
        if names:
            expr = '"cad_layer" NOT IN (%s)' % ",".join(_q(n) for n in names)
        for lyr in st.all_layers():
            lyr.setSubsetString(expr)
            lyr.triggerRepaint()

    # ------------------------------------------------ 一覧
    def _stats(self, st, own):
        stats = {}
        for lyr in st.all_layers():
            idx = {n: lyr.fields().indexOf(n) for n in ("cad_layer", "color", "linetype", "width")}
            req = QgsFeatureRequest().setFlags(CP.FR_NOGEOM).setSubsetOfAttributes([i for i in idx.values() if i >= 0])
            for f in lyr.getFeatures(req):
                nm = str(_val(f[idx["cad_layer"]]) or "0")
                d = stats.setdefault(nm, {"n": 0, "color": None, "lt": None, "w": None})
                d["n"] += 1
                if d["color"] is None:
                    d["color"] = _val(f[idx["color"]]) if idx["color"] >= 0 else None
                    d["lt"] = _val(f[idx["linetype"]]) if idx["linetype"] >= 0 else None
                    d["w"] = _val(f[idx["width"]]) if idx["width"] >= 0 else None
        for h_ in self.hidden(st):
            stats.setdefault(h_, {"n": None, "color": None, "lt": None, "w": None})
        if own:
            # 覚えているレイヤのスタイル（地物がまだ無いレイヤも一覧に出す）
            for nm, d0 in self.draw.plugin.layer_styles().items():
                d = stats.setdefault(nm, {"n": 0, "color": None, "lt": None, "w": None})
                d["color"], d["lt"], d["w"] = d0.get("color"), d0.get("linetype"), d0.get("width")
            s = self.draw.s
            stats.setdefault(s.layer, {"n": 0, "color": s.color, "lt": s.linetype, "w": s.width})
        return stats

    def refresh(self):
        ctx = self.ctx()
        if ctx is None:
            return
        cur = self.selected()
        lt_ja = dict((n, ja) for (n, _), ja in zip(SXF_LINETYPES, SXF_LINETYPE_JA))
        self.tree.blockSignals(True)
        self.tree.clear()
        self._setup_view()
        if self.order_mode:
            self._fill_order(ctx, lt_ja)
        for st in ([] if self.order_mode else self.containers()):
            own = is_own(ctx, st)
            stats = self._stats(st, own)
            hid = self.hidden(st)
            top = QTreeWidgetItem(self.tree)
            top.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable | CP.ITEM_AUTO_TRISTATE)
            top.setText(1, container_label(ctx, st))
            fnt = QFont(top.font(1))
            fnt.setBold(True)
            top.setFont(1, fnt)
            n_all = sum(d["n"] or 0 for d in stats.values())
            top.setText(5, str(n_all))
            top.setData(0, ROLE_STORE, st)
            top.setData(0, ROLE_NAME, None)
            top.setToolTip(1, "保存先のファイル：%s" % st.gpkg)
            if not own:
                top.setForeground(1, QColor("#4a7c65"))
            for nm in sorted(stats):
                self._leaf(QTreeWidgetItem(top), st, nm, stats[nm], hid, lt_ja)
            if top.childCount() == 0:
                top.setCheckState(0, Qt.Checked)
            top.setExpanded(True)
        self.tree.blockSignals(False)
        self._renderers()
        self.mark_current()
        if cur is not None:
            it = self.item_for(cur[0], cur[1])
            if it is not None:
                self.tree.setCurrentItem(it)
        self._update_buttons()

    def _leaf(self, it, st, nm, d, hid, lt_ja, label=None):
        it.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        it.setCheckState(0, Qt.Unchecked if nm in hid else Qt.Checked)
        it.setText(1, nm if label is None else "%s　〔%s〕" % (nm, label))
        it.setData(0, ROLE_STORE, st)
        it.setData(0, ROLE_NAME, nm)
        if d["color"]:
            it.setBackground(2, QColor(d["color"]))
        it.setData(2, ROLE_DATA, d["color"])
        it.setText(3, lt_ja.get(d["lt"], d["lt"] or ""))
        it.setData(3, ROLE_DATA, d["lt"])
        it.setText(4, "" if d["w"] is None else "%g" % d["w"])
        it.setText(5, "（非表示）" if d["n"] is None else str(d["n"]))
        return it

    # ------------------------------------------------ 表示順
    def _setup_view(self):
        t = self.tree
        if self.order_mode:
            t.setRootIsDecorated(False)
            t.setDragEnabled(True)
            t.setAcceptDrops(True)
            t.setDropIndicatorShown(True)
            t.setDragDropMode(QAbstractItemView.InternalMove)
            t.invisibleRootItem().setFlags(Qt.ItemIsEnabled | Qt.ItemIsDropEnabled)
        else:
            t.setRootIsDecorated(True)
            t.setDragDropMode(QAbstractItemView.NoDragDrop)
            t.setDragEnabled(False)

    def _set_mode(self, on):
        self.order_mode = bool(on)
        QgsSettings().setValue("fg_cad_studio/layer_view", "order" if on else "cont")
        self.refresh()

    def _present(self, ctx):
        """[(キー, 入れ物, CADレイヤ名, 統計, 非表示, ラベル)]（入れ物の順、名前の順）"""
        from . import layer_order as LO
        out = []
        for st in self.containers():
            own = is_own(ctx, st)
            stats = self._stats(st, own)
            hid = self.hidden(st)
            lab = "書き込み先" if own else "取込：%s" % st.title
            for nm in sorted(stats):
                out.append((LO.okey(st, nm), st, nm, stats[nm], hid, lab))
        return out

    def order_keys(self):
        """いまの表示順（キーの並び。上ほど手前）"""
        from . import layer_order as LO
        ctx = self.ctx()
        if ctx is None:
            return []
        pres = self._present(ctx)
        return LO.full_order(LO.load(self.draw.plugin, getattr(ctx, "section", None)), [p[0] for p in pres])

    def _fill_order(self, ctx, lt_ja):
        from . import layer_order as LO
        pres = self._present(ctx)
        by = dict((p[0], p) for p in pres)
        order = LO.full_order(LO.load(self.draw.plugin, getattr(ctx, "section", None)), [p[0] for p in pres])
        for k in order:
            _k, st, nm, d, hid, lab = by[k]
            it = self._leaf(QTreeWidgetItem(self.tree), st, nm, d, hid, lt_ja, label=lab)
            it.setFlags(it.flags() | Qt.ItemIsDragEnabled)
            it.setData(1, ROLE_DATA, k)
            it.setToolTip(1, "%s ／ CADレイヤ「%s」（%s）" % (container_label(ctx, st), nm, st.gpkg))
            if not is_own(ctx, st):
                it.setForeground(1, QColor("#4a7c65"))

    def _dropped(self):
        """並べ替えたら、記録してキャンバスに反映する"""
        keys = []
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            k = it.data(1, ROLE_DATA)
            if k:
                keys.append(k)
        self.save_order(keys)

    def save_order(self, keys):
        from . import layer_order as LO
        ctx = self.ctx()
        if ctx is None:
            return
        sec = getattr(ctx, "section", None)
        LO.save(self.draw.plugin, keys, sec)
        self.apply_order()
        cur = self.selected()
        self.refresh()
        if cur is not None:
            self.select_row(cur[0], cur[1])
        self.draw.status("CADレイヤの表示順を変えました（上ほど手前。CAD出力もこの順）")

    def apply_order(self):
        """記録した表示順をキャンバスに反映する"""
        from . import layer_order as LO
        ctx = self.ctx()
        if ctx is None:
            return
        sec = getattr(ctx, "section", None)
        keys = LO.load(self.draw.plugin, sec)
        if not keys:
            return
        if sec is None:
            LO.apply_plan(self.containers(), LO.ranks(keys))
        else:
            win = getattr(self.draw.plugin, "section_win", None)
            if win is not None and getattr(win, "sd", None) is sec:
                win.canvas.setLayers(self.draw.plugin.sections.canvas_layers(sec))
                win.canvas.refresh()

    def _renderers(self):
        """記録した表示順を、各レイヤの中の描画順に（スタイルを作り直したレイヤにも）"""
        from . import layer_order as LO
        ctx = self.ctx()
        if ctx is None:
            return
        keys = LO.load(self.draw.plugin, getattr(ctx, "section", None))
        if not keys:
            return
        rk = LO.ranks(keys)
        for st in self.containers():
            for l in st.all_layers():
                LO.apply_renderer(l, st, rk)

    def _leaves(self, st=None):
        out = []
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            items = [top] if self.order_mode else [top.child(j) for j in range(top.childCount())]
            for it in items:
                if it.data(0, ROLE_NAME) is None:
                    continue
                if st is None or it.data(0, ROLE_STORE) is st:
                    out.append(it)
        return out

    def item_for(self, st, name=None):
        if self.order_mode:
            for it in self._leaves(st):
                if name is None or it.data(0, ROLE_NAME) == name:
                    return it
            return None
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            if top.data(0, ROLE_STORE) is not st:
                continue
            if name is None:
                return top
            for j in range(top.childCount()):
                if top.child(j).data(0, ROLE_NAME) == name:
                    return top.child(j)
        return None

    def names(self, st=None):
        """入れ物のCADレイヤ名（既定は作図データ）"""
        return [it.data(0, ROLE_NAME) for it in self._leaves(st if st is not None else self.store())]

    def select_row(self, st, name=None):
        it = self.item_for(st, name)
        if it is not None:
            self.tree.setCurrentItem(it)
        return it

    def selected(self):
        it = self.tree.currentItem()
        if it is None:
            return None
        return it.data(0, ROLE_STORE), it.data(0, ROLE_NAME)

    def mark_current(self):
        """書き込み中のCADレイヤ（作図データ）の行を太字に"""
        ctx = self.ctx()
        if ctx is None:
            return
        cur = self.draw.s.layer
        self.tree.blockSignals(True)
        for it in self._leaves(ctx.store):
            f_ = QFont(it.font(1))
            f_.setBold(it.data(0, ROLE_NAME) == cur)
            it.setFont(1, f_)
        self.tree.blockSignals(False)

    def _update_buttons(self):
        sel = self.selected()
        ctx = self.ctx()
        st, nm = sel if sel else (None, None)
        own = is_own(ctx, st) if st is not None else False
        self.btn["select"].setEnabled(st is not None)
        self.btn["style"].setEnabled(nm is not None)
        self.btn["rename"].setEnabled(st is not None and (nm is not None or not own))
        self.btn["move"].setEnabled(st is not None and not own)
        self.btn["remove"].setEnabled(st is not None and not own)

    # ------------------------------------------------ 操作
    def _vis_changed(self, item, col):
        if col != 0:
            return
        st = item.data(0, ROLE_STORE)
        if st is None:
            return
        hid = [it.data(0, ROLE_NAME) for it in self._leaves(st) if it.checkState(0) != Qt.Checked]
        self._apply_hidden(st, hid)
        self.draw.update_sel_count() if hasattr(self.draw, "update_sel_count") else None

    def _clicked(self, item, col):
        self._update_buttons()
        if col == 0:
            return
        st, nm = item.data(0, ROLE_STORE), item.data(0, ROLE_NAME)
        if nm is not None and is_own(self.ctx(), st):
            self.set_current()

    def _double(self, item, col):
        if item.data(0, ROLE_NAME) is not None and col in (2, 3, 4):
            self.change_style()

    def set_current(self):
        """選んだ作図データのCADレイヤを書き込み先にする"""
        sel = self.selected()
        if not sel or sel[1] is None or not is_own(self.ctx(), sel[0]):
            return
        it = self.tree.currentItem()
        s = self.draw.s
        s.layer = sel[1]
        col, lt, w = it.data(2, ROLE_DATA), it.data(3, ROLE_DATA), it.text(4)
        if col:
            s.color = col
        if lt:
            s.linetype = lt
        try:
            s.width = float(w)
        except ValueError:
            pass
        self.draw.plugin.set_layer_style(s.layer, s.color, s.linetype, s.width)
        self.draw.refresh_from_settings()
        self.draw.plugin.save_settings()
        self.mark_current()

    def _expr(self, nm):
        return None if nm is None else '"cad_layer" = %s' % _q(nm)

    def select_feats(self):
        sel = self.selected()
        if not sel:
            return
        st, nm = sel
        ctx = self.ctx()
        for l in ctx.edit_layers() if ctx else []:
            l.removeSelection()
        for lyr in st.all_layers():
            if nm is None:
                lyr.selectAll()
            else:
                lyr.selectByExpression(self._expr(nm))
        if hasattr(self.draw, "update_sel_count"):
            self.draw.update_sel_count()

    def _fill_info(self, st, nm):
        """CADレイヤ nm の面の件数と、最初の面の設定"""
        import json
        lyr = st.layers.get("fill")
        if lyr is None:
            return {}
        out = {}
        for f in all_features(lyr, self._expr(nm)):
            k = "solid" if f["kind"] == "solid" else "hatch"
            out[k] = out.get(k, 0) + 1
            try:
                prm = json.loads(f["params"] or "{}")
            except (TypeError, ValueError):
                prm = {}
            if k == "solid" and "alpha" not in out:
                out["alpha"] = prm.get("alpha", 140)
            if k == "hatch" and "angle" not in out:
                out["angle"] = prm.get("angle", 45.0)
                out["spacing"] = prm.get("spacing_mm", 2.0)
        return out

    def _change_attrs(self, st, nm, values, label, fill=None):
        """CADレイヤ nm の全地物の属性を変える（ひとつ戻すで戻せる）→ 件数。
        fill：面の設定（alpha＝色塗りの不透明度、angle・spacing＝ハッチ着色の角度・用紙上の間隔 mm）"""
        import json
        ctx = self.ctx()
        ops = []
        n = 0
        for lyr in st.all_layers():
            idx = {lyr.fields().indexOf(k): v for k, v in values.items() if lyr.fields().indexOf(k) >= 0}
            if not idx:
                continue
            is_fill = lyr.customProperty("fgcad/kind") == "fill"
            ip = lyr.fields().indexOf("params")
            ch = {}
            for f in all_features(lyr, self._expr(nm)):
                vals = dict(idx)
                if is_fill and fill and ip >= 0:
                    try:
                        prm = json.loads(f["params"] or "{}")
                    except (TypeError, ValueError):
                        prm = {}
                    if f["kind"] == "solid" and "alpha" in fill:
                        prm["alpha"] = fill["alpha"]
                    if f["kind"] != "solid" and "angle" in fill:
                        prm["angle"] = fill["angle"]
                        prm["spacing_mm"] = fill["spacing"]
                        prm["dist"] = ctx.mm(fill["spacing"]) if ctx is not None else fill["spacing"]
                    vals[ip] = json.dumps(prm, ensure_ascii=False)
                ops.append(("attrs", lyr, f.id(), {i: f.attributes()[i] for i in vals}))
                ch[f.id()] = vals
            if ch:
                lyr.dataProvider().changeAttributeValues(ch)
                lyr.triggerRepaint()
                n += len(ch)
        if ops and ctx is not None:
            ctx.store.push_undo(ops)
        return n

    def change_style(self):
        sel = self.selected()
        if not sel or sel[1] is None:
            return
        st, nm = sel
        it = self.tree.currentItem()
        ctx = self.ctx()
        fills = self._fill_info(st, nm)
        dlg = StyleDialog(self, "%s ／ CADレイヤ「%s」" % (container_label(ctx, st), nm),
                          it.data(2, ROLE_DATA), it.data(3, ROLE_DATA), it.text(4) or None, fills)
        if not dlg.exec_():
            return
        col, lt, w = dlg.values()
        n = self._change_attrs(st, nm, {"color": col, "linetype": lt, "width": w}, "スタイル",
                               fill=dlg.fill_values())
        if is_own(ctx, st):
            self.draw.plugin.set_layer_style(nm, col, lt, w)
            if self.draw.s.layer == nm:
                self.draw.s.color, self.draw.s.linetype, self.draw.s.width = col, lt, w
                self.draw.refresh_from_settings()
        self.draw.status("CADレイヤ「%s」の %d 件のスタイルを変えました（ひとつ戻すで取り消せます）" % (nm, n))
        self.refresh()

    def rename(self):
        sel = self.selected()
        if not sel:
            return
        st, nm = sel
        ctx = self.ctx()
        if nm is None:
            if is_own(ctx, st):
                return
            t, ok = QInputDialog.getText(self, "名前を変える", "取り込みデータの名前", text=st.title)
            if ok and t.strip():
                self.draw.plugin.rename_container(ctx, st, t.strip())
                self.refresh()
            return
        t, ok = QInputDialog.getText(self, "名前を変える", "CADレイヤ名（同じ入れ物に同じ名前があれば1つになります）", text=nm)
        t = t.strip() if ok else ""
        if not t or t == nm:
            return
        hid = self.hidden(st)
        if nm in hid:
            self._apply_hidden(st, [h for h in hid if h != nm] + [t])
        n = self._change_attrs(st, nm, {"cad_layer": t}, "名前")
        from . import layer_order as LO
        LO.rename_key(self.draw.plugin, getattr(ctx, "section", None), st, nm, t)
        if is_own(ctx, st) and self.draw.s.layer == nm:
            self.draw.s.layer = t
            self.draw.refresh_from_settings()
        self.draw.status("CADレイヤ名を「%s」→「%s」に変えました（%d 件）" % (nm, t, n))
        self.refresh()
        self.select_row(st, t)

    def move_to_drawing(self, *a, prefix=None, skip_hidden=None):
        """取り込みデータ → 作図データ（prefix / skip_hidden を渡すと確認画面を出さない）"""
        sel = self.selected()
        ctx = self.ctx()
        if not sel or ctx is None or is_own(ctx, sel[0]):
            return 0
        src = sel[0]
        dest = ctx.store
        own_names = set(self.names(dest))
        src_names = self.names(src)
        hid = self.hidden(src)
        n = sum(len(all_features(l)) for l in src.all_layers())
        if prefix is None:
            dlg = MoveDialog(self, src, container_label(ctx, dest).replace("（書き込み先）", ""),
                             sorted(own_names & set(src_names)), n, hid)
            if not dlg.exec_():
                return 0
            prefix, skip_hidden = dlg.prefix.isChecked(), dlg.skip_hidden.isChecked()
        pre = "%s_" % src.title if prefix else ""
        carry = [] if skip_hidden else [pre + h for h in hid]       # 非表示のまま移す
        moved = self.draw.plugin.move_container(ctx, src, dest, prefix=pre, skip=hid if skip_hidden else [])
        from . import layer_order as LO
        for nm in src_names:                      # 表示順の位置はそのまま、作図データのCADレイヤとして
            if not (skip_hidden and nm in hid):
                LO.rename_key(self.draw.plugin, getattr(ctx, "section", None), src, nm, pre + nm, dest=dest)
        if carry:
            self._apply_hidden(dest, sorted(set(self.hidden(dest)) | set(carry)))
        self.draw.status("「%s」の %d 件を作図データへ移しました" % (src.title, moved))
        self.refresh()
        return moved

    def remove_container(self, *a, confirm=True):
        sel = self.selected()
        ctx = self.ctx()
        if not sel or ctx is None or is_own(ctx, sel[0]):
            return False
        st = sel[0]
        if confirm and QMessageBox.question(
                self, "取り込みを削除", "取り込みデータ「%s」を、入れ物（ファイル）ごと削除しますか？\n元に戻せません。" % st.title) \
                != QMessageBox.Yes:
            return False
        self.draw.plugin.remove_container(ctx, st)
        self.refresh()
        return True
