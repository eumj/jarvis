"""Pixel art for the closet page: base character, wearable items, icons, loot box.

Every drawing is a dict {(row, col): "#rrggbb"} on the base character's 16x27
grid. Item drawings are layered on the character in the same grid, so an
overlay only holds the pixels it changes. Epic and legendary items reach
outside the grid (negative rows/cols) for wings, hats and sparkles.

The same drawings were designed in Figma first; this module is what the app
renders. It holds data only, no user input ever reaches the SVG text.
"""
from functools import lru_cache
from html import escape

K = "#1d2330"   # outline ink

_BASE_ROWS = [
    "................", "................", "................",
    "....kkkkkkkk....", "...khhhhhhhhk...", "..khhhhhhhhhhk..", "..khhhhhhhhhhk..",
    "..khsssssssshk..", "..kssssssssssk..", "..kssessssessk..", "..kspsssssspsk..",
    "...kssskksssk...", "......kssk......", "...kuuuuuuuuk...", "..kuuuuuuuuuuk..",
    "..kskuuuuuuksk..", "..kskuuuuuuksk..", "..kskuuuuuuksk..", "..kskuuuuuuksk..",
    "..kskbbbbbbksk..", "...kkbbbbbbkk...", "....kbbkkbbk....", "....ksskkssk....",
    "....ksskkssk....", "....ksskkssk....", "...kdddkkdddk...", "...kkkk..kkkk...",
]
_BASE_PAL = {"k": K, "h": "#5c3a21", "s": "#f5cfa6", "e": K, "p": "#f4a3a3",
             "u": "#eef0f4", "b": "#9aa3b2", "d": "#4a4f5c"}


def _grid(rows, pal):
    return {(r, c): pal[ch] for r, row in enumerate(rows)
            for c, ch in enumerate(row) if ch in pal}


BASE = _grid(_BASE_ROWS, _BASE_PAL)


def _b(r, c):
    return _BASE_ROWS[r][c] if 0 <= r < len(_BASE_ROWS) and 0 <= c < 16 else "."


def _put(m, cells, col):
    for rc in cells:
        m[rc] = col


def _hline(m, r, c0, c1, col):
    for c in range(c0, c1 + 1):
        m[(r, c)] = col


def _mirror(m, cells):
    for r, c, col in cells:
        m[(r, c)] = col
        m[(r, 15 - c)] = col


def _top(pat, long=True):
    """Paint the shirt area: torso, shoulders and sleeves (long or short)."""
    m = {}
    for r in range(13, 20):
        for c in range(16):
            ch = _b(r, c)
            sleeve = ch == "s" and c in (3, 12) and 15 <= r <= (18 if long else 15)
            if ch == "u" or sleeve:
                m[(r, c)] = pat(r, c)
    return m


def _bottom(pat, long=True):
    """Paint the trousers area: waist and hips, plus the legs when long."""
    m = {}
    for r in range(19, 25):
        for c in range(16):
            ch = _b(r, c)
            if ch == "b" or (ch == "s" and r >= 22 and long):
                m[(r, c)] = pat(r, c)
    return m


def _outline(m, col=K):
    add = [(r + dr, c + dc) for (r, c) in m for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1))
           if (r + dr, c + dc) not in m]
    for rc in add:
        m[rc] = col
    return m


def _sparkle(m, r, c, arm, center="#ffffff"):
    _put(m, [(r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1)], arm)
    m[(r, c)] = center


_DRAW = {}      # name -> function returning the overlay
ITEM_INFO = {}  # name -> (grade, slot)


def _item(slot, grade, name):
    def deco(fn):
        _DRAW[name] = fn
        ITEM_INFO[name] = (grade, slot)
        return fn
    return deco


# ===== 옷 =====================================================================
@_item("옷", "일반", "흰 티셔츠")
def _():
    return _top(lambda r, c: "#d5dae3" if r == 18 or (c == 10 and r >= 15) else "#ffffff", long=False)


@_item("옷", "일반", "회색 후드")
def _():
    m = _top(lambda r, c: "#8b94a5")
    _hline(m, 13, 4, 11, "#6c7485")
    _put(m, [(17, 6), (17, 7), (17, 8), (17, 9), (18, 6), (18, 9)], "#6c7485")
    _put(m, [(14, 7), (15, 7)], "#c3c9d4")
    return m


