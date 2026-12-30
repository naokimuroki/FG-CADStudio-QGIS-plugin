# -*- coding: utf-8 -*-
"""
FG CAD Studio - 文字の大きさ・書体（太字・斜体・下線）

文字モードの「文字」と、編集モードの「文字書き換え」で同じものを使う（平面図・断面図とも）。
大きさは次のどれかで指定し、文字の高さ（用紙上の mm）に直して記録する。
  文字の高さ（mm）    ：そのまま
  フォントサイズ（pt）：1 pt ＝ 25.4/72 mm（約 0.353 mm）
  文字列の幅（mm）    ：いちばん長い行の幅がその値になる高さ（フォントの字幅から計算）
"""
from qgis.PyQt.QtGui import QFont, QFontMetricsF
from qgis.PyQt.QtWidgets import QWidget, QGridLayout, QLabel, QComboBox, QDoubleSpinBox, QCheckBox, QHBoxLayout

SIZE_MODES = ["文字の高さ（mm）", "フォントサイズ（pt）", "文字列の幅（mm）"]
PT_MM = 25.4 / 72.0
# 画面に文字を描くフォント。CAD で標準の MS ゴシックは Windows にしか無いため、
# この OS にあるものから選ぶ（無いフォント名を地図の文字の設定に書くと、プロジェクトを開くたびに
# 「フォント MS Gothic がこのOSでは利用できません」と出る）。CAD に書き出すフォント名（属性 font）は別
# 基本は Noto Sans JP（プラグインに同梱。fontreg.register_fonts で QGIS の中だけに登録する）
DISPLAY_FONTS = ["Noto Sans JP", "Hiragino Sans", "ヒラギノ角ゴシック", "Hiragino Kaku Gothic ProN", "ヒラギノ角ゴ ProN",
                 "Yu Gothic", "游ゴシック", "Meiryo", "メイリオ", "MS Gothic", "ＭＳ ゴシック", "MS ゴシック",
                 "Noto Sans CJK JP", "IPAexGothic", "IPAGothic", "TakaoGothic"]
_display = None


def display_font():
    """この OS にある日本語ゴシック体（無ければアプリの既定のフォント）"""
    global _display
    if _display is None:
        try:
            from .fontreg import register_fonts
            register_fonts()
        except Exception:
            pass
        try:
            from qgis.PyQt.QtGui import QFontDatabase
            fams = set(QFontDatabase().families())
        except Exception:
            fams = set()
        _display = next((f for f in DISPLAY_FONTS if f in fams), None)
        if _display is None:
            try:
                from qgis.PyQt.QtWidgets import QApplication
                _display = QApplication.font().family()
            except Exception:
                _display = "Sans Serif"
    return _display


FONT = None      # 幅の計算に使うフォント（None → display_font()）


def _width_per_height(text, font=FONT, bold=False, italic=False):
    """文字の高さ 1 あたりの、いちばん長い行の幅"""
    f = QFont(font or display_font())
    f.setPointSizeF(100.0)
    f.setBold(bool(bold))
    f.setItalic(bool(italic))
    fm = QFontMetricsF(f)
    lines = str(text or "").split("\n") or [""]
    adv = getattr(fm, "horizontalAdvance", None) or fm.width
    w = max(adv(l) for l in lines) if lines else 0.0
    return max(w / 100.0, 0.05)


def height_mm(mode, value, text="", font=FONT, bold=False, italic=False):
    """指定 → 文字の高さ（用紙上の mm）"""
    v = float(value or 0.0)
    if mode == SIZE_MODES[1]:
        return v * PT_MM
    if mode == SIZE_MODES[2]:
        return v / _width_per_height(text, font, bold, italic)
    return v


def value_from_height(mode, h_mm, text="", font=FONT, bold=False, italic=False):
    """文字の高さ（用紙上の mm）→ その指定方法での値"""
    if mode == SIZE_MODES[1]:
        return h_mm / PT_MM
    if mode == SIZE_MODES[2]:
        return h_mm * _width_per_height(text, font, bold, italic)
    return h_mm


class TextStyleBox(QWidget):
    """大きさの指定（方法と値）と、太字・斜体・下線"""

    def __init__(self, h_mm=2.5, bold=False, italic=False, underline=False, mode=None, text_fn=None, parent=None):
        super(TextStyleBox, self).__init__(parent)
        self.text_fn = text_fn or (lambda: "")
        g = QGridLayout(self)
        g.setContentsMargins(0, 0, 0, 0)
        self.mode = QComboBox()
        self.mode.addItems(SIZE_MODES)
        self.val = QDoubleSpinBox()
        self.val.setRange(0.01, 10000.0)
        self.val.setDecimals(2)
        self.val.setSingleStep(0.5)
        g.addWidget(QLabel("大きさの指定"), 0, 0)
        g.addWidget(self.mode, 0, 1)
        g.addWidget(self.val, 0, 2)
        hb = QHBoxLayout()
        self.bold = QCheckBox("太字")
        self.italic = QCheckBox("斜体")
        self.underline = QCheckBox("下線")
        for c in (self.bold, self.italic, self.underline):
            hb.addWidget(c)
        hb.addStretch(1)
        g.addLayout(hb, 1, 0, 1, 3)
        self.bold.setChecked(bool(bold))
        self.italic.setChecked(bool(italic))
        self.underline.setChecked(bool(underline))
        self._h = float(h_mm)
        self.mode.setCurrentText(mode if mode in SIZE_MODES else SIZE_MODES[0])
        self._show()
        self._last_mode = self.mode.currentText()
        self.mode.currentTextChanged.connect(self._mode_changed)

    def _show(self):
        self.val.blockSignals(True)
        self.val.setValue(value_from_height(self.mode.currentText(), self._h, self.text_fn(),
                                            bold=self.bold.isChecked(), italic=self.italic.isChecked()))
        self.val.blockSignals(False)

    def _mode_changed(self, m):
        # 方法を替えたら、今の大きさをその方法の値で見せる
        self._h = height_mm(self._last_mode, self.val.value(), self.text_fn(),
                            bold=self.bold.isChecked(), italic=self.italic.isChecked())
        self._last_mode = m
        self._show()

    def result(self):
        """→ (文字の高さ mm, {"bold","italic","underline"})"""
        h = height_mm(self.mode.currentText(), self.val.value(), self.text_fn(),
                      bold=self.bold.isChecked(), italic=self.italic.isChecked())
        return h, {"bold": int(self.bold.isChecked()), "italic": int(self.italic.isChecked()),
                   "underline": int(self.underline.isChecked())}
