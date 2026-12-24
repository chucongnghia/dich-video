"""API + giao diện web. Chỉ nghe trên 127.0.0.1."""
from __future__ import annotations

import logging
import os
import re
import shutil
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator, model_validator
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import claude_code, config, db, fetch, jobs, llm, media, render, voice

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".flv", ".m4v", ".ts"}


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    jobs.run_worker()
    # Kiểm tra trước ở nền để lần mở trang đầu tiên không phải đợi.
    for check in (media.has_nvenc, claude_code.status):
        threading.Thread(target=check, daemon=True).start()
    yield


app = FastAPI(title="Dịch Video", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])


@app.middleware("http")
async def same_origin(request: Request, call_next):
    """Trang web lạ đang mở trong trình duyệt không được ra lệnh cho app."""
    if request.method not in ("GET", "HEAD"):
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc != request.headers.get("host"):
            return JSONResponse({"detail": "Nguồn yêu cầu không hợp lệ"}, 403)
    return await call_next(request)


# ---------- kiểu dữ liệu ----------

Time = Annotated[float, Field(ge=0, le=1e6, allow_inf_nan=False)]
Frac = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Color = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]


class Segment(BaseModel):
    id: int = Field(ge=1)
    start: Time
    end: Time
    zh: str = Field("", max_length=2000)
    vi: str = Field("", max_length=2000)
    src: Literal["ocr", "asr", "manual"] = "manual"
    mute: bool = False  # thuyết minh bỏ qua câu này

    @model_validator(mode="after")
    def order(self):
        if self.end <= self.start:
            raise ValueError("Thời gian kết thúc phải sau thời gian bắt đầu")
        return self


class Region(BaseModel):
    id: int = Field(ge=1)
    kind: Literal["logo", "subtitle", "manual"] = "manual"
    label: str = Field("", max_length=80)
    x: Frac
    y: Frac
    w: Frac
    h: Frac
    mode: Literal["blur", "box", "delogo"] = "blur"
    enabled: bool = True
    dark: bool = False  # chữ tối trên nền sáng
    span: Literal["fit", "ranges", "all"] = "all"  # ôm từng câu | cả khung trong các khoảng thời gian | suốt video
    ranges: list[tuple[Time, Time]] | None = Field(None, max_length=20000)
    fit: list[tuple[Time, Time, Frac, Frac, Frac, Frac, bool]] | None = Field(None, max_length=20000)


class Style(BaseModel):
    size: float = Field(ge=2, le=15)
    color: Color
    outline_color: Color
    outline: float = Field(ge=0, le=12)
    bold: bool
    box: bool
    y: float = Field(ge=5, le=100)


class Voice(BaseModel):
    on: bool
    name: str
    speed: float = Field(ge=.8, le=1.6)
    volume: float = Field(ge=.3, le=2)
    original: Frac
    subs: bool = True

    @field_validator("name")
    @classmethod
    def known(cls, v: str) -> str:
        if v not in config.VOICES:
            raise ValueError("Không có giọng đọc này")
        return v


class Ctx(BaseModel):
    summary: str = Field("", max_length=5000)
    glossary: str = Field("", max_length=20000)


class Patch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    segments: list[Segment] | None = Field(None, max_length=20000)
    regions: list[Region] | None = Field(None, max_length=60)
    cuts: list[tuple[Time, Time]] | None = Field(None, max_length=200)
    style: Style | None = None
    voice: Voice | None = None
    context: Ctx | None = None


class AnalyzeIn(BaseModel):
    source: Literal["auto", "ocr", "asr"] = "auto"


class TranslateIn(BaseModel):
    ids: list[int] | None = None


class LinkIn(BaseModel):
    text: str = Field(max_length=20000)


class SettingsIn(BaseModel):
    provider: str | None = None
    asr_model: str | None = None
    auto_render: bool | None = None
    style: Style | None = None
    voice: Voice | None = None
    api_key: str | None = Field(None, max_length=500)
    model: str | None = Field(None, max_length=200)
    base_url: str | None = Field(None, max_length=500)
    clear_key: bool = False