@_item("옷", "일반", "초록 맨투맨")
def _():
    return _top(lambda r, c: "#548a59" if r in (13, 18) else "#6aa86f")


@_item("옷", "일반", "노란 반팔티")
def _():
    return _top(lambda r, c: "#f2b705" if r == 18 else "#ffd43b", long=False)


@_item("옷", "희귀", "가죽 재킷")
def _():
    m = _top(lambda r, c: "#4a2a17" if c == 7 else "#6a3b22" if c == 10 and r >= 15 else "#7a4528")
    _put(m, [(13, 5), (13, 10), (14, 5), (14, 10), (17, 5), (17, 9)], "#4a2a17")
    _put(m, [(13, 7), (13, 8)], "#eef0f4")
    _put(m, [(15, 7)], "#ced4da")
    return m


@_item("옷", "희귀", "스트라이프 셔츠")
def _():
    m = _top(lambda r, c: "#3a5bd9" if r % 2 else "#ffffff")
    _put(m, [(13, 5), (13, 6), (13, 9), (13, 10), (18, 3), (18, 12)], "#1c2b6b")
    _put(m, [(14, 7), (16, 7), (18, 7)], "#ced4da")
    return m


@_item("옷", "희귀", "체크 셔츠")
def _():
    m = _top(lambda r, c: "#7a1c1c" if r % 3 == 0 or c % 3 == 0 else "#c92a2a")
    _put(m, [(13, 5), (13, 6), (13, 9), (13, 10)], "#ffffff")
    return m


@_item("옷", "희귀", "청 재킷")
def _():
    m = _top(lambda r, c: "#2f5d99" if c == 7 else "#4c7fc0")
    _put(m, [(13, 4), (13, 5), (13, 10), (13, 11), (14, 4), (14, 11)], "#e9ecef")
    _put(m, [(15, 7), (17, 7)], "#ffd43b")
    _put(m, [(15, 5), (15, 10), (18, 3), (18, 12)], "#2f5d99")
    return m


@_item("옷", "에픽", "별빛 망토")
def _():
    g = lambda r: "#5f3dc4" if r <= 15 else "#4b2a8a" if r <= 18 else "#3b1f6e"
    m = _top(lambda r, c: g(r))
    for r in range(14, 25):
        m[(r, 1)] = m[(r, 14)] = g(r)
        m[(r, 0)] = m[(r, 15)] = K
    _put(m, [(13, 0), (13, 1), (13, 14), (13, 15)], K)
    _hline(m, 25, 0, 1, K)
    _hline(m, 25, 14, 15, K)
    _put(m, [(22, 1), (23, 1), (24, 1), (22, 14), (23, 14), (24, 14)], "#c92a2a")
    _hline(m, 13, 4, 11, "#f5d76e")
    _put(m, [(14, 7), (14, 8)], "#ff6b6b")
    _put(m, [(16, 6), (17, 9), (15, 10), (18, 6), (16, 1), (19, 14), (21, 1), (20, 14)], "#f5d76e")
    _put(m, [(17, 5), (18, 14), (15, 1)], "#ffffff")
    _put(m, [(12, -1), (18, 16), (24, -1), (9, 16), (21, 17)], "#fff3bf")
    _sparkle(m, 10, -1, "#f5d76e")
    return m


@_item("옷", "에픽", "네온 점퍼")
def _():
    g = lambda r: "#3ee06a" if r <= 15 else "#20c997" if r <= 17 else "#3bc9db"
    m = _top(lambda r, c: "#ff4fa3" if r in (14, 18) else "#ffffff" if c == 7 and r >= 15 else g(r))
    _put(m, [(16, 9)], "#ffe14d")
    _put(m, [(14, 1), (16, 1), (15, 14), (17, 14)], "#b2f2bb")
    _put(m, [(12, 15), (19, 0)], "#fcc2d7")
    _sparkle(m, 11, 16, "#ff4fa3")
    return m


