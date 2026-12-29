# -*- coding: utf-8 -*-
"""
FG CAD Studio - 地質・土質模様（ハッチング）を線データとして生成

模様の出典
  土・岩の模様と文字記号は、全国地質調査業協会連合会
  「ボーリング柱状図作成及びボーリングコア取扱い・保管要領（案）・同解説」(2017) の
  表3-1〜3-9（岩盤ボーリング）・表4-1〜4-3（土質ボーリング）に従う（boringlog-extension.js と同じ描き方）。
  柱状図用の模様を、面に敷き詰められるように並べ直している（間隔は柱状図の約1.6倍）。
  植物片・貝殻片・木片・コンクリート・アスファルト・砕石などは要領に無いため自作（SOURCE に明記）。

すべての模様は「線分・折線」に展開されるため、DXF / SFC / P21 にそのまま線として出力でき、
汎用CADで開いても模様が再現される（塗りつぶしは同心の線で表す）。

寸法は用紙上の mm で定義し、scale_unit（1mm あたりの地図単位, 例: 1/500 で m 単位なら 0.5）
を掛けて実座標に変換する。
"""
import math
import random

YORYO = "全地連 要領（案）2017"
# (key, 名称, 分類)。分類の順に並べる
PATTERNS = [
    ("hatch45", "斜線（45°）", "基本"), ("hatch135", "斜線（135°）", "基本"), ("cross", "交差斜線", "基本"),
    ("horiz", "横線", "基本"), ("vert", "縦線", "基本"), ("grid", "格子", "基本"),
    # 土（表4-1・4-2）
    ("clay", "粘土", "土"), ("silt", "シルト", "土"), ("cohesive", "粘性土", "土"),
    ("sand", "砂", "土"), ("sandy_soil", "砂質土", "土"),
    ("gravel", "礫", "土"), ("sandy_gravel", "砂礫", "土"), ("cobble", "玉石", "土"),
    ("organic", "有機質土", "土"), ("peat", "泥炭（高有機質土）", "土"),
    ("volcanic_ash", "火山灰", "土"), ("loam", "ローム", "土"),
    ("fill", "盛土・埋土", "土"), ("topsoil", "表土", "土"), ("talus", "崖錐堆積物", "土"),
    # 混じり（表4-3 の補助記号）と、自作の混入物
    ("gravel_mix", "礫混じり", "混じり・混入物"), ("organic_mix", "有機物混じり", "混じり・混入物"),
    ("shell_mix", "貝殻混じり", "混じり・混入物"),
    ("plant", "植物片", "混じり・混入物"), ("shell", "貝殻片", "混じり・混入物"), ("wood", "木片", "混じり・混入物"),
    ("gravelly_clay", "礫混じり粘土", "混じり・混入物"), ("gravelly_sand", "礫混じり砂", "混じり・混入物"),
    ("plant_clay", "植物片混じり粘土", "混じり・混入物"), ("plant_silt", "植物片混じりシルト", "混じり・混入物"),
    ("shell_sand", "貝殻混じり砂", "混じり・混入物"),
    # 人工物（自作。廃棄物・瓦礫は表4-1）
    ("concrete", "コンクリート", "人工物"), ("asphalt", "アスファルト", "人工物"), ("crushed", "砕石", "人工物"),
    ("waste", "廃棄物", "人工物"), ("rubble", "瓦礫", "人工物"),
    # 堆積岩（表3-1）
    ("conglomerate", "礫岩", "堆積岩"), ("breccia", "角礫岩", "堆積岩"), ("sandstone", "砂岩", "堆積岩"),
    ("siltstone", "シルト岩", "堆積岩"), ("mudstone", "泥岩", "堆積岩"), ("shale", "頁岩", "堆積岩"),
    ("limestone", "石灰岩", "堆積岩"), ("chert", "チャート", "堆積岩"),
    # 火砕岩・火山砕屑物（表3-4・表4-1）
    ("tuff", "凝灰岩", "火砕岩"), ("lapilli_tuff", "火山礫凝灰岩", "火砕岩"), ("tuff_breccia", "凝灰角礫岩", "火砕岩"),
    ("pumice_tuff", "軽石凝灰岩", "火砕岩"), ("welded_tuff", "溶結凝灰岩", "火砕岩"),
    ("volcanic_breccia", "火山角礫岩", "火砕岩"), ("pumice", "軽石", "火砕岩"), ("scoria", "スコリア", "火砕岩"),
    # 火成岩（表3-3・3-4）
    ("granite", "花崗岩", "火成岩"), ("rhyolite", "流紋岩", "火成岩"), ("andesite", "安山岩", "火成岩"),
    ("basalt", "玄武岩", "火成岩"), ("lava", "溶岩（ブロック溶岩）", "火成岩"),
    # 変成岩（表3-5）
    ("gneiss", "片麻岩", "変成岩"), ("schist", "結晶片岩", "変成岩"), ("slate", "粘板岩", "変成岩"),
    ("serpentinite", "蛇紋岩", "変成岩"),
    # 岩相（表3-8・3-9）
    ("weathered", "風化岩・軟岩", "岩相"), ("fault", "断層破砕帯", "岩相"),
]
PATTERN_NAMES = dict((k, n) for k, n, _ in PATTERNS)
PATTERN_GROUP = dict((k, g) for k, _, g in PATTERNS)

