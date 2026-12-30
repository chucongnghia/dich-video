"""Dịch bằng gói ChatGPT của chính người dùng (kể cả Free và Go), thông qua lệnh `codex` chính thức của OpenAI đã đăng nhập trên máy.

App không đọc, không lưu và không chuyển token đăng nhập; mọi việc xác thực do Codex tự làm.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from . import claude_code

AUTO = "auto"  # để Codex tự lấy model mặc định của gói, khỏi hỏng khi OpenAI thay model
# Codex vốn để viết mã: tắt hết công cụ, chỉ nhận chữ và trả chữ. Tên nào bản Codex trên máy không biết thì nó bỏ qua.
OFF = ["shell_tool", "unified_exec", "code_mode_host", "apps", "plugins", "hooks", "goals", "multi_agent", "sleep_tool", "tool_suggest", "view_image", "image_generation",
       "browser_use", "browser_use_external", "computer_use", "in_app_browser", "skill_mcp_dependency_install", "workspace_dependencies"]
QUIET = [x for name in OFF for x in ("-c", f"features.{name}=false")]
_cache: tuple[float, dict] | None = None
_lock = threading.Lock()


def _bin() -> str | None:
    local = Path.home() / ".local/bin/codex"
    return shutil.which("codex") or (str(local) if local.exists() else None)


def _env() -> dict:
    """Bỏ biến môi trường có thể khiến lệnh tính tiền vào API key thay vì gói ChatGPT."""
    return {k: v for k, v in os.environ.items() if k == "CODEX_HOME" or not k.startswith(("CODEX", "OPENAI_"))}


def _query(exe: str, asks: dict[str, dict], wait: float = 20) -> dict[str, dict]:
    """Hỏi `codex app-server` vài câu: {tên hàm: tham số} → {tên hàm: kết quả}. Hàm nào lỗi thì không có trong kết quả."""
    p = subprocess.Popen([exe, "app-server", *QUIET], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         text=True, encoding="utf-8", errors="replace", env=_env(), start_new_session=True)
    stop = threading.Timer(wait, claude_code.kill, (p,))
    stop.start()
    names, out, left = list(asks), {}, len(asks)
    lines = [{"id": 0, "method": "initialize", "params": {"clientInfo": {"name": "dich-video", "title": "Dịch Video", "version": "1"}}}, {"method": "initialized"},
             *({"id": i, "method": m, "params": asks[m]} for i, m in enumerate(names, 1))]
    try:
        p.stdin.write("".join(json.dumps(x) + "\n" for x in lines))
        p.stdin.flush()
        while left:
            line = p.stdout.readline()
            if not line:
                break
            d = json.loads(line)
            if "method" not in d and d.get("id") in range(1, len(names) + 1):
                left -= 1
                if isinstance(d.get("result"), dict):
                    out[names[d["id"] - 1]] = d["result"]
    finally:
        stop.cancel()
        claude_code.kill(p)
        p.stdin.close()
        p.stdout.close()
    return out


def _check() -> dict:
    exe, out = _bin(), {"installed": False, "logged_in": False, "plan": "", "used": None, "resets": None, "models": [{"id": AUTO, "name": ""}]}
    if not exe:
        return out
    out["installed"] = True
    try:
        d = _query(exe, {"account/read": {"refreshToken": False}, "account/rateLimits/read": {}, "model/list": {}})
        who = d.get("account/read", {}).get("account") or {}
        if who.get("type") == "chatgpt":  # đăng nhập bằng API key thì không tính là gói
            out.update(logged_in=True, plan=str(who.get("planType") or "").capitalize())
            spans = [x for x in ((d.get("account/rateLimits/read", {}).get("rateLimits") or {}).get(k) for k in ("primary", "secondary")) if x]
            if spans:
                most = max(spans, key=lambda x: x.get("usedPercent") or 0)
                out.update(used=round(most.get("usedPercent") or 0), resets=most.get("resetsAt"))
            out["models"] += [{"id": m["model"], "name": m.get("displayName") or m["model"]} for m in d.get("model/list", {}).get("data", []) if not m.get("hidden")]
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        pass
    return out


def status(refresh: bool = False) -> dict:
    """{installed, logged_in, plan, used: % hạn mức đã dùng, resets: lúc làm mới, models}. Không trả email hay mã tài khoản."""
    global _cache
    with _lock:
        if refresh or not _cache or time.monotonic() - _cache[0] >= 60:
            _cache = (time.monotonic(), _check())
        return _cache[1]


def _why(events: list[dict]) -> str:
    for d in reversed(events):
        if d.get("type") in ("turn.failed", "error"):
            e = d.get("error") if isinstance(d.get("error"), dict) else d
            return " ".join(str(e.get("message") or "").split())[:240]
    return ""


def ask(model: str, system: str, user: str, schema: dict, cancel: threading.Event | None = None) -> dict:
    global _cache
    from .llm import BadOutput, LLMError, parse_json
    exe = _bin()
    if not exe:
        raise LLMError("Máy chưa cài Codex")
    if not status()["logged_in"]:  # kể cả khi Codex đang dùng API key: không tự ý tiêu tiền API
        raise LLMError("Codex chưa đăng nhập bằng tài khoản ChatGPT: mở terminal, chạy “codex login”")
    with tempfile.TemporaryDirectory(prefix="dichvideo-") as tmp:
        home, rules, shape = Path(tmp, "trong"), Path(tmp, "system.md"), Path(tmp, "schema.json")
        home.mkdir()
        rules.write_text(system, "utf-8")
        shape.write_text(json.dumps(schema), "utf-8")
        cmd = [exe, "exec", "--json", "--ephemeral", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check", "-s", "read-only", "-C", str(home), *QUIET,
               "-c", 'approval_policy="never"', "-c", 'web_search="disabled"', "-c", "project_doc_max_bytes=0", "-c", 'model_reasoning_effort="low"',
               "-c", f"model_instructions_file={json.dumps(str(rules))}", "--output-schema", str(shape), *([] if model == AUTO else ["-m", model]), "-"]
        code, out, err = claude_code.run(cmd, user, str(home), _env(), cancel, "Codex")
    events = []
    for line in out.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict):
            events.append(d)
    said = [d["item"].get("text", "") for d in events if d.get("type") == "item.completed" and isinstance(d.get("item"), dict) and d["item"].get("type") == "agent_message"]
    if code or not any(d.get("type") == "turn.completed" for d in events):
        msg = _why(events) or " ".join(err.split())[-240:] or f"mã {code}"
        low = msg.lower()
        with _lock:
            _cache = None
        if "limit" in low or "429" in low:
            raise LLMError(f"Đã chạm giới hạn của gói ChatGPT, hãy đợi tới lúc được làm mới hoặc chọn nhà cung cấp khác. {msg}")
        if "401" in low or "unauthorized" in low or "log in" in low or "sign in" in low:
            raise LLMError("Codex cần đăng nhập lại: mở terminal, chạy “codex login”")
        raise LLMError(f"Codex báo lỗi: {msg}")
    if not said:
        raise BadOutput("ChatGPT không trả về bản dịch")
    return parse_json(said[-1])
