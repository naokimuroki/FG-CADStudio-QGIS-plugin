# -*- coding: utf-8 -*-
"""
FG CAD Studio - 作図する CAD レイヤの確認

作図のツール（線・円・寸法・文字・模様・塗りつぶし・方眼紙など）を選ぶたびに、
これから描くものをどの CAD レイヤに記録するかを、別ウィンドウで確かめる。
基本設定タブの「作図ツールを操作するたびに、CAD レイヤを確認する」で切り替えられる。
"""
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (QDialog, QVBoxLayout, QFormLayout, QComboBox, QLabel, QCheckBox, QDialogButtonBox,
                                 QDoubleSpinBox, QRadioButton, QButtonGroup, QHBoxLayout, QGroupBox)
from qgis.core import QgsFeatureRequest
from qgis.gui import QgsColorButton

from .core.cadmodel import SXF_LINETYPES, SXF_LINETYPE_JA
from . import compat as CP


def layer_names(store, plugin=None):
    """作図データにある CAD レイヤ名と、覚えているスタイルの CAD レイヤ名"""
    names = set()
    if store is not None:
        for lyr in store.all_layers():
            i = lyr.fields().indexOf("cad_layer")
            if i < 0:
                continue
            for v in lyr.uniqueValues(i):
                if v is not None and not (hasattr(v, "isNull") and v.isNull()) and str(v) != "":
                    names.add(str(v))
    if plugin is not None:
        names.update(plugin.layer_styles().keys())
    return sorted(names)


def needs_confirm(cls):
    """確認するツールか（選択・編集・移動などの、既存のものを扱うツールは確認しない）"""
    if getattr(cls, "edit_mode", None):
        return False
    from . import commands as C
    edit_keys = set()
    for name, _icon, secs in C.MODES:
        if name == "編集":
            for _t, keys in secs:
                edit_keys.update(keys)
    return cls.key not in edit_keys


