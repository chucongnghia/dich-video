"""Giọng Adam bản gốc: gọi API của ElevenLabs bằng key của chính người dùng, tính vào gói của họ."""
from __future__ import annotations

import subprocess
import threading
from pathlib import Path
from typing import Callable

import httpx
import numpy as np

from . import config, media, tts_worker

NAME = "adam_goc"
API, VOICE, MODEL = "https://api.elevenlabs.io", "pNInz6obpgDQGcFmaJgB", "eleven_v4"
LANES = 2  # số câu đọc cùng lúc; gói nhỏ không cho nhiều hơn
NEAR = 300  # gửi kèm chừng này chữ cái trước và sau câu đang đọc, để giọng liền mạch với cả đoạn
SAY = {401: "API key ElevenLabs không đúng", 402: "Tài khoản ElevenLabs hết lượt đọc hoặc gói này không dùng được giọng Adam",
       403: "API key ElevenLabs chưa được cấp quyền Text to Speech", 429: "ElevenLabs đang giới hạn tốc độ, hãy thử lại sau ít phút"}


class ElevenError(media.MediaError):
    """Lỗi hiện thẳng cho người dùng (tiếng Việt, không chứa key)."""
    code = 0


def _error(r: httpx.Response, key: str) -> ElevenError:
    try:
        d = r.json()["detail"]
        d = d if isinstance(d, dict) else {"message": str(d)}
    except (ValueError, KeyError, TypeError):
        d = {}
    why = f"{d.get('code')} {d.get('status')}"
    code = 403 if "permission" in why else 402 if "quota" in why or "credit" in why else r.status_code  # có lúc máy chủ báo hai lỗi này bằng mã 401
    more = " ".join(str(d.get("message", "")).replace(key, "***").split())[:200]
    err = ElevenError(f"{SAY.get(code, 'ElevenLabs báo lỗi')} (HTTP {r.status_code})" + (f": {more}" if more else ""))
    err.code = code
    return err


def _call(key: str, path: str, body: dict | None = None, stop=None, tries: int = 5) -> httpx.Response:
    wait = stop.wait if stop else threading.Event().wait
    for n in range(1, tries + 1):
        try:
            r = httpx.request("POST" if body else "GET", API + path, json=body, headers={"xi-api-key": key}, timeout=httpx.Timeout(120, connect=15))
        except httpx.TransportError as e:
            err = ElevenError(f"Không kết nối được tới ElevenLabs ({type(e).__name__})")
        else:
            if r.status_code == 200:
                return r
            err = _error(r, key)
            if r.status_code != 429 and r.status_code < 500:
                break
        if n < tries and wait(2 ** n):
            raise media.Cancelled()
    raise err


def account(key: str) -> str:
    """Thử key rồi kể gói còn bao nhiêu ký tự."""
    try:
        d = _call(key, "/v1/user/subscription", tries=1).json()
    except ElevenError as e:
        if e.code == 403:  # key chỉ được đọc văn bản, không được xem gói: vẫn dùng tốt
            return "Đã lưu key. Key này không cho xem số ký tự còn lại."
        raise
    left = f"{max(0, d['character_limit'] - d['character_count']):,}".replace(",", ".")
    return f"Key dùng được: gói {d['tier']}, còn {left} ký tự."


def _speak(key: str, text: str, before: str, after: str, stop) -> bytes:
    """MP3 của một câu ở nhịp tự nhiên. stability thấp thì giọng nhiều cảm xúc hơn."""
    body = {"text": text, "model_id": MODEL, "language_code": "vi", "voice_settings": {"stability": .35, "similarity_boost": .8},
            "previous_text": before[-NEAR:], "next_text": after[:NEAR]}
    return _call(key, f"/v1/text-to-speech/{VOICE}?output_format=mp3_44100_128", {k: v for k, v in body.items() if v}, stop).content


def _pcm(f: Path) -> np.ndarray:
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-ac", "1", "-ar", str(tts_worker.RATE), "-f", "f32le", "-"], capture_output=True)
    if r.returncode or not r.stdout:
        f.unlink(missing_ok=True)
        raise ElevenError("ElevenLabs trả về tiếng bị hỏng, hãy bấm chạy lại")
    return tts_worker.tidy(np.frombuffer(r.stdout, np.float32).copy())


def fetch(rows: list[dict], natural: dict, home: Path, rep: Callable, stop) -> dict[str, float]:
    """Đọc những câu còn thiếu ra {tag}.mp3. Trả {tag: dài bao nhiêu giây}. File mp3 được giữ lại nên đổi tốc độ hay chạy lại không tốn thêm lượt."""
    todo = list({r["tag"]: i for i, r in enumerate(rows) if r["tag"] not in natural or not (home / f"{r['tag']}.mp3").exists()}.values())
    key, out, done = config.load()["eleven_key"], {}, [0] * LANES
    if todo and not key:
        raise ElevenError("Giọng này cần API key của ElevenLabs. Mở Cài đặt để nhập, hoặc chọn giọng Adam đọc trên máy.")

    def lane(n: int, stop) -> None:
        for i in todo[n::LANES]:
            f = home / f"{rows[i]['tag']}.mp3"
            if not f.exists():
                before, after = (" ".join(r["text"] for r in part) for part in (rows[max(0, i - 4):i], rows[i + 1:i + 5]))
                f.with_suffix(".tmp").write_bytes(_speak(key, rows[i]["text"], before, after, stop))
                f.with_suffix(".tmp").replace(f)
            out[rows[i]["tag"]] = len(_pcm(f)) / tts_worker.RATE
            done[n] += 1
            rep(sum(done) / len(todo), f"Đang đọc {len(todo)} câu bằng ElevenLabs")
    media.together([lambda stop, n=n: lane(n, stop) for n in range(LANES)], stop)
    return out


def fit(row: dict, home: Path) -> None:
    """Chỉnh câu đã đọc cho đúng tốc độ, ghi ra {key}.wav."""
    tts_worker.save(home / f"{row['key']}.wav", tts_worker.stretch(_pcm(home / f"{row['tag']}.mp3"), 1 / row["speed"]))