# 文字記号（要領）。似た模様を見分けるため凡例に添える
SYMBOLS = {
    "clay": "C", "silt": "M", "cohesive": "Cs", "sand": "S", "sandy_soil": "SF", "gravel": "G", "sandy_gravel": "GS",
    "cobble": "B", "organic": "O", "peat": "Pt", "volcanic_ash": "VA", "loam": "Lm", "fill": "BS", "topsoil": "SF",
    "talus": "Tl", "gravel_mix": "(-G)", "organic_mix": "(-O)", "shell_mix": "(-Sh)",
    "gravelly_clay": "C(-G)", "gravelly_sand": "S(-G)", "plant_clay": "C(-O)", "plant_silt": "M(-O)", "shell_sand": "S(-Sh)",
    "waste": "W", "rubble": "BG",
    "conglomerate": "Cg", "breccia": "Br", "sandstone": "Ss", "siltstone": "Slt", "mudstone": "Ms", "shale": "Sh",
    "limestone": "Ls", "chert": "Cht", "tuff": "Tf", "lapilli_tuff": "Lt", "tuff_breccia": "Tb", "pumice_tuff": "Ptf",
    "welded_tuff": "Wtf", "volcanic_breccia": "Vb", "pumice": "Pm", "scoria": "Sc",
    "granite": "Gr", "rhyolite": "Ry", "andesite": "An", "basalt": "Ba", "lava": "Blv",
    "gneiss": "Gn", "schist": "Qsct", "slate": "Sl", "serpentinite": "Sp", "weathered": "WR",
}
# 出典
SOURCE = {}
for _k, _n, _g in PATTERNS:
    SOURCE[_k] = "一般的なハッチ" if _g == "基本" else YORYO
for _k in ("plant", "shell", "wood", "concrete", "asphalt", "crushed"):
    SOURCE[_k] = "自作"
SOURCE["topsoil"] = YORYO + " 表4-2"
SOURCE["fault"] = YORYO + " 表3-9 の補助模様7（破砕帯）を面に展開"
for _k in ("plant_clay", "plant_silt", "shell_sand"):
    SOURCE[_k] = YORYO + " の主模様＋自作の混入物"
for _k in ("gravelly_clay", "gravelly_sand"):
    SOURCE[_k] = YORYO + " の主模様＋表4-3 の補助記号"

# 旧版（v0.1.5 まで）のキー・名称 → 新しいキー
ALIASES = {"silty_sand": "sandy_soil", "rock": "weathered", "volcanic": "andesite",
           "斜線": "hatch45", "シルト質砂": "sandy_soil", "玉石・巨礫": "cobble", "有機質土・腐植土": "organic",
           "泥炭": "peat", "火山灰（ローム）": "volcanic_ash", "盛土・埋土": "fill", "植物片": "plant", "貝殻片": "shell",
           "木片・流木": "wood", "岩盤（一般）": "weathered", "頁岩・粘板岩": "shale", "火山岩（安山岩・玄武岩）": "andesite",
           "花崗岩・深成岩": "granite", "片岩・結晶片岩": "schist", "風化岩": "weathered"}


def label(key):
    """選択肢の表示名（分類：名称 文字記号（オリジナル））"""
    sym = SYMBOLS.get(key, "")
    src = SOURCE.get(key, "")
    return "%s：%s%s%s" % (PATTERN_GROUP.get(key, ""), PATTERN_NAMES.get(key, key), (" " + sym) if sym else "",
                          "（オリジナル）" if src == "自作" else "")


LABELS = [label(k) for k, _, _ in PATTERNS]


