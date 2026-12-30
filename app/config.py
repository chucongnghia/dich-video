"""Đường dẫn và cài đặt của app. API key chỉ nằm trong data/settings.json (chmod 600)."""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

from . import chatgpt, claude_code

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("DICHVIDEO_DATA", ROOT / "data")).resolve()
PROJECTS = DATA / "projects"
MODELS = DATA / "models"
FONTS = ROOT / "app" / "fonts"
TUNES = ROOT / "app" / "nhac"
UI = ROOT / "frontend" / "dist"
SETTINGS = DATA / "settings.json"

# kind: "openai" = API tương thích OpenAI /chat/completions; "anthropic" = SDK của Anthropic.
#       "claude_code" = gói Claude tháng, qua lệnh `claude` đã đăng nhập trên máy (không cần key).
#       "chatgpt" = gói ChatGPT, qua lệnh `codex` đã đăng nhập trên máy (không cần key).
PROVIDERS: dict[str, dict] = {
    "claude_code": {"name": "Claude gói tháng (không cần API key)", "kind": "claude_code", "base_url": "",
                    "key_url": "", "default_model": "opus"},
    "chatgpt": {"name": "ChatGPT gói Free, Go, Plus... (không cần API key)", "kind": "chatgpt", "base_url": "",
                "key_url": "", "default_model": chatgpt.AUTO},
    "deepseek": {"name": "DeepSeek", "kind": "openai", "base_url": "https://api.deepseek.com/v1",
                 "key_url": "https://platform.deepseek.com/api_keys"},
    "gemini": {"name": "Google Gemini", "kind": "openai",
               "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
               "key_url": "https://aistudio.google.com/apikey"},
    "anthropic": {"name": "Claude API (trả theo lượng dùng)", "kind": "anthropic", "base_url": "https://api.anthropic.com",
                  "key_url": "https://platform.claude.com/settings/keys"},
    "openai": {"name": "OpenAI API (trả theo lượng dùng)", "kind": "openai", "base_url": "https://api.openai.com/v1",
               "key_url": "https://platform.openai.com/api-keys"},
    "openrouter": {"name": "OpenRouter", "kind": "openai", "base_url": "https://openrouter.ai/api/v1",
                   "key_url": "https://openrouter.ai/settings/keys"},
    "custom": {"name": "Tùy chỉnh (tương thích OpenAI, Ollama...)", "kind": "openai", "base_url": "",
               "key_url": ""},
}
ASR_MODELS = ["large-v3-turbo", "medium", "small"]
VOICES = {"ngoc_huyen": ("Ngọc Huyền", "nữ, trầm ấm"), "quynh_nhu": ("Quỳnh Như", "nữ"), "be_miu": ("Miu", "thiếu nữ"),
          "adam": ("Adam", "nam trầm, giàu cảm xúc")}
KIDS = {"be_miu": ({"quynh_nhu": 1}, 1.18)}  # pha từ những giọng nào, rồi thu nhỏ ống giọng đi mấy lần (cao độ cũng lên theo)
SOFT = {"ngoc_huyen": .94}  # được hạ xuống từng này lần rồi làm ấm (tts_worker.soften)
# Adam đổi sắc thái theo cảm xúc của từng câu (app/mood.py): pha từ những giọng nào, nhịp nhanh chậm so với tốc độ đã chọn. Bốn bản pha
# này nghe vẫn là một người; pha lệch hơn nữa thì thành người khác. Đổi số ở SOFT hay MOODS thì video cũ dùng giọng đó tự đọc lại.
MOODS = {"adam": {"": ({"gia_bao": .5, "quang_huy": .5}, 1), "buồn": ({"gia_bao": .35, "quang_huy": .35, "huu_dat": .3}, .93),
                  "căng": ({"quang_huy": .55, "huu_dat": .45}, .97), "vui": ({"gia_bao": .45, "quang_huy": .4, "thanh_phong": .15}, 1.06)}}