@_item("옷", "에픽", "오로라 코트")
def _():
    g = lambda r: "#3bc9db" if r <= 15 else "#748ffc" if r <= 18 else "#da77f2" if r <= 21 else "#f783ac"
    m = _top(lambda r, c: g(r))
    for r in range(19, 24):
        for c in range(4, 12):
            m[(r, c)] = g(r)
    for r in range(20, 24):
        m[(r, 3)] = m[(r, 12)] = K
    _hline(m, 24, 3, 12, K)
    _hline(m, 13, 3, 12, "#ffffff")
    _put(m, [(12, 5), (12, 10)], "#ffffff")
    _hline(m, 19, 4, 11, "#343a40")
    _put(m, [(19, 7), (19, 8)], "#ffe066")
    _put(m, [(15, 5), (17, 9), (21, 6), (22, 10), (16, 10)], "#ffffff")
    _put(m, [(14, 0), (11, 14)], "#99e9f2")
    _put(m, [(18, 15), (16, 0)], "#d0bfff")
    _put(m, [(22, 1), (23, 14)], "#fcc2d7")
    return m


@_item("옷", "레전더리", "용의 갑옷")
def _():
    def pat(r, c):
        if r >= 17:
            return "#b3261e" if (r + c) % 2 else "#8a1c16"
        return "#e03131" if (r + c) % 2 else "#b3261e"
    m = _top(pat)
    _hline(m, 13, 4, 11, "#f0b429")
    _put(m, [(13, 5), (13, 10)], "#ffd43b")
    _put(m, [(15, 7), (15, 8), (17, 7), (17, 8)], "#b07d12")
    _put(m, [(16, 7)], "#c5f6fa")
    _put(m, [(16, 8)], "#4dd4ff")
    _hline(m, 19, 5, 10, "#5c0f0b")
    _put(m, [(19, 7), (19, 8)], "#f0b429")
    _mirror(m, [(14, 1, "#f0b429"), (14, 2, "#f0b429"), (14, 3, "#f0b429"), (15, 1, "#f0b429"),
                (15, 2, "#f0b429"), (13, 1, "#ffd43b"), (13, 2, "#ffd43b"), (13, 3, "#ffd43b"),
                (12, 1, "#b07d12"), (11, 1, "#b07d12"), (12, 3, "#b07d12"), (16, 1, K)])
    _put(m, [(10, -1), (18, -1), (9, 16), (17, 16)], "#ff922b")
    _put(m, [(14, -2), (13, 17)], "#ffe066")
    _put(m, [(22, 0), (21, 15)], "#ffa94d")
    _sparkle(m, 7, -1, "#ff922b", "#ffe066")
    _sparkle(m, 24, 16, "#ffa94d")
    return m


@_item("옷", "레전더리", "불사조 로브")
def _():
    g = lambda r: "#ffd43b" if r <= 15 else "#ff922b" if r <= 18 else "#e8590c" if r <= 21 else "#c92a2a"
    m = _top(lambda r, c: "#f0b429" if c == 7 else g(r))
    for r in range(19, 24):
        for c in range(4, 12):
            m[(r, c)] = "#f0b429" if c == 7 else g(r)
    for r in range(20, 24):
        m[(r, 3)] = m[(r, 12)] = K
    _hline(m, 24, 3, 12, K)
    _hline(m, 23, 4, 11, "#f0b429")
    _hline(m, 13, 4, 11, "#b07d12")
    _put(m, [(16, 5), (17, 10), (20, 5), (21, 10)], "#ffe066")
    _put(m, [(15, 7)], "#ffffff")
    _mirror(m, [(10, 0, "#ffe066"), (11, -1, "#ffd43b"), (11, 0, "#ff922b"), (12, -2, "#ffd43b"),
                (12, -1, "#ff922b"), (12, 0, "#e8590c"), (12, 1, "#ff922b"), (13, -2, "#ff922b"),
                (13, -1, "#e8590c"), (13, 0, "#c92a2a"), (13, 1, "#e8590c"), (14, -1, "#ff922b"),
                (14, 0, "#e8590c"), (14, 1, "#c92a2a"), (15, -2, "#ffd43b"), (15, 0, "#ff922b"),
                (15, 1, "#e8590c"), (16, -1, "#ffd43b"), (16, 1, "#ff922b"), (17, 0, "#ffe066"),
                (18, 1, "#ffd43b")])
    _put(m, [(8, 1)], "#ffa94d")
    _put(m, [(7, 14)], "#ffe066")
    _sparkle(m, 6, -1, "#ff922b", "#fff3bf")
    _sparkle(m, 6, 16, "#ff922b", "#fff3bf")
    _put(m, [(25, 1), (25, 14)], "#ffa94d")
    _put(m, [(24, -1), (24, 16)], "#ffe066")
    return m