def resolve(key_or_name):
    """キー・表示名・名称（旧版の名称も可）→ キー。見つからなければ None"""
    s = str(key_or_name or "").replace("（自作）", "（オリジナル）")      # v0.1.45 で表示名を変えた
    if s in PATTERN_NAMES:
        return s
    for k, _, _ in PATTERNS:
        if label(k) == s:
            return k
    for k, n, _ in PATTERNS:
        if n == s:
            return k
    a = ALIASES.get(s)
    return a if a in PATTERN_NAMES else None


U = 1.6          # 柱状図の模様（要領の寸法）→ 面の模様の拡大率


# ---------------------------------------------------------------- 図形部品（単位: mm）
def _circle(cx, cy, r, n=12):
    return [(cx + r * math.cos(2 * math.pi * i / n), cy + r * math.sin(2 * math.pi * i / n)) for i in range(n + 1)]


def _ellipse(cx, cy, rx, ry, rot, n=14):
    cr, sr = math.cos(rot), math.sin(rot)
    out = []
    for i in range(n + 1):
        t = 2 * math.pi * i / n
        x, y = rx * math.cos(t), ry * math.sin(t)
        out.append((cx + x * cr - y * sr, cy + x * sr + y * cr))
    return out


def _rot(pts, cx, cy, a):
    cr, sr = math.cos(a), math.sin(a)
    return [(cx + (x - cx) * cr - (y - cy) * sr, cy + (x - cx) * sr + (y - cy) * cr) for x, y in pts]


def _hlines(x0, y0, x1, y1, sp, off=0.0):
    out = []
    y = math.floor((y0 - off) / sp) * sp + off
    while y <= y1:
        out.append(("L", [(x0, y), (x1, y)]))
        y += sp
    return out


