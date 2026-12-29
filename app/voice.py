"""Thuyết minh: chọn câu để đọc, xếp giờ cho kịp hình rồi tạo giọng. Mọi mốc giờ tính theo video đã cắt, đã đổi tốc độ."""
from __future__ import annotations

import bisect
import hashlib
import json
import os
import re
import wave
from pathlib import Path
from typing import Callable

import numpy as np

from . import config, eleven, lettering, media, mood, render, tts_worker

VERSION = 1  # đổi cách đọc hay cách xếp giờ thì tăng số này để các video cũ được đọc lại
RATE = 44100
GAP, LATE, DROP = .08, .5, 3.  # giây: nghỉ giữa hai câu; được đọc trễ hơn phụ đề; trễ hơn nữa thì bỏ câu
NEAR = 1.5  # giây: hai dòng cách nhau xa hơn thì không coi là nói liền
BREATH = .55  # giây, ở tốc độ 1: giọng kể đọc cả câu trọn nên hết câu phải kịp lấy hơi, không thì nghe dính vào nhau
TOP = 1.8  # đọc nhanh hơn mức này thì bắt đầu khó nghe
RUSH = 1.5  # từ mức này là nghe đã vội, trang sửa cũng báo từ đây
SIZE = {"ngoc_huyen": (1.11, .6), "adam": (1.01, .18)}  # đọc một câu mất (a × natural - b) / speed giây; khớp từ hàng trăm lần đọc của mỗi giọng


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


def join(rows: list[dict], runs_on: Callable[[dict, dict], bool]) -> list[dict]:
    """Phụ đề của lời kể liền mạch hay chẻ một câu thành nhiều dòng 2-4 chữ nối sát nhau: ghép lại để đọc một hơi, khỏi lên giọng lại ở từng dòng.
    runs_on(dòng trước, dòng sau): câu còn nói tiếp sang dòng sau không."""
    out: list[dict] = []
    for before, r in zip([None, *rows], rows):
        a = out[-1] if out else None
        if a and r["start"] - a["end"] < .3 and r["end"] - a["start"] < 9 and runs_on(before, r):
            a.update(end=r["end"], text=f"{a['text']} {r['text']}", ids=[*a.get("ids", [a["id"]]), r["id"]])
        else:
            out.append({**r})
    return out


def script(p: dict) -> tuple[list[dict], float]:
    """([{id, start, end, text}], tổng thời lượng). Câu ghép từ nhiều dòng phụ đề thì có thêm ids."""
    total = p["info"]["duration"]
    cuts = render.clean_cuts(p["cuts"], total)
    rows: list[dict] = []
    for s in render.shift_segments(p["segments"], cuts, p["rate"]):
        text = clean(s["vi"]) if not s.get("mute") and lettering.spoken(s) else ""
        if not text or (rows and rows[-1]["text"] == text and s["start"] - rows[-1]["end"] < 1):  # một câu bị tách làm hai dòng giống nhau
            continue
        rows.append({"id": s["id"], "start": round(s["start"], 3), "end": round(s["end"], 3), "text": text})
    if teller(p["voice"]["name"]):
        rows = join(rows, lambda a, b: b["text"][0].islower() and a["text"][-1] not in ".!?…")
    for r, nxt in zip(rows, [*rows[1:], None]):
        if r["text"][-1] not in ".!?…,;:":
            # Dòng sau viết thường là còn nói tiếp: kết bằng dấu phẩy để giọng treo lên, không rơi xuống như hết câu.
            r["text"] += "," if nxt and nxt["text"][0].islower() and nxt["start"] - r["end"] < NEAR else "."
    return rows, round(render.shift(total, cuts, p["rate"]), 3)


def direct(rows: list[dict], advice: dict[str, list], shades: bool) -> list[dict]:
    """Đọc theo lời khuyên của LLM ({dòng: [sắc thái, còn nói tiếp]}): dòng còn nói tiếp thì ghép với dòng sau, khác sắc thái thì chỉ treo giọng ở chỗ nối."""
    for r, nxt in zip(rows, [*rows[1:], None]):
        mood, more = advice.get(r["text"], ("", False))
        r["mood"] = mood if shades else ""
        if more and r["text"][-1] == "." and nxt and nxt["start"] - r["end"] < NEAR:
            r["text"] = r["text"][:-1] + ","
    return join(rows, lambda a, b: a["text"][-1] in ",;:" and a["mood"] == b["mood"])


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


def teller(name: str) -> bool:
    return name in config.TELLERS or bool(config.lab(name))


def recipe(name: str) -> tuple[str, dict, float]:
    """(tên để tính mã, pha từ những giọng nào, cao lên mấy lần)."""
    if name in config.SOFT:
        return f"{name} {config.SOFT[name]}", {name: 1}, config.SOFT[name]
    if name in config.MOODS:
        return f"{name} {config.MOODS[name]}", config.MOODS[name][""][0], 1
    return name, *config.KIDS.get(name, ({name: 1}, 1))