# ---------- tiện ích ----------

def project(pid: str, light: bool = False) -> dict:
    p = db.get(pid, light) if re.fullmatch(r"[0-9a-f]{12}", pid) else None
    if not p:
        raise HTTPException(404, "Không tìm thấy dự án")
    return p


def busy(p: dict) -> bool:
    return p["status"] in ("queued", "running")


def view(p: dict) -> dict:
    d = jobs.folder(p["id"])
    has_output, plan = (d / "output.mp4").exists(), d / "voice" / "plan.json"
    more = {"voice_ready": voice.ready(p, d)} if "segments" in p else {}
    return {**more, "voice_at": plan.stat().st_mtime if plan.exists() else 0,
            **{k: v for k, v in p.items() if k not in ("source", "job", "stage_at", "edited_at")},
            "has_output": has_output, "has_proxy": (d / "proxy.mp4").exists(),
            "stale": has_output and (p["edited_at"] or 0) > (p["output_at"] or 0),  # đã sửa sau khi xuất
            "can_retry": p["status"] in ("error", "cancelled") and bool(p["job"].get("kind")),
            "elapsed": round(time.time() - p["stage_at"], 1) if p["status"] == "running" and p["stage_at"] else 0}


def disk(d: Path) -> int:
    n = 0
    try:
        with os.scandir(d) as files:
            for f in files:
                try:
                    n += disk(Path(f)) if f.is_dir() else f.stat().st_size
                except FileNotFoundError:
                    pass  # file tạm vừa bị xóa
    except FileNotFoundError:
        pass
    return n


def launch(p: dict, kind: str, **opt) -> dict:
    if not p["source"] and kind != "download":
        raise HTTPException(409, "Video này chưa tải về xong")
    if not jobs.start(p["id"], kind, **opt):
        raise HTTPException(409, "Video này đang được xử lý, hãy đợi xong hoặc bấm Dừng")
    return {"ok": True}


# ---------- dự án ----------

@app.get("/api/projects")
def projects():
    return [{**view(p), "size": disk(jobs.folder(p["id"]))} for p in db.list_all()]


@app.post("/api/projects")
async def upload(request: Request, name: str):
    ext = Path(name).suffix.lower()
    if ext not in EXTS:
        raise HTTPException(415, "Chỉ nhận video: " + ", ".join(sorted(e[1:] for e in EXTS)))
    size = int(request.headers.get("content-length") or 0)
    free = shutil.disk_usage(config.DATA).free
    if size > free * .6:
        raise HTTPException(507, "Ổ đĩa không đủ chỗ cho video này")
    pid = db.new_id()
    d = jobs.folder(pid)
    d.mkdir(parents=True)
    src = d / f"source{ext}"
    try:
        with src.open("wb") as f:
            async for chunk in request.stream():
                await run_in_threadpool(f.write, chunk)
        info = await run_in_threadpool(media.probe, src)
        await run_in_threadpool(media.make_thumb, src, d / "thumb.jpg", info)
    except media.MediaError as e:
        shutil.rmtree(d, ignore_errors=True)
        raise HTTPException(422, str(e).splitlines()[0][:200])
    except BaseException:  # kể cả khi người dùng ngắt giữa chừng
        shutil.rmtree(d, ignore_errors=True)
        raise
    db.create(pid, Path(name).stem[:200] or "Video", src.name, info)
    jobs.start(pid, "analyze")
    return view(db.get(pid, light=True))


@app.post("/api/links")
def add_links(body: LinkIn):
    found = fetch.links(body.text)
    if not found:
        raise HTTPException(422, "Không thấy link video nào trong nội dung đã dán")
    if len(found) > 20:
        raise HTTPException(422, "Mỗi lần chỉ nhận tối đa 20 link")
    out = []
    for url in found:
        pid = db.new_id()
        jobs.folder(pid).mkdir(parents=True)
        db.create(pid, url.split("//", 1)[1][:80], "", {"url": url})
        jobs.start(pid, "download")
        out.append(view(db.get(pid, light=True)))
    return out


