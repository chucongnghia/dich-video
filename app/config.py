"""Đường dẫn và cài đặt của app. API key chỉ nằm trong data/settings.json (chmod 600)."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from . import claude_code

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("DICHVIDEO_DATA", ROOT / "data")).resolve()
PROJECTS = DATA / "projects"
MODELS = DATA / "models"
FONTS = ROOT / "app" / "fonts"
UI = ROOT / "frontend" / "dist"
SETTINGS = DATA / "settings.json"

# kind: "openai" = API tương thích OpenAI /chat/completions; "anthropic" = SDK của Anthropic.
#       "claude_code" = gói Claude tháng, qua lệnh `claude` đã đăng nhập trên máy (không cần key).
PROVIDERS: dict[str, dict] = {
    "claude_code": {"name": "Claude gói tháng (không cần API key)", "kind": "claude_code", "base_url": "",
                    "key_url": "", "default_model": "opus"},
    "deepseek": {"name": "DeepSeek", "kind": "openai", "base_url": "https://api.deepseek.com/v1",
                 "key_url": "https://platform.deepseek.com/api_keys"},
    "gemini": {"name": "Google Gemini", "kind": "openai",
               "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
               "key_url": "https://aistudio.google.com/apikey"},
    "anthropic": {"name": "Claude API (trả theo lượng dùng)", "kind": "anthropic", "base_url": "https://api.anthropic.com",
                  "key_url": "https://platform.claude.com/settings/keys"},
    "openai": {"name": "OpenAI", "kind": "openai", "base_url": "https://api.openai.com/v1",
               "key_url": "https://platform.openai.com/api-keys"},
    "openrouter": {"name": "OpenRouter", "kind": "openai", "base_url": "https://openrouter.ai/api/v1",
                   "key_url": "https://openrouter.ai/settings/keys"},
    "custom": {"name": "Tùy chỉnh (tương thích OpenAI, Ollama...)", "kind": "openai", "base_url": "",
               "key_url": ""},
}
ASR_MODELS = ["large-v3-turbo", "medium", "small"]
VOICES = {"phuong_linh": ("Phương Linh", "nữ"), "ngoc_huyen": ("Ngọc Huyền", "nữ"), "khanh_vy": ("Khánh Vy", "nữ"),
          "bao_kim": ("Bảo Kim", "nữ"), "quynh_nhu": ("Quỳnh Như", "nữ"), "gia_bao": ("Gia Bảo", "nam"),
          "quang_huy": ("Quang Huy", "nam"), "hoang_nam": ("Hoàng Nam", "nam"), "thanh_phong": ("Thanh Phong", "nam, giọng cao"),
          "huu_dat": ("Hữu Đạt", "nam"),
          "be_na": ("Bé Na", "bé gái"), "be_bong": ("Bé Bông", "bé gái nhỏ"), "be_ti": ("Bé Tí", "bé trai"), "be_miu": ("Miu", "thiếu nữ")}
# Giọng trẻ con: pha từ các giọng người lớn ở trên rồi thu nhỏ ống giọng đi từng này lần (cao độ cũng lên theo).
# Pha nửa nam nửa nữ thì giọng nhảy tông giữa các câu; giọng nam chỉ nên góp khoảng 30%.
KIDS = {"be_na": ({"khanh_vy": .5, "phuong_linh": .5}, 1.33), "be_bong": ({"ngoc_huyen": 1}, 1.28),
        "be_ti": ({"gia_bao": .3, "phuong_linh": .7}, 1.33), "be_miu": ({"quynh_nhu": 1}, 1.18)}
# on: có thuyết minh; speed: tốc độ đọc; volume: độ to giọng đọc; original: tiếng gốc còn bao nhiêu phần trong lúc đọc; subs: vẫn hiện phụ đề
DEFAULT_VOICE = {"on": False, "name": "ngoc_huyen", "speed": 1.1, "volume": 1.0, "original": .2, "subs": True}
# auto_render: dịch xong thì xuất luôn; style, voice: kiểu chữ và thuyết minh mặc định cho video mới
DEFAULTS = {"provider": "claude_code", "providers": {}, "asr_model": "large-v3-turbo", "auto_render": False, "style": {}, "voice": {}}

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
    """patch: {provider?, asr_model?, auto_render?, style?, voice?, api_key?, model?, base_url?, clear_key?}; key/model/url gắn với provider."""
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
        for k in ("auto_render", "style", "voice"):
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
    return bool(c["base_url"] and c["model"] and (c["api_key"] or c["id"] == "custom"))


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
                    "has_key": bool(key), "key_hint": f"…{key[-4:]}" if len(key) >= 12 else ""})
    return {"provider": s["provider"], "asr_model": s["asr_model"], "asr_models": ASR_MODELS,
            "auto_render": bool(s["auto_render"]), "voice": {**DEFAULT_VOICE, **s["voice"]},
            "voices": [{"id": k, "name": name, "sex": sex, "kid": k in KIDS} for k, (name, sex) in VOICES.items()],
            "providers": out, "claude_code": {**claude_code.status(), "models": claude_code.MODELS}, "ready": llm_ready(active_llm(s))}