# ===== 바지 ====================================================================
@_item("바지", "일반", "청바지")
def _():
    return _bottom(lambda r, c: "#2c5491" if r == 19 else "#3b6fb6")


@_item("바지", "일반", "면 반바지")
def _():
    return _bottom(lambda r, c: "#b9a284" if r == 19 else "#d8c3a5", long=False)


@_item("바지", "일반", "회색 트레이닝 바지")
def _():
    return _bottom(lambda r, c: "#868e96" if r == 19 else "#adb5bd")


@_item("바지", "희귀", "카고 팬츠")
def _():
    m = _bottom(lambda r, c: "#6b7a3a")
    _hline(m, 19, 5, 10, "#3b2f1e")
    _put(m, [(19, 7)], "#ced4da")
    _put(m, [(21, 5), (21, 10)], "#8a9a50")
    _put(m, [(22, 5), (22, 10), (23, 5), (23, 10)], "#4f5c28")
    return m


@_item("바지", "희귀", "슬랙스")
def _():
    m = _bottom(lambda r, c: "#5b6172" if r >= 21 and c in (6, 9) else "#3d4250")
    _hline(m, 19, 5, 10, "#1d1f26")
    _put(m, [(19, 7)], "#ced4da")
    _hline(m, 24, 5, 6, "#2e323d")
    _hline(m, 24, 9, 10, "#2e323d")
    return m


@_item("바지", "희귀", "와이드 데님")
def _():
    m = _bottom(lambda r, c: "#2f4ac0" if r == 19 else "#3b5bdb")
    for r in range(22, 25):
        m[(r, 4)] = m[(r, 11)] = "#3b5bdb"
        m[(r, 3)] = m[(r, 12)] = K
    _hline(m, 24, 4, 6, "#a5d8ff")
    _hline(m, 24, 9, 11, "#a5d8ff")
    _put(m, [(22, 5), (23, 10)], "#e9ecef")
    return m


@_item("바지", "에픽", "달빛 레깅스")
def _():
    g = lambda r: "#3b3f9e" if r <= 20 else "#2b2d6e" if r <= 22 else "#1c1d4a"
    m = _bottom(lambda r, c: g(r))
    _put(m, [(20, 5), (21, 5)], "#fff3bf")
    _put(m, [(19, 6)], "#ffe066")
    _put(m, [(22, 9)], "#ffffff")
    _put(m, [(23, 6), (24, 10), (21, 3), (23, 12)], "#c9d3ff")
    _put(m, [(20, 9)], "#9775fa")
    _sparkle(m, 23, 2, "#9775fa")
    _sparkle(m, 21, 14, "#c9d3ff")
    return m


@_item("바지", "에픽", "번개 무늬 바지")
def _():
    m = _bottom(lambda r, c: "#343a40" if r <= 21 else "#23262f")
    _put(m, [(19, 5), (20, 6), (21, 5), (22, 6), (23, 5), (24, 6),
             (19, 10), (20, 9), (21, 10), (22, 9), (23, 10), (24, 9)], "#ffe14d")
    _put(m, [(20, 6), (22, 6), (21, 10), (23, 10)], "#ffffff")
    _put(m, [(19, 5), (19, 10)], "#fab005")
    _put(m, [(21, 3), (23, 3), (21, 12), (24, 13)], "#74c0fc")
    _put(m, [(22, 2), (22, 13), (18, 15), (19, 14), (20, 15)], "#ffe14d")
    _put(m, [(25, 1), (26, 2)], "#a5d8ff")
    return m