@app.post("/api/projects/{pid}/retry")
def retry(pid: str):
    """Chạy lại đúng bước bị lỗi hoặc bị dừng."""
    p = project(pid)
    if not p["job"].get("kind"):
        raise HTTPException(409, "Không có bước nào cần chạy lại")
    return launch(p, p["job"]["kind"], **p["job"].get("opt", {}))


@app.get("/api/projects/{pid}")
def read(pid: str):
    return view(project(pid))


@app.get("/api/projects/{pid}/status")
def status(pid: str):
    return view(project(pid, light=True))


@app.patch("/api/projects/{pid}")
def edit(pid: str, body: Patch):
    p = project(pid)
    ch = body.model_dump(exclude_none=True)
    if set(ch) - {"name"} and busy(p):
        raise HTTPException(409, "Đang xử lý nên chưa sửa được")
    if "regions" in ch:  # exclude_none bỏ mất ranges=None (= che suốt video)
        ch["regions"] = [r.model_dump() for r in body.regions]
    if "segments" in ch:
        if len({s["id"] for s in ch["segments"]}) != len(ch["segments"]):
            raise HTTPException(422, "Trùng mã câu phụ đề")
        ch["segments"].sort(key=lambda s: (s["start"], s["end"]))
    if ch:
        db.update(pid, **ch)
    return {k: v for k, v in view(project(pid)).items() if k in ("stale", "voice_ready")}


@app.delete("/api/projects/{pid}")
def remove(pid: str):
    p = project(pid)
    if busy(p):
        raise HTTPException(409, "Hãy bấm Dừng trước khi xóa")
    db.delete(pid)
    shutil.rmtree(jobs.folder(pid), ignore_errors=True)
    return {"ok": True}


@app.post("/api/projects/{pid}/analyze")
def analyze(pid: str, body: AnalyzeIn):
    return launch(project(pid), "analyze", source=body.source)


@app.post("/api/projects/{pid}/translate")
def do_translate(pid: str, body: TranslateIn):
    if not config.llm_ready():
        raise HTTPException(400, "Chưa có LLM để dịch. Mở Cài đặt để đăng nhập gói Claude hoặc nhập API key.")
    return launch(project(pid), "translate", ids=body.ids)


@app.post("/api/projects/{pid}/render")
def do_render(pid: str):
    return launch(project(pid), "render")


@app.post("/api/projects/{pid}/voice")
def do_voice(pid: str):
    return launch(project(pid), "voice")


@app.post("/api/projects/{pid}/cancel")
def do_cancel(pid: str):
    project(pid)
    jobs.cancel(pid)
    return {"ok": True}


def _file(path: Path, **kw):
    if not path.exists():
        raise HTTPException(404, "Chưa có file này")
    return FileResponse(path, **kw)


@app.get("/api/projects/{pid}/video")
def video(pid: str):
    p, d = project(pid), jobs.folder(pid)
    if not p["source"]:
        raise HTTPException(404, "Video chưa tải về xong")
    return _file(d / "proxy.mp4" if (d / "proxy.mp4").exists() else d / p["source"])


@app.get("/api/projects/{pid}/thumb")
def thumb(pid: str):
    project(pid)
    return _file(jobs.folder(pid) / "thumb.jpg")


@app.get("/api/projects/{pid}/output")
def output(pid: str, download: bool = False):
    p = project(pid)
    return _file(jobs.folder(pid) / "output.mp4", media_type="video/mp4",
                 **({"filename": f"{p['name']} - phụ đề Việt.mp4"} if download else {}))


