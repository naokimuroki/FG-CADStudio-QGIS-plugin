# -*- coding: utf-8 -*-
"""
FG CAD Studio - 操作マニュアル（help/manual.html）をブラウザで開く

マニュアルの元は help/manual.md（GitHub で公開する Markdown の素材にもなる）。
help/manual.html は manual.md から作ったもの（機能を改修するたびに両方を更新する）。
"""
import os
import re

HELP_DIR = os.path.join(os.path.dirname(__file__), "help")


def manual_path():
    return os.path.join(HELP_DIR, "manual.html")


def manual_version():
    """メタデータの版 → 「v0.1.27 対応」"""
    try:
        with open(os.path.join(os.path.dirname(__file__), "metadata.txt"), encoding="utf-8") as fp:
            m = re.search(r"^version=(\S+)", fp.read(), re.M)
        return "（v%s 対応）" % m.group(1) if m else ""
    except OSError:
        return ""


def open_manual(anchor=None):
    from qgis.PyQt.QtCore import QUrl
    from qgis.PyQt.QtGui import QDesktopServices
    p = manual_path()
    if not os.path.exists(p):
        return False
    url = QUrl.fromLocalFile(p)
    if anchor:
        url.setFragment(anchor)
    return bool(QDesktopServices.openUrl(url))
