# -*- coding: utf-8 -*-
"""
FG CAD Studio - インフォメーション（丸に i）のボタンと、説明のポップアップ

狭いパネルに説明文を並べず、ⓘ ボタンを押したときだけ別ウィンドウで読めるようにする。
"""
from qgis.PyQt.QtCore import Qt, QPoint, QRectF
from qgis.PyQt.QtGui import QIcon, QPixmap, QPainter, QColor, QFont, QPen
from qgis.PyQt.QtWidgets import (QToolButton, QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QWidget,
                                 QApplication, QScrollArea, QFrame)

INFO_COLOR = "#2b7bb9"


def info_icon(size=18):
    """丸に i のアイコン"""
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(QPen(QColor(INFO_COLOR), 1))
    p.setBrush(QColor(INFO_COLOR))
    p.drawEllipse(QRectF(2, 2, size * 2 - 4, size * 2 - 4))
    f = QFont("Times New Roman")
    f.setBold(True)
    f.setPixelSize(int(size * 1.45))
    p.setFont(f)
    p.setPen(QColor("white"))
    p.drawText(QRectF(0, 0, size * 2, size * 2), Qt.AlignCenter, "i")
    p.end()
    return QIcon(pm)


class InfoPopup(QDialog):
    """説明のポップアップ（作図しながら読めるよう、閉じるまで出しておける）"""

    def __init__(self, parent, title, html):
        super(InfoPopup, self).__init__(parent, Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setWindowTitle(title)
        from .theme import apply as _theme
        _theme(self)
        self.setWindowIcon(info_icon())
        v = QVBoxLayout(self)
        v.setContentsMargins(10, 8, 10, 8)
        h = QHBoxLayout()
        ic = QLabel()
        ic.setPixmap(info_icon(14).pixmap(28, 28))
        h.addWidget(ic, 0, Qt.AlignTop)
        self.title_lbl = QLabel()
        self.title_lbl.setObjectName("infotitle")
        self.title_lbl.setWordWrap(True)
        h.addWidget(self.title_lbl, 1)
        v.addLayout(h)
        self.body = QLabel()
        self.body.setObjectName("infobody")
        self.body.setWordWrap(True)
        self.body.setTextFormat(Qt.RichText)
        self.body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.NoFrame)
        sa.setWidget(self.body)
        v.addWidget(sa, 1)
        b = QPushButton("閉じる")
        b.clicked.connect(self.close)
        hb = QHBoxLayout()
        hb.addStretch(1)
        hb.addWidget(b)
        v.addLayout(hb)
        self.resize(380, 220)
        self.set_text(title, html)

    def set_text(self, title, html):
        self.setWindowTitle(title)
        self.title_lbl.setText("<b>%s</b>" % title)
        self.body.setText(_to_html(html))
        self.adjustSize()
        self.resize(max(380, self.width()), min(max(160, self.sizeHint().height()), 520))


def _to_html(text):
    t = str(text or "")
    if "<" in t and ">" in t:
        return t
    t = t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return t.replace("\n", "<br>")


class InfoButton(QToolButton):
    """ⓘ ボタン。text は文字列か、押したときに (題, 本文) を返す関数"""

    def __init__(self, text, title="説明", parent=None, tooltip="説明を見る"):
        super(InfoButton, self).__init__(parent)
        self.setObjectName("infobtn")
        self.setIcon(info_icon())
        self.setAutoRaise(True)
        self.setToolTip(tooltip)
        self.setCursor(Qt.PointingHandCursor)
        self._text = text
        self._title = title
        self.popup = None
        self.clicked.connect(self.show_info)

    def content(self):
        if callable(self._text):
            r = self._text()
            if isinstance(r, tuple):
                return r
            return self._title, r
        return self._title, self._text

    def set_text(self, text, title=None):
        self._text = text
        if title is not None:
            self._title = title
        if self.popup is not None and self.popup.isVisible():
            self.popup.set_text(*self.content())

    def show_info(self):
        title, html = self.content()
        if self.popup is None:
            self.popup = InfoPopup(self.window(), title, html)
        else:
            self.popup.set_text(title, html)
        # ボタンの右下あたりに出す（画面からはみ出さないように）
        g = self.mapToGlobal(QPoint(self.width(), self.height()))
        try:
            scr = QApplication.screenAt(g) or QApplication.primaryScreen()
            ar = scr.availableGeometry()
            x = min(max(ar.left(), g.x()), ar.right() - self.popup.width())
            y = min(max(ar.top(), g.y()), ar.bottom() - self.popup.height())
            self.popup.move(x, y)
        except Exception:
            self.popup.move(g)
        self.popup.show()
        self.popup.raise_()


def with_info(widget, text, title="説明", stretch=True):
    """[ウィジェット ⓘ] の横並び"""
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(2)
    h.addWidget(widget, 1 if stretch else 0)
    b = InfoButton(text, title)
    h.addWidget(b, 0, Qt.AlignVCenter)
    if not stretch:
        h.addStretch(1)
    w.info_btn = b
    return w
