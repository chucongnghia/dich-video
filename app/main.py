"""API + giao diện web. Chỉ nghe trên 127.0.0.1."""
from __future__ import annotations

import logging
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import canvas, chatgpt, claude_code, config, db, eleven, fetch, jobs, llm, media, music, render, title, voice

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".flv", ".m4v", ".ts"}


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    jobs.run_worker()
    # Kiểm tra trước ở nền để lần mở trang đầu tiên không phải đợi.
    for check in (media.has_nvenc, claude_code.status, chatgpt.status):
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
Percent = Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)]
Color = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]
Near = Annotated[float, Field(ge=-4, le=5, allow_inf_nan=False)]  # phần của hình, có khi đang ở ngoài mép
Box = tuple[Near, Near, Near, Near]
Way = list[tuple[Time, Near, Near]]


class Spot(BaseModel):
    """Chỗ đứng trên hình của một câu (app/spots.py). at, size: người dùng tự kéo đi, tự phóng to thu nhỏ."""
    role: Literal["talk", "tale", "name", "title"]
    who: str = Field("", max_length=100)
    box: Box
    room: Box
    cell: float = Field(gt=0, le=1)
    fill: Color
    edge: Color | None = None
    bord: Frac = .1
    plate: Box | None = None
    cover: list[tuple[Near, Near, Way]] = Field([], max_length=500)
    path: Way | None = None
    most: int = Field(80, ge=1, le=10000)
    at: tuple[Near, Near] | None = None
    size: float | None = Field(None, ge=.2, le=5)


class Segment(BaseModel):
    id: int = Field(ge=1)
    start: Time
    end: Time
    zh: str = Field("", max_length=2000)
    vi: str = Field("", max_length=2000)
    src: Literal["ocr", "asr", "manual"] = "manual"
    mute: bool = False  # thuyết minh bỏ qua câu này
    spot: Spot | None = None  # chữ này đứng ở đâu trên hình; không có thì là phụ đề thường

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
    span: Literal["fit", "ranges", "all", "path"] = "all"  # ôm từng câu | cả khung trong các khoảng thời gian | suốt video | đi theo logo trôi
    ranges: list[tuple[Time, Time]] | None = Field(None, max_length=20000)
    fit: list[tuple[Time, Time, Frac, Frac, Frac, Frac, bool]] | None = Field(None, max_length=20000)
    path: list[Way] | None = Field(None, max_length=2000)


class Style(BaseModel):
    size: float = Field(ge=2, le=15)
    color: Color
    outline_color: Color
    outline: float = Field(ge=0, le=12)
    bold: bool
    box: bool
    y: float = Field(ge=5, le=100)
    own: bool = True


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
        if v not in config.VOICES and not config.lab(v):
            raise ValueError("Không có giọng đọc này")
        return v


class Music(BaseModel):
    on: bool
    track: str = Field(max_length=40)
    volume: Frac
    source: Frac

    @model_validator(mode="after")
    def known(self):
        if self.on and not config.tune(self.track):
            raise ValueError("Không có bản nhạc này")
        return self


class Title(BaseModel):
    text: str = Field("", max_length=300)
    font: Literal["montserrat", "anton", "baloo", "bangers"]
    size: float = Field(ge=3, le=16)
    color: Color
    accent: Color
    edge: Color
    box: Literal["none", "hug", "band"]


class Canvas(Title):
    on: bool
    pos: Percent
    back: str = Field(pattern=r"^(blur|#[0-9a-fA-F]{6})$")
    zoom: float = Field(ge=50, le=250)
    y: Percent | None = None
    cut_top: float = Field(ge=0, le=45)
    cut_bottom: float = Field(ge=0, le=45)
    subs: Literal["in", "below"]


class Ctx(BaseModel):
    summary: str = Field("", max_length=5000)
    glossary: str = Field("", max_length=20000)


class Patch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    segments: list[Segment] | None = Field(None, max_length=20000)
    regions: list[Region] | None = Field(None, max_length=60)
    cuts: list[tuple[Time, Time]] | None = Field(None, max_length=200)
    rate: float | None = Field(None, ge=.5, le=2)
    style: Style | None = None
    voice: Voice | None = None
    music: Music | None = None
    canvas: Canvas | None = None
    context: Ctx | None = None


