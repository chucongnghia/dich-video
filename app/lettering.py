"""Đặt chữ Việt vào đúng chỗ chữ gốc trên hình: chọn cỡ chữ, ngắt dòng, rồi viết thành phụ đề ASS.
Hàm fit và các số ở đây phải giống hệt frontend/src/lettering.js; tests/test_spots.py so hai bên với nhau."""
from __future__ import annotations

from functools import lru_cache
from typing import Callable

from PIL import ImageFont

from . import config

FACE = 1.526  # cỡ chữ của ASS tính theo usWinAscent + usWinDescent của phông, gấp từng này lần cỡ chữ thật
DROP = 1.261 - FACE / 2 - .3675  # ASS đặt giữa dòng theo hai số đó; .3675 là chỗ trình duyệt đặt chân chữ, tính từ giữa dòng, nên giữa chữ hoa nằm đúng giữa dòng
LEAD = 1.2  # khoảng cách hai dòng, theo cỡ chữ
BIG = {"talk": .9, "tale": .86, "name": .84, "title": .9}  # chữ Việt to bằng mấy phần ô chữ Hán
STEP, STEPS = .95, 13  # không vừa chỗ thì nhỏ dần, nhỏ nhất còn chừng 54%
STOPS = ",.!?…:;"
SIDE, HEAD, ROUND = .4, .14, .27  # lề ngang, lề trên dưới và độ bo góc của tấm nền sau chữ, theo cỡ chữ


def spoken(s: dict) -> bool:
    """Lời kể, lời thoại, chứ không phải tiêu đề hay bảng tên trên hình: thuyết minh chỉ đọc và file .srt chỉ ghi những câu này."""
    return (s.get("spot") or {}).get("role") not in ("title", "name")


@lru_cache(maxsize=2)
def _face(bold: bool) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(config.FONTS / f"BeVietnamPro-{'Bold' if bold else 'Regular'}.ttf", 1000, layout_engine=ImageFont.Layout.BASIC)


def ruler(bold: bool) -> Callable[[str], float]:
    """Hàm đo bề ngang chữ, tính theo cỡ chữ."""
    return lambda text: _face(bold).getlength(text) / 1000


def split(wide: list[float], space: float, stops: list[bool], limit: float) -> list[list[int]]:
    """Xếp từ vào ít dòng nhất có thể, các dòng dài gần bằng nhau, và nên xuống dòng ở dấu câu (stops: từ nào có dấu câu ở cuối)."""
    count, at = 1, 0.
    for i, w in enumerate(wide):
        if i and at + space + w > limit:
            count, at = count + 1, w
        else:
            at = at + space + w if i else w
    if count == 1:
        return [list(range(len(wide)))]
    ends = [0.]  # vị trí cuối của từng từ khi xếp hết vào một dòng
    for w in wide:
        ends.append(ends[-1] + w + space)
    mean, n = (ends[-1] - space * count) / count, len(wide)
    best: list[dict] = [{0: (0., -1)}]
    for _ in range(count):  # best[k][j]: xếp j từ đầu vào k dòng thì xấu ít nhất là bao nhiêu, và dòng cuối bắt đầu từ đâu
        row: dict = {}
        for i, (bad, _) in best[-1].items():
            for j in range(i + 1, n + 1):
                long = ends[j] - ends[i] - space
                if long > limit + 1e-6 and j > i + 1:  # nới một chút xíu: cộng dồn số lẻ thì lệch nhau ở hàng thứ mười mấy
                    break
                cost = bad + ((long - mean) / mean) ** 2 + (0. if j == n or stops[j - 1] else .25)
                if j not in row or cost < row[j][0] - 1e-9:
                    row[j] = cost, i
        best.append(row)
    rows, j = [], n
    for row in best[:0:-1]:
        i = row[j][1]
        rows.insert(0, list(range(i, j)))
        j = i
    return rows


