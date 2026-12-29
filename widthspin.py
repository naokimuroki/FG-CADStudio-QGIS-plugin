# -*- coding: utf-8 -*-
"""
FG CAD Studio - 線幅の入力欄

▲▼（矢印キー・ホイール）では、CAD 製図の標準線幅（0.13・0.18・0.25・0.35・0.5・0.7・1・1.4・2 mm）を順にたどる。
それ以外の値は手で入力する。
"""
from qgis.PyQt.QtWidgets import QDoubleSpinBox

from .core.cadmodel import SXF_WIDTHS


def next_width(v, steps):
    """今の値 v から steps 段だけ先の標準線幅（標準線幅でない値なら、その上・下の標準線幅から数える）"""
    ws = sorted(SXF_WIDTHS)
    eps = 1e-6
    if steps > 0:
        up = [w for w in ws if w > v + eps]
        if not up:
            return ws[-1] if v < ws[-1] else v
        return up[min(steps, len(up)) - 1]
    down = [w for w in ws if w < v - eps]
    if not down:
        return ws[0] if v > ws[0] else v
    return down[-min(-steps, len(down))]


class WidthSpin(QDoubleSpinBox):
    """線幅（mm）。▲▼で標準線幅に沿って動く"""

    def __init__(self, parent=None):
        super(WidthSpin, self).__init__(parent)
        self.setRange(0.0, 10.0)
        self.setDecimals(2)
        self.setSuffix(" mm")
        self.setToolTip("線幅（mm）。▲▼で CAD 製図の標準線幅（%s）を順に選べます。ほかの値は手で入力します"
                        % "・".join("%g" % w for w in sorted(SXF_WIDTHS)))

    def stepBy(self, steps):
        self.setValue(next_width(self.value(), steps))

    def stepEnabled(self):
        v = self.value()
        ws = sorted(SXF_WIDTHS)
        f = QDoubleSpinBox.StepNone
        if v < ws[-1] - 1e-6:
            f |= QDoubleSpinBox.StepUpEnabled
        if v > ws[0] + 1e-6:
            f |= QDoubleSpinBox.StepDownEnabled
        return f
