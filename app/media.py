"""Gọi ffmpeg/ffprobe và tiến trình con, có báo tiến độ và hủy được."""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import Callable

BROWSER_VIDEO = {"h264"}
# App tắt đột ngột thì tiến trình con phải tắt theo, không thì lúc mở lại sẽ có hai ffmpeg cùng ghi một file.
GUARD = ["setpriv", "--pdeathsig", "KILL"] if shutil.which("setpriv") else []


class Cancelled(Exception):
    pass


class MediaError(RuntimeError):
    pass


class Stop:
    """Dừng khi người dùng bấm Dừng, hoặc khi một việc chạy cùng lúc đã hỏng."""

    def __init__(self, parent: "threading.Event | Stop | None" = None):
        self.parent, self.own = parent, threading.Event()

    def is_set(self) -> bool:
        return self.own.is_set() or (self.parent is not None and self.parent.is_set())

    def wait(self, sec: float) -> bool:
        end = time.monotonic() + sec
        while not self.is_set() and (left := end - time.monotonic()) > 0:
            self.own.wait(min(.2, left))
        return self.is_set()


def together(tasks: list[Callable[[Stop], object]], cancel: "threading.Event | Stop | None" = None) -> list:
    """Chạy cùng lúc nhiều việc và trả kết quả theo thứ tự. Một việc hỏng thì dừng hết rồi ném lỗi của việc đó."""
    stop = Stop(cancel)

    def go(f):
        try:
            return f(stop)
        except BaseException:
            stop.own.set()
            raise

    with ThreadPoolExecutor(len(tasks)) as ex:
        jobs = [ex.submit(go, f) for f in tasks]
    if cancel is not None and cancel.is_set():
        raise Cancelled()
    for e in (j.exception() for j in jobs):
        if e and not isinstance(e, Cancelled):
            raise e
    return [j.result() for j in jobs]


def probe(path: Path) -> dict:
    p = subprocess.run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
                       capture_output=True, text=True, timeout=60)
    if p.returncode:
        raise MediaError("Không đọc được file video này")
    d = json.loads(p.stdout)
    v = next((s for s in d.get("streams", []) if s.get("codec_type") == "video"
              and not s.get("disposition", {}).get("attached_pic")), None)
    if not v:
        raise MediaError("File không có hình ảnh video")
    a = next((s for s in d["streams"] if s.get("codec_type") == "audio"), None)
    stored = w, h = int(v["width"]), int(v["height"])
    num, _, den = (v.get("sample_aspect_ratio") or "1:1").partition(":")
    sar = int(num) / int(den) if num.isdigit() and den.isdigit() and int(num) and int(den) else 1.0
    if abs(sar - 1) > .01:  # phim TV/DVD cũ có điểm ảnh không vuông: tính theo kích thước lúc phát
        w = round(w * sar)
    rot = next((int(float(s["rotation"])) for s in v.get("side_data_list", []) if "rotation" in s), 0)
    if abs(rot) % 180 == 90:
        w, h, stored = h, w, stored[::-1]
    w, h = max(2, w // 2 * 2), max(2, h // 2 * 2)  # bộ nén H.264 cần cạnh chẵn
    dur = float(d.get("format", {}).get("duration") or v.get("duration") or 0)
    if dur <= 0:
        raise MediaError("Không xác định được thời lượng video")
    num, _, den = (v.get("avg_frame_rate") or "0/1").partition("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 0.0
    return {"duration": round(dur, 3), "width": w, "height": h, "scale": (w, h) != stored, "fps": round(fps, 3),
            "vcodec": v.get("codec_name", ""), "acodec": (a or {}).get("codec_name", ""), "has_audio": bool(a),
            "pix_fmt": v.get("pix_fmt", ""), "size": int(d.get("format", {}).get("size") or 0)}


def run(cmd: list[str], on_line: Callable[[str], None] | None = None, cancel: threading.Event | None = None,
        cwd: Path | None = None, env: dict | None = None) -> None:
    """Chạy lệnh trong nhóm tiến trình riêng; lỗi thì ném MediaError kèm đoạn cuối stderr."""
    with tempfile.TemporaryFile() as err:
        # nice: việc nặng nhường CPU cho giao diện, để đang xử lý vẫn tải lên và chỉnh sửa mượt.
        p = subprocess.Popen([*GUARD, "nice", "-n", "10", *cmd], stdout=subprocess.PIPE, stderr=err, stdin=subprocess.DEVNULL, cwd=cwd,
                             env={**os.environ, **(env or {})}, text=True, encoding="utf-8", errors="replace",
                             start_new_session=True)
        done = threading.Event()

        def watch():
            while not done.wait(0.2):
                if cancel is not None and cancel.is_set():
                    try:
                        os.killpg(p.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    return

        t = threading.Thread(target=watch, daemon=True)
        t.start()
        try:
            for line in p.stdout:
                if on_line:
                    on_line(line.rstrip("\n"))
            rc = p.wait()
        finally:
            done.set()
            if p.poll() is None:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait()
            t.join()
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        if rc:
            err.seek(0, 2)
            err.seek(max(0, err.tell() - 3000))
            tail = err.read().decode("utf-8", "replace").strip()
            raise MediaError(f"{Path(cmd[0]).name} lỗi (mã {rc}): {tail[-1200:]}")


def ffmpeg(args: list[str], total: float = 0, progress: Callable[[float], None] | None = None,
           cancel: threading.Event | None = None, cwd: Path | None = None) -> None:
    def line(s: str):
        if progress and total and s.startswith("out_time_us="):
            try:
                progress(min(1.0, int(s[12:]) / 1e6 / total))
            except ValueError:
                pass  # "N/A" ở những dòng đầu
    # Bộ lọc chạy trên vùng nhỏ: chia nhiều luồng thì công khởi tạo còn lâu hơn công làm (đo được chậm gấp 3).
    run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1", "-y", "-filter_complex_threads", "1", *args],
        line, cancel, cwd)


@lru_cache(maxsize=1)
def has_nvenc() -> bool:
    p = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                        "color=s=320x240:d=0.2", "-c:v", "h264_nvenc", "-f", "null", "-"],
                       capture_output=True, timeout=30)
    return p.returncode == 0