def fit(text: str, k: dict, w: float, h: float, zoom: float, wide: Callable[[str], float]) -> dict:
    """Xếp câu chữ Việt vào chỗ của câu gốc k (segment["spot"]) trên hình w × h: {size: cỡ chữ, rows: [(chữ, x giữa, y giữa)],
    hull: khung quanh chữ (x, y, rộng, cao), plate: tấm nền (x, y, rộng, cao) hoặc None}."""
    zoom *= k.get("size") or 1
    c, (bx, by, bw, bh), (rx, ry, rw, rh) = k["cell"] * h, *((q[0] * w, q[1] * h, q[2] * w, q[3] * h) for q in (k["box"], k["room"]))
    lines = [line.split() for line in text.split("\n") if line.strip()]
    lengths, stops, space, size = [[wide(t) for t in line] for line in lines], [[t[-1] in STOPS for t in line] for line in lines], wide(" "), BIG[k["role"]] * c * zoom
    more = max(1., k.get("size") or 1)  # người dùng tự phóng to thì được lấn ra ngoài chỗ trống
    rw, rh, pad = rw * more, rh * more, 2 * SIDE if k.get("plate") else 0.
    big = k["cell"] > .085  # chữ hiệu ứng to đùng: thà nhỏ lại, giữ số dòng như cũ, còn hơn tràn ra che hết hình
    soft = max(1.15 * bw, .5 * w) if big else rw if k["role"] in ("name", "title") else max(1.35 * bw, 11 * c * zoom)
    most = max(1, int(bh / (1.3 * c) + .5)) if big else 99
    for n in range(STEPS):
        for limit in (min(rw, soft),) if big else (min(rw, soft), rw):
            rows = [(line, row, sum(ls[i] for i in row) + space * (len(row) - 1)) for line, ls, st in zip(lines, lengths, stops) for row in split(ls, space, st, limit / size - pad)]
            width, high = max(r[2] for r in rows) * size, len(rows) * LEAD * size
            if width + pad * size <= limit + .01 and high <= rh + .01 and len(rows) <= most:
                break
        else:
            if n < STEPS - 1:
                size *= STEP
            continue
        break
    if k.get("at"):
        x, top = k["at"][0] * w, k["at"][1] * h - high / 2
    else:  # lời thoại mọc từ mép dưới lên để không che mặt người nói; chữ khác giữ đúng tâm cũ
        x, top = bx + bw / 2, by + bh - high if k["role"] == "talk" else by + (bh - high) / 2
        half = (width + pad * size) / 2
        x = min(max(x, rx + half), rx + k["room"][2] * w - half) if 2 * half < k["room"][2] * w else rx + k["room"][2] * w / 2
        top = min(max(top, ry), max(ry, ry + k["room"][3] * h - high))
    plate = None
    if k.get("plate"):
        px, py, pw, ph = k["plate"][0] * w, k["plate"][1] * h, k["plate"][2] * w, k["plate"][3] * h
        x0, y0, x1, y1 = x - width / 2 - SIDE * size, top - HEAD * size, x + width / 2 + SIDE * size, top + high + HEAD * size
        if not k.get("at"):
            x0, y0, x1, y1 = min(x0, px), min(y0, py), max(x1, px + pw), max(y1, py + ph)
        plate = x0, y0, x1 - x0, y1 - y0
    return {"size": size, "rows": [(" ".join(line[i] for i in row), x, top + (i + .5) * LEAD * size) for i, (line, row, _) in enumerate(rows)],
            "hull": (x - width / 2, top, width, high), "plate": plate}


# ---------- viết thành ASS ----------

STYLE = "Style: S,Be Vietnam Pro,60,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,{bold},0,0,0,100,100,0,0,1,0,0,5,0,0,0,1"


def stamp(t: float) -> str:
    n = round(max(0, t) * 100)
    s, f = divmod(n, 100)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02}:{s:02}.{f:02}"


def tint(c: str, alpha: str = "00") -> str:
    return f"&H{alpha}{c[5:7]}{c[3:5]}{c[1:3]}".upper()


def escape(t: str) -> str:
    t = t.replace("\\", "\\\u2060").replace("{", "\\{").replace("}", "\\}")
    return t.strip().replace("\r", "").replace("\n", "\\N")


def legs(start: float, end: float, path: list | None) -> list[tuple]:
    """Chia khoảng start..end theo các mốc của đường đi [(t, dx, dy)]: [(từ, đến, dx đầu, dy đầu, dx cuối, dy cuối)]."""
    if not path:
        return [(start, end, 0., 0., 0., 0.)]
    from .spots import shift
    cut = [start, *(q[0] for q in path if start < q[0] < end), end]
    return [(a, b, *shift(path, a), *shift(path, b)) for a, b in zip(cut, cut[1:]) if b - a > .001]


def panel(w: float, h: float, r: float) -> str:
    """Hình chữ nhật bo góc viết bằng lệnh vẽ của ASS."""
    a, b, c, d, e, f = (f"{v:.1f}" for v in (r, w - r, w, h - r, h, .45 * r))
    g, i = f"{w - .45 * r:.1f}", f"{h - .45 * r:.1f}"
    return f"m {a} 0 l {b} 0 b {g} 0 {c} {f} {c} {a} l {c} {d} b {c} {i} {g} {e} {b} {e} l {a} {e} b {f} {e} 0 {i} 0 {d} l 0 {a} b 0 {f} {f} 0 {a} 0"


