"""Tải video từ link bằng yt-dlp, và quản lý file cookie (data/cookies.txt, chmod 600)."""
from __future__ import annotations

import ipaddress
import os
import re
import shutil
import sys
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlsplit

from . import config, media

# Đoạn chia sẻ của Douyin/Xiaohongshu lẫn chữ Trung và link; chỉ lấy ký tự hợp lệ của URL.
URL = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+", re.I)


def links(text: str) -> list[str]:
    out: list[str] = []
    for u in URL.findall(text):
        u = u.rstrip(".,;:!?'()[]")
        try:
            host = urlsplit(u).hostname or ""
        except ValueError:
            continue
        try:
            local = not ipaddress.ip_address(host).is_global
        except ValueError:
            local = "." not in host or host.endswith((".local", ".localhost", ".internal"))
        if not local and u not in out:
            out.append(u)
    return out


# ---------- cookie ----------

def _cookies() -> Path:
    return config.DATA / "cookies.txt"


def _parse(text: str) -> list[list[str]]:
    rows = []
    for line in text.splitlines():
        if line.startswith("#") and not line.startswith("#HttpOnly_"):
            continue
        cols = line.split("\t")
        if len(cols) == 7 and cols[0].strip() and cols[5].strip():
            rows.append(cols)
    return rows


def _domain(row: list[str]) -> str:
    parts = row[0].removeprefix("#HttpOnly_").strip(".").split(".")
    long = len(parts) > 2 and len(parts[-1]) == 2 and parts[-2] in ("com", "net", "org", "gov", "edu", "co", "ac")  # sina.com.cn
    return ".".join(parts[-3 if long else -2:])


def cookie_sites() -> list[str]:
    try:
        return sorted({_domain(r) for r in _parse(_cookies().read_text("utf-8"))})
    except FileNotFoundError:
        return []


def add_cookies(text: str) -> None:
    """Gộp cookie mới; trang nào có trong file mới thì thay hẳn cookie cũ của trang đó."""
    new = _parse(text)
    if not new:
        raise ValueError("File không đúng định dạng cookies.txt (Netscape)")
    sites = {_domain(r) for r in new}
    old = [r for r in _parse(_cookies().read_text("utf-8")) if _domain(r) not in sites] if _cookies().exists() else []
    tmp = _cookies().with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("# Netscape HTTP Cookie File\n" + "".join("\t".join(r) + "\n" for r in old + new))
    os.replace(tmp, _cookies())


def clear_cookies() -> None:
    _cookies().unlink(missing_ok=True)


# ---------- tải ----------

def _explain(err: str, url: str) -> str:
    low, host = err.lower(), urlsplit(url).hostname or ""
    alt = "Hoặc tải video về máy rồi dùng nút “Tải video lên”."
    if "cookies" in low or "login" in low or "log in" in low or "sign in" in low:
        return f"{host} đòi cookie trình duyệt. Mở Cài đặt, phần “Cookie để tải từ link”, để nạp cookie của trang này. {alt}"
    if "unsupported url" in low:
        return f"Link này không phải trang video được hỗ trợ. Hãy mở đúng trang của một video rồi chép link. {alt}"
    if "geo" in low or "deleted" in low or "unavailable" in low or "private" in low or "404" in low or "removed" in low:
        return f"Video đã bị xóa, để riêng tư hoặc bị chặn theo khu vực. {alt}"
    if "no video formats" in low:
        return f"Không thấy video trong link này. Hãy dùng link lấy từ nút Chia sẻ của bài đăng. {alt}"
    if "does not pass filter" in low:
        return "Video đang phát trực tiếp nên chưa tải được."
    if any(k in low for k in ("timed out", "resolve", "connection", "network", "ssl")):
        return "Không kết nối được tới trang video. Kiểm tra mạng rồi thử lại."
    m = re.search(r"ERROR:\s*(.+)", err)
    return f"Không tải được video: {(m.group(1) if m else err)[:200]} {alt}"


def download(url: str, folder: Path, progress, cancel: threading.Event | None, sound: bool = False) -> tuple[Path, str]:
    """Tải vào folder/source.*, trả (file, tiêu đề). sound: chỉ cần phần tiếng."""
    for f in folder.glob("source.*"):  # phần dở của lần trước
        f.unlink()
    found = {"title": "", "part": -1, "last": 1.0}

    def line(s: str):
        if s.startswith("TITLE "):
            found["title"] = s[6:].strip()
        elif s.startswith("DL "):
            done, total = (float(x) if x not in ("NA", "") else 0 for x in s.split()[1:3])
            f = min(1.0, done / total) if total else 0
            if f < found["last"]:
                found["part"] += 1  # hình và tiếng thường tải thành hai file
            found["last"] = f
            progress(.85 * f if found["part"] <= 0 else .85 + .15 * f, "Đang tải video về")

    limit = int(shutil.disk_usage(config.DATA).free * .5)
    cmd = [sys.executable, "-m", "yt_dlp", "--no-config", "--no-playlist", "--playlist-items", "1", "--newline",
           "--progress", "--no-mtime", "--socket-timeout", "20", "--retries", "5", "--max-filesize", str(limit),
           "--match-filters", "!is_live", *(["-f", "ba/b"] if sound else ["-S", "res:1080,vcodec:h264,acodec:aac", "--merge-output-format", "mp4/mkv"]),
           "--no-simulate", "--print", "before_dl:TITLE %(title)s", "--progress-template",
           "download:DL %(progress.downloaded_bytes)s %(progress.total_bytes,progress.total_bytes_estimate)s",
           "-o", "source.%(ext)s"]
    if shutil.which("node"):
        cmd += ["--js-runtimes", "node"]
    with tempfile.TemporaryDirectory(prefix="dichvideo-") as tmp:
        if _cookies().exists():  # yt-dlp ghi lại file cookie nên chỉ đưa bản sao
            ck = Path(tmp) / "c.txt"
            shutil.copyfile(_cookies(), ck)
            ck.chmod(0o600)
            cmd += ["--cookies", str(ck)]
        try:
            media.run([*cmd, "--", url], line, cancel, cwd=folder)
        except media.MediaError as e:
            raise media.MediaError(_explain(str(e), url)) from e
    files = [f for f in folder.glob("source.*") if f.suffix not in (".part", ".ytdl")]
    if not files:
        raise media.MediaError("Không tải được: video quá lớn so với ổ đĩa, hoặc đang phát trực tiếp.")
    return max(files, key=lambda f: f.stat().st_size), found["title"]