@_item("바지", "레전더리", "시간의 각반")
def _():
    band = {20: "#a9773f", 21: "#ffd43b", 23: "#8d6e3f", 24: "#f0b429"}
    m = _bottom(lambda r, c: band.get(r, "#a9773f"))
    _mirror(m, [(22, 5, "#ffffff"), (22, 6, "#d0ebff"), (21, 4, "#f0b429"),
                (23, 6, "#5c4326"), (20, 5, "#c08a4a")])
    _hline(m, 19, 5, 10, "#5c4326")
    _put(m, [(19, 7), (19, 8)], "#ffd43b")
    _put(m, [(20, 7), (20, 8)], "#b197fc")
    _put(m, [(20, 2), (25, 14)], "#74c0fc")
    _sparkle(m, 23, 2, "#74c0fc")
    _sparkle(m, 21, 14, "#e5dbff")
    _put(m, [(19, 1)], "#b2f2bb")
    _put(m, [(26, 1)], "#e5dbff")
    _put(m, [(18, 14)], "#d0ebff")
    _put(m, [(17, 1), (24, 14)], "#b197fc")
    return m


@_item("바지", "레전더리", "황금 정복자 바지")
def _():
    def pat(r, c):
        if r == 20:
            return "#ffe066"
        if r == 21:
            return "#f0b429"
        if r == 22:
            return "#fff3bf" if c in (5, 9) else "#f0b429"
        if r == 23:
            return "#fff3bf" if c in (5, 9) else "#d99e00"
        return "#b07d12"
    m = _bottom(pat)
    _hline(m, 19, 5, 10, "#b07d12")
    _put(m, [(19, 7)], "#e03131")
    _put(m, [(19, 8)], "#ff8787")
    _put(m, [(19, 5), (19, 10)], "#40c057")
    _put(m, [(22, 6), (22, 10)], "#4dabf7")
    _put(m, [(20, 7), (20, 8)], "#fff9db")
    _mirror(m, [(20, 4, "#fab005"), (21, 4, "#b07d12")])
    _sparkle(m, 21, 2, "#ffe066")
    _sparkle(m, 23, 13, "#ffe066")
    _put(m, [(19, 2), (26, 2)], "#fff3bf")
    _put(m, [(25, 13)], "#fab005")
    _put(m, [(18, 14)], "#ffe066")
    return m


# ===== 악세사리 ================================================================
@_item("악세사리", "일반", "고무 팔찌")
def _():
    m = {}
    _put(m, [(18, 11), (18, 13)], "#c92a2a")
    _put(m, [(18, 12)], "#ff6b6b")
    return m


@_item("악세사리", "일반", "털모자")
def _():
    m, a, d = {}, "#e03131", "#a51d1d"
    _put(m, [(1, 7), (1, 8)], "#ffffff")
    _hline(m, 2, 5, 10, a)
    _hline(m, 3, 4, 11, a)
    _hline(m, 4, 3, 12, a)
    for c in range(2, 14):
        m[(5, c)] = a if c % 2 else d
    _put(m, [(2, 4), (2, 11), (3, 3), (3, 12), (4, 2), (4, 13)], K)
    return m


@_item("악세사리", "일반", "검은 뿔테 안경")
def _():
    m, f = {}, "#2b2b2b"
    for r in (8, 10):
        _hline(m, r, 4, 6, f)
        _hline(m, r, 9, 11, f)
    _put(m, [(9, 3), (9, 4), (9, 6), (9, 7), (9, 8), (9, 9), (9, 11), (9, 12)], f)
    return m


@_item("악세사리", "일반", "야구 모자")
def _():
    m, a = {}, "#1c7ed6"
    _hline(m, 2, 5, 10, a)
    _hline(m, 3, 4, 11, a)
    _hline(m, 4, 3, 12, a)
    _hline(m, 5, 0, 12, "#1864ab")
    _put(m, [(2, 7)], "#1864ab")
    return m


@_item("악세사리", "희귀", "은목걸이")
def _():
    m = {}
    _put(m, [(13, 5), (14, 6), (15, 7), (14, 9)], "#ced4da")
    _put(m, [(13, 10), (15, 8)], "#f1f3f5")
    _put(m, [(16, 7)], "#74c0fc")
    _put(m, [(16, 8)], "#4dabf7")
    _put(m, [(16, 6), (16, 9), (17, 7), (17, 8)], "#adb5bd")
    return m