class _P(object):
    """模様の部品を集める。L: クリップする線、G: 記号（全部の線が内側にあるときだけ残す）"""

    def __init__(self, bb, rnd):
        self.bb = bb
        self.rnd = rnd
        self.out = []

    # ---- 線
    def L(self, pts):
        self.out.append(("L", list(pts)))

    def G(self, strokes):
        self.out.append(("G", [list(s) for s in strokes]))

    def hlines(self, dy, off=0.0):
        x0, y0, x1, y1 = self.bb
        dy *= U
        j = math.floor(y0 / dy) - 1
        while j * dy <= y1 + dy:
            self.L([(x0 - 1, j * dy + off * U), (x1 + 1, j * dy + off * U)])
            j += 1

    def vlines(self, dx):
        x0, y0, x1, y1 = self.bb
        dx *= U
        i = math.floor(x0 / dx) - 1
        while i * dx <= x1 + dx:
            self.L([(i * dx, y0 - 1), (i * dx, y1 + 1)])
            i += 1

    def dashes(self, dy, dash, gap, stagger=True, ph=0, vertical=False):
        x0, y0, x1, y1 = self.bb
        dy, dash, gap = dy * U, dash * U, gap * U
        p = dash + gap
        if vertical:
            x0, y0, x1, y1 = y0, x0, y1, x1
        j = math.floor(y0 / dy) - 1
        while j * dy <= y1 + dy:
            off = p / 2 if (stagger and (j + ph) % 2) else 0.0
            x = math.floor((x0 - off) / p) * p + off - p
            while x < x1 + p:
                seg = [(x, j * dy), (x + dash, j * dy)]
                self.L([(b, a) for a, b in seg] if vertical else seg)
                x += p
            j += 1

    def _uv(self, deg):
        """傾いた座標 (u, v) の範囲と、(u, v) → (x, y) の変換"""
        x0, y0, x1, y1 = self.bb
        c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
        cs = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        us = [x * c + y * s for x, y in cs]
        vs = [-x * s + y * c for x, y in cs]
        return (min(us) - 1, max(us) + 1, min(vs) - 1, max(vs) + 1), (lambda u, v: (u * c - v * s, u * s + v * c))

    def diag(self, sp, deg, pair=0.0):
        (u0, u1, v0, v1), T = self._uv(deg)
        sp *= U
        v = math.floor(v0 / sp) * sp
        while v <= v1:
            self.L([T(u0, v), T(u1, v)])
            if pair:
                self.L([T(u0, v + pair * U), T(u1, v + pair * U)])
            v += sp

    def waves(self, sp, deg, amp, per, dbl=0.0):
        (u0, u1, v0, v1), T = self._uv(deg)
        sp, amp, per = sp * U, amp * U, per * U
        v = math.floor(v0 / sp) * sp
        n = int((u1 - u0) / (per / 8)) + 1
        while v <= v1 + sp:
            for o in ([0.0, dbl * U] if dbl else [0.0]):
                self.L([T(u0 + k * per / 8, v + o + amp * math.sin(2 * math.pi * (u0 + k * per / 8) / per))
                        for k in range(n + 1)])
            v += sp

    def brick(self, rowH, ln, joint=90.0, deg=0.0):
        (u0, u1, v0, v1), T = self._uv(deg)
        rowH, ln = rowH * U, ln * U
        jx = rowH / math.tan(math.radians(joint))
        j = math.floor(v0 / rowH)
        while j * rowH <= v1:
            v = j * rowH
            self.L([T(u0, v), T(u1, v)])
            off = ln / 2 if j % 2 else 0.0
            u = math.floor((u0 - off) / ln) * ln + off - ln
            while u <= u1 + ln:
                self.L([T(u, v), T(u + jx, v + rowH)])
                u += ln
            j += 1

    # ---- 格子点
    def grid(self, dx, dy, fn, stagger=True, ph=0, jitter=0.0):
        x0, y0, x1, y1 = self.bb
        dx, dy = dx * U, dy * U
        j = math.floor(y0 / dy) - 1
        while j * dy <= y1 + dy:
            off = dx / 2 if (stagger and (j + ph) % 2) else 0.0
            i = math.floor((x0 - off) / dx) - 1
            while i * dx + off <= x1 + dx:
                x, y = i * dx + off, j * dy + dy / 2
                if jitter:
                    x += self.rnd.uniform(-jitter, jitter) * dx
                    y += self.rnd.uniform(-jitter, jitter) * dy
                fn(x, y, i, j)
                i += 1
            j += 1

    # ---- 記号（r などは要領の寸法、内部で U 倍）
    def ring(self, r):
        return lambda x, y, *a: self.G([_circle(x, y, r * U, 10 if r < 0.3 else 14)])

    def dot(self, r):
        """塗った点（線だけのCADでも点に見えるよう、小さな円と中の円）"""
        def f(x, y, *a):
            R = r * U
            st = [_circle(x, y, R, 6 if R < 0.2 else 10)]
            if R >= 0.25:
                st.append(_circle(x, y, R * 0.5, 8))
            if R >= 0.5:
                st.append(_circle(x, y, R * 0.2, 6))
            self.G(st)
        return f

    def ell(self, rx, ry):
        return lambda x, y, *a: self.G([_ellipse(x, y, rx * U, ry * U, 0.0, 16)])

    def tri(self, s, filled=False, rot=None):
        def f(x, y, *a):
            S = s * U
            base = [(-S, -S * 0.75), (S, -S * 0.75), (0, S * 0.85), (-S, -S * 0.75)]
            ang = rot(x, y) if rot else 0.0
            st = [_rot([(x + p[0], y + p[1]) for p in base], x, y, ang)]
            if filled:
                for k in (0.62, 0.3):
                    st.append(_rot([(x + p[0] * k, y + p[1] * k) for p in base], x, y, ang))
            self.G(st)
        return f

    def mk(self, s, strokes, rot=0.0):
        def f(x, y, *a):
            S = s * U
            st = []
            for a0, b0, c0, d0 in strokes:
                st.append(_rot([(x + a0 * S, y + b0 * S), (x + c0 * S, y + d0 * S)], x, y, rot))
            self.G(st)
        return f

    def poly(self, s, pts, rot=0.0, closed=True):
        S = s * U
        q = [(p[0] * S, p[1] * S) for p in pts]
        if closed:
            q = q + [q[0]]
        return lambda x, y, *a: self.G([_rot([(x + p[0], y + p[1]) for p in q], x, y, rot)])


PLUS = [(-1, 0, 1, 0), (0, -1, 0, 1)]
PLUS2V = [(-1, 0, 1, 0), (-0.3, -1, -0.3, 1), (0.3, -1, 0.3, 1)]
XM = [(-1, -1, 1, 1), (-1, 1, 1, -1)]
ELL = [(-0.6, 0.9, -0.6, -0.7), (-0.6, -0.7, 0.9, -0.7)]
VEE = [(-1, 0.6, 0, -0.6), (0, -0.6, 1, 0.6)]
CARET = [(-1, -0.6, 0, 0.6), (0, 0.6, 1, -0.6)]
HAH = [(-0.9, -0.7, -0.15, 0.7), (0.15, 0.7, 0.9, -0.7)]
GT = [(-0.8, 0.6, 0.8, 0), (0.8, 0, -0.8, -0.6)]
LT = [(0.8, 0.6, -0.8, 0), (-0.8, 0, 0.8, -0.6)]
TICK2 = [(-0.25, -1, -0.25, 1), (0.25, -1, 0.25, 1)]
TUFT = [(0, -1, 0, 0.1), (0, 0.1, -0.55, 0.7), (-0.55, 0.7, -0.75, 1), (0, 0.1, 0.55, 0.7), (0.55, 0.7, 0.75, 1)]
ANG = [(-0.7, -0.5), (0.6, -0.6), (0.8, 0.2), (-0.1, 0.7)]


