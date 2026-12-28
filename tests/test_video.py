"""Những phần chạy ffmpeg thật: xuất video, che, tách tiếng, kích thước lạ."""
import importlib.util
import json
import shutil
import subprocess
import sys
import threading
import time
import wave

import cv2
import numpy as np
import pytest

from app import config, db, jobs, media, ocr_worker, render
from tests.conftest import region, seg


def ff(*args):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *map(str, args)], check=True)


def test_upload_edit_render(client, clip):
    assert client.post("/api/projects?name=a.txt", content=b"x").status_code == 415
    assert client.post("/api/projects?name=a.mp4", content=b"x").status_code == 422
    assert client.get("/api/projects").json() == []
    r = client.post("/api/projects?name=Phim%20hay.mp4", content=clip.read_bytes())
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    assert client.patch(f"/api/projects/{pid}", json={"segments": []}).status_code == 409  # đang chờ xử lý
    db.update(pid, status="ready")
    many = [[round(i * .02, 3), round(i * .02 + .01, 3)] for i in range(300)]  # rất nhiều khoảng thời gian
    fit = [[a, b, .3, .8, .4, .1, i % 2 == 0] for i, (a, b) in enumerate(many)]
    body = {"segments": [seg(2, 3, 4), seg(1, .5, 1.5)], "cuts": [[2, 4]],
            "regions": [region(), region(id=2, mode="delogo", x=0, y=0, ranges=[[0, 1]]), region(id=3, mode="box", x=.85, w=.15, ranges=many),
                        region(id=4, x=.5, y=.95, h=.05, ranges=many), region(id=5, kind="subtitle", span="fit", fit=fit, ranges=many)]}
    assert client.patch(f"/api/projects/{pid}", json=body).status_code == 200
    p = client.get(f"/api/projects/{pid}").json()
    assert [s["id"] for s in p["segments"]] == [1, 2] and p["regions"][0]["ranges"] is None and p["regions"][4]["fit"][2] == fit[2]
    assert client.patch(f"/api/projects/{pid}", json={"segments": [seg(1, 3, 2)]}).status_code == 422
    fr = client.get(f"/api/projects/{pid}/frame?t=1")
    assert fr.status_code == 200 and fr.content[:2] == b"\xff\xd8"
    render.render(db.get(pid), jobs.folder(pid), lambda *_: None, threading.Event())
    info = media.probe(jobs.folder(pid) / "output.mp4")
    assert abs(info["duration"] - 4) < .12 and info["has_audio"]
    one = client.get("/api/projects").json()[0]
    assert (one["total"], one["done"]) == (2, 2) and one["size"] > clip.stat().st_size and "segments" not in one
    db.update(pid, output_at=time.time())
    assert not client.get(f"/api/projects/{pid}").json()["stale"]
    client.patch(f"/api/projects/{pid}", json={"cuts": [[2, 4]]})
    assert client.get(f"/api/projects/{pid}/status").json()["stale"]
    assert client.get(f"/api/projects/{pid}/video", headers={"Range": "bytes=0-9"}).status_code == 206
    s = client.get(f"/api/projects/{pid}/srt")
    assert s.text.count("-->") == 1 and "00:00:00,500 --> 00:00:01,500" in s.text
    assert client.delete(f"/api/projects/{pid}").status_code == 200 and not jobs.folder(pid).exists()


@pytest.fixture()
def shot(data):
    """shot(video, vùng che, giây) → khung hình đúng như khi xuất."""
    d = config.PROJECTS / "x"
    d.mkdir(parents=True)

    def take(src, regions, t):
        shutil.copy(src, d / f"source{src.suffix}")
        out = d / "o.jpg"
        out.unlink(missing_ok=True)
        render.preview({"info": media.probe(src), "source": f"source{src.suffix}", "segments": [], "style": db.DEFAULT_STYLE, "voice": config.DEFAULT_VOICE, "music": config.DEFAULT_MUSIC, "canvas": config.DEFAULT_CANVAS, "rate": 1, "cuts": [],
                        "regions": regions}, d, t, out)
        assert not list(d.glob("*.ass"))
        return cv2.imread(str(out)).astype(int)
    return take