@_item("악세사리", "희귀", "선글라스")
def _():
    m, f = {}, "#f0b429"
    _hline(m, 8, 4, 11, f)
    _put(m, [(9, 3), (9, 12)], f)
    for c0, c1 in ((4, 6), (9, 11)):
        _hline(m, 9, c0, c1, "#364fc7")
        _hline(m, 10, c0, c1, "#1c7ed6")
    _put(m, [(9, 4), (9, 9)], "#a5d8ff")
    return m


@_item("악세사리", "희귀", "헤드폰")
def _():
    m, band, cup = {}, "#343a40", "#12b886"
    _hline(m, 2, 4, 11, band)
    _put(m, [(3, 3), (3, 12), (4, 2), (4, 13), (5, 2), (5, 13), (6, 2), (6, 13)], band)
    for r in range(7, 11):
        for c in (1, 2, 13, 14):
            m[(r, c)] = cup
    _put(m, [(7, 1), (7, 14)], "#96f2d7")
    _put(m, [(2, 6), (2, 9)], "#495057")
    return m


@_item("악세사리", "에픽", "수정 귀걸이")
def _():
    m = {}
    _mirror(m, [(10, 2, "#f0b429"), (11, 2, "#f0b429"), (12, 1, "#e3fafc"), (12, 2, "#99e9f2"),
                (13, 0, "#c5f6fa"), (13, 1, "#66d9ef"), (13, 2, "#3bc9db"), (14, 1, "#3bc9db"),
                (14, 2, "#1098ad"), (15, 1, "#0b7285")])
    _sparkle(m, 10, -1, "#e5dbff")
    _sparkle(m, 10, 16, "#e5dbff")
    _put(m, [(16, 0), (16, 15)], "#99e9f2")
    return m


@_item("악세사리", "에픽", "은하수 머플러")
def _():
    m = {}
    for r in (12, 13):
        for c in range(4, 12):
            m[(r, c)] = "#5f3dc4" if c <= 5 else "#4c6ef5" if c <= 8 else "#f783ac"
    _put(m, [(13, 12), (14, 12), (14, 13), (15, 13)], "#f783ac")
    _put(m, [(15, 14), (16, 14), (16, 15), (17, 15)], "#faa2c1")
    _put(m, [(18, 15), (12, 6), (12, 10)], "#ffffff")
    _put(m, [(17, 16), (13, 9)], "#ffe066")
    _put(m, [(11, 15), (19, 17)], "#e5dbff")
    _sparkle(m, 10, 16, "#91a7ff")
    return m


@_item("악세사리", "에픽", "마법사 모자")
def _():
    m, p = {}, "#6741d9"
    spans = {-7: (11, 11), -6: (10, 11), -5: (9, 10), -4: (8, 10), -3: (7, 10),
             -2: (6, 10), -1: (6, 11), 0: (5, 11), 1: (5, 11)}
    for r, (a, b) in spans.items():
        _hline(m, r, a, b, p)
    _hline(m, 2, 4, 11, "#fab005")
    _hline(m, 3, 1, 14, "#4527a0")
    _hline(m, 4, 2, 13, "#4527a0")
    _outline(m)
    _put(m, [(2, 7), (2, 8), (-2, 8), (0, 9), (-4, 9)], "#ffe066")
    _put(m, [(0, 6), (-1, 7), (1, 7)], "#fff3bf")
    _sparkle(m, -9, 12, "#ffe066")
    _put(m, [(-3, 3), (1, 16), (-6, 14), (5, -1)], "#d0bfff")
    return m