def _h(i, j, n):
    return (((i * 73856093) ^ (j * 19349663)) & 0xffffffff) % n


def _slashes(P, dx, dy, ln):
    def f(x, y, i, j):
        a = math.radians([-25, 20, -10, 30, 0, -35][_h(i, j, 6)])
        h = ln * U / 2
        P.G([[(x - h * math.cos(a), y - h * math.sin(a)), (x + h * math.cos(a), y + h * math.sin(a))]])
    P.grid(dx, dy, f, True)


# ---- 自作の混入物・人工物
def _plant(P, x, y, s=1.0):
    """植物片: 小枝（主軸＋2本の側枝＋先の葉）"""
    a = P.rnd.uniform(0, math.pi)
    S = 0.75 * U * s
    st = [[(-1.0 * S, 0), (1.0 * S, 0)],
          [(-0.3 * S, 0), (0.05 * S, 0.45 * S)], [(0.25 * S, 0), (0.6 * S, -0.4 * S)],
          _ellipse(1.18 * S, 0, 0.22 * S, 0.09 * S, 0.0, 10)]
    P.G([_rot([(x + p[0], y + p[1]) for p in q], x, y, a) for q in st])


def _shell(P, x, y, s=1.0):
    """貝殻片: 扇形の殻と放射肋"""
    a = P.rnd.uniform(-0.8, 0.8) + (math.pi if P.rnd.random() < 0.3 else 0.0)
    R = 0.55 * U * s
    arc = [(R * math.cos(math.pi * k / 10), R * math.sin(math.pi * k / 10)) for k in range(11)]
    st = [arc + [(-R * 0.45, -R * 0.25), (R * 0.45, -R * 0.25), arc[0]]]
    for t in (0.3, 0.5, 0.7):
        st.append([(R * 0.45 * (2 * t - 1), -R * 0.25), (R * 0.9 * math.cos(math.pi * t), R * 0.9 * math.sin(math.pi * t))])
    P.G([_rot([(x + p[0], y + p[1]) for p in q], x, y, a) for q in st])


def _wood(P, x, y):
    a = P.rnd.uniform(0, math.pi)
    L, W = 0.85 * U, 0.22 * U
    box = [(-L, -W), (L, -W), (L, W), (-L, W), (-L, -W)]
    P.G([_rot([(x + p[0], y + p[1]) for p in q], x, y, a) for q in (box, [(-L * 0.8, 0), (L * 0.6, W * 0.1)])])


