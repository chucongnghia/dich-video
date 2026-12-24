"""Dựng bộ lọc ffmpeg: che vùng → ghép phụ đề Việt → cắt bỏ đoạn, và trộn giọng thuyết minh. Mọi mốc thời gian tính theo video gốc, trừ giọng đọc."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import numpy as np

from . import config, detect, media

FONT = "Be Vietnam Pro"
FADE = (.25, .45)  # giây: tiếng gốc nhỏ dần trước khi thuyết minh, to dần sau đó
# Đưa mọi loại tiếng về hai kênh. Để ffmpeg tự đổi thì tiếng một kênh bị nhỏ đi 3 dB.
STEREO = "pan=stereo|" + "|".join(f"F{s}<F{s}+.7*FC+.7*B{s}+.7*S{s}+.7*BC" for s in "LR")


# ---------- cắt đoạn ----------

def clean_cuts(cuts: list, duration: float) -> list[list[float]]:
    out: list[list[float]] = []
    for a, b in sorted((max(0.0, float(a)), min(duration, float(b))) for a, b in cuts):
        if b - a < .02:
            continue
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def shift(t: float, cuts: list[list[float]]) -> float:
    """Thời điểm t của video gốc nằm ở đâu sau khi cắt."""
    return t - sum(min(t, b) - a for a, b in cuts if a < t)


def shift_segments(segs: list[dict], cuts: list[list[float]]) -> list[dict]:
    out = []
    for s in segs:
        a, b = shift(s["start"], cuts), shift(s["end"], cuts)
        if b - a >= .1:
            out.append({**s, "start": a, "end": b})
    return out


# ---------- SRT / ASS ----------

def _ts(t: float, ass: bool) -> str:
    n = round(max(0, t) * (100 if ass else 1000))
    unit = 100 if ass else 1000
    s, f = divmod(n, unit)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02}:{s:02}.{f:02}" if ass else f"{h:02}:{m:02}:{s:02},{f:03}"


def srt(segs: list[dict], key: str = "vi") -> str:
    rows = [s for s in segs if s[key].strip()]
    return "".join(f"{i}\n{_ts(s['start'], False)} --> {_ts(s['end'], False)}\n{s[key].strip()}\n\n"
                   for i, s in enumerate(rows, 1))


def _color(c: str, alpha: str = "00") -> str:
    return f"&H{alpha}{c[5:7]}{c[3:5]}{c[1:3]}".upper()


def _escape(t: str) -> str:
    t = t.replace("\\", "\\\u2060").replace("{", "\\{").replace("}", "\\}")
    return t.strip().replace("\r", "").replace("\n", "\\N")


def ass(p: dict) -> str:
    """Phụ đề Việt của dự án; có thuyết minh mà người dùng chọn không hiện phụ đề thì để trống."""
    st, w, h, v = p["style"], p["info"]["width"], p["info"]["height"], p["voice"]
    segs = [] if v["on"] and not v["subs"] else p["segments"]
    size = max(8, round(min(w, h) * st["size"] / 100))
    k = min(w, h) / 1080
    outline = round(st["outline"] * k * (2.2 if st["box"] else 1), 1)
    border = 3 if st["box"] else 1
    margin_v = max(0, round(h * (1 - st["y"] / 100)))
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: D,{FONT},{size},{_color(st['color'])},{_color(st['color'])},{_color(st['outline_color'], '40' if st['box'] else '00')},&H80000000,{-1 if st['bold'] else 0},0,0,0,100,100,0,0,{border},{max(outline, 4 * k if st['box'] else 0):.1f},0,2,{round(w * .05)},{round(w * .05)},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    return head + "".join(f"Dialogue: 0,{_ts(s['start'], True)},{_ts(s['end'], True)},D,,0,0,0,,{_escape(s['vi'])}\n"
                          for s in segs if s["vi"].strip())


# ---------- trộn thuyết minh ----------

def quiet(lines: list[dict]) -> list[list[float]]:
    """Những khoảng tiếng gốc phải nhỏ lại; hai câu gần nhau thì giữ nhỏ luôn, khỏi nhấp nhô."""
    out: list[list[float]] = []
    for r in lines:
        if out and r["at"] - out[-1][1] < 1:
            out[-1][1] = r["end"]
        else:
            out.append([r["at"], r["end"]])
    return out


def _voice_inputs(p: dict, folder: Path, total: float) -> list[str]:
    """Hai đầu vào thêm cho ffmpeg: giọng đọc, và đường âm lượng của tiếng gốc (1000 mẫu mỗi giây)."""
    x, y, low = [-1.], [1.], p["voice"]["original"]
    for a, b in quiet(json.loads((folder / "voice" / "plan.json").read_text("utf-8"))["lines"]):
        x += [a - FADE[0], a, b, b + FADE[1]]
        y += [1., low, low, 1.]
    np.interp(np.arange(round((total + 1) * 1000)) / 1000, x, y).astype("<f4").tofile(folder / "duck.tmp")
    return ["-i", "voice/voice.m4a", "-f", "f32le", "-ar", "1000", "-ac", "1", "-i", "duck.tmp"]


def _voice_graph(volume: float, original: str | None) -> str:
    """original: nhãn tiếng gốc trong đồ thị lọc, None nếu video không có tiếng."""
    flt = "aformat=sample_fmts=fltp:sample_rates=48000"
    voice, limit = f"[1:a]volume={volume:.2f},{flt},{STEREO}", "alimiter=limit=0.95:level=false:latency=true[aout]"
    if original is None:
        return f"{voice},{limit}"
    return (f"[{original}]aresample=48000:async=1:first_pts=0,{flt},{STEREO}[o];[2:a]{flt},{STEREO}[g];[o][g]amultiply[q];{voice}[n];"
            f"[q][n]amix=inputs=2:duration=longest:normalize=0,{limit}")


# ---------- bộ lọc ----------

def _between(ranges: list, var: str = "t") -> str:
    """Tổng các between() ghép cây cân bằng, tránh biểu thức lồng quá sâu khi có hàng trăm khoảng."""
    parts = [f"between({var},{a:.3f},{b:.3f})" for a, b in ranges]
    while len(parts) > 1:
        parts = [f"({parts[i]}+{parts[i + 1]})" if i + 1 < len(parts) else parts[i] for i in range(0, len(parts), 2)]
    return parts[0]


def _spans(r: dict) -> list[tuple]:
    """Những khung phải che của một vùng: (từ, đến, x, y, w, h, chữ tối?); từ = None là suốt video."""
    if r.get("span") == "fit" and r.get("fit"):
        return [tuple(f) for f in r["fit"]]
    box = (r["x"], r["y"], r["w"], r["h"], bool(r.get("dark")))
    if r.get("span") in ("fit", "ranges") and r.get("ranges") is not None:
        return [(a, b, *box) for a, b in r["ranges"]]
    return [(None, None, *box)]


def _mask(spans: list[tuple], w: int, h: int, crop: tuple[int, int, int, int], soft: float) -> str:
    """Mặt nạ trắng đen vẽ bằng ASS: bao nhiêu khung, bao nhiêu mốc thời gian cũng chỉ tốn một bộ lọc."""
    ox, oy, cw, ch = crop
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {cw}
PlayResY: {ch}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: M,{FONT},20,&H00FFFFFF,&H00FFFFFF,&H00FFFFFF,&H00FFFFFF,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    rows = []
    for a, b, x, y, rw, rh, _ in spans:
        # Khung chạm mép hình thì vẽ lố ra ngoài để mép hình không bị mờ dần.
        out = 4 * soft + 2
        x0, x1 = (-out if x <= .002 else x * w - ox), (cw + out if x + rw >= .998 else (x + rw) * w - ox)
        y0, y1 = (-out if y <= .002 else y * h - oy), (ch + out if y + rh >= .998 else (y + rh) * h - oy)
        t0, t1 = ("0:00:00.00", "99:59:59.99") if a is None else (_ts(a, True), _ts(b, True))
        rows.append(f"Dialogue: 0,{t0},{t1},M,,0,0,0,,{{\\an7\\pos(0,0)\\blur{soft:.1f}\\p1}}"
                    f"m {x0:.0f} {y0:.0f} l {x1:.0f} {y0:.0f} {x1:.0f} {y1:.0f} {x0:.0f} {y1:.0f}\n")
    return head + "".join(rows)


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


def graphs(p: dict, folder: Path, ass_name: str, cuts: list[list[float]], voiced: bool = False) -> tuple[list[str], bool]:
    """(các đồ thị lọc nối đuôi nhau qua nhãn, tiếng có qua bộ lọc không). ffmpeg chạy mỗi đồ thị một luồng nên chúng làm việc kiểu dây chuyền."""
    w, h = p["info"]["width"], p["info"]["height"]
    first = [f"[0:v]scale={w}:{h}:flags=bicubic,setsar=1[sq]"] if p["info"].get("scale") else []
    chain, cur = cover_filters(p["regions"], w, h, folder, Path(ass_name).stem, "sq" if first else "0:v")
    chain[:0] = first
    fonts = _q(os.path.relpath(config.FONTS, folder))
    tail = f"[{cur}]ass=filename={ass_name}:fontsdir='{fonts}'"
    sound, audio = [], "0:a:0" if p["info"]["has_audio"] else None
    if cuts:
        drop = _between([(a, b - .0005) for a, b in cuts])
        gone = "+".join(f"gte(T,{b - .001:.3f})*{b - a:.3f}" for a, b in cuts)
        tail += f",select='not({drop})',setpts='PTS-({gone})/TB'"
        if audio:
            sound.append(f"[0:a:0]aselect='not({drop})',asetpts='PTS-({gone})/TB',aresample=async=1[{'cut' if voiced else 'aout'}]")
            audio = "cut"
    if voiced:
        sound.append(_voice_graph(p["voice"]["volume"], audio))
    if sound:
        chain.append(";".join(sound))  # phần tiếng phải nằm trọn trong một đồ thị, tách ra hai thì ffmpeg treo
    chain.append(tail + ",format=yuv420p[vout]")
    return chain, bool(sound)


def render(p: dict, folder: Path, progress, cancel: threading.Event) -> None:
    info = p["info"]
    cuts = clean_cuts(p["cuts"], info["duration"])
    length = shift(info["duration"], cuts)
    if length < .2:
        raise media.MediaError("Bạn đã cắt bỏ hết video")
    (folder / "sub.ass").write_text(ass(p), "utf-8")
    voiced = p["voice"]["on"]
    chain, new_audio = graphs(p, folder, "sub.ass", cuts, voiced)
    args = ["-i", p["source"], *(_voice_inputs(p, folder, length) if voiced else [])]
    for i, g in enumerate(chain):  # để trong file vì có thể dài quá giới hạn của dòng lệnh
        (folder / f"filter-{i}.txt").write_text(g, "utf-8")
        args += ["-/filter_complex", f"filter-{i}.txt"]
    args += ["-map", "[vout]"]
    if new_audio:
        args += ["-map", "[aout]", "-c:a", "aac", "-b:a", "192k"]
    elif info["has_audio"]:
        args += ["-map", "0:a:0", "-c:a", *(["copy"] if info["acodec"] in ("aac", "mp3") else ["aac", "-b:a", "192k"])]
    args += [*media.video_encoder(info["width"], info["height"]), "-movflags", "+faststart", "output.tmp.mp4"]
    try:
        media.ffmpeg(args, length, progress, cancel, cwd=folder)
    finally:
        for f in [*folder.glob("filter-*.txt"), *folder.glob("sub*.ass"), *folder.glob("duck.tmp")]:
            f.unlink()
    (folder / "output.tmp.mp4").replace(folder / "output.mp4")


def preview(p: dict, folder: Path, t: float, out: Path) -> None:
    """Một khung hình đúng như khi xuất, để xem thử."""
    name = out.stem + ".ass"
    (folder / name).write_text(ass(p), "utf-8")
    try:
        g = ";".join(graphs(p, folder, name, [])[0]).replace(",format=yuv420p[vout]", ",scale='min(1280,iw)':-2[vout]")
        media.ffmpeg(["-ss", f"{t:.3f}", "-copyts", "-start_at_zero", "-i", p["source"], "-filter_complex", g,
                      "-map", "[vout]", "-frames:v", "1", "-update", "1", "-q:v", "3", out.name], cwd=folder)
        if not out.exists():
            raise media.MediaError("Không lấy được khung hình ở thời điểm này")
    finally:
        for f in folder.glob(out.stem + "*.ass"):
            f.unlink(missing_ok=True)
