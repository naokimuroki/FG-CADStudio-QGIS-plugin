# -*- coding: utf-8 -*-
"""
FG CAD Studio - ユーザシンボルの模様（CADで描いた模様1枚を取り込み、敷き詰めて使う）

模様はプロジェクトに依らず使えるよう、QGIS のユーザ設定フォルダ（…/fg_cad_studio/patterns/名前.json）に保存する。
模様の座標は用紙上の mm（CAD 図面の 1 単位＝ 1 mm として読む）。作図縮尺に合わせて実寸にする（地質模様と同じ考え方）。
v0.1.45 から設定は「大きさ倍率」「角度」だけ。取り込んだ図形の外接四角形を模様1枚の大きさにして敷き詰める
（外側に四角形を描いてあれば、それを1枚の区切りとして使い、四角形そのものは描かない）
（例：幅 10 mm の模様を幅 100 mm の範囲に入れると 10 個並ぶ。倍率 0.1 なら幅 1 mm になり 100 個並ぶ）。
"""
import json
import os
import re

from qgis.PyQt.QtWidgets import QFileDialog, QMessageBox
from qgis.core import QgsApplication

from .core import geom as G


def lib_dir():
    d = os.path.join(QgsApplication.qgisSettingsDirPath(), "fg_cad_studio", "patterns")
    os.makedirs(d, exist_ok=True)
    return d


def _fname(name):
    return os.path.join(lib_dir(), re.sub(r'[\\/:*?"<>|]', "_", name) + ".json")


def names():
    try:
        out = []
        for f in sorted(os.listdir(lib_dir())):
            if f.endswith(".json"):
                try:
                    with open(os.path.join(lib_dir(), f), encoding="utf-8") as fp:
                        out.append(json.load(fp).get("name") or f[:-5])
                except (OSError, ValueError):
                    continue
        return out
    except OSError:
        return []


def load(name):
    try:
        with open(_fname(name), encoding="utf-8") as fp:
            return json.load(fp)
    except (OSError, ValueError):
        return None


def save(pat):
    with open(_fname(pat["name"]), "w", encoding="utf-8") as fp:
        json.dump(pat, fp, ensure_ascii=False)


def remove(name):
    try:
        os.remove(_fname(name))
        return True
    except OSError:
        return False


def _is_frame(pts, bb, tol):
    """図形全体の外接四角形と同じ四角形（模様1枚の区切り）か"""
    if len(pts) < 4:
        return False
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    if abs(min(xs) - bb[0]) > tol or abs(max(xs) - bb[2]) > tol or abs(min(ys) - bb[1]) > tol or abs(max(ys) - bb[3]) > tol:
        return False
    return all((abs(p[0] - bb[0]) <= tol or abs(p[0] - bb[2]) <= tol) and
               (abs(p[1] - bb[1]) <= tol or abs(p[1] - bb[3]) <= tol) for p in pts)


def from_drawing(dw, name):
    """読み込んだ CAD 図面 → 模様（用紙上の mm）。図形全体の外接四角形を模様1枚の大きさにする（文字・点は使わない）。
    外接四角形と同じ四角形（模様1枚の区切り）が描いてあれば、大きさにだけ使い、線としては描かない"""
    lines = []
    skipped = 0
    for e in dw.entities:
        if e.kind in ("text", "point"):
            skipped += 1
            continue
        pts = [(p[0], p[1]) for p in e.polyline(5.0)]
        if len(pts) >= 2:
            lines.append(pts)
    if not lines:
        raise ValueError("模様にできる線がありません（文字・点は使えません）")
    xs = [p[0] for l in lines for p in l]
    ys = [p[1] for l in lines for p in l]
    bb = (min(xs), min(ys), max(xs), max(ys))
    tol = max(bb[2] - bb[0], bb[3] - bb[1]) * 1e-6 + 1e-9
    framed = [l for l in lines if _is_frame(l, bb, tol)]
    if framed:
        lines = [l for l in lines if not _is_frame(l, bb, tol)]
        if not lines:
            raise ValueError("外側の四角形のほかに、模様の線がありません")
    pw, ph = bb[2] - bb[0], bb[3] - bb[1]
    if pw <= 0 and ph <= 0:
        raise ValueError("模様の大きさが 0 です")
    # 縦か横の一方だけ 0（水平線だけの模様など）は、もう一方の大きさを使う
    pw = pw if pw > 0 else ph
    ph = ph if ph > 0 else pw
    lines = [[(p[0] - bb[0], p[1] - bb[1]) for p in l] for l in lines]
    return {"name": name, "w": pw, "h": ph, "shift": 0.0, "lines": lines, "skipped": skipped, "frame": bool(framed)}


def import_dialog(parent):
    """CADファイルを選んで模様として取り込む（名前はファイル名）。戻り値：模様 dict、やめたら None"""
    p, _ = QFileDialog.getOpenFileName(parent, "ユーザシンボルにする CAD ファイル（用紙上の mm で描いたもの）", "",
                                       "CAD (*.dxf *.sfc *.p21 *.sfz *.p2z)")
    if not p:
        return None
    from .io_dialogs import read_cad_file
    try:
        pat = from_drawing(read_cad_file(p), os.path.splitext(os.path.basename(p))[0])
    except Exception as ex:
        QMessageBox.warning(parent, "ユーザシンボル", "取り込めませんでした：%s" % ex)
        return None
    if pat["name"] in names() and QMessageBox.question(
            parent, "ユーザシンボル", "「%s」は既にあります。置き換えますか？" % pat["name"]) != QMessageBox.Yes:
        return None
    save(pat)
    return pat
