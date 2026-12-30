"""Dịch bằng gói Claude tháng của chính người dùng, thông qua lệnh `claude` chính thức đã đăng nhập trên máy.

App không đọc, không lưu và không chuyển token đăng nhập; mọi việc xác thực do Claude Code tự làm.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path

MODELS = ["opus", "sonnet", "haiku"]
TIMEOUT = 420
_cache: tuple[float, dict] | None = None
_lock = threading.Lock()


def _bin() -> str | None:
    local = Path.home() / ".local/bin/claude"
    return shutil.which("claude") or (str(local) if local.exists() else None)


def _env() -> dict:
    """Bỏ biến môi trường có thể khiến lệnh tính tiền vào API key hay dính vào phiên Claude Code khác."""
    return {k: v for k, v in os.environ.items()
            if k == "CLAUDE_CONFIG_DIR" or not k.startswith(("CLAUDE", "ANTHROPIC_"))}


def status(refresh: bool = False) -> dict:
    """{installed, logged_in, plan}. Không trả email hay mã tổ chức."""
    global _cache
    with _lock:
        if not refresh and _cache and time.monotonic() - _cache[0] < 60:
            return _cache[1]
        exe, out = _bin(), {"installed": False, "logged_in": False, "plan": ""}
        if exe:
            out["installed"] = True
            try:
                p = subprocess.run([exe, "auth", "status"], capture_output=True, text=True, timeout=20, env=_env(),
                                   stdin=subprocess.DEVNULL)
                d = json.loads(p.stdout)
                out["logged_in"] = bool(d.get("loggedIn")) and d.get("authMethod") == "claude.ai"
                out["plan"] = str(d.get("subscriptionType") or "").capitalize() if out["logged_in"] else ""
            except (subprocess.TimeoutExpired, OSError, ValueError, AttributeError):
                pass
        _cache = (time.monotonic(), out)
        return out


def kill(p: subprocess.Popen) -> None:
    """Dừng lệnh cùng mọi tiến trình con của nó."""
    if p.poll() is None:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.wait()


def run(cmd: list[str], data: str | None, cwd: str, env: dict, cancel: threading.Event | None, name: str) -> tuple[int, str, str]:
    """Chạy một lệnh, đưa data vào và đợi xong: (mã thoát, chữ in ra, chữ báo lỗi). Hủy được giữa chừng."""
    from .llm import LLMError
    from .media import Cancelled
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         encoding="utf-8", errors="replace", cwd=cwd, env=env, start_new_session=True)
    end = time.monotonic() + TIMEOUT
    try:
        while True:
            try:
                out, err = p.communicate(data, timeout=.3)
                return p.returncode, out, err
            except subprocess.TimeoutExpired:
                data = None  # đã đưa vào ở lần gọi đầu
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                if time.monotonic() > end:
                    raise LLMError(f"{name} không phản hồi sau {TIMEOUT // 60} phút")
    finally:
        if p.poll() is None:
            kill(p)
            p.communicate()


def ask(model: str, system: str, user: str, schema: dict, cancel: threading.Event | None = None) -> dict:
    from .llm import BadOutput, LLMError
    exe = _bin()
    if not exe:
        raise LLMError("Máy chưa cài Claude Code")
    # Không công cụ, không hook/plugin/MCP/CLAUDE.md, không lưu phiên: chỉ nhận chữ và trả chữ.
    cmd = [exe, "-p", "--model", model, "--effort", "low", "--output-format", "json", "--json-schema", json.dumps(schema),
           "--system-prompt", system, "--tools", "", "--strict-mcp-config", "--safe-mode", "--no-session-persistence"]
    with tempfile.TemporaryDirectory(prefix="dichvideo-") as cwd:
        code, out, err = run(cmd, user, cwd, _env(), cancel, "Claude Code")
    try:
        d = json.loads(out)
    except ValueError:
        d = None
    if not isinstance(d, dict):
        raise LLMError("Claude Code lỗi: " + (" ".join((err or out or "").split())[:240] or f"mã {code}"))
    if d.get("is_error") or code:
        msg = " ".join(str(d.get("result") or d.get("subtype") or "").split())[:240]
        http = d.get("api_error_status")
        if http == 401 or "/login" in msg:
            status(refresh=True)
            raise LLMError("Claude Code cần đăng nhập lại: mở terminal, chạy “claude” rồi gõ /login")
        if http == 429 or "limit" in msg.lower():
            raise LLMError(f"Đã chạm giới hạn của gói Claude, hãy đợi tới lúc được làm mới hoặc chọn model nhẹ hơn. {msg}")
        if "max_structured_output_retries" in str(d.get("subtype")):
            raise BadOutput("Claude trả lời sai định dạng")
        raise LLMError(f"Claude Code báo lỗi: {msg}")
    r = d.get("structured_output")
    if not isinstance(r, dict):
        raise BadOutput("Claude không trả về bản dịch")
    return r