def test_cover_changes_only_its_place_and_time(shot, clip):
    r = region(x=.25, y=.25, w=.25, h=.25, ranges=[[1, 2]])
    diff = np.abs(shot(clip, [], 1.5) - shot(clip, [r], 1.5))
    assert diff[100:170, 170:310].mean() > 8 and diff[200:, 340:].mean() < 1.5
    assert np.abs(shot(clip, [r], 3) - shot(clip, [], 3)).mean() < .5  # ngoài khoảng thời gian thì không che


def test_cover_follows_the_current_line(shot, clip):
    r = region(kind="subtitle", span="fit", x=.05, y=.1, w=.9, h=.8, fit=[[0, 2, .05, .1, .3, .15, False], [3, 5, .6, .7, .35, .15, True]])
    a, b = np.abs(shot(clip, [], 1) - shot(clip, [r], 1)), np.abs(shot(clip, [], 4) - shot(clip, [r], 4))
    first, second = (slice(45, 80), slice(50, 210)), (slice(260, 300), slice(400, 590))
    assert a[first].mean() > 8 and a[second].mean() < 1.5
    assert b[second].mean() > 8 and b[first].mean() < 1.5
    assert np.abs(shot(clip, [], 2.5) - shot(clip, [r], 2.5)).mean() < .5


@pytest.mark.parametrize("dark", [False, True])
def test_covered_text_really_disappears(shot, tmp_path, dark):
    rng = np.random.default_rng(3)
    bg = cv2.GaussianBlur(cv2.resize(rng.integers(60, 190, (12, 20, 3), np.uint8), (640, 360), interpolation=cv2.INTER_CUBIC), (0, 0), 8)
    bg = bg // 3 + 160 if dark else bg // 2
    text = bg.copy()
    if not dark:
        cv2.putText(text, "PHU DE GOC", (170, 300), 0, 1.6, (0, 0, 0), 9)
    cv2.putText(text, "PHU DE GOC", (170, 300), 0, 1.6, (15,) * 3 if dark else (250,) * 3, 4)
    cv2.imwrite(str(tmp_path / "t.png"), text)
    ff("-loop", 1, "-t", 1, "-i", tmp_path / "t.png", "-pix_fmt", "yuv420p", tmp_path / "t.mp4")
    box = [0, 1, .25, .7, .5, .16, dark]
    out = shot(tmp_path / "t.mp4", [region(kind="subtitle", span="fit", fit=[box], x=box[2], y=box[3], w=box[4], h=box[5])], .5)
    ink = np.abs(text.astype(int) - bg).max(axis=2) > 100
    left = np.abs(out - bg)[ink].mean() / np.abs(text.astype(int) - bg)[ink].mean()
    assert left < .2, left


# ---------- file lạ ----------

def test_non_square_pixels_and_odd_sizes(data, tmp_path):
    ff("-f", "lavfi", "-i", "testsrc2=s=320x240:d=1", "-vf", "setsar=4/3", "-pix_fmt", "yuv420p", tmp_path / "tv.mp4")
    ff("-f", "lavfi", "-i", "testsrc=s=321x241:d=1", "-c:v", "ffv1", tmp_path / "le.mkv")
    ff("-display_rotation", 90, "-i", tmp_path / "tv.mp4", "-c", "copy", tmp_path / "xoay.mp4")
    for name, size in (("tv.mp4", (426, 240)), ("le.mkv", (320, 240)), ("xoay.mp4", (240, 426))):
        info = media.probe(tmp_path / name)
        assert (info["width"], info["height"]) == size and info["scale"], name
        d = config.PROJECTS / name.split(".")[0]
        d.mkdir(parents=True)
        shutil.copy(tmp_path / name, d / name)
        p = {"info": info, "source": name, "segments": [seg(1, 0, 1)], "style": db.DEFAULT_STYLE, "voice": config.DEFAULT_VOICE, "music": config.DEFAULT_MUSIC, "canvas": config.DEFAULT_CANVAS, "rate": 1, "cuts": [], "regions": [region()]}
        render.render(p, d, lambda *_: None, threading.Event())
        media.make_thumb(d / name, d / "thumb.jpg", info)
        out = media.probe(d / "output.mp4")
        assert (out["width"], out["height"], out["scale"]) == (*size, False), name
        th = cv2.imread(str(d / "thumb.jpg"))
        assert abs(th.shape[1] / th.shape[0] - size[0] / size[1]) < .02
    assert media.probe(tmp_path / "tv.mp4")["scale"] and not media.probe(d / "output.mp4")["scale"]


