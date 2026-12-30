"""Gọi LLM và nhận về JSON. Claude dùng SDK chính thức; các hãng khác qua API tương thích OpenAI."""
from __future__ import annotations

import json
import re
import threading
import time

import anthropic
import httpx

from . import chatgpt, claude_code
from .media import Cancelled


class LLMError(RuntimeError):
    """Lỗi hiện thẳng cho người dùng (đã viết bằng tiếng Việt, không chứa key)."""


class BadOutput(LLMError):
    """Model trả lời nhưng không dùng được; thử lại có thể thành công."""


# Các model này có thể từ chối nhầm; máy chủ sẽ tự chuyển sang model dự phòng.
FALLBACK_MODELS = {"claude-opus-5-6", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-6", "claude-sonnet-5-5",
                   "claude-fable-5-2", "claude-fable-5-1"}


def parse_json(text: str) -> dict:
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b < a:
        raise BadOutput("LLM không trả về JSON")
    try:
        d = json.loads(text[a:b + 1])
    except json.JSONDecodeError as e:
        raise BadOutput("LLM trả về JSON hỏng") from e
    if not isinstance(d, dict):
        raise BadOutput("LLM trả về sai định dạng")
    return d


def _status_message(code: int, detail: str = "") -> str:
    if code == 400 and "api key" in detail.lower():
        code = 401  # Gemini báo key sai bằng mã 400
    base = {400: "Yêu cầu bị từ chối (kiểm tra lại tên model)", 401: "API key không đúng", 402: "Tài khoản API hết tiền",
            403: "API key không có quyền dùng model này", 404: "Không tìm thấy model hoặc địa chỉ API",
            429: "Bị giới hạn tốc độ hoặc hết hạn mức"}.get(code, "Máy chủ LLM lỗi" if code >= 500 else "LLM báo lỗi")
    detail = " ".join(detail.split())[:240]
    return f"{base} (HTTP {code})" + (f": {detail}" if detail else "")


def _detail(r: httpx.Response, key: str) -> str:
    try:
        d = r.json()
        d = d[0] if isinstance(d, list) and d else d
        e = d.get("error", d) if isinstance(d, dict) else d
        msg = str(e.get("message", "") if isinstance(e, dict) else e)
    except ValueError:
        msg = ""
    return msg.replace(key, "***") if key else msg


def _sleep(sec: float, cancel: threading.Event | None) -> None:
    if cancel is None:
        time.sleep(sec)
    elif cancel.wait(sec):
        raise Cancelled()


def _openai(cfg: dict, system: str, user: str, cancel) -> str:
    body = {"model": cfg["model"], "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_object"}}
    headers = {"Authorization": f"Bearer {cfg['api_key']}"} if cfg["api_key"] else {}
    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    last = ""
    with httpx.Client(timeout=httpx.Timeout(300, connect=15)) as c:
        for attempt in range(5):
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            try:
                r = c.post(url, json=body, headers=headers)
            except httpx.TransportError as e:
                last = f"Không kết nối được tới {cfg['name']} ({type(e).__name__})"
                _sleep(2 ** attempt, cancel)
                continue
            if r.status_code == 400 and "response_format" in body:
                del body["response_format"]  # vài máy chủ/model không hỗ trợ chế độ JSON
                continue
            if r.status_code == 429 or r.status_code >= 500:
                last = _status_message(r.status_code, _detail(r, cfg["api_key"]))
                try:
                    wait = float(r.headers.get("retry-after", ""))
                except ValueError:
                    wait = 2 ** (attempt + 1)
                if attempt < 4:
                    _sleep(min(wait, 60), cancel)
                continue
            if r.status_code != 200:
                raise LLMError(_status_message(r.status_code, _detail(r, cfg["api_key"])))
            try:
                ch = r.json()["choices"][0]
                text = ch["message"].get("content") or ""
            except (ValueError, KeyError, IndexError, TypeError) as e:
                raise LLMError("Địa chỉ API trả về dữ liệu không đúng chuẩn OpenAI") from e
            if ch.get("finish_reason") == "length":
                raise BadOutput("Câu trả lời của LLM bị cắt giữa chừng")
            return text
    raise LLMError(last or "LLM không phản hồi")


