"""Hàng đợi công việc. Mỗi bước một hàng: tải link (mạng), nhận diện (CPU + Whisper), dịch (LLM), thuyết minh (CPU), xuất (NVENC).

Nhờ vậy video này đang đợi LLM dịch thì video sau đã được nhận diện, video nào xong trước thì được xuất trước;
còn trong mỗi hàng thì chạy lần lượt để không tràn RAM và 4 GB VRAM.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import site
import sys
import threading
import time
from pathlib import Path
from typing import Callable

from . import config, db, detect, fetch, llm, media, render, title, translate, voice

log = logging.getLogger("dichvideo")
_queues: dict[str, queue.Queue] = {k: queue.Queue() for k in ("download", "analyze", "translate", "voice", "render")}
_cancels: dict[str, threading.Event] = {}


def folder(pid: str) -> Path:
    return config.PROJECTS / pid


def _gpu_env() -> dict:
    libs = [str(d) for s in site.getsitepackages() for d in Path(s).glob("nvidia/*/lib")]
    return {"LD_LIBRARY_PATH": ":".join([*libs, os.environ.get("LD_LIBRARY_PATH", "")]).strip(":"),
            "PYTHONPATH": str(config.ROOT), "HF_HUB_DISABLE_TELEMETRY": "1"}


def _put(pid: str, kind: str, opt: dict, ev: threading.Event | None = None) -> None:
    ev = _cancels[pid] = ev or threading.Event()
    _queues[kind].put((pid, kind, opt, ev))


def start(pid: str, kind: str, **opt) -> bool:
    if not db.claim(pid, {"kind": kind, "opt": opt}):
        return False
    _put(pid, kind, opt)
    return True


def cancel(pid: str) -> None:
    ev = _cancels.get(pid)
    if ev:
        ev.set()
        db.cancel_queued(pid)  # đang xếp hàng thì dừng ngay; đang chạy thì việc đó tự dừng rồi ghi trạng thái


class Reporter:
    """Ghi tiến độ vào DB, tối đa ~3 lần/giây."""

    def __init__(self, pid: str):
        self.pid, self.last = pid, 0.0

    def stage(self, stage: str, msg: str) -> None:
        self.last = 0.0
        db.update(self.pid, status="running", stage=stage, stage_at=time.time(), progress=0, message=msg)

    def __call__(self, p: float, msg: str | None = None) -> None:
        now = time.monotonic()
        if now - self.last > .35 or p >= 1:
            self.last = now
            db.update(self.pid, progress=round(p, 4), **({"message": msg} if msg else {}))


def _together(tasks: dict[str, tuple[float, Callable]], rep: Reporter, ev: threading.Event) -> dict:
    """Chạy cùng lúc nhiều việc: tên → (tỉ trọng, hàm(báo tiến độ, stop)), và gộp tiến độ của chúng."""
    part, note = dict.fromkeys(tasks, 0.0), dict.fromkeys(tasks, "")
    total = sum(weight for weight, _ in tasks.values())

    def run(name: str, stop: media.Stop):
        def report(p: float, msg: str | None = None):
            part[name], note[name] = p, msg or ""
            rep(sum(part[k] * tasks[k][0] for k in tasks) / total,
                " · ".join(note[k] if note[k] and part[k] == 0 else f"{k} {part[k]:.0%}" for k in tasks if part[k] < 1) or "Sắp xong")
        r = tasks[name][1](report, stop)
        report(1.0)
        return r

    return dict(zip(tasks, media.together([lambda stop, k=k: run(k, stop) for k in tasks], ev)))


def _worker_cmd(mod: str, args: list[str], rep: Callable, stop) -> None:
    """Tiến trình con báo tiến độ bằng dòng {"p", "msg"}; lỗi mà nó đoán trước được thì báo bằng dòng {"error"}."""
    told: list[str] = []

    def line(s: str):
        if s.startswith("{"):
            try:
                d = json.loads(s)
                told.append(d["error"]) if "error" in d else rep(d["p"], d["msg"])
            except (ValueError, KeyError):
                pass
    try:
        media.run([sys.executable, "-m", mod, *args], line, stop, env=_gpu_env(), cwd=config.ROOT)
    except media.MediaError as e:
        if told:
            log.warning("%s: %s", mod, e)
            raise media.MediaError(told[-1]) from None
        raise


def _asr(src: Path, info: dict, rep: Callable, stop) -> dict:
    """{segments, language, slow}; slow = phải chạy bằng CPU."""
    wav, out, dur = src.with_name("audio.wav"), src.with_name("asr.json"), info["duration"]
    media.make_wav(src, wav, stop)
    model, slow = config.load()["asr_model"], False
    try:
        for dev in ("cuda", "cpu"):
            try:
                _worker_cmd("app.asr_worker", [str(wav), str(out), model, str(config.MODELS), dev, str(dur)], rep, stop)
                break
            except media.MediaError as e:
                log.warning("ASR trên %s lỗi: %s", dev, e)
                if dev == "cpu":
                    raise
                slow = True
        return {**json.loads(out.read_text("utf-8")), "slow": slow}
    finally:
        wav.unlink(missing_ok=True)


LANGS = {"en": "tiếng Anh", "ja": "tiếng Nhật", "ko": "tiếng Hàn", "vi": "tiếng Việt", "th": "tiếng Thái", "ru": "tiếng Nga",
         "fr": "tiếng Pháp", "de": "tiếng Đức", "es": "tiếng Tây Ban Nha"}


def _analyze(pid: str, rep: Reporter, ev: threading.Event, source: str = "auto") -> tuple[str, dict] | None:
    p, d = db.get(pid), folder(pid)
    info, src, warnings = p["info"], d / p["source"], []

    def ocr(report, stop):
        mode = source if source in ("auto", "all") else "band"
        _worker_cmd("app.ocr_worker", [str(src), str(d / "ocr.json"), json.dumps({**info, "mode": mode})], report, stop)
        return json.loads((d / "ocr.json").read_text("utf-8"))

    def asr(report, stop):
        try:
            return _asr(src, info, report, stop)
        except media.MediaError as e:  # đọc được chữ trên hình thì vẫn làm tiếp
            return e

    # Đọc hình dùng CPU, nghe dùng GPU nên chạy cùng lúc được.
    tasks: dict[str, tuple[float, Callable]] = {"Đọc hình": (3, ocr)}
    if source != "ocr" and info["has_audio"]:
        tasks["Nghe lời thoại"] = (2, asr)
    if media.needs_proxy(info, p["source"]) and not (d / "proxy.mp4").exists():
        tasks["Tạo bản xem trước"] = (1, lambda report, stop: media.make_proxy(src, d / "proxy.mp4", info, report, stop))
    rep.stage("detect", "Đang nhận diện")
    done = _together(tasks, rep, ev)
    seen, heard = done["Đọc hình"], done.get("Nghe lời thoại") or {"segments": []}
    if isinstance(heard, Exception):
        if not seen["segments"] or source == "asr":
            raise heard
        log.error("ASR lỗi: %s", heard)
        warnings.append("Không nghe được lời thoại; chỉ dùng phụ đề đọc từ hình.")
        heard = {"segments": []}
    if heard.get("slow"):
        warnings.append("Không dùng được GPU để nghe lời thoại nên đã chuyển sang CPU (chậm hơn).")
    if seen["all"]:
        segs, ignored = detect.with_speech(seen["segments"], heard["segments"], info["duration"])
        if ignored:
            warnings.append("Lời nghe được không trùng với chữ trên hình (thường là lời bài hát) nên app chỉ dịch chữ. Muốn dịch lời nói thì mở thẻ Bối cảnh, bấm “Chỉ nghe lời thoại”.")
    else:
        segs = detect.merge_sources([] if source == "asr" else seen["segments"], heard["segments"])
    lang = heard.get("language", "zh")
    if lang != "zh" and any(s["src"] == "asr" for s in segs):
        warnings.append(f"Người trong video nói {LANGS.get(lang, 'ngôn ngữ khác (' + lang + ')')}, không phải tiếng Trung. "
                        "Những chỗ không có phụ đề Trung trên hình được dịch thẳng từ lời nói.")
    regions = [{"id": i + 1, "enabled": True, "mode": "blur", "dark": False, "span": "all" if r["ranges"] is None else "ranges", "fit": None, **r}
               for i, r in enumerate(seen["regions"])]
    if seen["still"]:
        warnings.append("Cảnh gần như đứng yên nên không tự tìm được logo dạng hình. Hãy kiểm tra và tự thêm khung che nếu cần.")
    if not segs:
        warnings.append("Không tìm thấy phụ đề hay lời thoại. Bạn vẫn có thể thêm câu bằng tay.")
    style = p["style"]
    if seen["band"]:
        # Đặt dòng chữ Việt vào giữa hàng chữ cũ (y là mép dưới của dòng chữ).
        half = style["size"] / 2 * min(info["width"], info["height"]) / info["height"]
        style["y"] = round(min(98.5, max(5, sum(seen["band"]) * 50 + half)), 1)
    if seen["head"] and not p["cuts"]:
        db.update(pid, cuts=[[0, seen["head"]]])
        warnings.append("Vài khung hình đầu là ảnh bìa có chữ Trung nên đã được cắt bỏ (chưa tới một phần tư giây).")
    db.update(pid, segments=segs, regions=regions, style=style, warnings=warnings, context=p["context"] if p["context"].get("mine") else {})  # bối cảnh do LLM viết theo lời cũ thì viết lại
    if p["canvas"]["on"] and not (p["canvas"]["cut_top"] or p["canvas"]["cut_bottom"]):
        top, low = media.bars(src, info)
        db.update(pid, canvas={**p["canvas"], "cut_top": top, "cut_bottom": low})
    return ("translate", {"auto": True}) if segs and config.llm_ready() else None


def _translate(pid: str, rep: Reporter, ev: threading.Event, ids: list[int] | None = None,
               auto: bool = False) -> tuple[str, dict] | None:
    """auto: bước nối sau nhận diện, xong thì đọc thuyết minh và xuất video luôn nếu người dùng bật."""
    p, cfg = db.get(pid), config.active_llm()
    if not config.llm_ready(cfg):
        raise llm.LLMError("Chưa có LLM để dịch. Mở Cài đặt để đăng nhập gói Claude hoặc nhập API key.")
    segs, ctx = p["segments"], p["context"]
    want = {s["id"] for s in segs if not s["vi"].strip()} if ids is None else set(ids)
    if not want:
        return None
    rep.stage("translate", "Đang đọc hiểu nội dung")
    if not ctx.get("summary") and not ctx.get("glossary"):
        try:
            ctx = translate.build_context(cfg, segs, ev, p["name"])
            db.update(pid, context=ctx)
        except llm.BadOutput:
            ctx = {}  # thiếu bối cảnh vẫn dịch được
    by_id = {s["id"]: s for s in segs}
    n = 0

    def on_batch(got: dict[int, str], frac: float):
        nonlocal n
        for i, vi in got.items():
            by_id[i]["vi"] = vi
        n = min(len(want), n + len(got))
        db.update(pid, segments=segs)
        rep(frac, f"Đã dịch {n}/{len(want)} câu")

    failed = translate.translate(cfg, segs, want, ctx, on_batch, ev)
    keep = [w for w in db.get(pid)["warnings"] if not w.startswith(("Chưa dịch", "LLM bỏ sót"))]
    if failed:
        keep.append(f"LLM bỏ sót {len(failed)} câu. Bấm “Dịch câu còn thiếu” để thử lại, hoặc nhập tay.")
    db.update(pid, warnings=keep)
    if auto and p["canvas"]["on"] and not p["canvas"]["text"].strip():
        rep(1, "Đang viết tiêu đề")
        try:
            db.update(pid, canvas={**p["canvas"], "text": title.suggest({**p, "context": ctx}, ev)[0]})
        except llm.LLMError as e:
            log.warning("Không viết được tiêu đề: %s", e)
            db.update(pid, warnings=[*keep, "Chưa viết được tiêu đề cho khung dọc. Hãy nhập trong thẻ Tiêu đề."])
    if auto and not failed:
        if p["voice"]["on"]:
            return "voice", {"auto": True}
        if config.load()["auto_render"]:
            return "render", {}


def _voice(pid: str, rep: Reporter, ev: threading.Event, auto: bool = False, export: bool = False) -> tuple[str, dict] | None:
    """auto: bước nối sau khi dịch; export: đang xuất video thì thấy giọng đọc chưa có hoặc đã cũ."""
    rep.stage("voice", "Đang chuẩn bị giọng đọc")
    voice.make(db.get(pid), folder(pid), _worker_cmd, rep, ev)
    return ("render", {}) if export or auto and config.load()["auto_render"] else None


def _render(pid: str, rep: Reporter, ev: threading.Event) -> tuple[str, dict] | None:
    p, d = db.get(pid), folder(pid)
    if p["voice"]["on"] and not voice.ready(p, d):
        return "voice", {"export": True}
    rep.stage("render", "Đang xuất video")
    render.render(p, d, rep, ev)
    db.update(pid, output_at=time.time())


def _download(pid: str, rep: Reporter, ev: threading.Event) -> tuple[str, dict]:
    url = db.get(pid)["info"]["url"]
    rep.stage("download", "Đang mở link")
    src, title = fetch.download(url, folder(pid), rep, ev)
    info = media.probe(src)
    media.make_thumb(src, folder(pid) / "thumb.jpg", info)
    db.update(pid, source=src.name, info={**info, "url": url}, **({"name": title[:200]} if title else {}))
    return "analyze", {}


KINDS = {"download": _download, "analyze": _analyze, "translate": _translate, "voice": _voice, "render": _render}


def _loop(q: queue.Queue) -> None:
    while True:
        pid, kind, opt, ev = q.get()
        then = None
        try:
            if ev.is_set():  # bấm Dừng lúc đang chờ; nếu đã bấm chạy lại thì việc mới nằm sau trong hàng
                if _cancels.get(pid) is ev:
                    db.cancel_queued(pid)
                continue
            if db.get(pid) is None:
                continue
            then = KINDS[kind](pid, Reporter(pid), ev, **opt)
            if then:  # làm tiếp bước sau, vẫn giữ nút Dừng
                db.update(pid, status="queued", stage="", progress=0, message="Đang chờ tới lượt", job={"kind": then[0], "opt": then[1]})
                _put(pid, *then, ev)
            else:
                db.update(pid, status="ready", stage="", progress=1, message="", job={})
        except media.Cancelled:
            db.update(pid, status="cancelled", stage="", message="Đã dừng")
        except (llm.LLMError, media.MediaError) as e:
            log.warning("%s %s: %s", kind, pid, e)
            db.update(pid, status="error", stage="", error=str(e)[:900])
        except Exception:
            log.exception("%s %s lỗi", kind, pid)
            db.update(pid, status="error", stage="", error="Lỗi không mong đợi. Xem chi tiết ở cửa sổ đang chạy app.")
        finally:
            if not then and _cancels.get(pid) is ev:
                del _cancels[pid]
            for f in ("output.tmp.mp4", "proxy.tmp.mp4"):
                (folder(pid) / f).unlink(missing_ok=True)


def resume() -> None:
    """Làm tiếp những việc đang dở lúc app tắt. Đã thử lại một lần mà vẫn dở thì để người dùng quyết định."""
    for p in db.unfinished():
        job, tries = p["job"], p["job"].get("tries", 0)
        if job.get("kind") in KINDS and tries < 1:
            db.update(p["id"], status="queued", stage="", progress=0, message="Đang chờ tới lượt", job={**job, "tries": tries + 1})
            _put(p["id"], job["kind"], job.get("opt", {}))
        else:
            db.update(p["id"], status="error", stage="", error="App đã tắt khi đang xử lý.")


def run_worker() -> None:
    resume()
    for q in _queues.values():
        threading.Thread(target=_loop, args=(q,), daemon=True).start()
