"""Dựng bộ lọc ffmpeg: che vùng → đặt vào khung dọc → ghép phụ đề Việt → cắt bỏ đoạn → đổi tốc độ, và trộn tiếng gốc, giọng thuyết minh, nhạc nền.
Mọi mốc thời gian tính theo video gốc, trừ giọng đọc và nhạc: hai thứ đó tính theo video đã cắt, đã đổi tốc độ."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import numpy as np

from . import canvas, config, detect, lettering, media, music
from .lettering import escape, stamp, tint

FONT = "Be Vietnam Pro"
FADE = (.25, .45)  # giây: tiếng gốc nhỏ dần trước khi thuyết minh, to dần sau đó


# ---------- cắt đoạn, đổi tốc độ ----------

def clean_cuts(cuts: list, duration: float) -> list[list[float]]:
    out: list[list[float]] = []
    for a, b in sorted((max(0.0, float(a)), min(duration, float(b))) for a, b in cuts):
        if b - a < .01:  # một khung hình của video 60 hình mỗi giây là .017
            continue
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def shift(t: float, cuts: list[list[float]], rate: float = 1) -> float:
    """Thời điểm t của video gốc nằm ở đâu sau khi cắt và đổi tốc độ."""
    t -= sum(min(t, b) - a for a, b in cuts if a < t)
    return t if rate == 1 else t / rate


def shift_segments(segs: list[dict], cuts: list[list[float]], rate: float = 1) -> list[dict]:
    out = []
    for s in segs:
        a, b = shift(s["start"], cuts, rate), shift(s["end"], cuts, rate)
        if b - a >= .1:
            out.append({**s, "start": a, "end": b})
    return out


# ---------- SRT / ASS ----------

def _clock(t: float) -> str:
    n = round(max(0, t) * 1000)
    return f"{n // 3600000:02}:{n // 60000 % 60:02}:{n // 1000 % 60:02},{n % 1000:03}"


def srt(segs: list[dict], key: str = "vi") -> str:
    rows = [s for s in segs if s[key].strip() and lettering.spoken(s)]
    return "".join(f"{i}\n{_clock(s['start'])} --> {_clock(s['end'])}\n{s[key].strip()}\n\n"
                   for i, s in enumerate(rows, 1))


STYLES = "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
EVENTS = "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"


def ass(p: dict) -> str:
    """Phụ đề Việt của dự án; có thuyết minh mà người dùng chọn không hiện phụ đề thì chỉ còn tiêu đề và bảng tên."""
    st, w, h, v, c = p["style"], p["info"]["width"], p["info"]["height"], p["voice"], p["canvas"]
    segs = [s for s in p["segments"] if s["vi"].strip() and (v["subs"] or not v["on"] or not lettering.spoken(s))]
    align, side, y = 2, .05, h * st["y"] / 100  # y: mép dưới của phụ đề
    seat = 0., 0., 1., None
    if c["on"]:
        left, top, vw, vh = canvas.place(c, w, h)
        seat = left, top - h * c["cut_top"] / 100 * vw / w, vw / w, (left, top, left + vw, top + vh)
        y = top + min(.985 * vh, max(0, y - h * c["cut_top"] / 100) * vw / w)
        w, h, side = canvas.W, canvas.H, (1 - canvas.SAFE) / 2
    size = max(8, round(min(w, h) * st["size"] / 100))
    k = min(w, h) / 1080
    outline = round(st["outline"] * k * (2.2 if st["box"] else 1), 1)
    border = 3 if st["box"] else 1
    margin_v = max(0, round(h - y))
    if c["on"] and c["subs"] == "below":  # canh theo mép trên, để câu một dòng và câu hai dòng cùng bắt đầu ở một chỗ
        align, margin_v = 8, round(min(top + vh + canvas.GAP, h - 2.5 * size))
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0
ScaledBorderAndShadow: yes
YCbCr Matrix: None

[V4+ Styles]
{STYLES}Style: D,{FONT},{size},{tint(st['color'])},{tint(st['color'])},{tint(st['outline_color'], '40' if st['box'] else '00')},&H80000000,{-1 if st['bold'] else 0},0,0,0,100,100,0,0,{border},{max(outline, 4 * k if st['box'] else 0):.1f},0,{align},{round(w * side)},{round(w * side)},{margin_v},1
{lettering.STYLE.format(bold=-1 if st['bold'] else 0)}

{EVENTS}"""
    return head + "".join(lettering.events({**p, "segments": [s for s in segs if s.get("spot")]}, *seat)) \
        + "".join(f"Dialogue: 3,{stamp(s['start'])},{stamp(s['end'])},D,,0,0,0,,{escape(s['vi'])}\n" for s in segs if not s.get("spot"))