def _stamp(p: dict, rows: list[dict], total: float) -> str:
    return _hash(rows, total, recipe(p["voice"]["name"])[0], p["voice"]["speed"])


def ready(p: dict, folder: Path) -> bool:
    """Giọng đọc đã tạo có khớp với phụ đề hiện tại không. Bản tạo từ hồi chưa biết xếp lại giờ (chưa có "late") mà bỏ câu thì phải tạo lại."""
    d = plan(folder)
    return (folder / "voice" / "voice.m4a").exists() and d.get("stamp") == _stamp(p, *script(p)) and ("late" in d or not d["lost"])


# ---------- xếp giờ ----------

def _size(speed: float, name: str) -> tuple[float, float]:
    """(a, b): đọc ở tốc độ speed thì tiếng thật, sau khi bỏ lặng hai đầu, dài a × natural - b giây."""
    if config.lab(name):  # natural là độ dài thật của file đã đọc
        return 1 / speed, 0
    if name in SIZE:
        a, b = SIZE[name]
        return a / speed, b / speed
    v = tts_worker.calm(speed, recipe(name)[2])  # các giọng khác: khớp từ 280 lần đọc, lệch trung bình 0,1 giây
    return 1.15 / speed, (.69 / v ** 2 + .03 * v) / speed


def _len(natural: float, speed: float, name: str = "") -> float:
    a, b = _size(speed, name)
    return max(.15, a * natural - b)


def _rest(r: dict, speed: float) -> float:
    """Nghỉ bao lâu sau câu này. Đọc càng nhanh thì lấy hơi càng ngắn, nên chỗ dày vẫn kịp mà không phải đọc gấp thêm."""
    return max(GAP, r.get("breath", 0) / speed ** 3)


def pace(rows: list[dict], total: float, base: float, name: str = "") -> list[float]:
    """Tốc độ từng câu. Chỗ thưa thì đọc đúng tốc độ đã chọn (tempo: câu buồn chậm lại, câu vui nhanh lên); chỗ dày thì cả cụm câu nhanh lên
    đều nhau, vừa đủ để không trễ quá LATE."""
    v, at = [round(base * r.get("tempo", 1), 3) for r in rows], [0.] * len(rows)

    def lay(k: int, end: int, t: float) -> float:
        for j in range(k, end):
            at[j] = max(rows[j]["start"], t)
            t = at[j] + _len(rows[j]["natural"], v[j], name) + _rest(rows[j], v[j])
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


def calm(rows: list[dict], total: float, base: float, name: str, rate: float) -> float:
    """Video chạy nhanh nhất là bao nhiêu thì giọng đọc còn thong thả (cả phim chỉ còn vài câu phải đọc vội). Đang ở tốc độ rate; không gợi ý chậm hơn 0,7 vì hình sẽ như quay chậm."""
    def rushed(r: float) -> bool:
        wide = [{**x, "start": x["start"] * rate / r} for x in rows]
        return sum(v >= RUSH for v in pace(wide, total * rate / r, base, name)) > max(2, .02 * len(rows))
    steps = [r / 100 for r in range(70, round(rate * 100), 5)] + [rate]
    return steps[max(0, bisect.bisect_left(steps, True, key=rushed) - 1)]


def place(rows: list[dict], total: float) -> tuple[list[dict], list[int]]:
    """Giờ đọc thật khi đã biết mỗi câu dài bao nhiêu: (câu đọc được, id những câu không kịp đọc)."""
    out, lost, t = [], [], 0.
    for r in rows:
        at = max(t, min(r["start"], total - r["len"]))  # câu cuối phim: đọc sớm hơn một chút còn hơn bị cụt
        if r["len"] < .05 or at - r["start"] > DROP or at + r["len"] > total + .3:
            lost += r.get("ids", [r["id"]])
            continue
        out.append({"id": r["id"], "at": round(at, 3), "end": round(at + r["len"], 3), "speed": r["speed"], "key": r["key"]})
        t = at + r["len"] + _rest(r, r["speed"])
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
               f"aformat=sample_fmts=fltp:sample_rates=8000,{media.STEREO},asetnsamples=4000,astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=RMS_level,"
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


def _advice(rows: list[dict], home: Path, rep: Callable, stop) -> dict[str, list]:
    """{dòng: [sắc thái, còn nói tiếp]}. Dòng nào LLM đã xem thì giữ nguyên, nên sửa một câu không làm những câu khác phải đọc lại."""
    known = _read(home / "moods.json")
    if any(r["text"] not in known for r in rows):
        rep(0, "Đang đọc trước lời thuyết minh")
        known = mood.choose([r["text"] for r in rows], stop) | known
        _write(home / "moods.json", known)
    return {r["text"]: known.get(r["text"]) or [mood.guess(r["text"]), False] for r in rows}