def _gen(key, bb, sz, rnd):
    P = _P(bb, rnd)
    k = key
    # ---- 基本（角度は呼び出し側で回す）
    if k in ("hatch45", "hatch135", "horiz", "vert", "cross", "grid"):
        return _hlines(bb[0], bb[1], bb[2], bb[3], 3.0)
    # ---- 土（表4-1・4-2）
    if k == "clay":
        P.hlines(0.9)
    elif k == "silt":
        P.dashes(0.9, 1.1, 0.6, False)
    elif k == "cohesive":
        P.dashes(0.9, 1.1, 0.6, True)
    elif k == "sand":
        P.grid(1.5, 0.8, P.dot(0.09), True)
    elif k == "sandy_soil":
        P.grid(0.9, 0.75, P.dot(0.09), False)
    elif k == "gravel":
        P.grid(1.9, 0.95, P.ring(0.38), True)
    elif k == "sandy_gravel":
        P.grid(2.0, 0.95, P.ring(0.38), True)
        P.grid(2.0, 0.95, lambda x, y, *a: P.dot(0.09)(x + 1.0 * U, y), True)
    elif k == "cobble":
        P.grid(3.6, 2.0, P.ell(0.8, 0.5), True)
    elif k == "organic":
        P.grid(1.6, 1.1, P.mk(0.3, TICK2), False)
    elif k == "peat":
        P.grid(1.6, 1.2, P.mk(0.38, TUFT), False)
    elif k == "volcanic_ash":
        _slashes(P, 1.0, 0.65, 0.7)
    elif k == "loam":
        P.grid(1.2, 0.9, lambda x, y, i, j: P.mk(0.4, VEE if j % 2 else HAH)(x, y), False)
    elif k == "fill":
        P.diag(3.3, 34.0, pair=0.25)
    elif k == "topsoil":
        P.diag(3.3, 34.0)
    elif k == "talus":
        P.grid(1.4, 0.8, P.tri(0.3), True)
    # ---- 混じり（表4-3）・混入物（自作）
    elif k == "gravel_mix":
        P.grid(2.6, 2.0, P.dot(0.16), True, jitter=0.25)
    elif k == "organic_mix":
        P.grid(2.6, 2.0, P.mk(0.15, [(-0.45, -1, -0.45, 1), (0.45, -1, 0.45, 1)]), True, jitter=0.2)
    elif k == "shell_mix":
        P.grid(2.8, 2.2, lambda x, y, *a: P.G([_circle(x, y, 0.22 * U, 12), _circle(x, y - 0.08 * U, 0.12 * U, 8)]), True,
               jitter=0.2)
    elif k == "plant":
        P.grid(3.2, 2.4, lambda x, y, *a: _plant(P, x, y), True, jitter=0.25)
    elif k == "shell":
        P.grid(3.0, 2.4, lambda x, y, *a: _shell(P, x, y), True, jitter=0.25)
    elif k == "wood":
        P.grid(3.6, 2.4, lambda x, y, *a: _wood(P, x, y), True, jitter=0.2)
    elif k == "gravelly_clay":
        P.hlines(0.9)
        P.grid(2.6, 2.0, lambda x, y, *a: P.dot(0.16)(x, y + 0.45 * U), True, jitter=0.0)
    elif k == "gravelly_sand":
        P.grid(1.5, 0.8, P.dot(0.09), True)
        P.grid(3.0, 2.4, P.dot(0.18), True, ph=1, jitter=0.15)
    elif k == "plant_clay":
        P.hlines(0.9)
        P.grid(4.2, 3.0, lambda x, y, *a: _plant(P, x, y, 0.9), True, jitter=0.2)
    elif k == "plant_silt":
        P.dashes(0.9, 1.1, 0.6, False)
        P.grid(4.2, 3.0, lambda x, y, *a: _plant(P, x, y, 0.9), True, jitter=0.2)
    elif k == "shell_sand":
        P.grid(1.5, 0.8, P.dot(0.09), True)
        P.grid(4.0, 3.0, lambda x, y, *a: _shell(P, x, y, 0.9), True, jitter=0.2)
    # ---- 人工物
    elif k == "concrete":
        def conc(x, y, i, j):
            r = P.rnd.random()
            if r < 0.55:
                P.tri(P.rnd.uniform(0.28, 0.45), rot=lambda *a: P.rnd.uniform(0, 2 * math.pi))(x, y)
            else:
                for _ in range(P.rnd.randint(1, 3)):
                    P.dot(0.05)(x + P.rnd.uniform(-0.5, 0.5) * U, y + P.rnd.uniform(-0.4, 0.4) * U)
        P.grid(1.8, 1.5, conc, True, jitter=0.25)
    elif k == "asphalt":
        P.grid(0.75, 0.6, lambda x, y, *a: P.dot(0.045)(x, y), True, jitter=0.35)
        P.grid(2.6, 2.0, lambda x, y, *a: P.poly(P.rnd.uniform(0.22, 0.32), ANG, P.rnd.uniform(0, 6.3))(x, y), True,
               jitter=0.25)
    elif k == "crushed":
        P.grid(1.5, 1.25, lambda x, y, *a: P.poly(P.rnd.uniform(0.32, 0.5), ANG, P.rnd.uniform(0, 6.3))(x, y), True,
               jitter=0.18)
    elif k == "waste":
        P.diag(4.0, -34.0, pair=0.25)
        P.diag(4.0, 34.0)
    elif k == "rubble":
        P.diag(4.0, -34.0)
        P.diag(4.0, 34.0, pair=0.25)
    # ---- 堆積岩（表3-1）
    elif k == "conglomerate":
        P.grid(1.6, 0.95, P.dot(0.38), True)
    elif k == "breccia":
        P.grid(1.9, 1.0, P.poly(0.32, ANG), True)
    elif k == "sandstone":
        P.grid(1.0, 0.5, P.dot(0.07), True)
    elif k == "siltstone":
        P.dashes(0.65, 0.9, 0.5, True, 1)
    elif k == "mudstone":
        P.dashes(0.55, 0.9, 0.45, True)
    elif k == "shale":
        x0, y0, x1, y1 = bb
        dy = 0.45 * U
        j = math.floor(y0 / dy) - 1
        while j * dy <= y1 + dy:
            y = j * dy
            if j % 2:
                x = math.floor(x0 / (1.4 * U)) * 1.4 * U - 1.4 * U
                while x < x1:
                    P.L([(x, y), (x + 0.95 * U, y)])
                    x += 1.4 * U
            else:
                P.L([(x0 - 1, y), (x1 + 1, y)])
            j += 1
    elif k == "limestone":
        P.brick(1.0, 2.4, 90.0)
    elif k == "chert":
        P.brick(1.0, 2.4, 55.0)
    # ---- 火砕岩（表3-4・表4-1）
    elif k == "tuff":
        P.grid(1.6, 0.8, P.mk(0.38, HAH), True)
    elif k in ("lapilli_tuff", "tuff_breccia"):
        sc = 0.25 if k == "lapilli_tuff" else 0.36
        P.grid(1.0 if k == "lapilli_tuff" else 1.25, 0.7 if k == "lapilli_tuff" else 0.85,
               lambda x, y, i, j: (P.mk(0.3, HAH) if (i + j) % 2 else P.tri(sc, True))(x, y), False)
    elif k == "pumice_tuff":
        P.grid(1.0, 0.7, lambda x, y, i, j: (P.mk(0.3, HAH) if (i + j) % 2 else P.tri(0.25))(x, y), False)
    elif k == "welded_tuff":
        P.grid(0.8, 0.6, lambda x, y, i, j: P.mk(0.3, LT if i % 2 else GT)(x, y), False)
    elif k == "volcanic_breccia":
        P.grid(1.4, 0.8, P.tri(0.32, True), True)
    elif k == "pumice":
        P.grid(2.0, 1.1, P.tri(0.35), True)
    elif k == "scoria":
        P.grid(2.0, 1.1, P.tri(0.35, True), True)
    # ---- 火成岩（表3-3・3-4）
    elif k == "granite":
        P.grid(2.0, 1.1, P.mk(0.4, PLUS), True)
    elif k == "rhyolite":
        P.grid(1.6, 0.75, P.mk(0.38, ELL), True)
    elif k == "andesite":
        P.grid(2.0, 1.1, P.mk(0.5, VEE), True)
    elif k == "basalt":
        P.grid(1.6, 0.8, P.mk(0.38, VEE), True)
    elif k == "lava":
        P.grid(2.0, 1.1, P.mk(0.45, CARET), True)
    # ---- 変成岩（表3-5）
    elif k == "gneiss":
        P.waves(1.8, 50.0, 0.18, 1.2, dbl=0.18)
    elif k == "schist":
        P.waves(1.4, 50.0, 0.18, 1.2)
    elif k == "slate":
        P.hlines(0.45)
    elif k == "serpentinite":
        P.grid(2.6, 1.3, P.mk(0.38, PLUS2V), True)
    # ---- 岩相
    elif k == "weathered":
        P.dashes(0.55, 0.55, 0.35, False, vertical=True)
    elif k == "fault":
        P.diag(0.9, 45.0)
        P.diag(0.9, -45.0)
    else:
        return _hlines(bb[0], bb[1], bb[2], bb[3], 3.0)
    return P.out