def video_encoder(width: int, height: int, quality: int = 26) -> list[str]:
    # p4 cho hình đẹp ngang p5 mà nhanh gần gấp đôi; mức 26 so với 23: file nhỏ hơn 30%, VMAF chỉ lệch 0,3-0,6.
    if max(width, height) <= 4096 and min(width, height) >= 160 and has_nvenc():
        return ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", str(quality), "-b:v", "0"]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(quality - 2)]


def needs_proxy(info: dict, source: str) -> bool:
    """Trình duyệt không chắc phát được HEVC, MKV, 10-bit..., nên cần bản xem trước riêng."""
    return not (info["vcodec"] in BROWSER_VIDEO and info["pix_fmt"] in ("yuv420p", "yuvj420p")
                and Path(source).suffix in (".mp4", ".m4v", ".mov") and info["acodec"] in ("", "aac", "mp3"))


def make_wav(src: Path, dst: Path, cancel=None) -> None:
    """Tiếng 16 kHz mono cho Whisper. first_pts=0: tiếng bắt đầu trễ hơn hình thì chèn im lặng, không thì phụ đề lệch giờ."""
    ffmpeg(["-i", str(src), "-map", "0:a:0", "-af", "aresample=async=1:first_pts=0", "-ac", "1", "-ar", "16000", str(dst)], cancel=cancel)


def make_thumb(src: Path, dst: Path, info: dict) -> None:
    ffmpeg(["-ss", f"{min(info['duration'] * .2, 8):.2f}", "-i", str(src), "-frames:v", "1", "-update", "1",
            "-vf", f"scale=480:{max(2, round(480 * info['height'] / info['width'] / 2) * 2)},setsar=1", str(dst)])


def make_proxy(src: Path, dst: Path, info: dict, progress=None, cancel=None) -> None:
    tmp = dst.with_name("proxy.tmp.mp4")
    k = min(1, 1280 / max(info["width"], info["height"]))
    ffmpeg(["-i", str(src), "-map", "0:v:0", "-map", "0:a:0?", "-vf",
            f"scale={max(2, round(info['width'] * k / 2) * 2)}:{max(2, round(info['height'] * k / 2) * 2)},setsar=1",
            *video_encoder(1280, 720, 26), "-pix_fmt", "yuv420p", "-c:a", "aac", "-ac", "2",
            "-movflags", "+faststart", str(tmp)], info["duration"], progress, cancel)
    tmp.replace(dst)
