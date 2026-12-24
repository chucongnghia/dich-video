"""Thuyết minh: chọn câu để đọc, xếp giờ cho kịp hình rồi tạo giọng. Mọi mốc giờ tính theo video đã cắt."""
from __future__ import annotations

import hashlib
import json
import os
import re
import wave
from pathlib import Path
from typing import Callable

import numpy as np

from . import config, media, render, tts_worker

VERSION = 1  # đổi cách đọc hay cách xếp giờ thì tăng số này để các video cũ được đọc lại
RATE = 44100
GAP, LATE, DROP = .08, .5, 3.  # giây: nghỉ giữa hai câu; được đọc trễ hơn phụ đề; trễ hơn nữa thì bỏ câu
TOP = 1.8  # đọc nhanh hơn mức này thì bắt đầu khó nghe


# ---------- câu để đọc ----------

def clean(text: str) -> str:
    """Bỏ những thứ không phải lời nói. Trả rỗng nếu câu không có gì để đọc."""
    if re.search("[♪♫]", text):  # lời bài hát
        return ""
    text = re.sub(r"\([^)]*\)|\[[^\]]*\]|（[^）]*）|【[^】]*】|[\u3040-\u30ff\u3400-\u9fff]+", " ", text)
    text = re.sub(r"^\s*[-–—]\s*", "", text, flags=re.M)
    text = re.sub(r"([^\s.,;:!?…])\s*\n\s*", r"\1, ", text.strip())
    text = " ".join(text.split())
    return text if re.search(r"[^\W_]", text) else ""


def script(p: dict) -> tuple[list[dict], float]:
    """([{id, start, end, text}], tổng thời lượng)."""
    total = p["info"]["duration"]
    cuts = render.clean_cuts(p["cuts"], total)
    rows: list[dict] = []
    for s in render.shift_segments(p["segments"], cuts):
        text = "" if s.get("mute") else clean(s["vi"])
        if not text or (rows and rows[-1]["text"] == text and s["start"] - rows[-1]["end"] < 1):  # một câu bị tách làm hai dòng giống nhau
            continue
        rows.append({"id": s["id"], "start": round(s["start"], 3), "end": round(s["end"], 3), "text": text})
    for r, nxt in zip(rows, [*rows[1:], None]):
        if r["text"][-1] not in ".!?…,;:":
            # Dòng sau viết thường là còn nói tiếp: kết bằng dấu phẩy để giọng treo lên, không rơi xuống như hết câu.
            r["text"] += "," if nxt and nxt["text"][0].islower() and nxt["start"] - r["end"] < 1.5 else "."
    return rows, round(render.shift(total, cuts), 3)


def _hash(*x) -> str:
    return hashlib.sha1(json.dumps([VERSION, *x], ensure_ascii=False).encode()).hexdigest()[:16]