def _final(stream, cancel):
    for _ in stream:
        if cancel is not None and cancel.is_set():
            raise Cancelled()
    return stream.get_final_message()


def _anthropic(cfg: dict, system: str, user: str, schema: dict, cancel=None) -> str:
    client = anthropic.Anthropic(api_key=cfg["api_key"], base_url=cfg["base_url"], max_retries=4)
    kw = dict(model=cfg["model"], max_tokens=32000, system=system, messages=[{"role": "user", "content": user}],
              output_config={"format": {"type": "json_schema", "schema": schema}})
    try:
        if cfg["model"] in FALLBACK_MODELS:
            kw["output_config"]["effort"] = "medium"
            with client.beta.messages.stream(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kw) as s:
                m = _final(s, cancel)
        else:
            with client.messages.stream(**kw) as s:
                m = _final(s, cancel)
    except anthropic.APIStatusError as e:
        body = e.body if isinstance(e.body, dict) else {}
        err = body.get("error", {})
        raise LLMError(_status_message(e.status_code, str(err.get("message", "")) if isinstance(err, dict) else "")) from e
    except anthropic.APIConnectionError as e:
        raise LLMError("Không kết nối được tới Anthropic") from e
    if m.stop_reason == "refusal":
        raise LLMError("Claude từ chối dịch đoạn này. Hãy thử model khác hoặc dịch tay các câu đó.")
    if m.stop_reason != "end_turn":
        raise BadOutput(f"Claude dừng sớm ({m.stop_reason})")
    return "".join(b.text for b in m.content if b.type == "text")


def ask_json(cfg: dict, system: str, user: str, schema: dict, cancel: threading.Event | None = None) -> dict:
    if cancel is not None and cancel.is_set():
        raise Cancelled()
    if cfg["kind"] == "claude_code":
        return claude_code.ask(cfg["model"], system, user, schema, cancel)
    if cfg["kind"] == "chatgpt":
        return chatgpt.ask(cfg["model"], system, user, schema, cancel)
    text = _anthropic(cfg, system, user, schema, cancel) if cfg["kind"] == "anthropic" else _openai(cfg, system, user, cancel)
    return parse_json(text)


def list_models(cfg: dict) -> list[str]:
    if cfg["kind"] == "claude_code":
        return claude_code.MODELS
    if cfg["kind"] == "chatgpt":
        return [m["id"] for m in chatgpt.status()["models"]]
    if cfg["kind"] == "anthropic":
        try:
            return [m.id for m in anthropic.Anthropic(api_key=cfg["api_key"], base_url=cfg["base_url"], timeout=20).models.list()]
        except anthropic.APIStatusError as e:
            raise LLMError(_status_message(e.status_code)) from e
        except anthropic.APIConnectionError as e:
            raise LLMError("Không kết nối được tới Anthropic") from e
    try:
        r = httpx.get(cfg["base_url"].rstrip("/") + "/models", timeout=20,
                      headers={"Authorization": f"Bearer {cfg['api_key']}"} if cfg["api_key"] else {})
    except (httpx.TransportError, httpx.InvalidURL) as e:
        raise LLMError(f"Không kết nối được tới {cfg['name']}") from e
    if r.status_code != 200:
        raise LLMError(_status_message(r.status_code, _detail(r, cfg["api_key"])))
    try:
        ids = [str(m["id"]).removeprefix("models/") for m in r.json()["data"]]
    except (ValueError, KeyError, TypeError) as e:
        raise LLMError("Địa chỉ API không trả về danh sách model") from e
    return sorted(ids)
