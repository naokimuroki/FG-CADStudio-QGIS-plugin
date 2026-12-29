# -*- coding: utf-8 -*-
"""
FG CAD Studio - ForestGeo Studio のテーマ（dialog.ui の配色・フォント・角丸に準拠）
"""
DEEP = "#43A28C"    # 濃い緑（実行ボタン・見出し・フォーカス）
MID = "#6ABC6E"     # 緑（通常ボタン・選択）
LIGHT = "#BEDFC2"   # 淡緑（枠線・淡色ボタン）
CREAM = "#FFFDF6"   # クリーム（背景）
YELLOW = "#FFFCDA"  # 淡黄（グループ背景・交互行）
TEXT = "#1e3a2f"    # 文字色
SUB = "#4a7c65"     # 補助文字色
WHITE = "#FFFFFF"

import os as _os
_IMG = _os.path.join(_os.path.dirname(__file__), "img").replace("\\", "/")

QSS = """
* {{ font-family: "Noto Sans JP", "Yu Gothic UI", "Meiryo", sans-serif; }}
QDialog, QMainWindow, QDockWidget > QWidget, QWidget#fgcad_root {{ background: {cream}; color: {text}; }}
QLabel, QCheckBox, QRadioButton {{ color: {text}; }}
QLabel#tip {{ color: {sub}; }}
QGroupBox {{ background: {yellow}; border: 1px solid {light}; border-radius: 6px; margin-top: 10px; padding: 6px 4px 4px 4px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 8px; padding: 0 4px; color: {deep}; background: {cream}; font-weight: bold; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{ background: {white}; color: {text}; border: 1px solid {light};
    border-radius: 4px; padding: 2px 4px; selection-background-color: {mid}; selection-color: {cream}; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border: 1px solid {deep}; }}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{ background: {yellow}; color: {sub}; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ subcontrol-origin: border; width: 16px; border: none;
    background: {yellow}; }}
QAbstractSpinBox::up-button {{ subcontrol-position: top right; border-top-right-radius: 4px; }}
QAbstractSpinBox::down-button {{ subcontrol-position: bottom right; border-bottom-right-radius: 4px; }}
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{ background: {light}; }}
QAbstractSpinBox::up-arrow {{ image: url({img}/up.png); width: 10px; height: 6px; }}
QAbstractSpinBox::down-arrow {{ image: url({img}/down.png); width: 10px; height: 6px; }}
QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: top right; width: 18px; border: none;
    border-top-right-radius: 4px; border-bottom-right-radius: 4px; background: {yellow}; }}
QComboBox::down-arrow {{ image: url({img}/down.png); width: 10px; height: 6px; }}
QComboBox QAbstractItemView {{ background: {white}; selection-background-color: {mid}; selection-color: {cream}; }}
QPushButton {{ background: {mid}; color: {cream}; border: none; border-radius: 4px; padding: 5px 10px; }}
QPushButton:hover {{ background: {deep}; }}
QPushButton:pressed {{ background: {text}; }}
QPushButton:disabled {{ background: {light}; color: {sub}; }}
QPushButton#run {{ background: {deep}; font-weight: bold; border-radius: 6px; padding: 6px 12px; }}
QPushButton#run:hover {{ background: {text}; }}
QPushButton#light {{ background: {light}; color: {text}; }}
QPushButton#light:hover {{ background: {mid}; color: {cream}; }}
QToolButton#cmd {{ background: {white}; color: {text}; border: 1px solid {light}; border-radius: 4px; padding: 2px 3px;
    text-align: left; }}
QToolButton#cmd:hover {{ background: {yellow}; border: 1px solid {mid}; }}
QToolButton#cmd:checked {{ background: {deep}; color: {cream}; border: 1px solid {deep}; }}
QToolButton#aid {{ background: {white}; color: {sub}; border: 1px solid {light}; border-radius: 4px; padding: 2px; }}
QToolButton#aid:hover {{ background: {yellow}; border: 1px solid {mid}; }}
QToolButton#aid:checked {{ background: {light}; color: {text}; border: 2px solid {deep}; font-weight: bold; }}
QToolButton#aid:disabled {{ background: {yellow}; color: {light}; }}
QWidget#modebar {{ background: {light}; border-radius: 6px; padding: 2px; }}
QToolButton#mode {{ background: {cream}; color: {text}; border: 1px solid {light}; border-radius: 6px;
    padding: 2px 1px; font-weight: bold; }}
QToolButton#mode:hover {{ background: {yellow}; border: 1px solid {mid}; }}
QToolButton#mode:checked {{ background: {deep}; color: {cream}; border: 1px solid {deep}; }}
QLabel#subhead {{ color: {sub}; font-weight: bold; border-bottom: 1px solid {light}; padding: 0 0 0 2px; margin-top: 1px; }}
QGroupBox#tool {{ margin-top: 2px; padding: 2px 2px 2px 2px; }}
QToolButton#tipbtn {{ background: {light}; color: {text}; border: none; border-radius: 4px; padding: 1px 6px; }}
QToolButton#tipbtn:checked {{ background: {mid}; color: {cream}; }}
QToolButton#infobtn {{ background: transparent; border: none; padding: 0px; min-width: 20px; min-height: 20px; }}
QToolButton#infobtn:hover {{ background: {light}; border-radius: 10px; }}
QLabel#infotitle {{ font-size: 14px; color: {text}; }}
QLabel#infobody {{ color: {text}; padding: 2px; }}
QPushButton#small {{ padding: 3px 6px; }}
QLabel#crs {{ color: {deep}; font-weight: bold; }}
QTabWidget#common QTabBar::tab {{ padding: 4px 8px; }}
QSplitter::handle:vertical {{ background: {light}; height: 5px; margin: 1px 30px; border-radius: 2px; }}
QToolButton#fold {{ border: none; border-radius: 4px; background: {light}; color: {text}; font-weight: bold; padding: 4px 6px;
    text-align: left; }}
QToolButton#fold:checked {{ background: {yellow}; color: {sub}; }}
QCheckBox::indicator {{ width: 14px; height: 14px; border: 1px solid {light}; border-radius: 4px; background: {white}; }}
QCheckBox::indicator:checked {{ background: {light}; border: 1px solid {deep}; image: url({img}/check.png); }}
QCheckBox::indicator:hover {{ border: 1px solid {mid}; }}
QTabWidget::pane {{ border: 1px solid {light}; border-radius: 4px; background: {cream}; top: -1px; }}
QTabBar::tab {{ background: {yellow}; color: {sub}; border: 1px solid {light}; border-bottom: none;
    border-top-left-radius: 6px; border-top-right-radius: 6px; padding: 5px 12px; margin-right: 2px; }}
QTabBar::tab:selected {{ background: {deep}; color: {cream}; font-weight: bold; }}
QTableWidget, QListWidget, QTreeWidget {{ background: {white}; color: {text}; border: 1px solid {light}; border-radius: 4px;
    gridline-color: {light}; alternate-background-color: {yellow}; selection-background-color: {mid}; selection-color: {cream}; }}
QHeaderView::section {{ background: {deep}; color: {cream}; border: none; border-right: 1px solid {mid}; padding: 3px; }}
QTableCornerButton::section {{ background: {deep}; border: none; }}
QToolBar {{ background: {light}; border: none; border-bottom: 1px solid {mid}; spacing: 6px; padding: 4px 6px; }}
QToolBar::separator {{ background: {mid}; width: 2px; margin: 3px 6px; }}
QToolBar QLabel {{ color: {text}; font-weight: bold; }}
QToolBar QToolButton {{ background: {white}; color: {text}; border: 1px solid {mid}; border-radius: 6px;
    padding: 4px 10px; margin: 1px 0; }}
QToolBar QToolButton:hover {{ background: {yellow}; border: 1px solid {deep}; }}
QToolBar QToolButton:pressed {{ background: {deep}; color: {cream}; border: 1px solid {deep}; }}
QToolBar QToolButton#danger {{ color: #b03a2e; border: 1px solid #e0a49c; }}
QToolBar QToolButton#danger:hover {{ background: #fdecea; border: 1px solid #b03a2e; }}
QToolBar QToolButton::menu-indicator {{ image: none; width: 0; }}
QToolButton#act {{ background: {white}; color: {text}; border: 1px solid {light}; border-radius: 5px; padding: 3px 4px; }}
QToolButton#act:hover {{ background: {yellow}; border: 1px solid {mid}; }}
QToolButton#act:pressed {{ background: {light}; border: 1px solid {deep}; }}
QStatusBar {{ background: {yellow}; color: {sub}; }}
QScrollBar:vertical {{ background: {cream}; width: 11px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {light}; border-radius: 5px; min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: {mid}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{ background: {cream}; height: 11px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {light}; border-radius: 5px; min-width: 24px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
""".format(img=_IMG, deep=DEEP, mid=MID, light=LIGHT, cream=CREAM, yellow=YELLOW, text=TEXT, sub=SUB, white=WHITE)


def apply(widget):
    widget.setStyleSheet(QSS)
    return widget