@app.get("/api/projects/{pid}/voice")
def voice_plan(pid: str):
    """Giờ đọc từng câu và những khoảng tiếng gốc nhỏ lại, để phát thử trong trang sửa đúng như bản xuất."""
    project(pid, light=True)
    plan = voice.plan(jobs.folder(pid))
    return {"lines": plan.get("lines", []), "lost": plan.get("lost", []), "quiet": render.quiet(plan.get("lines", [])), "fade": render.FADE}


@app.get("/api/projects/{pid}/voice.m4a")
def voice_track(pid: str):
    project(pid, light=True)
    return _file(jobs.folder(pid) / "voice" / "voice.m4a", media_type="audio/mp4")


@app.get("/api/projects/{pid}/srt")
def srt(pid: str, lang: Literal["vi", "zh"] = "vi"):
    p = project(pid)
    if not p["source"]:
        raise HTTPException(404, "Video chưa tải về xong")
    cuts = render.clean_cuts(p["cuts"], p["info"]["duration"])
    from urllib.parse import quote
    return PlainTextResponse(render.srt(render.shift_segments(p["segments"], cuts), lang), headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(p['name'], safe='')}.{lang}.srt"})


@app.get("/api/projects/{pid}/frame")
def frame(pid: str, t: float = 0):
    p, d = project(pid), jobs.folder(pid)
    if not p["source"]:
        raise HTTPException(404, "Video chưa tải về xong")
    out = d / f"frame-{uuid.uuid4().hex[:8]}.jpg"
    try:
        render.preview(p, d, max(0, min(t, p["info"]["duration"] - .1)), out)
    except media.MediaError as e:
        out.unlink(missing_ok=True)
        raise HTTPException(500, str(e)[:300])
    return FileResponse(out, headers={"Cache-Control": "no-store"}, background=BackgroundTask(out.unlink, missing_ok=True))


# ---------- cài đặt ----------

@app.get("/api/settings")
def get_settings(refresh: bool = False):
    if refresh:
        claude_code.status(refresh=True)
    return {**config.public(), "gpu": media.has_nvenc(), "cookie_sites": fetch.cookie_sites()}


@app.put("/api/settings")
def put_settings(body: SettingsIn):
    try:
        config.update(body.model_dump(exclude_none=True))
    except ValueError as e:
        raise HTTPException(422, str(e))
    return get_settings()


@app.put("/api/cookies")
async def put_cookies(request: Request):
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > 2_000_000:
            raise HTTPException(413, "File cookie quá lớn")
    try:
        fetch.add_cookies(data.decode("utf-8", "replace"))
    except ValueError as e:
        raise HTTPException(422, str(e))
    return {"cookie_sites": fetch.cookie_sites()}


@app.delete("/api/cookies")
def delete_cookies():
    fetch.clear_cookies()
    return {"cookie_sites": []}


@app.post("/api/settings/models")
def models():
    try:
        return {"models": llm.list_models(config.active_llm())}
    except llm.LLMError as e:
        raise HTTPException(400, str(e))


@app.post("/api/settings/test")
def test_llm():
    cfg = config.active_llm()
    if not config.llm_ready(cfg):
        raise HTTPException(400, "Claude Code trên máy chưa đăng nhập gói tháng" if cfg["kind"] == "claude_code"
                            else "Cần nhập API key và chọn model trước")
    from . import translate as tr
    out: dict = {}
    try:
        tr.translate(cfg, [{"id": 1, "start": 0, "end": 3, "zh": "你好，很高兴认识你。", "vi": ""}], {1}, {},
                     lambda got, _: out.update(got))
    except llm.LLMError as e:
        raise HTTPException(400, str(e))
    if not out:
        raise HTTPException(400, "Kết nối được nhưng model không trả lời đúng định dạng. Hãy thử model khác.")
    return {"zh": "你好，很高兴认识你。", "vi": out[1]}


app.mount("/fonts", StaticFiles(directory=config.FONTS), name="fonts")
if config.UI.exists():
    app.mount("/", StaticFiles(directory=config.UI, html=True), name="ui")
