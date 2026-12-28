"""Nhạc nền: các bản có sẵn, các bản người dùng tự thêm (data/music), và nối vòng cho dài bằng video."""
from __future__ import annotations

import tempfile
import uuid
from pathlib import Path

import numpy as np

from . import config, db, fetch, media

RATE = 48000
LEVEL = .1  # RMS: mọi bản nhạc được đưa về cùng độ to này, nên đổi bản khác không phải chỉnh lại độ to
JOIN = 3.  # giây: nối vòng thì đoạn cuối lịm dần chồng lên đoạn đầu to dần


def listing() -> list[dict]:
    return [*db.tunes(), *({"id": i, "name": name, "note": note, "mine": False} for i, (name, note) in config.MUSIC.items())]


# ---------- thêm nhạc ----------

def prepare(src: Path, dst: Path, stop=None) -> None:
    """Tách tiếng, san đều chỗ to chỗ nhỏ (nhạc nền lúc chìm lúc át lời thì khó nghe), bỏ lặng hai đầu, đưa về cùng một độ to."""
    raw, said = dst.with_suffix(".tmp"), [0.]

    def line(s: str):
        if s.startswith("lavfi.r128.I="):
            said[0] = float(s.partition("=")[2])
    try:
        media.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-map", "0:a:0", "-af",
                   f"aresample={RATE},aformat=sample_fmts=fltp,{media.STEREO},dynaudnorm=f=500:g=15:r={LEVEL}:p=.9:m=3,"
                   "ebur128=metadata=1,ametadata=print:key=lavfi.r128.I:file=-", "-f", "s16le", str(raw)], line, stop)
        x = np.memmap(raw, "<i2", "r").reshape(-1, 2) if raw.stat().st_size >= 4 else np.zeros((0, 2), "<i2")
        step = RATE // 10
        loud = [i for i in range(0, len(x), step) if np.abs(x[i:i + step].astype(np.int32)).max() > 100]
        if not loud or (sec := (loud[-1] + step - loud[0]) / RATE) < 3:
            raise media.MediaError("Không thấy tiếng nhạc trong file này" if not loud else "Bản nhạc quá ngắn, cần ít nhất 3 giây")
        gain = 20 * np.log10(LEVEL) - said[0]  # tai nghe tiếng trầm nhỏ hơn thật, nên chỉnh lần cuối theo độ to nghe được
        media.ffmpeg(["-f", "s16le", "-ar", str(RATE), "-ac", "2", "-ss", f"{loud[0] / RATE:.3f}", "-i", str(raw), "-af", f"volume={gain:.2f}dB,alimiter=limit=.9:level=false",
                      "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", "-t", f"{sec:.3f}", "-f", "mp4", str(dst)], cancel=stop)
    except media.MediaError as e:
        dst.unlink(missing_ok=True)
        if "ffmpeg lỗi" in str(e):
            raise media.MediaError("File này không có tiếng, hoặc không phải file nhạc") from e
        raise
    finally:
        raw.unlink(missing_ok=True)


def add(src: Path, name: str) -> dict:
    tid = uuid.uuid4().hex[:12]
    (config.DATA / "music").mkdir(exist_ok=True)
    prepare(src, config.DATA / "music" / f"{tid}.m4a")
    return db.add_tune(tid, name.strip()[:120] or "Nhạc của tôi")


def add_link(text: str) -> dict:
    urls = fetch.links(text)
    if not urls:
        raise media.MediaError("Không thấy link nào trong nội dung đã dán")
    with tempfile.TemporaryDirectory(prefix="nhac-", dir=config.DATA) as tmp:
        src, title = fetch.download(urls[0], Path(tmp), lambda *_: None, None, sound=True)
        return add(src, title)


def remove(tid: str) -> None:
    db.delete_tune(tid)
    (config.DATA / "music" / f"{tid}.m4a").unlink(missing_ok=True)


# ---------- nối vòng ----------

def fill(tid: str, dst: Path, total: float, stop=None) -> None:
    """Ghi ra dst đúng total giây nhạc, hết bản thì nối lại từ đầu. Dạng thô 16 bit hai kênh, vì lặp lại file đã nén thì hở tiếng ở chỗ nối."""
    src = config.tune(tid)
    if not src:
        raise media.MediaError("Không thấy bản nhạc nền đã chọn. Vào mục Nhạc nền để chọn bản khác.")
    one, n = dst.with_name("music-1.tmp"), round(total * RATE)
    media.ffmpeg(["-i", str(src), "-t", f"{total:.3f}", "-f", "s16le", "-ar", str(RATE), "-ac", "2", str(one)], cancel=stop)
    x = np.memmap(one, "<i2", "r").reshape(-1, 2)
    j = min(round(JOIN * RATE), len(x) // 4)
    tail, head = x[len(x) - j:].astype(np.float32), x[:j].astype(np.float32)
    same = max(0., float((tail * head).sum() / (np.linalg.norm(tail) * np.linalg.norm(head) + 1)))
    up = np.linspace(0, 1, j, dtype=np.float32)[:, None] ** (.5 + .5 * np.log2(1 + same))  # hai đoạn càng giống nhau thì chồng lên càng to, nên phải bớt đi
    seam = (tail * up[::-1] + head * up).clip(-32768, 32767).astype("<i2")
    with dst.open("wb") as f:
        f.write(x[:n] if len(x) >= n else x[:len(x) - j])
        while f.tell() < n * 4:
            f.write(seam)
            f.write(x[j:len(x) - j])
        f.truncate(n * 4)
    one.unlink()