EXTRA_ANGLE = {"hatch45": 45.0, "hatch135": 135.0, "horiz": 0.0, "vert": 90.0, "cross": 45.0, "grid": 0.0}


# ---------------------------------------------------------------- クリップ
def point_in_rings(p, rings):
    x, y = p
    inside = False
    for ring in rings:
        n = len(ring)
        j = n - 1
        for i in range(n):
            xi, yi = ring[i][0], ring[i][1]
            xj, yj = ring[j][0], ring[j][1]
            if (yi > y) != (yj > y):
                xx = (xj - xi) * (y - yi) / (yj - yi) + xi
                if x < xx:
                    inside = not inside
            j = i
    return inside


def _seg_ts(a, b, rings):
    ts = [0.0, 1.0]
    dx, dy = b[0] - a[0], b[1] - a[1]
    for ring in rings:
        for i in range(len(ring) - 1):
            p, q = ring[i], ring[i + 1]
            ex, ey = q[0] - p[0], q[1] - p[1]
            den = dx * ey - dy * ex
            if abs(den) < 1e-15:
                continue
            wx, wy = p[0] - a[0], p[1] - a[1]
            t = (wx * ey - wy * ex) / den
            u = (wx * dy - wy * dx) / den
            if 0.0 < t < 1.0 and -1e-12 <= u <= 1 + 1e-12:
                ts.append(t)
    return sorted(ts)