def _refit(rows: list[dict], total: float, base: float, name: str, home: Path, stop) -> None:
    """Câu nào cũng đoán lệch vài phần trăm; lời dày liền mấy phút thì cộng dồn thành trễ hình vài giây. Đọc xong đã biết độ dài thật
    nên xếp lại nhịp, câu nào đổi nhịp thì co giãn cho khớp chứ không đọc lại."""
    for r in rows:
        a, b = _size(r["speed"], name)
        r["natural"] = (r["len"] + b) / a
    _write(home / "length.json", {r["tag"]: r["natural"] for r in rows})
    todo = {}
    for r, speed in zip(rows, pace(rows, total, base, name)):
        if speed != r["speed"]:
            old, by = home / f"{r['key']}.wav", r["speed"] / speed
            r["speed"], r["key"] = speed, _hash(r["text"], r["who"], speed)
            todo[home / f"{r['key']}.wav"] = old, by

    def lane(n: int, stop) -> None:
        for new in list(todo)[n::3]:
            if not new.exists() and not stop.is_set():
                old, by = todo[new]
                tts_worker.save(new, tts_worker.stretch(_pcm(old), by))
    media.together([lambda stop, n=n: lane(n, stop) for n in range(3)], stop)


def make(p: dict, folder: Path, worker: Callable, rep: Callable, stop) -> None:
    """Đọc những câu mới hoặc vừa sửa rồi ghép lại. worker(module, tham số, báo tiến độ, stop) chạy tiến trình con."""
    home, name = folder / "voice", p["voice"]["name"]
    (key, mix, up), shades, remote = recipe(name), config.MOODS.get(name), config.lab(name)
    home.mkdir(exist_ok=True)
    rows, total = script(p)
    stamp, natural = _stamp(p, rows, total), _read(home / "length.json")
    if teller(name) and not remote:
        rows = direct(rows, _advice(rows, home, rep, stop), bool(shades))
    for r in rows:
        r["mix"], r["tempo"] = shades[r["mood"]] if shades else (mix, 1)
        r["who"] = key + r.get("mood", "")
        r["tag"] = _hash(r["text"], r["who"])
        r["breath"] = BREATH if teller(name) and r["text"][-1] in ".!?…" else 0
    new = {r["tag"]: {"key": r["tag"], "text": r["text"], "voice": r["mix"]} for r in rows if r["tag"] not in natural}
    if remote:
        natural |= eleven.fetch(remote, rows, natural, home, rep, stop)
    elif new or not tts_worker.model_dir(config.MODELS).exists():  # chưa có model thì để một tiến trình tải trước
        _write(home / "todo.json", list(new.values()))
        worker("app.tts_worker", ["length", str(home / "todo.json"), str(home / "out.json"), str(config.MODELS)], rep, stop)
        natural |= _read(home / "out.json")
    _write(home / "length.json", {r["tag"]: natural[r["tag"]] for r in rows})
    for r in rows:
        r["natural"] = natural[r["tag"]]
    for r, speed in zip(rows, pace(rows, total, p["voice"]["speed"], name)):
        r["speed"], r["key"] = speed, _hash(r["text"], r["who"], speed)

    need = list({r["key"]: {"key": r["key"], "text": r["text"], "voice": r["mix"], "speed": r["speed"], "up": up, "firm": bool(shades), "tag": r["tag"]}
                 for r in rows if not (home / f"{r['key']}.wav").exists()}.values())
    level = plan(folder).get("level")
    tasks = [lambda stop: source_level(folder / p["source"], stop)] if level is None and p["info"]["has_audio"] else []
    if remote:
        tasks.append(lambda stop: [eleven.fit(r, home) for r in need])
    elif need:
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

    def lay() -> tuple[list[dict], list[int], float]:
        for r in rows:
            with wave.open(str(home / f"{r['key']}.wav")) as w:
                r["len"] = w.getnframes() / RATE
        lines, lost = place(rows, total)
        start = {r["id"]: r["start"] for r in rows}
        return lines, lost, round(max((x["at"] - start[x["id"]] for x in lines), default=0.), 2)

    lines, lost, late = lay()
    if lost or late > LATE + .15:
        rep(1, "Đang khớp giọng đọc với hình")
        _refit(rows, total, p["voice"]["speed"], name, home, stop)
        lines, lost, late = lay()
    _track(lines, home, total, render.voice_level(level), stop)
    _write(home / "plan.json", {"stamp": stamp, "level": level, "lines": lines, "lost": lost, "late": late,
                                "rate": p["rate"], "calm": calm(rows, total, p["voice"]["speed"], name, p["rate"])})
    keep = {f"{r['key']}.wav" for r in rows} | {f"{r['tag']}.mp3" for r in rows}
    for f in home.iterdir():
        old = f.name not in keep and (f.suffix == ".wav" or f.suffix == ".mp3" and remote)  # đổi sang giọng khác thì vẫn giữ mp3 vì đã tốn lượt đọc
        if old or f.suffix == ".tmp" or f.name.startswith(("todo", "out.")):
            f.unlink()