# ---------- trộn tiếng ----------

def quiet(lines: list[dict]) -> list[list[float]]:
    """Những khoảng tiếng gốc phải nhỏ lại; hai câu gần nhau thì giữ nhỏ luôn, khỏi nhấp nhô."""
    out: list[list[float]] = []
    for r in lines:
        if out and r["at"] - out[-1][1] < 1:
            out[-1][1] = r["end"]
        else:
            out.append([r["at"], r["end"]])
    return out


def voice_level(source: float | None) -> float:
    """Giọng đọc to ngang những đoạn to của tiếng gốc (RMS), nên không bị át mà cũng không chói."""
    return min(.2, max(.07, source or .1))


def music_gain(p: dict, plan: dict) -> float:
    """Nhân nhạc lên mấy lần. 100% là to ngang giọng đọc; video không có thuyết minh thì lấy mức thường gặp của video trên mạng."""
    return p["music"]["volume"] * (voice_level(plan.get("level")) if plan else .14) / music.LEVEL


def _voice_inputs(p: dict, folder: Path, plan: dict, total: float) -> list[str]:
    """Hai đầu vào thêm cho ffmpeg: giọng đọc, và đường âm lượng của tiếng gốc (1000 mẫu mỗi giây)."""
    x, y, low = [-1.], [1.], p["voice"]["original"]
    for a, b in quiet(plan["lines"]):
        x += [a - FADE[0], a, b, b + FADE[1]]
        y += [1., low, low, 1.]
    np.interp(np.arange(round((total + 1) * 1000)) / 1000, x, y).astype("<f4").tofile(folder / "duck.tmp")
    return ["-i", "voice/voice.m4a", "-f", "f32le", "-ar", "1000", "-ac", "1", "-i", "duck.tmp"]


def _sound(p: dict, cuts: list[list[float]], total: float, voiced: bool, gain: float) -> str:
    """Đồ thị lọc của phần tiếng, rỗng nếu giữ nguyên tiếng gốc. Đầu vào 0 là video, rồi tới hai đầu vào của giọng đọc, rồi nhạc (gain > 0).
    Phải nằm trọn trong một đồ thị: tách ra hai thì ffmpeg treo."""
    flt, rate, loud = f"aformat=sample_fmts=fltp:sample_rates=48000,{media.STEREO}", p["rate"], p["music"]["source"]
    own, parts, mix = [], [], []
    if cuts:
        own += [f"aselect='not({_drop(cuts)})'", f"asetpts='PTS-({_gone(cuts)})/TB'"]
    if cuts or rate != 1 or voiced or gain:
        own.append("aresample=48000:async=1:first_pts=0")  # chỗ nào thiếu tiếng thì chèn im lặng, để tiếng không trôi khỏi hình
    if rate != 1:
        own.append(f"atempo={rate}")  # nhanh chậm mà không đổi cao độ
    if loud != 1:
        own.append(f"volume={loud}")
    if p["info"]["has_audio"] and own:
        parts.append(f"[0:a:0]{','.join(own)}" + (f",{flt}[o]" if voiced or gain else "[aout]"))
        if voiced:
            parts.append(f"[2:a]{flt}[g];[o][g]amultiply[q]")
        mix.append("[q]" if voiced else "[o]")
    if voiced:
        parts.append(f"[1:a]volume={p['voice']['volume']:.2f},{flt}[n]")
        mix.append("[n]")
    if gain:
        rise, fall = min(1., total / 4), min(3., total / 3)
        parts.append(f"[{3 if voiced else 1}:a]volume={gain:.4f},afade=t=in:d={rise:.2f},afade=t=out:st={total - fall:.3f}:d={fall:.2f},{flt}[m]")
        mix.append("[m]")
    if voiced or gain:
        parts.append("".join(mix) + (f"amix=inputs={len(mix)}:duration=longest:normalize=0," if len(mix) > 1 else "") + "alimiter=limit=0.95:level=false:latency=true[aout]")
    return ";".join(parts)


# ---------- bộ lọc ----------