def colors(k: dict, style: dict) -> tuple[str, str, float]:
    """(màu chữ, màu viền, bề dày viền theo cỡ chữ) của một câu trên hình: theo chữ gốc, hoặc theo kiểu chữ của dự án."""
    if not style.get("own", True) and not k.get("plate"):
        return style["color"], style["outline_color"], max(.04, .035 * style["outline"])
    r, g, b = (int(k["fill"][i:i + 2], 16) for i in (1, 3, 5))
    edge = k["edge"] or ("#000000" if .3 * r + .59 * g + .11 * b > 110 else "#ffffff")
    return k["fill"], edge, max(.05, k["bord"]) * style["outline"] / 3


def events(p: dict, x0: float = 0., y0: float = 0., zoom: float = 1., clip: tuple | None = None) -> list[str]:
    """Các dòng ASS của chữ Việt nằm đúng chỗ chữ gốc. Hình video đặt ở (x0, y0) và phóng zoom lần trong khung sẽ vẽ; clip là phần khung có hình."""
    w, h, style, half, wide = p["info"]["width"], p["info"]["height"], p["style"], .5 / (p["info"].get("fps") or 30), ruler(p["style"]["bold"])
    inside = f"\\clip({clip[0]:.0f},{clip[1]:.0f},{clip[2]:.0f},{clip[3]:.0f})" if clip else ""
    out: list[tuple] = []

    def add(layer: int, s: dict, x: float, y: float, tags: str, body: str) -> None:
        for a, b, dx0, dy0, dx1, dy1 in legs(s["start"], s["end"], s["spot"].get("path")):
            p0, p1 = ((x0 + (x + dx * w) * zoom, y0 + (y + dy * h) * zoom) for dx, dy in ((dx0, dy0), (dx1, dy1)))
            at = f"\\pos({p0[0]:.1f},{p0[1]:.1f})" if max(abs(p0[0] - p1[0]), abs(p0[1] - p1[1])) < .1 else f"\\move({p0[0]:.1f},{p0[1]:.1f},{p1[0]:.1f},{p1[1]:.1f})"
            out.append((layer, a - half, f"Dialogue: {layer},{stamp(a - half)},{stamp(b - half)},S,,0,0,0,,{{{at}{inside}{tags}}}{body}\n"))

    for s in p["segments"]:
        k = s.get("spot")
        if not k or not s["vi"].strip():
            continue
        got, (fill, edge, bord) = fit(s["vi"], k, w, h, style["size"] / 6.6, wide), colors(k, style)
        size = got["size"] * zoom
        if got["plate"]:
            px, py, pw, ph = got["plate"]
            add(0, s, px, py, f"\\an7\\bord0\\1c{tint(edge)}&\\p1", panel(pw * zoom, ph * zoom, ROUND * size))
        for text, x, y in got["rows"]:
            base, body = f"\\an5\\q2\\fs{size * FACE:.1f}\\1c{tint(fill)}&", escape(text)
            y -= DROP * got["size"]
            rim = "" if got["plate"] else f"\\3c{tint(edge)}&\\bord{bord * size:.1f}"
            if rim and len(got["rows"]) > 1:  # viền của mọi dòng nằm dưới, để viền dòng này không đè lên dấu của dòng kia
                add(1, s, x, y, base + rim, body)
                rim = ""
            add(2, s, x, y, base + rim, body)
    return [e for _, _, e in sorted(out, key=lambda e: e[:2])]


# ---------- che chữ gốc ----------

def erase(pieces: list, w: int, h: int, soft: float, half: float) -> list[str]:
    """Mặt nạ của những khung che [rộng, cao, [[giây, x, y]]] viết bằng ASS, vẽ trắng trên nền đen."""
    out = []
    for pw, ph, path in pieces:
        shape = f"m 0 0 l {pw * w:.0f} 0 {pw * w:.0f} {ph * h:.0f} 0 {ph * h:.0f}"
        for (a, ax, ay), (b, bx, by) in zip(path, path[1:]):
            if b - a > .001:
                at = f"\\pos({ax * w:.1f},{ay * h:.1f})" if (ax, ay) == (bx, by) else f"\\move({ax * w:.1f},{ay * h:.1f},{bx * w:.1f},{by * h:.1f})"
                out.append(f"Dialogue: 0,{stamp(a - half)},{stamp(b - half)},M,,0,0,0,,{{\\an7{at}{f'\\blur{soft:.1f}' if soft else ''}\\p1}}{shape}\n")
    return out
