# -*- coding: utf-8 -*-
"""
FG CAD Studio - 角度・距離・座標の表記と解釈（度分秒 / 10進、mm / m / km）
"""
import math
import re

UNIT_FACTOR = {"mm": 1000.0, "m": 1.0, "km": 0.001}   # m → 各単位


def fmt_angle(deg, fmt="dms", sec_prec=1, dec_prec=4):
    """角度の文字。fmt=dms（度分秒。sec_prec＝秒の小数点以下の桁）/ dec（10進。dec_prec＝度の小数点以下の桁）"""
    if fmt in ("dec", "度（小数）"):
        return "%.*f°" % (int(dec_prec), deg)
    sec_prec = int(sec_prec)
    sg = "-" if deg < 0 else ""
    d = abs(deg)
    dd = int(d)
    mm_ = int((d - dd) * 60 + 1e-12)
    ss = (d - dd - mm_ / 60.0) * 3600
    lim = 60 - 0.5 * 10 ** (-sec_prec)
    if ss >= lim:
        ss = 0.0
        mm_ += 1
    if mm_ >= 60:
        mm_ = 0
        dd += 1
    w = 3 + sec_prec if sec_prec > 0 else 2
    return "%s%d°%02d′%0*.*f″" % (sg, dd, mm_, w, sec_prec, ss)


def fmt_len(v_m, unit="m", prec=3, with_unit=True):
    v = v_m * UNIT_FACTOR.get(unit, 1.0)
    s = ("%." + str(int(prec)) + "f") % v
    return s + (unit if with_unit else "")


def fmt_area(v_m2, unit="m", prec=3):
    if unit == "km":
        return ("%." + str(int(prec)) + "f") % (v_m2 * 1e-6) + "km²"
    if unit == "mm":
        return ("%." + str(int(prec)) + "f") % (v_m2 * 1e6) + "mm²"
    return ("%." + str(int(prec)) + "f") % v_m2 + "m²"


_DMS = re.compile(r"""^\s*(?P<h1>[NSEWnsew北南東西]?)\s*(?P<sg>[-+]?)\s*(?P<d>\d+(?:\.\d*)?)
    (?:\s*[°度:\s\-]\s*(?P<m>\d+(?:\.\d*)?))?
    (?:\s*['′分:\s\-]\s*(?P<s>\d+(?:\.\d*)?))?\s*['′分"″秒]*\s*(?P<h2>[NSEWnsew北南東西]?)\s*$""", re.X)


def parse_angle(s):
    """'35°12'30.5"' / '35:12:30.5' / '35 12 30.5' / '35.2085' / 'N35°…' → 10進度"""
    t = str(s).strip().replace("’", "'").replace("”", '"').replace("＇", "'").replace("″", '"')
    try:
        return float(t)
    except ValueError:
        pass
    m = _DMS.match(t)
    if not m:
        raise ValueError("角度を解釈できません: %s" % s)
    v = float(m.group("d")) + float(m.group("m") or 0) / 60.0 + float(m.group("s") or 0) / 3600.0
    hemi = (m.group("h1") or m.group("h2") or "").upper()
    if m.group("sg") == "-" or hemi in ("S", "W", "南", "西"):
        v = -v
    return v


def looks_dms(s):
    return bool(re.search(r"[°度′″'\"分秒:NSEWnsew北南東西]", str(s))) or len(str(s).strip().split()) >= 3