def _between(ranges: list, var: str = "t") -> str:
    """Tổng các between() ghép cây cân bằng, tránh biểu thức lồng quá sâu khi có hàng trăm khoảng."""
    parts = [f"between({var},{a:.3f},{b:.3f})" for a, b in ranges]
    while len(parts) > 1:
        parts = [f"({parts[i]}+{parts[i + 1]})" if i + 1 < len(parts) else parts[i] for i in range(0, len(parts), 2)]
    return parts[0]


def _drop(cuts: list[list[float]]) -> str:
    return _between([(a, b - .001) for a, b in cuts])  # hình nằm đúng lúc đoạn cắt kết thúc thì giữ lại


def _gone(cuts: list[list[float]]) -> str:
    """Tới lúc này đã bỏ đi bao nhiêu giây."""
    return "+".join(f"gte(T,{b - .001:.3f})*{b - a:.3f}" for a, b in cuts)


def _spans(r: dict) -> list[tuple]:
    """Những khung phải che của một vùng: (từ, đến, x, y, w, h, chữ tối?); từ = None là suốt video."""
    if r.get("span") == "path":  # watermark trôi thì để veil lo
        return []
    if r.get("span") == "fit" and r.get("fit"):
        return [tuple(f) for f in r["fit"]]
    box = (r["x"], r["y"], r["w"], r["h"], bool(r.get("dark")))
    if r.get("span") in ("fit", "ranges") and r.get("ranges") is not None:
        return [(a, b, *box) for a, b in r["ranges"]]
    return [(None, None, *box)]


def _sheet(w: int, h: int, color: str = "FFFFFF") -> str:
    """Đầu file ASS chỉ dùng để vẽ hình."""
    return (f"[Script Info]\nScriptType: v4.00+\nPlayResX: {w}\nPlayResY: {h}\n\n[V4+ Styles]\n{STYLES}"
            f"Style: M,{FONT},20,{','.join(['&H00' + color] * 4)},0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1\n\n{EVENTS}")


def _mask(spans: list[tuple], w: int, h: int, crop: tuple[int, int, int, int], soft: float) -> str:
    """Mặt nạ trắng đen vẽ bằng ASS: bao nhiêu khung, bao nhiêu mốc thời gian cũng chỉ tốn một bộ lọc."""
    ox, oy, cw, ch = crop
    rows = []
    for a, b, x, y, rw, rh, _ in spans:
        # Khung chạm mép hình thì vẽ lố ra ngoài để mép hình không bị mờ dần.
        out = 4 * soft + 2
        x0, x1 = (-out if x <= .002 else x * w - ox), (cw + out if x + rw >= .998 else (x + rw) * w - ox)
        y0, y1 = (-out if y <= .002 else y * h - oy), (ch + out if y + rh >= .998 else (y + rh) * h - oy)
        t0, t1 = ("0:00:00.00", "99:59:59.99") if a is None else (stamp(a), stamp(b))
        rows.append(f"Dialogue: 0,{t0},{t1},M,,0,0,0,,{{\\an7\\pos(0,0)\\blur{soft:.1f}\\p1}}"
                    f"m {x0:.0f} {y0:.0f} l {x1:.0f} {y0:.0f} {x1:.0f} {y1:.0f} {x0:.0f} {y1:.0f}\n")
    return _sheet(cw, ch) + "".join(rows)