class AnalyzeIn(BaseModel):
    source: Literal["auto", "all", "ocr", "asr"] = "auto"  # tự chọn | mọi chữ trên hình | chỉ dải phụ đề | chỉ lời nói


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
    music: Music | None = None
    canvas: Canvas | None = None
    api_key: str | None = Field(None, max_length=500)
    model: str | None = Field(None, max_length=200)
    base_url: str | None = Field(None, max_length=500)
    clear_key: bool = False


class KeyIn(BaseModel):
    key: str = Field("", max_length=500)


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


async def receive(request: Request, dst: Path) -> None:
    """Ghi thẳng nội dung gửi lên ra file, không giữ trong RAM."""
    if int(request.headers.get("content-length") or 0) > shutil.disk_usage(config.DATA).free * .6:
        raise HTTPException(507, "Ổ đĩa không đủ chỗ cho file này")
    with dst.open("wb") as f:
        async for chunk in request.stream():
            await run_in_threadpool(f.write, chunk)


@app.post("/api/projects")
async def upload(request: Request, name: str):
    ext = Path(name).suffix.lower()
    if ext not in EXTS:
        raise HTTPException(415, "Chỉ nhận video: " + ", ".join(sorted(e[1:] for e in EXTS)))
    pid = db.new_id()
    d = jobs.folder(pid)
    d.mkdir(parents=True)
    src = d / f"source{ext}"
    try:
        await receive(request, src)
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
        ch["segments"] = [s.model_dump(exclude=None if s.spot else {"spot"}) for s in body.segments]
        if len({s["id"] for s in ch["segments"]}) != len(ch["segments"]):
            raise HTTPException(422, "Trùng mã câu phụ đề")
        ch["segments"].sort(key=lambda s: (s["start"], s["end"]))
    if "context" in ch:
        ch["context"]["mine"] = True  # người dùng tự viết thì nhận diện lại cũng không bỏ đi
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
    return {"lines": plan.get("lines", []), "lost": plan.get("lost", []), "quiet": render.quiet(plan.get("lines", [])), "fade": render.FADE,
            "rate": plan.get("rate", 1), "calm": plan.get("calm", 0), "level": render.voice_level(plan.get("level"))}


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
    return PlainTextResponse(render.srt(render.shift_segments(p["segments"], cuts, p["rate"]), lang), headers={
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


# ---------- khung dọc có tiêu đề ----------

@app.get("/api/title.png")
def title_image(c: Annotated[str, Query(max_length=4000)]):
    """Ảnh tiêu đề để xem trong trang sửa, vẽ bằng đúng hàm dùng lúc xuất."""
    try:
        im = canvas.draw(Title.model_validate_json(c).model_dump())
    except ValidationError:
        raise HTTPException(422, "Tiêu đề không hợp lệ")
    if im is None:
        raise HTTPException(404, "Tiêu đề chưa có chữ")
    return Response(canvas.png(im), media_type="image/png", headers={"Cache-Control": "private, max-age=60"})


@app.post("/api/projects/{pid}/titles")
def titles(pid: str):
    p = project(pid)
    if not config.llm_ready():
        raise HTTPException(400, "Chưa có LLM để viết tiêu đề. Mở Cài đặt để đăng nhập gói Claude hoặc nhập API key.")
    if not any(s["vi"].strip() for s in p["segments"]):
        raise HTTPException(409, "Hãy dịch phụ đề trước để AI biết video nói về gì")
    try:
        return {"titles": title.suggest(p)}
    except llm.LLMError as e:
        raise HTTPException(502, str(e))


@app.get("/api/projects/{pid}/bars")
def bars(pid: str):
    """Dải đen có sẵn trong video gốc, để bỏ đi khi đặt vào khung."""
    p = project(pid)
    if not p["source"]:
        raise HTTPException(404, "Video chưa tải về xong")
    top, low = media.bars(jobs.folder(pid) / p["source"], p["info"])
    return {"cut_top": top, "cut_bottom": low}


# ---------- nhạc nền ----------

@app.get("/api/music/{tid}")
def tune(tid: str):
    f = config.tune(tid)
    if not f:
        raise HTTPException(404, "Không có bản nhạc này")
    return FileResponse(f, media_type="audio/mp4")


@app.post("/api/music")
async def add_tune(request: Request, name: str):
    """Nhận file nhạc, hoặc video để lấy phần tiếng."""
    with tempfile.TemporaryDirectory(prefix="nhac-", dir=config.DATA) as tmp:
        await receive(request, src := Path(tmp) / "source")
        try:
            return await run_in_threadpool(music.add, src, Path(name).stem)
        except media.MediaError as e:
            raise HTTPException(422, str(e)[:300])


@app.post("/api/music/link")
def link_tune(body: LinkIn):
    try:
        return music.add_link(body.text)
    except media.MediaError as e:
        raise HTTPException(422, str(e)[:400])


@app.delete("/api/music/{tid}")
def remove_tune(tid: str):
    if tid in config.MUSIC or not config.tune(tid):
        raise HTTPException(404, "Không có bản nhạc này")
    if used := db.tune_users(tid):
        raise HTTPException(409, f"Bản nhạc này đang dùng cho video “{used[0]}”" + (f" và {len(used) - 1} video khác" if len(used) > 1 else "") + ". Hãy đổi nhạc ở đó trước.")
    if config.load()["music"].get("track") == tid:  # đang là nhạc mặc định cho video mới
        config.update({"music": {}})
    music.remove(tid)
    return get_settings()


# ---------- cài đặt ----------

@app.get("/api/settings")
def get_settings(refresh: bool = False):
    if refresh:
        claude_code.status(refresh=True)
        chatgpt.status(refresh=True)
    return {**config.public(), "tunes": music.listing(), "gpu": media.has_nvenc(), "cookie_sites": fetch.cookie_sites()}


@app.put("/api/settings")
def put_settings(body: SettingsIn):
    try:
        config.update(body.model_dump(exclude_none=True))
    except ValueError as e:
        raise HTTPException(422, str(e))
    return get_settings()


@app.put("/api/eleven")
def put_eleven(body: KeyIn):
    """Thử key ElevenLabs rồi mới lưu. Gửi key trống là xóa."""
    key = body.key.strip()
    try:
        note = eleven.account(key) if key else ""
    except eleven.ElevenError as e:
        raise HTTPException(400, str(e))
    found = []
    if key:
        try:
            found = eleven.voices(key)
            note += f" Tìm thấy {len(found)} giọng."
        except eleven.ElevenError as e:  # key vẫn đúng, chỉ là chưa xem được danh sách
            note += f" Chưa lấy được danh sách giọng: {NEED_VOICES if e.code == 403 else e}"
    config.update({"eleven_key": key, "eleven_voices": found})
    return {**get_settings(), "note": note}


NEED_VOICES = "key này cần thêm quyền Voices (Read) trong trang API key của ElevenLabs."


@app.post("/api/eleven/voices")
def reload_voices():
    """Lấy lại danh sách giọng sau khi người dùng thêm bớt giọng ở ElevenLabs."""
    key = config.load()["eleven_key"]
    if not key:
        raise HTTPException(400, eleven.NO_KEY)
    try:
        found = eleven.voices(key)
    except eleven.ElevenError as e:
        raise HTTPException(400, f"Chưa lấy được danh sách giọng: {NEED_VOICES}" if e.code == 403 else str(e))
    config.update({"eleven_voices": found})
    return get_settings()


@app.post("/api/eleven/sample/{name}")
def make_sample(name: str):
    """Đọc thử một câu bằng giọng ElevenLabs, lần đầu tính ký tự vào gói của người dùng."""
    if not config.lab(name):
        raise HTTPException(404, "Không có giọng đọc này")
    try:
        eleven.sample(config.lab(name))
    except eleven.ElevenError as e:
        raise HTTPException(400, str(e))
    return {"url": f"/api/eleven/sample/{name}"}


@app.get("/api/eleven/sample/{name}")
def get_sample(name: str):
    f = config.DATA / "giong-thu" / f"{config.lab(name)}.mp3"
    if not config.lab(name) or not f.exists():
        raise HTTPException(404, "Chưa có bản nghe thử")
    return FileResponse(f, media_type="audio/mpeg")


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
        raise HTTPException(400, {"claude_code": "Claude Code trên máy chưa đăng nhập gói tháng", "chatgpt": "Codex trên máy chưa đăng nhập bằng tài khoản ChatGPT"}
                            .get(cfg["kind"], "Cần nhập API key và chọn model trước"))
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
