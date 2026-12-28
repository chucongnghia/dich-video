"""Khung dọc 9:16 cho TikTok: hình video nằm trong khung, tiêu đề nằm ngoài hình.
Tiêu đề chỉ được vẽ ở đây, trang sửa và lúc xuất dùng chung một ảnh, nên xem sao thì xuất ra vậy."""
from __future__ import annotations

import io
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import config

W, H = 1080, 1920
DIM, RICH = .5, 1.5  # nền làm mờ: tối đi còn từng này để tiêu đề và hình nổi lên, màu đậm lên từng này để khỏi xỉn
SAFE = .88  # chữ chỉ chiếm từng này bề ngang: điện thoại màn hình dài cắt mất một ít ở hai mép
# Phông: (file, chữ hoa cao mấy phần cỡ chữ, chừa phía trên cho dấu chồng như Ế, cách dòng); hai số sau tính theo cỡ chữ đã quy đổi.
FACES = {"montserrat": ("Montserrat-ExtraBold.ttf", .7, 1.02, 1.2), "anton": ("Anton-Regular.ttf", .859, .98, 1.2),
         "baloo": ("Baloo2-ExtraBold.ttf", .617, 1.06, 1.22), "bangers": ("Bangers-Regular.ttf", .738, 1.12, 1.26)}
GAP = 24  # điểm ảnh từ mép dưới hình tới phụ đề nằm dưới hình
CAP, LOW = .7, .27  # chữ hoa cao từng này, đuôi chữ thò xuống từng này, tính theo cỡ chữ đã quy đổi
EMOJI = re.compile("((?:[0-9#*]\ufe0f?\u20e3|[\u200d\u203c\u2049\u231a-\u23ff\u25aa-\u27bf\u2934\u2935\u2b05-\u2b55\u3030\u303d\u3297\u3299\ufe0f"
                   "\U0001f000-\U0001faff\U000e0020-\U000e007f])+)")


def place(c: dict, w: int, h: int) -> tuple[float, float, float, float]:
    """Hình video, đã bỏ phần cắt ở trên và dưới, nằm ở đâu trong khung: x, y, rộng, cao. Hàm place trong canvas.js phải giống hệt."""
    h *= 1 - (c["cut_top"] + c["cut_bottom"]) / 100
    k = min(W / w, .75 * H / h) * c["zoom"] / 100
    w, h = w * k, h * k
    y = c["y"] if c["y"] is not None else 100 if h > .6 * H else 50  # hình cao thì đẩy xuống đáy để phía trên còn chỗ cho tiêu đề
    return (W - w) / 2, (H - h) * y / 100, w, h


# ---------- tiêu đề ----------