TELLERS = {"ngoc_huyen", "adam"}  # giọng kể chuyện: đọc liền cả câu dù phụ đề chẻ nhỏ, hết câu thì lấy hơi; giọng ElevenLabs cũng vậy
OLD = {"adam_goc": "el_pNInz6obpgDQGcFmaJgB"}  # tên cũ trong app → tên bây giờ
# on: có thuyết minh; speed: tốc độ đọc; volume: độ to giọng đọc; original: tiếng gốc còn bao nhiêu phần trong lúc đọc; subs: vẫn hiện phụ đề
DEFAULT_VOICE = {"on": False, "name": "ngoc_huyen", "speed": 1.1, "volume": 1.0, "original": .2, "subs": True}
# Nhạc nền có sẵn: (tên, không khí). Tác giả và giấy phép ghi trong app/nhac/NGUON.md.
MUSIC = {"dem_khuya": ("Đêm khuya", "lo-fi buồn"), "lang_le": ("Lặng lẽ", "lo-fi trầm lắng"), "ngay_mua": ("Ngày mưa", "piano buồn"),
         "mot_minh": ("Một mình", "piano man mác"), "nang_am": ("Nắng ấm", "nhẹ nhàng, cảm động"), "nghet_tho": ("Nghẹt thở", "hồi hộp, căng thẳng"),
         "pho_dem": ("Phố đêm", "điện tử, dồn dập"), "ra_tran": ("Ra trận", "hùng tráng"), "rung_ron": ("Rùng rợn", "kinh dị, u ám"),
         "tinh_nghich": ("Tinh nghịch", "vui, hài")}
# on: có nhạc nền; track: bản nào; volume: độ to nhạc, 1 là to ngang giọng đọc; source: tiếng gốc của cả video còn bao nhiêu phần
DEFAULT_MUSIC = {"on": False, "track": "dem_khuya", "volume": .2, "source": 1.0}
# Khung dọc 9:16 có tiêu đề (app/canvas.py). text: tiêu đề, chữ giữa hai dấu * dùng màu nhấn; size: cỡ chữ, % bề ngang khung; accent: màu nhấn;
# edge: màu viền, hoặc màu ô nền; box: chữ trần, ô ôm từng dòng, dải ngang; pos: 0 là sát mép trên khung, 100 là sát mép trên hình;
# back: "blur" là nền làm mờ từ video, không thì mã màu; zoom, y: cỡ và vị trí hình trong khung, y = None là tự chọn;
# cut_top, cut_bottom: bỏ bao nhiêu % ở trên, ở dưới hình gốc; subs: phụ đề nằm trong hình hay dưới hình
DEFAULT_CANVAS = {"on": False, "text": "", "font": "montserrat", "size": 8.0, "color": "#ffe600", "accent": "#ffffff", "edge": "#000000", "box": "none", "pos": 85.0,
                  "back": "blur", "zoom": 100.0, "y": None, "cut_top": 0.0, "cut_bottom": 0.0, "subs": "in"}
# auto_render: dịch xong thì xuất luôn; style, voice, music, canvas: kiểu chữ, thuyết minh, nhạc nền và khung tiêu đề mặc định cho video mới
DEFAULTS = {"provider": "claude_code", "providers": {}, "asr_model": "large-v3-turbo", "auto_render": False, "style": {}, "voice": {}, "music": {}, "canvas": {}, "eleven_key": "", "eleven_voices": []}

_lock = threading.Lock()


def ensure_dirs() -> None:
    for d in (PROJECTS, MODELS):
        d.mkdir(parents=True, exist_ok=True)


def load() -> dict:
    try:
        saved = json.loads(SETTINGS.read_text("utf-8"))
    except FileNotFoundError:
        saved = {}
    return {**DEFAULTS, **saved}


def _write(s: dict) -> None:
    ensure_dirs()
    tmp = SETTINGS.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=2)
    os.replace(tmp, SETTINGS)


def update(patch: dict) -> dict:
    """patch: {provider?, asr_model?, auto_render?, style?, voice?, music?, canvas?, eleven_key?, eleven_voices?, api_key?, model?, base_url?, clear_key?}; key/model/url gắn với provider."""
    with _lock:
        s = load()
        s["providers"] = {k: dict(v) for k, v in s["providers"].items()}
        pid = patch.get("provider") or s["provider"]
        if pid not in PROVIDERS:
            raise ValueError("Nhà cung cấp không hợp lệ")
        s["provider"] = pid
        if patch.get("asr_model"):
            if patch["asr_model"] not in ASR_MODELS:
                raise ValueError("Model nhận giọng nói không hợp lệ")
            s["asr_model"] = patch["asr_model"]
        for k in ("auto_render", "style", "voice", "music", "canvas", "eleven_key", "eleven_voices"):
            if patch.get(k) is not None:
                s[k] = patch[k]
        p = s["providers"].setdefault(pid, {})
        if pid == "custom" and patch.get("base_url") is not None:
            url = patch["base_url"].strip().rstrip("/")
            if url and not url.startswith(("http://", "https://")):
                raise ValueError("Base URL phải bắt đầu bằng http:// hoặc https://")
            if url != p.get("base_url", ""):
                p.pop("api_key", None)  # không gửi key cũ sang máy chủ khác
            p["base_url"] = url
        if patch.get("model") is not None:
            p["model"] = patch["model"].strip()
        if patch.get("clear_key"):
            p.pop("api_key", None)
        if patch.get("api_key"):
            p["api_key"] = patch["api_key"].strip()
        _write(s)
        return s