@_item("악세사리", "레전더리", "영웅의 왕관")
def _():
    m = {}
    _put(m, [(-3, 4)], "#e03131")
    _put(m, [(-3, 7), (-3, 8)], "#4dabf7")
    _put(m, [(-3, 11)], "#40c057")
    _put(m, [(-2, 4), (-2, 6), (-2, 7), (-2, 8), (-2, 9), (-2, 11)], "#f0b429")
    _hline(m, -1, 3, 12, "#f0b429")
    _hline(m, -1, 5, 10, "#c92a2a")
    _put(m, [(-1, 3), (-1, 12)], "#ffe066")
    _hline(m, 0, 3, 12, "#d99e00")
    _put(m, [(0, 5)], "#e03131")
    _put(m, [(0, 7), (0, 8)], "#ffffff")
    _put(m, [(0, 10)], "#40c057")
    _hline(m, 1, 3, 12, "#f0b429")
    _put(m, [(1, 4)], "#fff3bf")
    _hline(m, 2, 3, 12, "#b07d12")
    _outline(m)
    _sparkle(m, -4, 1, "#ffe066")
    _sparkle(m, -4, 14, "#ffe066")
    _sparkle(m, 3, -1, "#4dabf7")
    _sparkle(m, 3, 16, "#e03131")
    _put(m, [(-5, 7), (1, 0), (1, 15)], "#fff3bf")
    _put(m, [(-5, 8)], "#ffe066")
    return m


@_item("악세사리", "레전더리", "세계수 반지")
def _():
    m = {}
    _put(m, [(19, 11), (19, 13)], "#f0b429")
    _put(m, [(19, 12)], "#2f9e44")
    _put(m, [(18, 12), (17, 14)], "#69db7c")
    _put(m, [(20, 14), (19, 14), (18, 15), (17, 15), (16, 14), (15, 15), (14, 15), (13, 14)], "#5c940d")
    _put(m, [(20, 15), (16, 15), (12, 16)], "#37b24d")
    _put(m, [(18, 16), (14, 16), (12, 14)], "#8ce99a")
    _put(m, [(11, 15)], "#faa2c1")
    _put(m, [(11, 16)], "#fcc2d7")
    _put(m, [(21, 15), (19, 16)], "#ffe066")
    _sparkle(m, 22, 14, "#b2f2bb")
    _sparkle(m, 9, 16, "#8ce99a")
    _put(m, [(10, 13), (24, 15)], "#d3f9d8")
    return m


@_item("악세사리", "레전더리", "천상의 날개")
def _():
    m = {}
    fill = lambda r: "#fff9db" if r <= 10 else "#e7f5ff" if r <= 15 else "#d0ebff" if r <= 20 else "#a5d8ff"
    pal = {"P": "#ffe066", "G": "#f0b429", "D": "#b07d12", "C": "#4dabf7"}
    wing = ["....DG..", "...DGPG.", "..DGPWWG", ".DGPWWWW", "DGPWWCWW", "DPWWCWWW", "DPWCWWWW",
            ".DPWWCWW", ".DPWCWWW", "..DPWWCW", ".DPWWCW.", ".DPWCWW.", "..DPWWC.", "..DPWCW.",
            "...DPWW.", "...DPWC.", "....DPW.", "....DW..", ".....D.."]
    for i, row in enumerate(wing):
        r = 6 + i
        for j, ch in enumerate(row):
            col = fill(r) if ch == "W" else pal.get(ch)
            if col:
                m[(r, j - 6)] = m[(r, 15 - (j - 6))] = col
    _hline(m, 0, 4, 11, "#ffe066")
    _put(m, [(1, 3), (1, 12)], "#ffe066")
    _hline(m, -1, 5, 10, "#fff9db")
    _put(m, [(0, 6), (0, 9)], "#ffffff")
    _put(m, [(0, 4), (0, 11), (13, 7), (13, 8), (15, 7), (15, 8)], "#f0b429")
    _put(m, [(14, 7)], "#74c0fc")
    _put(m, [(14, 8)], "#4dabf7")
    _put(m, [(13, 6), (13, 9)], "#b07d12")
    for r, c, col in [(2, -4, "#f783ac"), (1, 19, "#66d9ef"), (25, -3, "#ffd43b"), (25, 18, "#f783ac"),
                      (16, -8, "#66d9ef"), (10, 22, "#ffd43b"), (-4, 2, "#ffd43b"), (-4, 13, "#66d9ef")]:
        _sparkle(m, r, c, col)
    _put(m, [(-1, 1), (-1, 14)], "#fff3bf")
    _put(m, [(20, -6), (20, 21)], "#e5dbff")
    _put(m, [(-3, 7)], "#ffe066")
    _put(m, [(23, -5), (4, 20)], "#b2f2bb")
    _put(m, [(8, -6), (13, 21), (19, -8), (22, 22)], "#fcc2d7")
    return m


