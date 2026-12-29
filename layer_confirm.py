# -*- coding: utf-8 -*-
"""
FG CAD Studio - 書き込む CAD レイヤの確認

作図のツール（線・円・寸法・文字・模様・色塗り・方眼紙など）を選ぶたびに、
これから描くものをどの CAD レイヤに記録するかを、別ウィンドウで確かめる。
「基本設定」の「ツールを選ぶたびに、書き込むCADレイヤを確認する」で切り替えられる。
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
        self.setWindowTitle("書き込む CAD レイヤの確認")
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
        self.kind = "fixed" if fixed else ("param" if "layer" in params else "style")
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
            if self.kind == "param":
                cur = (vals.get("layer", params["layer"][2]) or "").strip() or settings.layer
            else:
                cur = settings.layer
            self.layer_cb.setEditText(cur)
            f.addRow("記録する CAD レイヤ", self.layer_cb)
            if self.kind == "style":
                self.color = QgsColorButton()
                self.lt = QComboBox()
                for (n, _), ja in zip(SXF_LINETYPES, SXF_LINETYPE_JA):
                    self.lt.addItem(ja, n)
                self.w = QDoubleSpinBox()
                self.w.setRange(0.0, 10.0)
                self.w.setDecimals(2)
                self.w.setSingleStep(0.05)
                self.w.setSuffix(" mm")
                f.addRow("色", self.color)
                f.addRow("線種", self.lt)
                f.addRow("線幅", self.w)
                self._load_style(cur)
                self.layer_cb.currentTextChanged.connect(self._load_style)
            else:
                tip = QLabel("色・不透明度などはツールの設定で決めます。")
                tip.setObjectName("tip")
                f.addRow(tip)
            v.addWidget(gb)
            if "own_layer" in params:
                own = vals.get("own_layer", params["own_layer"][2])
                pat = self._pattern_name(vals, params)
                self.own = QRadioButton("模様名の CAD レイヤ（%s）" % ("模様_" + pat if pat else "模様_○○"))
                other = QRadioButton("上で選んだ CAD レイヤ")
                grp = QButtonGroup(self)
                grp.addButton(self.own)
                grp.addButton(other)
                (self.own if own else other).setChecked(True)
                hb = QHBoxLayout()
                hb.addWidget(self.own)
                hb.addWidget(other)
                v.addLayout(hb)
                self.layer_cb.setEnabled(not own)
                self.own.toggled.connect(lambda on: self.layer_cb.setEnabled(not on))
        self.always = QCheckBox("ツールを選ぶたびに確認する（基本設定でも切り替え可）")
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

    @staticmethod
    def _pattern_name(vals, params):
        if "pattern" in params:
            from .core import hatch as H
            k = H.resolve(vals.get("pattern", params["pattern"][2]))
            return H.PATTERN_NAMES.get(k, "") if k else ""
        if "upat" in params:
            return vals.get("upat", "") or ""
        return ""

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
        elif self.kind == "param":
            s.params.setdefault(self.cmd.key, {})["layer"] = self.layer()
        if self.own is not None:
            s.params.setdefault(self.cmd.key, {})["own_layer"] = self.own.isChecked()
            if not self.own.isChecked() and self.kind == "style":
                pass
        self.plugin.save_settings()
        if draw is not None:
            try:
                draw.refresh_from_settings()
                draw.layer_tbl.mark_current()
            except Exception:
                pass