def active_llm(s: dict | None = None) -> dict:
    s = s or load()
    pid = s["provider"]
    p, saved = PROVIDERS[pid], s["providers"].get(pid, {})
    return {"id": pid, "kind": p["kind"], "name": p["name"],
            "base_url": saved.get("base_url") or p["base_url"],
            "api_key": saved.get("api_key", ""), "model": saved.get("model") or p.get("default_model", "")}


def llm_ready(llm: dict | None = None) -> bool:
    c = llm or active_llm()
    if c["kind"] == "claude_code":
        return bool(c["model"]) and claude_code.status()["logged_in"]
    if c["kind"] == "chatgpt":
        return bool(c["model"]) and chatgpt.status()["logged_in"]
    return bool(c["base_url"] and c["model"] and (c["api_key"] or c["id"] == "custom"))


def lab(name: str) -> str:
    """Mã giọng ở ElevenLabs của "el_<mã>"; rỗng nếu là giọng đọc trên máy."""
    return name[3:] if re.fullmatch(r"el_[A-Za-z0-9]{8,64}", name) else ""


def voice(saved: dict) -> dict:
    """Cài đặt thuyết minh đầy đủ. Giọng đã bỏ khỏi app thì đổi về giọng mặc định."""
    v = {**DEFAULT_VOICE, **saved}
    v["name"] = OLD.get(v["name"], v["name"])
    return v if v["name"] in VOICES or lab(v["name"]) else {**v, "name": DEFAULT_VOICE["name"]}


def tune(tid: str) -> Path | None:
    """File của một bản nhạc: có sẵn trong app, hoặc người dùng tự thêm."""
    f = (TUNES if tid in MUSIC else DATA / "music") / f"{tid}.m4a"
    return f if re.fullmatch(r"\w{1,40}", tid) and f.exists() else None


def music(saved: dict) -> dict:
    """Cài đặt nhạc nền đầy đủ. Đang tắt mà bản nhạc không còn thì đổi về bản mặc định; đang bật thì để lúc xuất báo lỗi cho rõ."""
    m = {**DEFAULT_MUSIC, **saved}
    return m if m["on"] or tune(m["track"]) else {**m, "track": DEFAULT_MUSIC["track"]}


def canvas(saved: dict) -> dict:
    return {**DEFAULT_CANVAS, **saved}


def _hint(key: str) -> str:
    return f"…{key[-4:]}" if len(key) >= 12 else ""


def public() -> dict:
    """Bản an toàn cho trình duyệt: không bao giờ trả API key."""
    s = load()
    out = []
    for pid, p in PROVIDERS.items():
        saved = s["providers"].get(pid, {})
        key = saved.get("api_key", "")
        out.append({"id": pid, "name": p["name"], "key_url": p["key_url"],
                    "base_url": saved.get("base_url") or p["base_url"], "model": saved.get("model") or p.get("default_model", ""),
                    "kind": p["kind"],
                    "has_key": bool(key), "key_hint": _hint(key)})
    return {"provider": s["provider"], "asr_model": s["asr_model"], "asr_models": ASR_MODELS,
            "auto_render": bool(s["auto_render"]), "voice": voice(s["voice"]), "music": music(s["music"]), "canvas": canvas(s["canvas"]),
            "voices": [{"id": k, "name": name, "sex": sex} for k, (name, sex) in VOICES.items()] + (s["eleven_voices"] if s["eleven_key"] else []),
            "eleven": {"has_key": bool(s["eleven_key"]), "key_hint": _hint(s["eleven_key"])},
            "providers": out, "claude_code": {**claude_code.status(), "models": [{"id": m, "name": ""} for m in claude_code.MODELS]}, "chatgpt": chatgpt.status(), "ready": llm_ready(active_llm(s))}