class LayerConfirmDialog(QDialog):
    """これから描くものを記録する CAD レイヤを確かめる"""

    def __init__(self, parent, plugin, store, settings, cmd=None, title=None, fixed=None):
        """fixed: [(項目名, 既定のCADレイヤ名)]（方眼紙の「方眼」「図枠」のように、名前だけを決めるとき）"""
        super(LayerConfirmDialog, self).__init__(parent)
        self.plugin, self.store, self.s, self.cmd = plugin, store, settings, cmd
        self.setWindowTitle("作図する CAD レイヤの確認")
        from .theme import apply as _theme
        _theme(self)
        self.setMinimumWidth(540)
        v = QVBoxLayout(self)
        head = QLabel("<b>%s</b> で描くものを、どの CAD レイヤに記録しますか？" % (title or (cmd.label if cmd else "")))
        head.setWordWrap(True)
        v.addWidget(head)
        names = layer_names(store, plugin)
        self.fixed_cbs = []
        self.layer_cb = None
        self.own = None
        params = {p[0]: p for p in (cmd.params if cmd else [])}
        vals = settings.params.get(cmd.key, {}) if cmd else {}
        # pattern：模様（地質模様・ユーザシンボル）。CAD レイヤを自由に選び、その色・線種・線幅で描く。
        #   今の CAD レイヤ（直近に使ったもの）は変えない
        self.pattern = cmd is not None and hasattr(cmd, "pattern_name")
        self.kind = "fixed" if fixed else ("pattern" if self.pattern else ("param" if ("layer" in params or hasattr(cmd, "layer_default")) else "style"))
        if fixed:
            f = QFormLayout()
            for label, default in fixed:
                cb = QComboBox()
                cb.setEditable(True)
                cb.addItems(names)
                cb.setEditText(default)
                f.addRow(label, cb)
                self.fixed_cbs.append(cb)
            v.addLayout(f)
        else:
            gb = QGroupBox("CAD レイヤ")
            f = QFormLayout(gb)
            self.layer_cb = QComboBox()
            self.layer_cb.setEditable(True)
            self.layer_cb.addItems(names)
            if self.kind == "pattern":
                pat = cmd.pattern_name(vals)
                self.pattern_default = ("模様_" + pat) if pat else "模様"
                cur = (vals.get("layer", "") or "").strip()
                if not cur or vals.get("layer_auto"):
                    cur = self.pattern_default          # 初期値のまま使っていたら、今の模様の名前に合わせる
                if cur not in names:
                    self.layer_cb.insertItem(0, cur)
            elif self.kind == "param":
                dflt = getattr(cmd, "layer_default", None) or (params["layer"][2] if "layer" in params else "")
                cur = (vals.get("layer", dflt) or "").strip() or dflt or settings.layer
                if cur not in names:
                    self.layer_cb.insertItem(0, cur)
            else:
                cur = settings.layer
            self.layer_cb.setEditText(cur)
            f.addRow("記録する CAD レイヤ", self.layer_cb)
            if self.kind in ("style", "pattern"):
                self.color = QgsColorButton()
                self.lt = QComboBox()
                for (n, _), ja in zip(SXF_LINETYPES, SXF_LINETYPE_JA):
                    self.lt.addItem(ja, n)
                from .widthspin import WidthSpin
                self.w = WidthSpin()         # ▲▼で標準線幅に沿って動く
                f.addRow("色", self.color)
                f.addRow("線種", self.lt)
                f.addRow("線幅", self.w)
                self._load_style(cur)
                self.layer_cb.currentTextChanged.connect(self._load_style)
            else:
                tip = QLabel("色・不透明度などはツールの設定で決めます。")
                tip.setObjectName("tip")
                f.addRow(tip)
            if self.kind == "pattern":
                tip = QLabel("模様ごとに CAD レイヤを分けるときは、模様ごとに別の名前にします（初期値は「模様_模様名」）。")
                tip.setObjectName("tip")
                tip.setWordWrap(True)
                f.addRow(tip)
            v.addWidget(gb)
        self.always = QCheckBox("ツールを選ぶたびに、レイヤ設定の確認をする（基本設定タブでも切り替え可）")
        self.always.setChecked(bool(getattr(settings, "confirm_layer", True)))
        v.addWidget(self.always)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("この CAD レイヤで描く")
        bb.button(QDialogButtonBox.Cancel).setText("やめる")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        if self.layer_cb is not None:
            self.layer_cb.setFocus()
            self.layer_cb.lineEdit().selectAll()

    def _load_style(self, name):
        st = self.plugin.layer_style(name, self.store) if name else None
        s = self.s
        col, lt, w = (st["color"], st["linetype"], st["width"]) if st else (s.color, s.linetype, s.width)
        self.color.setColor(QColor(col or "#000000"))
        self.lt.setCurrentIndex(max(0, self.lt.findData(lt or "continuous")))
        self.w.setValue(float(w if w is not None else 0.25))

    # ---- 結果
    def layer(self):
        return (self.layer_cb.currentText().strip() or "0") if self.layer_cb is not None else None

    def fixed_names(self):
        return [cb.currentText().strip() for cb in self.fixed_cbs]

    def apply(self, draw=None):
        """設定に反映する"""
        s = self.s
        s.confirm_layer = self.always.isChecked()
        if self.kind == "style":
            s.layer = self.layer()
            s.color, s.linetype, s.width = self.color.color().name(), self.lt.currentData(), float(self.w.value())
            self.plugin.set_layer_style(s.layer, s.color, s.linetype, s.width)
        elif self.kind == "pattern":
            p = s.params.setdefault(self.cmd.key, {})
            p["layer"] = self.layer()
            p["layer_auto"] = self.layer() == self.pattern_default
            self.plugin.set_layer_style(self.layer(), self.color.color().name(), self.lt.currentData(),
                                        float(self.w.value()))
        elif self.kind == "param":
            s.params.setdefault(self.cmd.key, {})["layer"] = self.layer()
        self.plugin.save_settings()
        if draw is not None:
            try:
                draw.refresh_from_settings()
                draw.layer_tbl.mark_current()
            except Exception:
                pass