def _read(f: Path) -> dict:
    try:
        return json.loads(f.read_text("utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def _write(f: Path, data) -> None:
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    tmp.replace(f)


def plan(folder: Path) -> dict:
    return _read(folder / "voice" / "plan.json")


def _stamp(p: dict, rows: list[dict], total: float) -> str:
    return _hash(rows, total, p["voice"]["name"], p["voice"]["speed"])


def ready(p: dict, folder: Path) -> bool:
    """Giọng đọc đã tạo có khớp với phụ đề hiện tại không."""
    return (folder / "voice" / "voice.m4a").exists() and plan(folder).get("stamp") == _stamp(p, *script(p))


# ---------- xếp giờ ----------

def _len(natural: float, speed: float, up: float = 1.) -> float:
    """Tiếng thật dài bao lâu sau khi bỏ lặng hai đầu. Khớp từ 280 lần đọc, lệch trung bình 0,1 giây."""
    v = tts_worker.calm(speed, up)
    return max(.15, 1.15 * natural / v - .69 / v ** 3 - .03) * v / speed


def pace(rows: list[dict], total: float, base: float, up: float = 1.) -> list[float]:
    """Tốc độ từng câu. Chỗ thưa thì đọc đúng tốc độ đã chọn; chỗ dày thì cả cụm câu nhanh lên đều nhau, vừa đủ để không trễ quá LATE."""
    v, at = [base] * len(rows), [0.] * len(rows)

    def lay(k: int, end: int, t: float) -> float:
        for j in range(k, end):
            at[j] = max(rows[j]["start"], t)
            t = at[j] + _len(rows[j]["natural"], v[j], up) + GAP
        return t

    t = 0.
    for i in range(len(rows) + 1):
        due = rows[i]["start"] + LATE if i < len(rows) else total
        while i and t > due:
            k = i - 1  # đầu cụm: câu gần nhất còn đọc đúng giờ
            while k > max(0, i - 12) and at[k] > rows[k]["start"]:
                k -= 1
            slow = min(v[k:i])
            if slow >= TOP:
                break
            v[k:i] = [max(x, round(slow + .05, 2)) for x in v[k:i]]
            t = lay(k, i, at[k])
        if i < len(rows):
            t = lay(i, i + 1, t)
    return v


def place(rows: list[dict], total: float) -> tuple[list[dict], list[int]]:
    """Giờ đọc thật khi đã biết mỗi câu dài bao nhiêu: (câu đọc được, id những câu không kịp đọc)."""
    out, lost, t = [], [], 0.
    for r in rows:
        at = max(t, min(r["start"], total - r["len"]))  # câu cuối phim: đọc sớm hơn một chút còn hơn bị cụt
        if r["len"] < .05 or at - r["start"] > DROP or at + r["len"] > total + .3:
            lost.append(r["id"])
            continue
        out.append({"id": r["id"], "at": round(at, 3), "end": round(at + r["len"], 3), "speed": r["speed"], "key": r["key"]})
        t = at + r["len"] + GAP
    return out, lost


# ---------- tạo giọng ----------

def _helpers(rows: list[dict]) -> int:
    """Số tiến trình đọc cùng lúc: mỗi cái tốn 1,1 GB RAM và 2 lõi; quá 3 thì không nhanh hơn nữa."""
    free = int(re.search(r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text())[1]) / 1e6
    return max(1, min(3, len(rows) // 5 + 1, int((free - 1) / 1.1), (os.cpu_count() or 1) // 3))


def source_level(src: Path, stop=None) -> float:
    """Độ to (RMS) của những đoạn to trong tiếng gốc."""
    db: list[float] = []

    def line(s: str):
        if s.startswith("lavfi.") and not s.endswith("inf"):
            db.append(float(s.rpartition("=")[2]))
    media.run(["ffmpeg", "-v", "error", "-i", str(src), "-map", "0:a:0", "-af",
               f"aformat=sample_fmts=fltp:sample_rates=8000,{render.STEREO},asetnsamples=4000,astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=RMS_level,"
               "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-", "-f", "null", "-"], line, stop)
    return float(10 ** (np.percentile(db, 90) / 20)) if db else 0.


def _pcm(f: Path) -> np.ndarray:
    with wave.open(str(f)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32) / 32768


def _track(lines: list[dict], home: Path, total: float, level: float, stop=None) -> None:
    """Ghép các câu vào đúng giờ thành một file tiếng dài bằng video."""
    raw, tmp = home / "track.tmp", home / "voice.tmp"
    try:
        with raw.open("wb") as f:
            for r in lines:
                x = _pcm(home / f"{r['key']}.wav") * (level / .05)  # file từng câu để ở RMS 0,05
                top = np.abs(x)
                x = np.where(top > .7, np.sign(x) * (.7 + .28 * np.tanh((top - .7) / .28)), x)  # gọt đỉnh êm thay vì xén ngang
                f.seek(round(r["at"] * RATE) * 2)
                f.write((x * 32767).astype("<i2").tobytes())
            f.truncate(round(total * RATE) * 2)
        media.ffmpeg(["-f", "s16le", "-ar", str(RATE), "-ac", "1", "-i", raw.name, "-c:a", "aac", "-aac_coder", "fast", "-b:a", "160k",
                      "-movflags", "+faststart", "-f", "mp4", tmp.name], cancel=stop, cwd=home)
        tmp.replace(home / "voice.m4a")
    finally:
        raw.unlink(missing_ok=True)


def make(p: dict, folder: Path, worker: Callable, rep: Callable, stop) -> None:
    """Đọc những câu mới hoặc vừa sửa rồi ghép lại. worker(module, tham số, báo tiến độ, stop) chạy tiến trình con."""
    home, name = folder / "voice", p["voice"]["name"]
    mix, up = config.KIDS.get(name, ({name: 1}, 1))
    home.mkdir(exist_ok=True)
    rows, total = script(p)
    stamp, natural = _stamp(p, rows, total), _read(home / "length.json")
    for r in rows:
        r["tag"] = _hash(r["text"], name)
    new = {r["tag"]: {"key": r["tag"], "text": r["text"], "voice": mix} for r in rows if r["tag"] not in natural}
    if new or not tts_worker.model_dir(config.MODELS).exists():  # chưa có model thì để một tiến trình tải trước
        _write(home / "todo.json", list(new.values()))
        worker("app.tts_worker", ["length", str(home / "todo.json"), str(home / "out.json"), str(config.MODELS)], rep, stop)
        natural |= _read(home / "out.json")
        _write(home / "length.json", {r["tag"]: natural[r["tag"]] for r in rows})
    for r in rows:
        r["natural"] = natural[r["tag"]]
    for r, speed in zip(rows, pace(rows, total, p["voice"]["speed"], up)):
        r["speed"], r["key"] = speed, _hash(r["text"], name, speed)

    need = list({r["key"]: {"key": r["key"], "text": r["text"], "voice": mix, "speed": r["speed"], "up": up}
                 for r in rows if not (home / f"{r['key']}.wav").exists()}.values())
    level = plan(folder).get("level")
    tasks = [lambda stop: source_level(folder / p["source"], stop)] if level is None and p["info"]["has_audio"] else []
    if need:
        need.sort(key=lambda r: -len(r["text"]))
        n = _helpers(need)
        part = [0.] * n

        def reader(i: int):
            def report(frac: float, _msg: str = ""):
                part[i] = frac
                rep(sum(part) / n, f"Đang đọc {len(need)} câu")

            def go(stop):
                f = home / f"todo-{i}.json"
                _write(f, need[i::n])
                worker("app.tts_worker", ["read", str(f), str(home), str(config.MODELS)], report, stop)
            return go
        rep(0, f"Đang đọc {len(need)} câu")
        tasks += [reader(i) for i in range(n)]
    done = media.together(tasks, stop) if tasks else []
    if level is None:
        level = done[0] if p["info"]["has_audio"] else 0.

    for r in rows:
        with wave.open(str(home / f"{r['key']}.wav")) as w:
            r["len"] = w.getnframes() / RATE
    lines, lost = place(rows, total)
    # Giọng đọc to ngang những đoạn to của tiếng gốc, nên không bị nhạc nền át mà cũng không chói.
    _track(lines, home, total, min(.2, max(.07, level or .1)), stop)
    _write(home / "plan.json", {"stamp": stamp, "level": level, "lines": lines, "lost": lost})
    keep = {r["key"] for r in rows}
    for f in home.iterdir():
        if f.suffix == ".tmp" or f.name.startswith(("todo", "out.")) or (f.suffix == ".wav" and f.stem not in keep):
            f.unlink()
