# -*- coding: utf-8 -*-
"""
プラグインに同梱した Noto Sans JP（fonts/）を、QGIS の中だけで使えるように登録する。
OS にフォントを入れなくても、パネルの文字・地図の文字（ラベル）が Noto Sans JP で描かれる。
プロジェクトを開く前（プラグインの読み込み時）に登録するので、保存したプロジェクトを開いても
「フォント … がこのOSでは利用できません」とならない。
"""
import os

FAMILY = "Noto Sans JP"
FILES = ("NotoSansJP-Regular.ttf", "NotoSansJP-Bold.ttf")
_done = None


def font_dir():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")


def register_fonts():
    """同梱フォントを登録する（何度呼んでも1回だけ）→ 使えるようになったファミリー名の一覧"""
    global _done
    if _done is not None:
        return _done
    fams = []
    try:
        from qgis.PyQt.QtGui import QFontDatabase
        for fn in FILES:
            p = os.path.join(font_dir(), fn)
            if not os.path.exists(p):
                continue
            fid = QFontDatabase.addApplicationFont(p)
            if fid >= 0:
                fams.extend(QFontDatabase.applicationFontFamilies(fid))
    except Exception:
        pass
    _done = sorted(set(fams))
    return _done


def available():
    """Noto Sans JP が使えるか（同梱フォントの登録、または OS に入っている）"""
    register_fonts()
    try:
        from qgis.PyQt.QtGui import QFontDatabase
        return FAMILY in QFontDatabase().families()
    except Exception:
        return False