def clip_polyline(pts, rings):
    """折線を多角形（外周＋穴, 偶奇判定）でクリップ → 折線のリスト"""
    out = []
    cur = []
    for k in range(len(pts) - 1):
        a, b = pts[k], pts[k + 1]
        ts = _seg_ts(a, b, rings)
        for i in range(len(ts) - 1):
            t0, t1 = ts[i], ts[i + 1]
            if t1 - t0 < 1e-12:
                continue
            tm = (t0 + t1) / 2
            m = (a[0] + (b[0] - a[0]) * tm, a[1] + (b[1] - a[1]) * tm)
            p0 = (a[0] + (b[0] - a[0]) * t0, a[1] + (b[1] - a[1]) * t0)
            p1 = (a[0] + (b[0] - a[0]) * t1, a[1] + (b[1] - a[1]) * t1)
            if point_in_rings(m, rings):
                if cur and abs(cur[-1][0] - p0[0]) < 1e-12 and abs(cur[-1][1] - p0[1]) < 1e-12:
                    cur.append(p1)
                else:
                    if len(cur) >= 2:
                        out.append(cur)
                    cur = [p0, p1]
            else:
                if len(cur) >= 2:
                    out.append(cur)
                cur = []
    if len(cur) >= 2:
        out.append(cur)
    return out


def _fully_inside(pts, rings):
    if not all(point_in_rings(p, rings) for p in pts):
        return False
    for k in range(len(pts) - 1):
        if len(_seg_ts(pts[k], pts[k + 1], rings)) > 2:
            return False
    return True


# ---------------------------------------------------------------- メイン
def generate(key, rings, scale_unit, size=1.0, angle=0.0, seed=1, whole_symbols=True, spacing=None):
    """模様を生成。

    rings: [[(x,y),...] 外周, [穴], ...]（閉じた座標列）
    scale_unit: 用紙 1mm あたりの実座標単位（例: 1/500, m単位 → 0.5）
    size: 模様の大きさ倍率
    angle: 模様の回転角（度）
    spacing: 線ハッチの間隔(mm)。None なら既定
    戻り値: 折線のリスト（実座標）
    """
    key = resolve(key) or key
    rings = [[(float(p[0]), float(p[1])) for p in r] for r in rings if len(r) >= 3]
    rings = [r if r[0] == r[-1] else r + [r[0]] for r in rings]
    if not rings:
        return []
    k = float(scale_unit) * float(size)
    xs = [p[0] for r in rings for p in r]
    ys = [p[1] for r in rings for p in r]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    out = []
    angles = [angle + EXTRA_ANGLE.get(key, 0.0)]
    if key == "cross":
        angles.append(angle + 135.0)
    if key == "grid":
        angles.append(angle + 90.0)
    for ang in angles:
        a = math.radians(ang)
        ca, sa = math.cos(-a), math.sin(-a)
        # 多角形を模様座標系（mm）へ
        loc = [[(((x - cx) * ca - (y - cy) * sa) / k, ((x - cx) * sa + (y - cy) * ca) / k) for x, y in r] for r in rings]
        lx = [p[0] for r in loc for p in r]
        ly = [p[1] for r in loc for p in r]
        bb = (min(lx), min(ly), max(lx), max(ly))
        rnd = random.Random(seed)
        prims = _gen(key, bb, 1.0, rnd)
        if spacing and key in EXTRA_ANGLE:
            prims = _hlines(bb[0], bb[1], bb[2], bb[3], float(spacing))
        cb, sb = math.cos(a), math.sin(a)

        def back(p):
            x, y = p[0] * k, p[1] * k
            return (cx + x * cb - y * sb, cy + x * sb + y * cb)
        for kind, pts in prims:
            if kind == "G":
                # 記号: すべての線が内側にあるときだけ残す（端で欠けた記号を出さない）
                if not (bb[0] - 3 <= pts[0][0][0] <= bb[2] + 3 and bb[1] - 3 <= pts[0][0][1] <= bb[3] + 3):
                    continue
                if not whole_symbols or all(_fully_inside(s, loc) for s in pts):
                    for s in pts:
                        out.append([back(p) for p in s])
                continue
            if kind == "S" and whole_symbols:
                # 記号の外接範囲で事前判定
                if not (bb[0] - 3 <= pts[0][0] <= bb[2] + 3):
                    continue
                if _fully_inside(pts, loc):
                    out.append([back(p) for p in pts])
            else:
                for piece in clip_polyline(pts, loc):
                    out.append([back(p) for p in piece])
    return out