def veil(p: dict, folder: Path, name: str, cur: str) -> tuple[list[str], str]:
    """Xóa chữ nằm rải khắp hình và watermark trôi: những khung che di động gom chung một mặt nạ, chỗ bị xóa thì lấy màu từ xung quanh lấp vào.
    Càng vào sâu càng lấy màu ở vùng rộng hơn, nên không để lại vệt. Trả (các đồ thị lọc, nhãn đầu ra); không có gì để xóa thì trả ([], cur)."""
    w, h, half = p["info"]["width"], p["info"]["height"], .5 / (p["info"].get("fps") or 30)
    drift = [(r["mode"], [r["w"], r["h"], q]) for r in p["regions"] if r.get("enabled", True) and r.get("span") == "path" for q in r.get("path") or []]
    fill = [c for s in p["segments"] for c in (s.get("spot") or {}).get("cover") or []] + [c for mode, c in drift if mode != "box"]
    black = [c for mode, c in drift if mode == "box"]
    out = []
    if fill:
        (folder / f"{name}-veil.ass").write_text(_sheet(w, h) + "".join(lettering.erase(fill, w, h, max(w, h) / 480, half)), "utf-8")
        k = max(1., max(w, h) / 240)  # lấp ở hình thu nhỏ cho nhanh, đằng nào chỗ đó cũng mờ
        sw, sh = max(8, round(w / k)), max(8, round(h / k))
        blur = [f"[n{i}]gblur=sigma={sigma}:steps=2,unpremultiply=inplace=1,format=gbrap,lut=c3='min(255,2*val)'[l{i}]" for i, sigma in ((1, 1), (2, 2.7), (3, 6.7))]
        tv = ":in_color_matrix=bt709:in_range=tv", ":out_color_matrix=bt709:out_range=tv"  # đi và về cùng một chuẩn thì màu không lệch, video theo chuẩn nào cũng vậy
        real = media.space(folder / p["source"])
        # Hình, chỗ lấp và mặt nạ phải ghi cùng một chuẩn màu, không thì ffmpeg tự đổi màu của mặt nạ và chữ gốc chỉ mờ đi một nửa.
        same, first = ("setparams=colorspace=bt709:range=tv", ":out_color_matrix=bt709") if real == "gbr" else (f"setparams=colorspace={real}:range=tv", "")
        out = [f"[{cur}]scale=out_range=tv{first},format=yuv420p,{same},split=3[m0][m1][m2]",
               f"[m2]extractplanes=y,lut=c0=0,ass=filename={name}-veil.ass,lut=c0='min(255,val*1.0851+.5)',setrange=tv,split=3[m3][m4][m5]",
               "[m5]scale=iw/2:ih/2:flags=area,split[m6][m7]",
               f"[m4]scale={sw}:{sh}:flags=area,lut=c0='255-min(255,val*4)',setrange=pc[m9];[m1]scale={sw}:{sh}:flags=area{tv[0]},format=rgba[n5];"
               "[n5][m9]alphamerge,format=gbrapf32le,premultiply=inplace=1,split=4[n1][n2][n3][n4]",
               f"[n4]gblur=sigma=18.7:steps=2,unpremultiply=inplace=1,format=gbrp[l4];{blur[2]};[l4][l3]overlay=format=gbrp[l5]",
               f"{blur[1]};{blur[0]};[l5][l2]overlay=format=gbrp[l6];[l6][l1]overlay=format=gbrp,scale={w}:{h}:flags=bicubic{tv[1]},format=yuv420p,{same}[l7]",
               f"[m3][m6][m7]mergeplanes=map1s=1:map2s=2:format=yuv420p,{same}[m8];[m0][l7][m8]maskedmerge[l8]"]
        cur = "l8"
    if black:
        (folder / f"{name}-box.ass").write_text(_sheet(w, h, "000000") + "".join(lettering.erase(black, w, h, 0, half)), "utf-8")
        out.append(f"[{cur}]ass=filename={name}-box.ass[l9]")
        cur = "l9"
    return out, cur