@lru_cache(maxsize=64)
def _font(name: str, px: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(config.FONTS / FACES[name][0], px)


@lru_cache(maxsize=1)
def _emoji() -> ImageFont.FreeTypeFont | None:
    """Phông emoji màu của máy (gói fonts-noto-color-emoji); không có thì tiêu đề bỏ qua emoji."""
    f = next(Path("/usr/share/fonts").rglob("NotoColorEmoji.ttf"), None)
    try:
        return f and ImageFont.truetype(f, 109)  # phông này chỉ có một cỡ
    except OSError:
        return None


def _words(line: str) -> list[list[tuple[str, str]]]:
    """Chia dòng thành từ, mỗi từ gồm những mẩu (chữ, loại). Chữ nằm giữa hai dấu sao dùng màu nhấn."""
    words: list[list[tuple[str, str]]] = [[]]
    for i, part in enumerate(re.split(r"\*([^*]+)\*", line)):
        for j, bit in enumerate(EMOJI.split(part)):
            for k, text in enumerate(bit.split(" ")):
                if k:
                    words.append([])
                if text and (j % 2 == 0 or _emoji()):
                    words[-1].append((text, "emoji" if j % 2 else "accent" if i % 2 else "color"))
    return [w for w in words if w]


def _wrap(wide: list[float], space: float, limit: float) -> list[list[int]]:
    """Xếp từ vào các dòng: ít dòng nhất có thể, rồi thu hẹp dần cho các dòng dài ngang nhau."""
    def fill(limit: float) -> list[list[int]]:
        rows, at = [[]], 0.
        for i, w in enumerate(wide):
            if rows[-1] and at + space + w > limit:
                rows.append([])
            at = at + space + w if rows[-1] else w
            rows[-1].append(i)
        return rows

    best, low = fill(limit), max(wide)
    for _ in range(10):
        mid = (low + limit) / 2
        if len(rows := fill(mid)) == len(best):
            best, limit = rows, mid
        else:
            low = mid
    return best


def draw(c: dict) -> Image.Image | None:
    """Ảnh nền trong suốt rộng bằng khung, cao vừa đủ cho tiêu đề. Không có chữ thì trả None."""
    lines = [w for t in unicodedata.normalize("NFC", c["text"]).splitlines() if (w := _words(t))]
    if not lines:
        return None
    _, cap, top, pitch = FACES[c["font"]]
    size, limit = W * c["size"] / 100, W * SAFE

    def length(t: str, kind: str) -> float:
        return _emoji().getlength(t) * size / 109 if kind == "emoji" else font.getlength(t)

    for _ in range(2):
        font = _font(c["font"], round(size * CAP / cap))  # quy đổi để chữ hoa của phông nào cũng cao bằng nhau
        wide = [[sum(length(*bit) for bit in w) for w in line] for line in lines]
        size *= min(1, limit / max(map(max, wide)))  # một từ đã dài hơn khung thì thu nhỏ cả tiêu đề, đo lại
    space, boxed = font.getlength(" "), c["box"] != "none"
    if boxed:
        top, pitch = top + .06, max(pitch, top + LOW + .1)  # ô nền của hai dòng liền nhau phải chạm nhau
    edge, side = size * (.16 if boxed else .085), size * .34  # lề quanh chữ, hoặc bề dày viền
    # Chữ trần: chừa thêm phía trên vì dấu chồng của vài phông cao hơn top, và hai điểm ảnh cho nét khỏi chạm mép ảnh.
    head, tail = (edge, edge) if boxed else (edge + size * .24 + 2, edge + 2)
    rows = [([lines[n][i] for i in row], sum(wide[n][i] for i in row) + space * (len(row) - 1))
            for n in range(len(lines)) for row in _wrap(wide[n], space, limit)]
    im = Image.new("RGBA", (W, round((top + LOW + pitch * (len(rows) - 1)) * size + head + tail)))
    d = ImageDraw.Draw(im)
    if c["box"] == "band":
        d.rectangle((0, 0, *im.size), c["edge"])
    bits = []  # (x, y chân chữ, chữ, loại)
    for n, (words, width) in enumerate(rows):
        x, y = (W - width) / 2, head + (top + pitch * n) * size
        if c["box"] == "hug":
            d.rounded_rectangle((x - side, y - top * size - edge, x + width + side, y + LOW * size + edge), size * .26, c["edge"])
        for word in words:
            for t, kind in word:
                bits.append((x, y, t, kind))
                x += length(t, kind)
            x += space
    if not boxed:  # vẽ hết viền rồi mới tới chữ, để viền dòng dưới không đè lên đuôi chữ dòng trên
        for x, y, t, kind in bits:
            if kind != "emoji":
                d.text((x, y), t, c["edge"], font, "ls", stroke_width=edge, stroke_fill=c["edge"])
    for x, y, t, kind in bits:
        if kind != "emoji":
            d.text((x, y), t, c[kind], font, "ls")
            continue
        tile = Image.new("RGBA", (round(_emoji().getlength(t)), 128))
        ImageDraw.Draw(tile).text((0, 0), t, font=_emoji(), anchor="lt", embedded_color=True)
        tile = tile.resize((max(1, round(tile.width * size / 109)), round(128 * size / 109)), Image.Resampling.LANCZOS)
        im.alpha_composite(tile, (round(x), max(0, round(y - CAP / 2 * size - tile.height / 2))))
    return im


def png(im: Image.Image) -> bytes:
    im.save(out := io.BytesIO(), "PNG", compress_level=1)
    return out.getvalue()


# ---------- bộ lọc ffmpeg ----------

def graphs(c: dict, w: int, h: int, matrix: str, cur: str, folder: Path, name: str) -> tuple[list[str], str]:
    """Từ nhãn cur (hình đã che, cỡ gốc) dựng cả khung. Trả (các đồ thị lọc, nhãn đầu ra); ảnh tiêu đề ghi thành {name}-title.png trong folder.
    matrix: chuẩn màu của video gốc. Khung lớn cỡ HD nên người xem sẽ hiểu màu theo bt709, video nhỏ phải đổi sang chuẩn đó."""
    x, y, vw, vh = place(c, w, h)
    k, color = vw / w, f":in_color_matrix={matrix}:out_color_matrix=bt709:out_range=tv,format=yuv420p"  # gốc có khi là 10 bit hoặc dải màu đầy đủ
    x0, y0, x1, y1 = (round(v / 2) * 2 for v in (max(0., x), max(0., y), min(W, x + vw), min(H, y + vh)))  # phần nằm trong khung
    top, high = round(h * c["cut_top"] / 100), round(h * (1 - (c["cut_top"] + c["cut_bottom"]) / 100))
    cw, ch = min(w, round((x1 - x0) / k)), min(high, round((y1 - y0) / k))
    cx, cy = min(w - cw, round((x0 - x) / k)), top + min(high - ch, round((y0 - y) / k))
    fit = f"crop={cw}:{ch}:{cx}:{cy},scale={x1 - x0}:{y1 - y0}:flags=bicubic{color}"
    if c["back"] == "blur":  # lutyuv bỏ phần lẻ, nên cộng thêm .5 để làm tròn; không thì nền ngả xanh lá
        out = [f"[{cur}]split[k0][k1]", f"[k0]{fit}[k2]",
               f"[k1]crop={w}:{high}:0:{top},scale=90:160:force_original_aspect_ratio=increase:flags=area{color},crop=90:160,"
               f"gblur=sigma=4:steps=3,lutyuv=y=(val-16)*{DIM}+16.5:u=(val-128)*{DIM * RICH}+128.5:v=(val-128)*{DIM * RICH}+128.5,scale={W}:{H}:flags=bicubic,setsar=1[k3]",
               f"[k3][k2]overlay={x0}:{y0}[k4]"]
    else:
        out = [f"[{cur}]{fit},pad={W}:{H}:{x0}:{y0}:0x{c['back'][1:]},setsar=1[k4]"]
    if (im := draw(c)) is None:
        return out, "k4"
    (folder / f"{name}-title.png").write_bytes(png(im))
    at = round(max(0., y - im.height) * c["pos"] / 100)  # Stage.jsx đặt ảnh theo đúng cách này
    return [*out, f"movie=filename={name}-title.png,scale=out_color_matrix=bt709:out_range=tv,format=yuva420p[k5];[k4][k5]overlay=0:{at}[k6]"], "k6"
