"""Các giọng trong tài khoản ElevenLabs của người dùng: gọi API bằng key của chính họ, tính vào gói của họ."""
from __future__ import annotations

import subprocess
import threading
from pathlib import Path
from typing import Callable
from urllib.parse import quote

import httpx
import numpy as np

from . import config, media, tts_worker

API, MODEL = "https://api.elevenlabs.io", "eleven_v4"
LANES = 2  # số câu đọc cùng lúc; gói nhỏ không cho nhiều hơn
NEAR = 300  # gửi kèm chừng này chữ cái trước và sau câu đang đọc, để giọng liền mạch với cả đoạn
SAY = {401: "API key ElevenLabs không đúng", "quota": "Tài khoản ElevenLabs hết lượt đọc", 402: "Gói ElevenLabs của bạn không dùng được giọng này qua API, hãy chọn giọng khác",
       403: "API key ElevenLabs chưa được cấp quyền", 404: "Tài khoản ElevenLabs không còn giọng này, hãy chọn giọng khác", 429: "ElevenLabs đang giới hạn tốc độ, hãy thử lại sau ít phút"}
SEX = {"male": "nam", "female": "nữ", "neutral": "trung tính"}
AGE = {"young": "trẻ", "middle_aged": "trung niên", "middle-aged": "trung niên", "old": "lớn tuổi"}
KIND = {"cloned": "nhân bản", "professional": "chuyên nghiệp", "generated": "tự thiết kế", "premade": "mặc định"}
HELLO = "Ngày hôm đó, anh ấy không hề biết rằng cuộc đời mình sắp thay đổi mãi mãi."  # câu nghe thử, tính ký tự vào gói một lần cho mỗi giọng
_hello = threading.Lock()
NO_KEY = "Giọng này cần API key của ElevenLabs. Mở Cài đặt để nhập, hoặc chọn một giọng đọc trên máy."


class ElevenError(media.MediaError):
    """Lỗi hiện thẳng cho người dùng (tiếng Việt, không chứa key)."""
    code = 0


def _error(r: httpx.Response, key: str) -> ElevenError:
    try:
        d = r.json()["detail"]
        d = d if isinstance(d, dict) else {"message": str(d)}
    except (ValueError, KeyError, TypeError):
        d = {}
    why = f"{d.get('code')} {d.get('status')}"  # có lúc máy chủ báo các lỗi này bằng mã 400 hoặc 401
    code = next((c for word, c in (("permission", 403), ("quota", "quota"), ("credit", "quota"), ("voice_not_found", 404)) if word in why), r.status_code)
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


def voices(key: str) -> list[dict]:
    """Mọi giọng trong tài khoản, giọng tiếng Việt lên đầu: [{id, name, sex, lab}], id là "el_<mã giọng>"."""
    out, page = [], ""
    for _ in range(10):  # mỗi trang 100 giọng
        d = _call(key, "/v2/voices?page_size=100" + (f"&next_page_token={quote(page, safe='')}" if page else ""), tries=2).json()
        for v in d["voices"]:
            says = v.get("labels") or {}
            viet = "vi" in [says.get("language"), *(x.get("language") for x in v.get("verified_languages") or [])]
            note = [SEX.get(says.get("gender")), AGE.get(says.get("age")), viet and "tiếng Việt", KIND.get(v.get("category"))]
            if config.lab(f"el_{v['voice_id']}"):
                out.append((not viet, {"id": f"el_{v['voice_id']}", "name": " ".join(str(v.get("name") or "Không tên").split())[:80], "sex": ", ".join(x for x in note if x), "lab": True}))
        page = d.get("next_page_token") if d.get("has_more") else ""
        if not page:
            break
    return [v for _, v in sorted(out, key=lambda x: x[0])]


def sample(vid: str) -> Path:
    """File nghe thử của một giọng. Chỉ gọi ElevenLabs ở lần đầu."""
    f = config.DATA / "giong-thu" / f"{vid}.mp3"
    with _hello:  # bấm liền hai lần cũng chỉ tính tiền một lần
        if not f.exists():
            key = config.load()["eleven_key"]
            if not key:
                raise ElevenError(NO_KEY)
            f.parent.mkdir(parents=True, exist_ok=True)
            f.with_suffix(".tmp").write_bytes(_speak(key, vid, HELLO, "", "", None))
            f.with_suffix(".tmp").replace(f)
    return f


def _speak(key: str, vid: str, text: str, before: str, after: str, stop) -> bytes:
    """MP3 của một câu ở nhịp tự nhiên. stability thấp thì giọng nhiều cảm xúc hơn."""
    body = {"text": text, "model_id": MODEL, "language_code": "vi", "voice_settings": {"stability": .35, "similarity_boost": .8},
            "previous_text": before[-NEAR:], "next_text": after[:NEAR]}
    return _call(key, f"/v1/text-to-speech/{vid}?output_format=mp3_44100_128", {k: v for k, v in body.items() if v}, stop).content


def _pcm(f: Path) -> np.ndarray:
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-ac", "1", "-ar", str(tts_worker.RATE), "-f", "f32le", "-"], capture_output=True)
    if r.returncode or not r.stdout:
        f.unlink(missing_ok=True)
        raise ElevenError("ElevenLabs trả về tiếng bị hỏng, hãy bấm chạy lại")
    return tts_worker.tidy(np.frombuffer(r.stdout, np.float32).copy())


def fetch(vid: str, rows: list[dict], natural: dict, home: Path, rep: Callable, stop) -> dict[str, float]:
    """Đọc những câu còn thiếu ra {tag}.mp3. Trả {tag: dài bao nhiêu giây}. File mp3 được giữ lại nên đổi tốc độ hay chạy lại không tốn thêm lượt."""
    todo = list({r["tag"]: i for i, r in enumerate(rows) if r["tag"] not in natural or not (home / f"{r['tag']}.mp3").exists()}.values())
    key, out, done = config.load()["eleven_key"], {}, [0] * LANES
    if todo and not key:
        raise ElevenError(NO_KEY)

    def lane(n: int, stop) -> None:
        for i in todo[n::LANES]:
            f = home / f"{rows[i]['tag']}.mp3"
            if not f.exists():
                before, after = (" ".join(r["text"] for r in part) for part in (rows[max(0, i - 4):i], rows[i + 1:i + 5]))
                f.with_suffix(".tmp").write_bytes(_speak(key, vid, rows[i]["text"], before, after, stop))
                f.with_suffix(".tmp").replace(f)
            out[rows[i]["tag"]] = len(_pcm(f)) / tts_worker.RATE
            done[n] += 1
            rep(sum(done) / len(todo), f"Đang đọc {len(todo)} câu bằng ElevenLabs")
    media.together([lambda stop, n=n: lane(n, stop) for n in range(LANES)], stop)
    return out


def fit(row: dict, home: Path) -> None:
    """Chỉnh câu đã đọc cho đúng tốc độ, ghi ra {key}.wav."""
    tts_worker.save(home / f"{row['key']}.wav", tts_worker.stretch(_pcm(home / f"{row['tag']}.mp3"), 1 / row["speed"]))