def cover_filters(regions: list[dict], w: int, h: int, folder: Path, name: str, cur: str = "0:v") -> tuple[list[str], str]:
    """cur: nhãn đầu vào. Trả (mỗi vùng một đồ thị lọc, nhãn đầu ra); mặt nạ ghi thành {name}-{số}.ass trong folder."""
    def when(rows: list[tuple]) -> str:
        return "" if rows[0][0] is None else ":enable='" + _between(detect.merge_ranges([s[:2] for s in rows], .5)) + "'"

    chain, n = [], 0
    for r in regions:
        spans = [s for s in _spans(r) if s[4] * w >= 4 and s[5] * h >= 4] if r.get("enabled", True) else []
        if not spans:
            continue
        n += 1
        x0, y0 = min(s[2] for s in spans) * w, min(s[3] for s in spans) * h
        x1, y1 = max(s[2] + s[4] for s in spans) * w, max(s[3] + s[5] for s in spans) * h
        line = max(8., min(s[5] for s in spans) * h / 1.45)  # cỡ chữ cần che
        soft = 0. if r["mode"] == "box" else max(1.5, min(14., .1 * line))
        # Lấy rộng ra một chút: để mép mềm có chỗ mờ dần, và để có nền xung quanh mà lấp.
        pad = 3 * soft + (.6 * line if r["mode"] == "blur" else 4)
        cx, cy = max(0, int(x0 - pad) // 2 * 2), max(0, int(y0 - pad) // 2 * 2)
        cw, ch = min(w - cx, int(x1 + pad) - cx + 2) // 2 * 2, min(h - cy, int(y1 + pad) - cy + 2) // 2 * 2
        en = when(spans)
        if r["mode"] == "box":
            fill = "format=yuv420p,lutyuv=y=16:u=128:v=128"
        elif r["mode"] == "delogo":
            # delogo cần chừa ít nhất 1 điểm ảnh ở mỗi phía để lấy màu
            dx, dy = max(1, int(x0) - cx), max(1, int(y0) - cy)
            fill = f"delogo=x={dx}:y={dy}:w={min(cw - dx - 1, int(x1 - x0) + 2)}:h={min(ch - dy - 1, int(y1 - y0) + 2)}{en}"
        else:
            # Thu nhỏ cho nhanh, lấy màu nền quanh nét chữ (chữ sáng thì lấy phần tối, chữ tối thì ngược lại) rồi làm mờ:
            # chữ biến mất hẳn chứ không để lại vệt sáng như khi chỉ làm mờ.
            k = max(1., line / 12)
            tones = "".join(f"median=radius=6:planes=1:percentile={pick}{when(rows)}," for dark, pick in ((False, .3), (True, .7))
                            if (rows := [s for s in spans if bool(s[6]) == dark]))
            fill = (f"scale={max(16, round(cw / k))}:{max(16, round(ch / k))}:flags=area,format=yuv444p,{tones}"
                    f"median=radius=6:planes=6{en},gblur=sigma=3{en},scale={cw}:{ch}:flags=bicubic")
        mask = f"{name}-{n}.ass"
        (folder / mask).write_text(_mask(spans, w, h, (cx, cy, cw, ch), soft), "utf-8")
        still = "trim=end_frame=1," if spans[0][0] is None else ""  # che suốt video: vẽ mặt nạ một lần, alphamerge tự dùng lại
        chain.append(f"[{cur}]split[a{n}][b{n}];[b{n}]crop={cw}:{ch}:{cx}:{cy},split[c{n}][d{n}];"
                     f"[c{n}]{fill},format=yuva420p[e{n}];"
                     f"[d{n}]{still}format=yuv420p,lutyuv=y=16:u=128:v=128,ass=filename={mask},format=gray[f{n}];"
                     f"[e{n}][f{n}]alphamerge[g{n}];[a{n}][g{n}]overlay={cx}:{cy}{en}[v{n}]")
        cur = f"v{n}"
    return chain, cur


def _q(path: str) -> str:
    return path.replace("\\", "/").replace("'", r"\'").replace(":", r"\:")


def picture(p: dict, folder: Path, ass_name: str) -> list[str]:
    """Che, đặt vào khung dọc nếu có, rồi ghép phụ đề (viết ra file ass_name): các đồ thị lọc nối đuôi nhau qua nhãn, đồ thị cuối còn để ngỏ đầu ra.
    ffmpeg chạy mỗi đồ thị một luồng nên chúng làm việc kiểu dây chuyền."""
    w, h = p["info"]["width"], p["info"]["height"]
    matrix = media.matrix(folder / p["source"], w, h)
    first = [f"[0:v]scale={w}:{h}:flags=bicubic,setsar=1[sq]"] if p["info"].get("scale") else []
    name = Path(ass_name).stem
    chain, cur = veil(p, folder, name, "sq" if first else "0:v")
    more, cur = cover_filters(p["regions"], w, h, folder, name, cur)
    chain += more
    if p["canvas"]["on"]:
        more, cur = canvas.graphs(p["canvas"], w, h, matrix, cur, folder, name)
        chain += more
    fonts = _q(os.path.relpath(config.FONTS, folder))
    # Bộ lọc ass pha màu chữ theo chuẩn màu ghi trong hình (YCbCr Matrix: None); hình HD không ghi gì thì nó tưởng là chuẩn cũ và chữ vàng ngả cam.
    said = "setparams=colorspace=bt709," if matrix == "bt709" and not p["canvas"]["on"] else ""
    text = ass(p).splitlines(True)
    low = [s for s in text if s.startswith(("Dialogue: 0", "Dialogue: 1"))]  # tấm nền và viền chữ, nằm dưới mọi thứ khác
    if low:  # vẽ nhiều chữ là khâu chậm nhất nên chia cho hai luồng, luồng sau chỉ vẽ ruột chữ
        text = [s for s in text if s not in set(low)]
        (folder / f"{name}-low.ass").write_text("".join([s for s in text if not s.startswith("Dialogue:")] + low), "utf-8")
        chain.append(f"[{cur}]{said}ass=filename={name}-low.ass:fontsdir='{fonts}'[t]")
        cur = "t"
    (folder / ass_name).write_text("".join(text), "utf-8")
    return [*first, *chain, f"[{cur}]{said}ass=filename={ass_name}:fontsdir='{fonts}'"]


def _timing(cuts: list[list[float]], rate: float, fps: float) -> str:
    """Bỏ những đoạn đã cắt rồi đổi tốc độ. Đổi tốc độ thì khung nào cũng giữ lại và hiện lâu như nhau, nên chuyển động không bị giật;
    TikTok chỉ nhận từ 23 tới 60 hình mỗi giây nên thiếu thì lặp đôi, thừa thì bớt."""
    out = f",select='not({_drop(cuts)})',setpts='PTS-({_gone(cuts)})/TB'" if cuts else ""
    if rate != 1:
        fps = (fps or 30) * rate
        while fps < 23:
            fps *= 2
        out += f",setpts=PTS/{rate},fps={min(60., fps):.5f}"
    return out


def render(p: dict, folder: Path, progress, cancel: threading.Event) -> None:
    info, voiced, tune = p["info"], p["voice"]["on"], p["music"]
    cuts = clean_cuts(p["cuts"], info["duration"])
    length = shift(info["duration"], cuts, p["rate"])
    if length < .2:
        raise media.MediaError("Bạn đã cắt bỏ hết video")
    try:
        args, gain = ["-i", p["source"]], 0.
        plan = json.loads((folder / "voice" / "plan.json").read_text("utf-8")) if voiced else {}
        if voiced:
            args += _voice_inputs(p, folder, plan, length)
        if tune["on"] and tune["volume"]:
            gain = music_gain(p, plan)
            music.fill(tune["track"], folder / "music.tmp", length, cancel)
            args += ["-f", "s16le", "-ar", str(music.RATE), "-ac", "2", "-i", "music.tmp"]
        *chain, last = picture(p, folder, "sub.ass")
        sound = _sound(p, cuts, length, voiced, gain)
        chain += [sound] * bool(sound) + [last + _timing(cuts, p["rate"], info["fps"]) + ",format=yuv420p[vout]"]
        for i, g in enumerate(chain):  # để trong file vì có thể dài quá giới hạn của dòng lệnh
            (folder / f"filter-{i}.txt").write_text(g, "utf-8")
            args += ["-/filter_complex", f"filter-{i}.txt"]
        args += ["-map", "[vout]"]
        if sound:
            args += ["-map", "[aout]", "-c:a", "aac", "-b:a", "192k"]
        elif info["has_audio"]:
            args += ["-map", "0:a:0", "-c:a", *(["copy"] if info["acodec"] in ("aac", "mp3") else ["aac", "-b:a", "192k"])]
        size = (canvas.W, canvas.H) if p["canvas"]["on"] else (info["width"], info["height"])
        media.ffmpeg([*args, *media.video_encoder(*size), "-movflags", "+faststart", "output.tmp.mp4"], length, progress, cancel, cwd=folder)
    finally:
        for f in [f for k in ("filter-*.txt", "sub*.ass", "sub-*.png", "duck.tmp", "music*.tmp") for f in folder.glob(k)]:
            f.unlink()
    (folder / "output.tmp.mp4").replace(folder / "output.mp4")


def preview(p: dict, folder: Path, t: float, out: Path) -> None:
    """Một khung hình đúng như khi xuất, để xem thử."""
    try:
        matrix = "bt709" if p["canvas"]["on"] else media.matrix(folder / p["source"], p["info"]["width"], p["info"]["height"])
        g = ";".join(picture(p, folder, out.stem + ".ass")) + f",scale='min(1280,iw)':-2:in_color_matrix={matrix}:out_color_matrix=bt601:out_range=pc,format=yuvj420p[vout]"  # màu theo chuẩn của JPEG
        media.ffmpeg(["-ss", f"{t:.3f}", "-copyts", "-start_at_zero", "-i", p["source"], "-filter_complex", g,
                      "-map", "[vout]", "-frames:v", "1", "-update", "1", "-q:v", "3", out.name], cwd=folder)
        if not out.exists():
            raise media.MediaError("Không lấy được khung hình ở thời điểm này")
    finally:
        for f in [*folder.glob(out.stem + "*.ass"), *folder.glob(out.stem + "-*.png")]:
            f.unlink(missing_ok=True)