# ===== 상자 ====================================================================
_BOX_PAL = {"k": K, "m": "#9a5a2e", "w": "#c8834a", "g": "#f0b429", "y": "#ffe066", "H": "#ffffff"}
_BOX_CLOSED = ["..kkkkkkkkkkkk..", ".kmmmmmmmmmmmmk.", ".kwwwwwwwwwwwwk.", ".kwwwwwwwwwwwwk.",
               ".kggggggggggggk.", ".kkkkkkyykkkkkk.", ".kmmmmkyykmmmmk.", ".kwwwwkkkkwwwwk.",
               ".kwwwwwwwwwwwwk.", ".kwwwwwwwwwwwwk.", ".kggggggggggggk.", ".kmmmmmmmmmmmmk.",
               ".kkkkkkkkkkkkkk.", "................"]
_BOX_OPEN = ["....y..y...y....", "..kkkkkkkkkkkk..", ".kmmmmmmmmmmmmk.", ".kwwwwwwwwwwwwk.",
             ".kkkkkkkkkkkkkk.", ".kyyyyyyyyyyyyk.", ".kyHyyHyyyHyyyk.", ".kkkkkkyykkkkkk.",
             ".kmmmmkyykmmmmk.", ".kwwwwkkkkwwwwk.", ".kwwwwwwwwwwwwk.", ".kggggggggggggk.",
             ".kmmmmmmmmmmmmk.", ".kkkkkkkkkkkkkk."]


def _banded(rows):
    return ["".join("g" if c in (3, 12) and ch in "wm" else ch for c, ch in enumerate(row))
            for row in rows]


# ===== 그리기 ==================================================================
@lru_cache(maxsize=None)
def _overlay(name):
    return dict(_DRAW[name]())


def item_colors(name: str) -> set[str]:
    """Distinct colors in an item's drawing (used to check grade richness)."""
    return set(_overlay(name).values())


def _svg(m, view, size, label):
    r0, c0, h, w = view
    rects = []
    for r in range(r0, r0 + h):
        c = c0
        while c < c0 + w:
            col = m.get((r, c))
            if not col:
                c += 1
                continue
            e = c + 1
            while e < c0 + w and m.get((r, e)) == col:
                e += 1
            rects.append(f'<rect x="{c - c0}" y="{r - r0}" width="{e - c}" height="1" fill="{col}"/>')
            c = e
    width, height = size
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{width}" '
            f'height="{height}" shape-rendering="crispEdges" role="img" '
            f'aria-label="{escape(label, quote=True)}">'
            + "".join(rects) + "</svg>")


# Fixed frame so the character never moves when wings or hats are added.
_STAGE = (-10, -8, 37, 32)      # first row, first col, rows, cols
SLOT_ORDER = ("바지", "옷", "악세사리")   # drawn bottom to top


def character_svg(equipped: dict, scale: int = 9) -> str:
    """The base character with the worn items layered on top."""
    m = dict(BASE)
    for slot in SLOT_ORDER:
        name = equipped.get(slot)
        if name in _DRAW:
            m.update(_overlay(name))
    r0, c0, h, w = _STAGE
    return _svg(m, _STAGE, (w * scale, h * scale), "내 캐릭터")


def icon_svg(name: str, size: int = 64) -> str:
    """Item alone, outlined and cropped to its own bounds. Unknown name: empty box."""
    if name not in _DRAW:
        return _svg({}, (0, 0, 1, 1), (size, size), name)
    m = _outline(dict(_overlay(name)))
    rows = [r for r, _ in m]
    cols = [c for _, c in m]
    side = max(max(rows) - min(rows), max(cols) - min(cols)) + 1
    r0 = min(rows) - (side - (max(rows) - min(rows) + 1)) // 2
    c0 = min(cols) - (side - (max(cols) - min(cols) + 1)) // 2
    return _svg(m, (r0, c0, side, side), (size, size), name)


def box_svg(opened: bool = False, scale: int = 8) -> str:
    rows = _banded(_BOX_OPEN if opened else _BOX_CLOSED)
    return _svg(_grid(rows, _BOX_PAL), (0, 0, len(rows), 16), (16 * scale, len(rows) * scale),
                "열린 상자" if opened else "뽑기 상자")