def test_late_audio_keeps_its_time(clip, tmp_path):
    ff("-i", clip, "-itsoffset", 2, "-i", clip, "-map", "0:v", "-map", "1:a", "-c", "copy", tmp_path / "tre.mp4")
    media.make_wav(tmp_path / "tre.mp4", tmp_path / "a.wav")
    with wave.open(str(tmp_path / "a.wav")) as w:
        pcm = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(float)
    start = np.argmax(np.abs(pcm) > 500) / 16000
    assert 1.9 < start < 2.1


def test_frames_have_the_right_time(tmp_path):
    ff("-f", "lavfi", "-i", "color=black:s=64x64:r=25:d=4", "-vf", "geq=lum='floor(N/25*8)*7+16':cb=128:cr=128", "-pix_fmt", "yuv420p", "-qp", 0, tmp_path / "n.mp4")
    full = [int(im.mean()) for _, im in ocr_worker.frames(str(tmp_path / "n.mp4"), 0, 32, 8, 64, 64)]
    part = [(t, int(im.mean())) for t, im in ocr_worker.frames(str(tmp_path / "n.mp4"), 1.5, 8, 8, 64, 64)]
    assert len(full) == 32 and [t for t, _ in part] == [1.5 + i / 8 for i in range(8)]
    assert max(abs(v - full[12 + i]) for i, (_, v) in enumerate(part)) <= 9  # nhảy tới giữa video vẫn khớp với đọc từ đầu


def test_ocr_engine_never_calls_home():
    code = """
import socket
calls = []
socket.getaddrinfo = lambda *a, **k: calls.append(a[0]) or []
socket.socket.connect = lambda s, a: calls.append(a)
from app.ocr_worker import ocr_params
from rapidocr import RapidOCR
import time; RapidOCR(params=ocr_params()); time.sleep(.5)
assert not calls, calls
"""
    subprocess.run([sys.executable, "-c", code], check=True, cwd=config.ROOT)


@pytest.mark.skipif(not importlib.util.find_spec("openvino"), reason="máy không có OpenVINO")
def test_first_reads_at_the_same_moment_do_not_lock_up(clip, tmp_path):
    """Các luồng đọc chữ lần đầu tiên cùng một lúc từng làm bộ đọc kẹt mãi, app đứng ở 0%. Ở đây ép chúng tới cùng lúc nên lỗi cũ lần nào cũng lộ ra."""
    code = """
import os, sys, threading
from app import ocr_worker
from rapidocr.inference_engine.openvino.main import OpenVINOInferSession as Session
real, gate, mine = Session.__call__, threading.Barrier(max(1, min(8, (os.cpu_count() or 2) * 2 // 3))), threading.local()
def read(self, x):
    if threading.current_thread() is not threading.main_thread() and not hasattr(mine, "came"):
        mine.came = True
        try:
            gate.wait(8)
        except threading.BrokenBarrierError:
            pass
    return real(self, x)
Session.__call__ = read
sys.setswitchinterval(1e-6)  # đổi luồng liên tục thì khoảnh khắc kẹt nhau lần nào cũng tới
ocr_worker.main()
"""
    out = tmp_path / "out.json"
    subprocess.run([sys.executable, "-c", code, str(clip), str(out), json.dumps({**media.probe(clip), "mode": "band"})], cwd=config.ROOT, check=True, capture_output=True, timeout=40)
    assert json.loads(out.read_text("utf-8"))["all"] is False


def test_cancel_kills_process():
    ev = threading.Event()
    threading.Timer(.4, ev.set).start()
    t = time.time()
    with pytest.raises(media.Cancelled):
        media.run(["sleep", "30"], None, ev)
    assert time.time() - t < 3


@pytest.mark.skipif(not media.GUARD, reason="máy không có setpriv")
def test_child_dies_with_the_app(tmp_path):
    name = f"ngu-{tmp_path.name}"
    (tmp_path / name).symlink_to(shutil.which("sleep"))
    p = subprocess.Popen([sys.executable, "-c", f"from app import media; media.run([{str(tmp_path / name)!r}, '30'])"], cwd=config.ROOT)
    alive = lambda: subprocess.run(["pgrep", "-f", name + " 30$"], capture_output=True).returncode == 0
    end = time.time() + 10
    while not alive() and time.time() < end:
        time.sleep(.05)
    assert alive()
    p.kill()
    p.wait()
    time.sleep(.5)
    assert not alive()
