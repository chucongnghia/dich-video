"""Thuyết minh: chọn câu, xếp giờ, đọc lại đúng câu đã sửa, trộn tiếng, chuỗi việc."""
import json
import re
import subprocess
import sys
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import pytest

from app import config, db, eleven, jobs, llm, media, mood, render, tts_worker, voice
from tests.conftest import seg
from tests.test_app import add, steps, until  # noqa: F401 (steps là fixture)

RATE = voice.RATE


def film(segments, duration=20., cuts=(), has_audio=True, rate=1, **v):
    return {"info": {"duration": duration, "has_audio": has_audio}, "source": "source.mp4", "cuts": list(cuts), "rate": rate, "segments": segments, "music": config.DEFAULT_MUSIC, "canvas": config.DEFAULT_CANVAS,
            "voice": {**config.DEFAULT_VOICE, "on": True, **v}}


# ---------- câu để đọc ----------

@pytest.mark.parametrize("text, want", [
    ("Xin chào", "Xin chào"), ("(cười) Đi thôi!", "Đi thôi!"), ("[tiếng cửa]", ""), ("♪ la la la ♪", ""), ("- Ai đó?\n- Tôi đây", "Ai đó? Tôi đây"),
    ("Hôm nay trời đẹp\nmình đi chơi", "Hôm nay trời đẹp, mình đi chơi"), ("……", ""), ("李明 Lý Minh", "Lý Minh"), ("30%", "30%"), ("  a \n b ", "a, b")])
def test_only_spoken_words_are_read(text, want):
    assert voice.clean(text) == want


def test_split_sentences_are_read_in_one_breath():
    s = [seg(1, 0, 1, vi="Bố Xanh đang"), seg(2, 1, 2, vi="soạn cặp sách,"), seg(3, 2.1, 3, vi="cho con"), seg(4, 3, 4, vi="Tiểu Hoàng vào lớp 1"), seg(5, 4, 5, vi="mà vui lắm!"),
         seg(6, 5, 6, vi="rồi sao nữa"), seg(7, 7, 8, vi="sau một lúc"), {**seg(8, 8, 9, vi="không đọc"), "mute": True}, seg(9, 9, 10, vi="thì về")]
    rows, _ = voice.script(film(s, name="ngoc_huyen"))
    assert [(r["start"], r["end"], r["text"]) for r in rows] == [(0, 3, "Bố Xanh đang soạn cặp sách, cho con."), (3, 5, "Tiểu Hoàng vào lớp 1 mà vui lắm!"), (5, 6, "rồi sao nữa,"), (7, 8, "sau một lúc,"), (9, 10, "thì về.")]
    assert rows[0]["ids"] == [1, 2, 3] and "ids" not in rows[2]
    assert len(voice.script(film(s, name="quynh_nhu"))[0]) == 8  # giọng khác vẫn đọc từng dòng như trước
    assert len(voice.script(film([seg(i, i, i + 1, vi=f"a b {i}") for i in range(20)], name="ngoc_huyen"))[0]) == 3  # không ghép quá 9 giây kẻo tiếng lệch hình
    late = [{**r, "natural": 1, "speed": 1, "key": "k", "len": 60} for r in rows]
    assert voice.place(late[:2], 100)[1] == [4, 5]  # câu ghép không kịp đọc thì báo đủ mọi dòng của nó


def test_script_skips_and_shifts():
    s = [seg(1, 1, 2, vi="Câu một"), seg(2, 2.2, 3, vi="câu một nối tiếp"), seg(3, 5, 6, vi="Bị cắt"), seg(4, 9, 10, vi="Lặp"), seg(5, 10, 11, vi="Lặp"),
         {**seg(6, 12, 13, vi="Không đọc"), "mute": True}, seg(7, 14, 15, vi=" "), seg(8, 16, 17, vi="Hết!")]
    rows, total = voice.script(film(s, cuts=[[4, 7]], name="quynh_nhu"))
    assert total == 17 and [(r["id"], r["start"]) for r in rows] == [(1, 1), (2, 2.2), (4, 6), (8, 13)]
    assert [r["text"] for r in rows] == ["Câu một,", "câu một nối tiếp.", "Lặp.", "Hết!"]  # còn nói tiếp thì treo giọng bằng dấu phẩy


# ---------- xếp giờ ----------

def rows(*items):
    return [{"id": i, "start": a, "end": a + 1, "natural": n} for i, (a, n) in enumerate(items, 1)]


def late(rs, speeds):
    t, worst = 0., 0.
    for r, v in zip(rs, speeds):
        at = max(t, r["start"])
        worst, t = max(worst, at - r["start"]), at + voice._len(r["natural"], v) + voice.GAP
    return worst


def test_pace_speeds_up_only_where_crowded():
    rs = rows((1, 1), (5, 3), (7, 3), (9, 3), (11.5, 1), (30, 2))
    v = voice.pace(rs, 60, 1.1)
    assert v[0] == v[-1] == 1.1 and 1.1 < max(v) <= voice.TOP
    assert max(v[1:4]) - min(v[1:4]) < .3  # cả cụm nhanh lên đều nhau, không câu chậm câu vội
    assert late(rs, v) <= voice.LATE + .01


def test_pace_gives_up_politely_and_stays_quick():
    rs = rows(*[(i * .8, 3) for i in range(3000)])  # dày tới mức không cách nào kịp
    t = time.time()
    v = voice.pace(rs, 2400, 1)
    assert time.time() - t < 5 and max(v) <= voice.TOP + .05


def test_place_never_overlaps_and_reports_lost_lines():
    rs = [{"id": i, "start": s, "len": n, "speed": 1, "key": str(i)} for i, (s, n) in enumerate([(1, 3), (2, 3), (3, 3), (5, 3), (19.5, 2), (19.8, 1)], 1)]
    lines, lost = voice.place(rs, 20)
    assert all(a["end"] + voice.GAP <= b["at"] + 1e-6 for a, b in zip(lines, lines[1:]))
    assert lost == [3, 6] and [x["id"] for x in lines] == [1, 2, 4, 5]
    assert lines[-1]["at"] == 18 and lines[-1]["end"] <= 20  # câu cuối phim được đọc sớm hơn để không bị cụt


# ---------- tạo giọng ----------

def tone(hz, sec, amp, rate=RATE):
    return amp * np.sin(2 * np.pi * hz * np.arange(round(sec * rate)) / rate)


@pytest.fixture()
def worker(data):
    """Bộ đọc giả: 15 chữ mỗi giây, mỗi câu là một tiếng tít 1500 Hz. worker.read là những câu đã phải đọc, worker.longer: câu nào cũng dài hơn dự đoán mấy lần."""
    def run(mod, args, rep, stop):
        mode, todo, out, _ = args
        todo = json.loads(Path(todo).read_text("utf-8"))
        assert mod == "app.tts_worker"
        if mode == "length":
            run.measured += [r["text"] for r in todo]
            return Path(out).write_text(json.dumps({r["key"]: len(r["text"]) / 15 for r in todo}))
        for r in todo:
            if stop.is_set():
                raise media.Cancelled()
            run.read.append(r["text"])
            run.how[r["text"]] = r["voice"], r["up"], r["firm"]
            like = "adam" if r["firm"] else {config.SOFT["ngoc_huyen"]: "ngoc_huyen", 1.18: "be_miu"}.get(r["up"], "")
            with wave.open(str(Path(out) / f"{r['key']}.wav"), "wb") as w:
                w.setparams((1, 2, RATE, 0, "NONE", ""))
                w.writeframes((tone(1500, voice._len(len(r["text"]) / 15, r["speed"], like) * run.longer, .0707) * 32767).astype("<i2").tobytes())
        rep(1, "Đang đọc")
    run.read, run.measured, run.how, run.longer = [], [], {}, 1
    tts_worker.model_dir(config.MODELS).mkdir(parents=True)
    return run


@pytest.fixture()
def place(data):
    d = config.PROJECTS / "x"
    d.mkdir(parents=True)
    return d


def make(p, d, worker, rep=lambda *_: None):
    voice.make(p, d, worker, rep, threading.Event())
    return voice.plan(d)


def test_only_changed_lines_are_read_again(worker, place):
    p = film([seg(i, i * 3, i * 3 + 2, vi=f"Đây là câu thứ {i}") for i in range(1, 6)], has_audio=False)
    assert not voice.ready(p, place)
    plan = make(p, place, worker)
    assert voice.ready(p, place) and len(worker.read) == 5 and [x["id"] for x in plan["lines"]] == [1, 2, 3, 4, 5] and plan["lost"] == []
    assert all(abs(x["at"] - x["id"] * 3) < .01 for x in plan["lines"])
    worker.read.clear()
    p["segments"][2]["vi"] = "Câu này vừa được sửa"
    assert not voice.ready(p, place)
    make(p, place, worker)
    assert worker.read == ["Câu này vừa được sửa."] and voice.ready(p, place)
    assert len(list((place / "voice").glob("*.wav"))) == 5 and not list((place / "voice").glob("t*"))  # câu cũ và file tạm đã dọn
    worker.read.clear()
    p["segments"][0].update(start=4, end=5)  # chỉ dời giờ thì không phải đọc lại
    assert not voice.ready(p, place)
    assert make(p, place, worker)["lines"][0]["at"] == 4 and worker.read == []
    for k, v in (("volume", 2), ("original", .5)):  # hai mức này chỉ dùng lúc trộn
        assert voice.ready({**p, "voice": {**p["voice"], k: v}}, place)
    for k, v in (("speed", 1.3), ("name", "quynh_nhu")):
        assert not voice.ready({**p, "voice": {**p["voice"], k: v}}, place)


BASE = {"phuong_linh", "ngoc_huyen", "khanh_vy", "bao_kim", "quynh_nhu", "gia_bao", "quang_huy", "hoang_nam", "thanh_phong", "huu_dat"}  # các giọng có trong model
LOCAL = list(config.VOICES)


@pytest.mark.parametrize("name", LOCAL)
def test_every_voice_has_a_recipe(worker, place, name):
    make(film([seg(1, 1, 2)], has_audio=False, name=name), place, worker)
    (mix, up, firm), = worker.how.values()
    assert set(mix) <= BASE and sum(mix.values()) == pytest.approx(1) and firm == (name in config.MOODS)
    assert up == {"ngoc_huyen": .94, "be_miu": 1.18}.get(name, 1)
    for shade, tempo in config.MOODS.get(name, {}).values():
        assert set(shade) <= BASE and sum(shade.values()) == pytest.approx(1) and .9 <= tempo <= 1.1


def test_every_voice_but_the_paid_one_has_a_sample():
    files = {f.stem: f.stat().st_size for f in (config.ROOT / "frontend" / "public" / "giong").glob("*.m4a")}
    assert set(files) == set(LOCAL) and min(files.values()) > 20000


def test_voices_made_before_are_still_valid():
    """Đổi cách tính hai mã này là mọi video đã có giọng đọc phải đọc lại từ đầu."""
    p = film([seg(1, 1, 2, vi="Câu một")], name="quynh_nhu", speed=1.2)
    assert voice._stamp(p, *voice.script(p)) == "8a083da1744dbaa3" and voice._hash("Câu một.", "quynh_nhu", 1.2) == "97036fe7a5e8124a"


def test_storyteller_breathes_between_sentences(worker, place):
    s = [seg(i, i * 1.2, i * 1.2 + 1.2, vi=f"Câu thứ {i} dài vừa đủ đấy nhé") for i in range(1, 9)]  # lời kể dày, câu nào cũng sát câu sau
    for name in ("ngoc_huyen", "adam", "quynh_nhu"):
        (place / name).mkdir()
        lines = make(film(s, has_audio=False, name=name), place / name, worker)["lines"]
        rest = [(b["at"] - a["end"], a["speed"]) for a, b in zip(lines, lines[1:])]
        if name == "quynh_nhu":
            assert min(rest)[0] == pytest.approx(voice.GAP, abs=.01)
        else:  # nghỉ rõ ràng, và đọc nhanh lên thì nghỉ ngắn lại
            assert all(g >= voice.BREATH / v ** 3 - .01 for g, v in rest) and min(rest)[0] > 1.5 * voice.GAP


@pytest.mark.parametrize("name", ["ngoc_huyen", "be_miu"])  # hai công thức đoán độ dài khác nhau
def test_small_errors_do_not_pile_up(worker, place, name):
    """Lời dày liền 1 phút, câu nào cũng dài hơn dự đoán 10%: phải xếp lại cho kịp hình, không bỏ câu nào và không đọc lại."""
    p = film([seg(i, i * 1.6, i * 1.6 + 1.6, vi=f"Câu số {i:02} nói dài vừa đủ nhé") for i in range(1, 41)], duration=68., has_audio=False, name=name)
    worker.longer = 1.1
    plan = make(p, place, worker)
    lines = plan["lines"]
    assert plan["lost"] == [] and len(lines) == len(worker.read) == 40 and plan["late"] <= voice.LATE + .15
    assert plan["late"] == pytest.approx(max(x["at"] - x["id"] * 1.6 for x in lines), abs=.01)
    assert all(a["end"] + voice.GAP <= b["at"] + 1e-6 for a, b in zip(lines, lines[1:]))
    long = {f.stem: wave.open(str(f)).getnframes() / RATE for f in (place / "voice").glob("*.wav")}
    assert set(long) == {x["key"] for x in lines} and all(x["end"] - x["at"] == pytest.approx(long[x["key"]], abs=.002) for x in lines)
    assert make(p, place, worker)["lines"] == lines and len(worker.read) == 40  # chạy lại thì ra y hệt
    p["segments"][20]["vi"] = "Câu này vừa được sửa lại"
    plan = make(p, place, worker)
    assert plan["lost"] == [] and plan["late"] <= voice.LATE + .15 and voice.ready(p, place)
    assert len(worker.read) < 40 + 25  # chỉ đọc lại câu đó và những câu quanh nó phải đổi nhịp


def test_old_reading_that_dropped_lines_is_made_again(worker, place):
    p = film([seg(1, 1, 2, vi="a" * 100), seg(2, 2, 3, vi="b" * 100), seg(3, 3, 4)], has_audio=False)
    plan = make(p, place, worker)
    assert plan["lost"] == [3] and voice.ready(p, place)  # dày quá thì đành bỏ, vẫn coi là xong
    del plan["late"]  # bản do app hồi trước tạo
    f = place / "voice" / "plan.json"
    f.write_text(json.dumps(plan))
    assert not voice.ready(p, place)
    f.write_text(json.dumps({**plan, "lost": []}))
    assert voice.ready(p, place)


def test_faster_reading_takes_shorter_breaths():
    r = {"breath": voice.BREATH}
    assert voice._rest(r, 1) == voice.BREATH > voice._rest(r, 1.25) > voice._rest(r, 1.5) > voice.GAP
    assert voice._rest(r, 3) == voice.GAP == voice._rest({}, 1)  # không ngắn hơn mức thường; giọng khác giữ nguyên


def test_retuned_voice_is_read_again(worker, place, monkeypatch):
    """Sửa giọng nào thì chỉ video dùng giọng đó phải đọc lại."""
    films = {n: film([seg(1, 1, 2)], has_audio=False, name=n) for n in LOCAL}
    for name, p in films.items():
        (place / name).mkdir()
        make(p, place / name, worker)
    monkeypatch.setitem(config.SOFT, "ngoc_huyen", .9)
    assert [n for n, p in films.items() if not voice.ready(p, place / n)] == ["ngoc_huyen"]
    monkeypatch.setitem(config.MOODS["adam"], "vui", ({"gia_bao": 1}, 1))
    assert [n for n, p in films.items() if not voice.ready(p, place / n)] == ["ngoc_huyen", "adam"]
    worker.read.clear()
    make(films["ngoc_huyen"], place / "ngoc_huyen", worker)
    assert len(worker.read) == 1 and [*worker.how.values()][-1] == ({"ngoc_huyen": 1}, .9, False) and voice.ready(films["ngoc_huyen"], place / "ngoc_huyen")


def test_nothing_to_read_is_fine(worker, place):
    p = film([seg(1, 1, 2, vi="")], has_audio=False)
    assert make(p, place, worker)["lines"] == [] and voice.ready(p, place) and worker.read == []


def test_missing_model_is_fetched_by_one_process(worker, place):
    p = film([seg(1, 1, 2)], has_audio=False)
    make(p, place, worker)
    for f in (place / "voice").glob("*.wav"):
        f.unlink()
    tts_worker.model_dir(config.MODELS).rmdir()
    calls = []

    def spy(mod, args, rep, stop):
        calls.append(args[0])
        worker(mod, args, rep, stop)
    voice.make(p, place, spy, lambda *_: None, threading.Event())
    assert calls == ["length", "read"]


def test_cancel_keeps_finished_lines(worker, place):
    p, ev, n = film([seg(i, i * 3, i * 3 + 2, vi=f"Đây là câu thứ {i}") for i in range(1, 5)], has_audio=False), threading.Event(), []

    def slow(mod, args, rep, stop):
        if args[0] == "read":
            ev.set()
            time.sleep(.3)
        worker(mod, args, rep, stop)
    with pytest.raises(media.Cancelled):
        voice.make(p, place, slow, lambda *a: n.append(a), ev)
    assert not voice.ready(p, place)
    assert len(make(p, place, worker)["lines"]) == 4 and voice.ready(p, place)


# ---------- trộn tiếng ----------

def amp(x, hz, a, b, rate=48000):
    """Biên độ của tiếng tít tần số hz trong khoảng a–b giây."""
    x = x[int(a * rate):int(b * rate)]
    return 2 * abs((x * np.exp(-2j * np.pi * hz * np.arange(len(x)) / rate)).mean())


def sound(f):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-f", "f32le", "-ar", "48000", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32).reshape(-1, 2).T


LAYOUT = {"mono": "mono|c0=c0", "stereo": "stereo|c0=c0|c1=.5*c0", "5.1": "5.1|FL=c0|FR=c0|FC=c0|LFE=0*c0|BL=c0|BR=c0", "": ""}


@pytest.mark.parametrize("layout, cut", [("mono", False), ("stereo", True), ("5.1", False), ("", True)])
def test_mix_is_right_at_every_moment(worker, place, layout, cut):
    audio = ["-f", "lavfi", "-i", f"sine=440:d=10,volume=1.6,pan={LAYOUT[layout]}", "-c:a", "aac", "-b:a", "192k"] if layout else []
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=320x180:r=25:d=10", *audio, "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", str(place / "source.mp4")], check=True)
    info = media.probe(place / "source.mp4")
    p = {**film([seg(1, 2, 3, vi="Đây là câu đầu tiên."), seg(2, 7, 8, vi="Đây là câu thứ hai.")], cuts=[[4, 5]] if cut else [], volume=1.5, original=.25),
         "info": info, "style": db.DEFAULT_STYLE, "regions": []}
    assert info["has_audio"] == bool(layout)
    plan = make(p, place, worker)
    render.render(p, place, lambda *_: None, threading.Event())
    left, right = out = sound(place / "output.mp4")
    assert abs(len(left) / 48000 - (9 if cut else 10)) < .1 and np.abs(out).max() < .97
    assert not [f.name for f in place.iterdir() if f.name not in ("source.mp4", "output.mp4", "voice")]
    first, second = plan["lines"]
    assert first["at"] == 2 and second["at"] == (6 if cut else 7)
    loud = min(.2, max(.07, plan["level"] or .1)) * 2 ** .5 * 1.5  # biên độ giọng đọc trong bản trộn
    for line in (first, second):
        a, b = line["at"], line["end"]
        assert amp(left, 1500, a + .1, b - .1) == pytest.approx(loud, rel=.06) == pytest.approx(amp(right, 1500, a + .1, b - .1), rel=.06)
        assert amp(left, 1500, a - .5, a - .02) < .1 * loud and amp(left, 1500, b + .02, b + .5) < .1 * loud
    if layout:
        for ch, k in ((left, 1), (right, .5 if layout == "stereo" else 1)):
            assert amp(ch, 440, 1, 1.7) == pytest.approx(.2 * k, rel=.06) == pytest.approx(amp(ch, 440, second["end"] + .5, second["end"] + 1), rel=.06)
            assert amp(ch, 440, 2.05, first["end"] - .05) == pytest.approx(.05 * k, rel=.1)


def test_real_source_level_is_the_same_for_mono_and_stereo(tmp_path):
    got = []
    for n in ("mono|c0=c0", "stereo|c0=c0|c1=c0"):
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=440:d=3,volume=1.6,pan={n}", str(tmp_path / "a.wav")], check=True)
        got.append(voice.source_level(tmp_path / "a.wav"))
    assert got == pytest.approx([.1414] * 2, rel=.02)


# ---------- API, chuỗi việc ----------

PID = "0123456789ab"
ON = {**config.DEFAULT_VOICE, "on": True}


@pytest.fixture()
def one(client, place):
    db.create(PID, "Phim", "source.mp4", {"duration": 20., "has_audio": False, "width": 320, "height": 180})
    db.update(PID, status="ready", segments=[seg(1, 1, 3, vi="Đây là câu đầu tiên."), seg(2, 5, 7, vi="Đây là câu thứ hai.")])
    jobs.folder(PID).mkdir(parents=True)
    return client


def test_api(one, worker):
    url = f"/api/projects/{PID}"
    p = one.get(url).json()
    assert p["voice"] == config.DEFAULT_VOICE and p["voice_ready"] is False and p["voice_at"] == 0
    assert one.get(f"{url}/voice").json()["lines"] == [] and one.get(f"{url}/voice.m4a").status_code == 404
    assert one.patch(url, json={"voice": ON}).json() == {"stale": False, "voice_ready": False}
    for bad in ({"name": "ai đó"}, {"speed": 9}, {"volume": 0}, {"original": 2}, {"on": None}):
        assert one.patch(url, json={"voice": {**ON, **bad}}).status_code == 422, bad
    voice.make(db.get(PID), jobs.folder(PID), worker, lambda *_: None, threading.Event())
    p, plan = one.get(url).json(), one.get(f"{url}/voice").json()
    assert p["voice_ready"] and p["voice_at"] > 0 and [x["id"] for x in plan["lines"]] == [1, 2] and len(plan["quiet"]) == 2 and plan["fade"] == [.25, .45]
    assert one.get(f"{url}/voice.m4a", headers={"Range": "bytes=0-9"}).status_code == 206
    muted = [{**s, "mute": s["id"] == 2} for s in p["segments"]]
    assert one.patch(url, json={"segments": muted}).json()["voice_ready"] is False
    assert [r["id"] for r in voice.script(db.get(PID))[0]] == [1]
    assert one.post(f"{url}/voice").status_code == 200 and one.patch(url, json={"voice": ON}).status_code == 409
    assert "voice_ready" not in one.get(f"{url}/status").json()


def test_default_voice_for_new_videos(client):
    r = client.put("/api/settings", json={"voice": {**ON, "name": "adam"}}).json()
    assert r["voice"]["name"] == "adam" and [v["id"] for v in r["voices"]] == list(config.VOICES)
    assert db.create("a", "a", "", {})["voice"] == {**ON, "name": "adam"}
    assert client.put("/api/settings", json={"voice": {**ON, "name": "x"}}).status_code == 422


def test_voice_happens_between_translation_and_export(data, mock, monkeypatch, worker):
    config.update({"provider": "custom", "base_url": mock, "api_key": "test-key-123456", "model": "mock-a", "voice": ON})
    monkeypatch.setattr(jobs, "_worker_cmd", worker)
    done = []
    monkeypatch.setattr(render, "render", lambda p, *_: done.append(p["id"]))
    add("a")
    db.update("a", info={"duration": 60, "has_audio": False}, segments=[seg(i, i * 5, i * 5 + 3, vi="") for i in range(1, 6)])
    ev = threading.Event()
    go = lambda f, **k: f("a", jobs.Reporter("a"), ev, **k)
    assert go(jobs._translate, auto=True) == ("voice", {"auto": True})  # có thuyết minh thì đọc luôn, dù chưa bật tự xuất
    assert go(jobs._voice, auto=True) is None and len(worker.read) == 5
    config.update({"auto_render": True})
    assert go(jobs._voice, auto=True) == ("render", {}) and go(jobs._voice) is None  # tự bấm tạo giọng thì không tự xuất
    assert go(jobs._render) is None and done == ["a"]
    p = db.get("a")
    p["segments"][0]["vi"] = "Câu đã sửa"
    db.update("a", segments=p["segments"])
    assert go(jobs._render) == ("voice", {"export": True}) and done == ["a"]  # giọng đọc đã cũ: đọc lại rồi mới xuất
    config.update({"auto_render": False})
    assert go(jobs._voice, export=True) == ("render", {}) and go(jobs._render) is None and done == ["a", "a"]
    db.update("a", voice={**ON, "on": False}, segments=[seg(1, 1, 2)])
    assert go(jobs._render) is None and len(done) == 3


def test_queue_runs_voice_then_render(steps):  # noqa: F811
    steps("translate", then=("voice", {"auto": True}))
    steps("voice", then=("render", {}))
    steps("render")
    a = add("a")
    jobs.start("a", "translate", auto=True)
    until(lambda: a() == "ready")
    assert [r[1:] for r in steps.ran] == [("translate", {"auto": True}), ("voice", {"auto": True}), ("render", {})]


def test_database_from_before_voices(data):
    with db._conn() as c:
        c.execute("ALTER TABLE projects DROP COLUMN voice")
        c.execute("INSERT INTO projects(id,name,source,created,segments) VALUES('cu','Cũ','s.mp4',1,?)", (json.dumps([seg(1, 0, 1)]),))
    db.init()
    assert db.get("cu")["voice"] == config.DEFAULT_VOICE == db.list_all()[0]["voice"] and db.get("cu")["segments"] == [seg(1, 0, 1)]


def test_removed_voice_becomes_the_default(client):
    """Video và cài đặt cũ có thể còn dùng một giọng đã bỏ khỏi app."""
    config.update({"voice": {**ON, "name": "be_na", "speed": 1.3}})
    want = {**ON, "speed": 1.3}
    assert client.get("/api/settings").json()["voice"] == want == db.create("a", "a", "", {})["voice"] == db.list_all()[0]["voice"]
    assert client.patch("/api/projects/a", json={}).status_code == 404 and voice.recipe(db.get("a")["voice"]["name"])[2] == .94


# ---------- sắc thái ----------

STORY = ["Hôm ấy trời mưa.", "Bà mất.", "Ai ở ngoài cửa?", "Con về rồi!"]
CLOUD = {"id": "x", "kind": "openai", "name": "x", "base_url": "http://x", "api_key": "k", "model": "m"}


@pytest.fixture()
def director(data, monkeypatch):
    """LLM giả: trả lời director.say; director.asked là những lời nhắc đã nhận."""
    def ask(cfg, system, user, schema, stop):
        ask.asked.append(user)
        if isinstance(ask.say, Exception):
            raise ask.say
        return ask.say
    ask.asked, ask.say = [], {"buon": [2], "cang": [3], "vui": [4, 99, "x"], "noi": []}
    monkeypatch.setattr(llm, "ask_json", ask)
    monkeypatch.setattr(config, "active_llm", lambda s=None: CLOUD)
    return ask


def test_mood_of_every_line(director):
    director.say["noi"] = [1]
    assert mood.choose(STORY) == dict(zip(STORY, [["", True], ["buồn", False], ["căng", False], ["vui", False]]))
    assert director.asked == ["1. Hôm ấy trời mưa.\n2. Bà mất.\n3. Ai ở ngoài cửa?\n4. Con về rồi!"]
    assert set(mood.NAMES.values()) | {""} == set(config.MOODS["adam"])
    long = [f"Câu số {i}." for i in range(400)]
    director.asked.clear()
    got = mood.choose(long)
    assert len(director.asked) == 3 and len(got) == 400 and [i for i, t in enumerate(long) if got[t][0] == "buồn"] == [1, 151, 301]  # mỗi phần đánh số lại từ 1
    for bad in ({}, {"buon": None, "cang": "3", "vui": [1.5], "noi": {"1": 1}}):
        director.say = bad
        assert mood.choose(STORY) == {t: ["", False] for t in STORY}
    director.say = llm.LLMError("hết hạn mức")
    assert mood.choose(STORY) == {}


def test_no_director_means_punctuation(data):
    assert not config.llm_ready() and mood.choose(STORY) == {}
    assert [mood.guess(t) for t in ("Con về rồi!", "Không! Sao thế?", "Bà đi rồi…", "Thế là hết...", "Ông ấy đi.", "Ừ… được.")] == ["vui", "vui", "buồn", "buồn", "", ""]


def test_slow_director_is_not_waited_for(data, monkeypatch):
    """Mất mạng thì đọc theo dấu câu, không treo; còn người dùng bấm Dừng thì phải dừng hẳn."""
    def ask(cfg, system, user, schema, stop):
        while not stop.wait(.05):
            pass
        raise media.Cancelled()
    monkeypatch.setattr(llm, "ask_json", ask)
    monkeypatch.setattr(config, "active_llm", lambda s=None: CLOUD)
    monkeypatch.setattr(mood, "WAIT", .3)
    t = time.time()
    assert mood.choose(STORY, threading.Event()) == {} and time.time() - t < 2
    monkeypatch.setattr(mood, "WAIT", 60)
    ev = threading.Event()
    threading.Timer(.3, ev.set).start()
    with pytest.raises(media.Cancelled):
        mood.choose(STORY, ev)
    assert time.time() - t < 4


def test_unfinished_lines_run_into_the_next_one():
    say = lambda *items: [{"id": i, "start": a, "end": b, "text": t} for i, (a, b, t) in enumerate(items, 1)]
    text = lambda rows: [r["text"] for r in rows]
    more = {"Hôm sau.": ["", True], "Ông ra phố.": ["", False], "Vừa tới nơi.": ["căng", True], "Có người gọi.": ["vui", False], "Đứng lại!": ["", True], "Rồi thôi.": ["", True]}
    s = say((0, 1, "Hôm sau."), (1, 2, "Ông ra phố."), (2, 3, "Vừa tới nơi."), (3, 4, "Có người gọi."), (4, 5, "Đứng lại!"), (5, 6, "Hôm sau."), (9, 10, "Rồi thôi."))
    got = voice.direct([dict(r) for r in s], more, True)
    assert text(got) == ["Hôm sau, Ông ra phố.", "Vừa tới nơi,", "Có người gọi.", "Đứng lại!", "Hôm sau.", "Rồi thôi."]  # khác sắc thái thì chỉ treo giọng; câu cách xa, câu cuối phim thì đọc trọn
    assert got[0]["ids"] == [1, 2] and (got[0]["start"], got[0]["end"]) == (0, 2) and [r["mood"] for r in got[1:3]] == ["căng", "vui"]
    assert text(voice.direct([dict(r) for r in s], more, False))[1] == "Vừa tới nơi, Có người gọi."  # giọng không có sắc thái thì ghép luôn
    long = say(*[(i * 2, i * 2 + 2, f"Câu {i}.") for i in range(8)])
    assert [r["end"] - r["start"] for r in voice.direct(long, {f"Câu {i}.": ["", True] for i in range(8)}, True)] == [8, 8]


def test_storytellers_read_whole_sentences(worker, place, director):
    """Phụ đề dòng nào cũng viết hoa thì phải nhờ LLM mới biết dòng nào còn nói tiếp. Mã của bản đọc cũ không đổi vì việc này."""
    director.say = {"buon": [2], "cang": [], "vui": [], "noi": [1]}
    for name in ("ngoc_huyen", "adam", "quynh_nhu"):
        (place / name).mkdir()
        worker.read.clear()
        p = film([seg(1, 1, 2, vi="Sáng sớm hôm sau"), seg(2, 2, 4, vi="Chàng trai nấu ăn"), seg(3, 6, 7, vi="Ngon quá")], has_audio=False, name=name)
        stamp = voice._stamp(p, *voice.script(p))
        plan = make(p, place / name, worker)
        assert plan["stamp"] == stamp and voice.ready(p, place / name)
        assert sorted(worker.read) == sorted({"ngoc_huyen": ["Sáng sớm hôm sau, Chàng trai nấu ăn.", "Ngon quá."], "adam": ["Sáng sớm hôm sau,", "Chàng trai nấu ăn.", "Ngon quá."],
                                              "quynh_nhu": ["Sáng sớm hôm sau.", "Chàng trai nấu ăn.", "Ngon quá."]}[name])
    assert len(director.asked) == 2


def test_adam_reads_each_line_in_its_mood(worker, place, director):
    p = film([seg(i, i * 4, i * 4 + 3, vi=t) for i, t in enumerate(STORY, 1)], has_audio=False, name="adam", speed=1.2)
    lines, shades = make(p, place, worker)["lines"], config.MOODS["adam"]
    assert {t: h[0] for t, h in worker.how.items()} == {t: shades[m][0] for t, m in zip(STORY, ("", "buồn", "căng", "vui"))}
    assert [x["speed"] for x in lines] == [round(1.2 * shades[m][1], 3) for m in ("", "buồn", "căng", "vui")]
    p["segments"][0]["vi"] = "Hôm ấy trời nắng."
    director.say = {"buon": [1, 4], "cang": [], "vui": []}  # LLM đổi ý về câu cũ thì kệ, chỉ nghe nó về câu mới
    worker.read.clear()
    make(p, place, worker)
    assert worker.read == ["Hôm ấy trời nắng."] and worker.how["Hôm ấy trời nắng."][0] == shades["buồn"][0] and len(director.asked) == 2
    p["segments"][1].update(start=9, end=11)  # không có câu mới thì không hỏi nữa
    make(p, place, worker)
    assert len(director.asked) == 2 and voice.ready(p, place)


def test_adam_still_reads_when_the_director_is_away(worker, place, director):
    p = film([seg(i, i * 4, i * 4 + 3, vi=t) for i, t in enumerate(STORY, 1)], has_audio=False, name="adam")
    director.say = llm.LLMError("mất mạng")
    make(p, place, worker)
    assert [h[0] for h in worker.how.values()].count(config.MOODS["adam"][""][0]) == 3 and worker.how["Con về rồi!"][0] == config.MOODS["adam"]["vui"][0]
    make({**p, "voice": {**p["voice"], "name": "quynh_nhu"}}, place, worker)
    assert len(director.asked) == 1  # giọng không có sắc thái thì không hỏi


# ---------- Adam gốc của ElevenLabs ----------

GOOD = "sk_test_0123456789abcd"


@pytest.fixture(scope="session")
def mp3(tmp_path_factory):
    f = tmp_path_factory.mktemp("a") / "a.mp3"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=1500:d=2", "-ar", "44100", "-b:a", "128k", str(f)], check=True)
    return f.read_bytes()


@pytest.fixture()
def lab(data, mp3, monkeypatch):
    """Máy chủ ElevenLabs giả: mỗi câu là 2 giây tiếng tít. lab.fail: các lỗi trả về trước khi chạy đúng."""
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def send(self, code, body, kind="application/json"):
            body = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def go(self, ok):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or "{}")
            if self.headers["xi-api-key"] != GOOD:
                return self.send(401, {"detail": {"type": "authentication_error", "code": "invalid_api_key", "message": f"Invalid API key {self.headers['xi-api-key']}"}})
            if s.fail:
                return self.send(*s.fail.pop(0))
            ok(body)

        def do_GET(self):
            if self.path.startswith("/v2/voices?"):
                page = "next_page_token=p%262" in self.path
                return self.go(lambda _: self.send(200, {"voices": s.pages[page], "has_more": not page, "next_page_token": None if page else "p&2"}))
            assert self.path == "/v1/user/subscription"
            self.go(lambda _: self.send(200, {"tier": "free", "character_count": 1200, "character_limit": 10000}))

        def do_POST(self):
            vid = re.fullmatch(r"/v1/text-to-speech/(\w+)\?output_format=mp3_44100_128", self.path)[1]
            self.go(lambda body: (s.said.append({**body, "vid": vid}), self.send(200, mp3, "audio/mpeg")))

    s = ThreadingHTTPServer(("127.0.0.1", 0), H)
    s.said, s.fail = [], []
    s.pages = [[{"voice_id": ADAM, "name": "Adam", "category": "premade", "labels": {"gender": "male", "age": "middle_aged", "language": "en"}},
                {"voice_id": "../../etc", "name": "bậy"}],
               [{"voice_id": HOA, "name": " Hoa  kể chuyện ", "category": "professional", "labels": {"gender": "female", "age": "young"}, "verified_languages": [{"language": "vi"}]},
                {"voice_id": "x" * 20, "name": None, "labels": None, "verified_languages": None}]]
    threading.Thread(target=s.serve_forever, daemon=True).start()
    monkeypatch.setattr(eleven, "API", f"http://127.0.0.1:{s.server_port}")
    monkeypatch.setattr(media.Stop, "wait", lambda self, sec: time.sleep(.01) or self.is_set())  # khỏi đợi giữa hai lần thử
    yield s
    s.shutdown()


ADAM, HOA = "pNInz6obpgDQGcFmaJgB", "HoaKeChuyen123456789"


def origin(n=4, **v):
    return film([seg(i, i * 4, i * 4 + 3, vi=f"Đây là câu thứ {i}.") for i in range(1, n + 1)], duration=30., has_audio=False, **{"name": f"el_{HOA}", **v})


def no_worker(*_):
    raise AssertionError("giọng này không đọc trên máy")


def test_lab_voice_is_paid_for_once(lab, place, worker):
    config.update({"eleven_key": GOOD})
    p = origin(speed=1.25)
    plan = make(p, place, no_worker)
    assert voice.ready(p, place) and len(lab.said) == 4 and [x["at"] for x in plan["lines"]] == [4, 8, 12, 16]
    assert all(x["end"] - x["at"] == pytest.approx(2 / 1.25, abs=.12) for x in plan["lines"])  # tiếng tít 2 giây, đọc nhanh 1,25 lần
    second = next(b for b in lab.said if b["text"] == "Đây là câu thứ 2.")
    assert second["previous_text"] == "Đây là câu thứ 1." and second["next_text"].startswith("Đây là câu thứ 3.") and second["model_id"] == "eleven_v4" and second["language_code"] == "vi"
    assert "previous_text" not in next(b for b in lab.said if b["text"] == "Đây là câu thứ 1.")
    faster = {**p, "voice": {**p["voice"], "speed": 1.5}}
    make(faster, place, no_worker)
    make({**p, "voice": {**p["voice"], "name": "quynh_nhu"}}, place, worker)  # đổi sang giọng khác rồi quay lại
    assert len(worker.read) == 4 and make(p, place, no_worker)["lines"] == plan["lines"]
    assert len(lab.said) == 4  # đổi tốc độ, đổi giọng qua lại đều không tốn thêm lượt nào
    p["segments"][1]["vi"] = "Câu mới."
    make(p, place, no_worker)
    assert [b["text"] for b in lab.said[4:]] == ["Câu mới."] and len(list((place / "voice").glob("*.mp3"))) == 4


def test_lab_voice_retries_and_keeps_what_was_paid(lab, place):
    config.update({"eleven_key": GOOD})
    lab.fail = [(429, {"detail": {"type": "rate_limit_error", "code": "concurrent_limit_exceeded", "message": "x"}}), (500, b"oops")]
    assert len(make(origin(), place, no_worker)["lines"]) == 4 and len(lab.said) == 4
    p = origin(8)
    lab.fail = [(401, {"detail": {"status": "quota_exceeded", "message": f"0 credits left for {GOOD}"}})]
    with pytest.raises(media.MediaError, match="hết lượt đọc") as e:
        make(p, place, no_worker)
    assert GOOD not in str(e.value)
    make(p, place, no_worker)
    assert sorted(b["text"] for b in lab.said) == sorted(s["vi"] for s in p["segments"])  # câu đã đọc xong trước khi hỏng thì không đọc lại


def test_lab_voice_needs_a_key(lab, place):
    with pytest.raises(media.MediaError, match="cần API key"):
        make(origin(), place, no_worker)
    config.update({"eleven_key": "sai"})
    with pytest.raises(media.MediaError, match="API key ElevenLabs không đúng"):
        make(origin(), place, no_worker)
    assert lab.said == []


def test_eleven_key_is_checked_saved_and_never_returned(client, lab):
    put = lambda key: client.put("/api/eleven", json={"key": key})  # noqa: E731
    assert client.get("/api/settings").json()["eleven"] == {"has_key": False, "key_hint": ""}
    r = put("sk_sai_9999999999")
    assert r.status_code == 400 and "không đúng" in r.json()["detail"] and "sk_sai" not in r.text and not config.load()["eleven_key"]
    r = put(f" {GOOD} ")
    assert r.json()["note"] == "Key dùng được: gói free, còn 8.800 ký tự. Tìm thấy 3 giọng." and r.json()["eleven"] == {"has_key": True, "key_hint": "…abcd"}
    assert GOOD not in r.text + client.get("/api/settings").text and config.load()["eleven_key"] == GOOD and config.SETTINGS.stat().st_mode & 0o777 == 0o600
    assert client.put("/api/settings", json={"auto_render": True}).json()["eleven"]["has_key"]  # lưu cài đặt khác không làm mất key
    shut = (401, {"detail": {"status": "missing_permissions", "message": "x"}})
    lab.fail = [shut, shut]
    r = put(GOOD).json()
    assert r["note"].startswith("Đã lưu key") and "Voices (Read)" in r["note"] and r["eleven"]["has_key"] and not any(v.get("lab") for v in r["voices"])
    assert put("").json()["eleven"]["has_key"] is False and config.load()["eleven_key"] == ""


def test_every_voice_of_the_account_can_be_chosen(client, lab):
    r = client.put("/api/eleven", json={"key": GOOD}).json()
    assert [v for v in r["voices"] if v.get("lab")] == [
        {"id": f"el_{HOA}", "name": "Hoa kể chuyện", "sex": "nữ, trẻ, tiếng Việt, chuyên nghiệp", "lab": True},
        {"id": f"el_{ADAM}", "name": "Adam", "sex": "nam, trung niên, mặc định", "lab": True},
        {"id": "el_" + "x" * 20, "name": "Không tên", "sex": "", "lab": True}]
    pick = lambda name: client.put("/api/settings", json={"voice": {**config.DEFAULT_VOICE, "name": name}})  # noqa: E731
    assert pick(f"el_{HOA}").json()["voice"]["name"] == f"el_{HOA}"
    assert [pick(x).status_code for x in ("el_../../../etc/x", "el_", "khong_co")] == [422] * 3
    lab.pages = [[], lab.pages[1][:1]]
    assert len([v for v in client.post("/api/eleven/voices").json()["voices"] if v.get("lab")]) == 1
    lab.fail = [(401, {"detail": {"status": "missing_permissions", "message": "x"}})]
    r = client.post("/api/eleven/voices")
    assert r.status_code == 400 and "Voices (Read)" in r.json()["detail"] and len(config.load()["eleven_voices"]) == 1  # hỏng thì giữ danh sách cũ
    assert not any(v.get("lab") for v in client.put("/api/eleven", json={"key": ""}).json()["voices"])
    assert client.post("/api/eleven/voices").status_code == 400


def test_a_lab_voice_is_sampled_once(client, lab, mp3):
    url = f"/api/eleven/sample/el_{HOA}"
    assert client.post(url).status_code == 400 and client.get(url).status_code == 404  # chưa có key
    config.update({"eleven_key": GOOD})
    assert client.post(url).json() == {"url": url} and client.post(url).status_code == 200
    assert [(b["vid"], b["text"]) for b in lab.said] == [(HOA, eleven.HELLO)] and client.get(url).content == mp3
    assert client.post("/api/eleven/sample/adam").status_code == 404 and client.get("/api/eleven/sample/adam").status_code == 404
    lab.fail = [(402, {"detail": {"code": "paid_plan_required", "message": "Free users cannot use library voices"}})]
    r = client.post(f"/api/eleven/sample/el_{ADAM}")
    assert r.status_code == 400 and "không dùng được giọng này" in r.json()["detail"] and client.get(f"/api/eleven/sample/el_{ADAM}").status_code == 404


def test_each_lab_voice_reads_for_itself(lab, place):
    config.update({"eleven_key": GOOD})
    p = origin()
    make(p, place, no_worker)
    other = {**p, "voice": {**p["voice"], "name": f"el_{ADAM}"}}
    assert not voice.ready(other, place)
    make(other, place, no_worker)
    assert [b["vid"] for b in lab.said] == [HOA] * 4 + [ADAM] * 4 and voice.ready(other, place)
    lab.fail = [(400, {"detail": {"status": "voice_not_found", "message": "x"}})] * 2
    with pytest.raises(media.MediaError, match="không còn giọng này"):
        make(origin(5), place, no_worker)


def test_the_old_adam_choice_still_works():
    assert config.voice({"on": True, "name": "adam_goc"})["name"] == f"el_{ADAM}" and config.voice({"name": "el_/x"})["name"] == "ngoc_huyen"


# ---------- bộ đọc thật ----------

def test_numbers_become_words():
    t = tts_worker.spoken("Giá 5.000.000 đồng, giảm 30% từ 20/11.")
    assert not any(c.isdigit() for c in t) and "%" not in t and "<" not in t and "triệu" in t and "phần trăm" in t


@pytest.mark.parametrize("text, want", [
    ("Tôi mua iPhone 17 và MacBook.", "tôi mua iPhone mười bảy và MacBook."), ("Ai bảo AI giỏi hơn ai?", "ai bảo AI giỏi hơn ai?"), ("CEO chụp MRI ở TP.HCM.", "CEO chụp MRI ở thành phố hồ chí minh."),
    ("KHÔNG, ANH ƠI", "không, anh ơi"), ("nặng 2 kg", "nặng hai ki lô gam")])
def test_foreign_names_keep_their_spelling(text, want):
    assert tts_worker.spoken(text) == want  # "i phone", "a i", "c e o" thì mô hình đọc sai


def test_long_text_is_split_at_punctuation():
    text = ("Đây là một câu khá dài để thử, " * 20).strip()
    got = tts_worker.pieces(text)
    assert all(len(x) <= 240 and x.endswith(",") for x in got) and " ".join(got) == text
    assert "".join(tts_worker.pieces("a" * 600)) == "a" * 600 and tts_worker.pieces(" ") == []


def test_tidy_trims_silence_and_levels():
    x = np.concatenate([np.zeros(RATE), tone(300, 1, .4), np.zeros(RATE)]).astype(np.float32)
    y = tts_worker.tidy(x)
    assert 1 < len(y) / RATE < 1.12 and np.sqrt((y[RATE // 4:RATE // 2] ** 2).mean()) == pytest.approx(tts_worker.LOUD, rel=.02)
    assert len(tts_worker.tidy(np.zeros(RATE, np.float32))) == 0


def pitch(x):
    y = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    return np.argmax(y) * RATE / len(x)


@pytest.mark.parametrize("by", [.9, 1.1, 1.33, 1.8])
@pytest.mark.parametrize("hz", [110, 240, 420])
def test_stretch_keeps_pitch_and_shrink_raises_it(hz, by):
    x = tone(hz, 1.5, .1).astype(np.float32)
    y = tts_worker.stretch(x, by)
    mid = y[RATE // 10:-RATE // 10]
    assert len(y) == round(len(x) * by) and pitch(mid) == pytest.approx(hz, rel=.01)
    assert np.abs(mid).max() < .11 and np.sqrt((mid ** 2).mean()) == pytest.approx(.0707, rel=.03)  # chỗ nối không gợn, không hụt
    z = tts_worker.shrink(y, by)
    assert len(z) == pytest.approx(len(x), abs=1) and pitch(z[RATE // 10:-RATE // 10]) == pytest.approx(hz * by, rel=.01)


def test_stretch_and_shrink_edges():
    x = tone(200, .3, .1).astype(np.float32)
    assert tts_worker.stretch(x, 1) is x and tts_worker.shrink(x, 1) is x  # giọng người lớn đi qua y nguyên
    for n in (0, 1, 50):
        assert len(tts_worker.stretch(x[:n], 1.5)) == round(n * 1.5) and len(tts_worker.shrink(x[:n], 1.3)) == round(n / 1.3)


def test_model_never_reads_too_slow_or_too_fast():
    for up in (1, 1.33, *config.SOFT.values()):
        for v in (.8, 1.1, 1.8, voice.TOP + .05):
            assert tts_worker.CALM <= tts_worker.calm(v, up) <= tts_worker.RUSH
    assert tts_worker.calm(voice.TOP + .05) == voice.TOP + .05  # giọng thường không bao giờ phải rút tiếng


def test_every_voice_takes_about_as_long():
    for name in LOCAL:
        for v in (1.1, 1.5, 1.8):
            assert voice._len(3, v, name) == pytest.approx(voice._len(3, v), abs=.3)  # cùng tốc độ thì giọng nào cũng đọc lâu như nhau


def vowel(f0, tubes, sec=1.):
    """Nguyên âm giả: các hài của f0 to nhỏ theo cộng hưởng ở các tần số tubes."""
    f = np.arange(f0, 6000, f0)
    amp = sum(1 / (1 + ((f - c) / 120) ** 2) for c in tubes) + .01
    return .05 * (np.sin(2 * np.pi * f[:, None] * np.arange(int(sec * RATE)) / RATE) * amp[:, None]).sum(0).astype(np.float32)


def test_soften_lowers_pitch_but_not_the_vocal_tract():
    def peak(x, lo, hi):  # tâm của cụm cộng hưởng trong khoảng lo-hi
        y, f = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2, np.fft.rfftfreq(len(x), 1 / RATE)
        on = (f > lo) & (f < hi)
        return (f[on] * y[on]).sum() / y[on].sum()
    x = vowel(150, (600, 3000))
    low = tts_worker.shrink(x, .85)
    y = tts_worker.soften(low, .85)
    n = pitch(y) / (150 * .85)  # hài to nhất vẫn là bội số của cao độ đã hạ
    assert len(y) == len(low) and n == pytest.approx(round(n), abs=.01)
    assert peak(low, 2000, 4000) < 2650 and peak(y, 2000, 4000) == pytest.approx(peak(x, 2000, 4000), rel=.05)
    assert np.isfinite(y).all() and np.abs(y).max() < 1


def test_soften_warms_and_survives_edges():
    noise = np.random.default_rng(1).standard_normal(RATE).astype(np.float32) * .05
    a, b = (np.abs(np.fft.rfft(z)) ** 2 for z in (noise, tts_worker.soften(noise, .94)))
    db = lambda lo, hi: 10 * np.log10(b[lo:hi].sum() / a[lo:hi].sum())  # noqa: E731 (1 giây tiếng nên mỗi ô phổ là 1 Hz)
    assert db(100, 300) == pytest.approx(1.5, abs=.8) and db(1000, 2500) == pytest.approx(-4.4, abs=.8) and db(10000, 15000) == pytest.approx(0, abs=.8)
    for n in (0, 1, 50, 3000):
        assert len(tts_worker.soften(noise[:n], .94)) == n
    assert not tts_worker.soften(np.zeros(5000, np.float32), .94).any()


def test_firm_tone_is_clear_not_hissy():
    noise = np.random.default_rng(1).standard_normal(RATE).astype(np.float32) * .05
    a, b = (np.abs(np.fft.rfft(z)) ** 2 for z in (noise, tts_worker.tone(noise, tts_worker.FIRM)))
    db = lambda lo, hi: 10 * np.log10(b[lo:hi].sum() / a[lo:hi].sum())  # noqa: E731
    assert db(340, 360) == pytest.approx(-2, abs=.3) and db(1400, 1600) == pytest.approx(3, abs=.3) and db(2900, 3100) == pytest.approx(.5, abs=.3) and max(tts_worker.FIRM, key=lambda x: x[1])[1] <= 6
    assert len(tts_worker.tone(noise[:0], tts_worker.FIRM)) == 0 and len(tts_worker.tone(noise[:99], tts_worker.FIRM)) == 99


class Fake(tts_worker.Reader):
    """Mô hình giả: mỗi chữ là 0,2 giây tiếng, sau dấu phẩy lặng 0,2 giây, hết câu lặng 0,4 giây. Mấy lần đọc đầu (bad) thì đọc chữ thứ word hai lần (times=0: nuốt mất)."""
    def __init__(self, gap=.4, bad=0, word=0, times=2):
        self.gap, self.bad, self.word, self.times, self.said, self.pace = gap, bad, word, times, [], []

    def _letters(self, text):
        return text

    def _sec(self, text, voice):
        return sum(.2 + self.rest(w) for w in text.split())

    def rest(self, w):
        return self.gap if w[-1] in ".!?…:" else .2 if w[-1] == "," else 0

    def _wave(self, text, voice, speed, seed):
        self.said.append(text)
        self.pace.append(round(speed, 2))
        out, path, at = [], [], 0
        for i, w in enumerate(text.split()):
            for _ in range(self.times if i == self.word and seed <= self.bad else 1):
                out.append(tone(300, .2, .3))
                path += [at, at + len(w) - 1]
            out.append(np.zeros(int(RATE * self.rest(w))))
            at += len(w) + 1
        return np.concatenate(out).astype(np.float32), path


def test_short_lines_are_read_before_a_long_sentence():
    """Ngọc Huyền đọc câu ngắn liền với một câu dài cho đúng giọng, và câu dài đó không được lọt vào video."""
    low = config.SOFT["ngoc_huyen"]
    for text, sec, said in (("Mẹ ơi, về nhà thôi!", 1.2, "mẹ ơi, về nhà thôi!"), ("Vì sợ tốn tiền,", .8, "vì sợ tốn tiền:"), ("Vâng.", .2, "vâng.")):
        r = Fake()
        x = r.read(text, {"a": 1}, 1.25, low)
        assert r.said == [f"{said} {tts_worker.TAIL}"] and len(x) / RATE == pytest.approx(sec / low, abs=.12), text
        assert r.pace == [round(1.25 / low * (.85 if len(text.split()) < 4 else 1), 2)]
    long = "Một hai ba bốn năm sáu bảy tám chín."
    for reader, text, up, said in ((Fake(), long, low, long.lower()), (Fake(), "Vâng.", 1, "vâng."), (Fake(), "Vâng.", 1.2, "vâng."), (Fake(gap=.02), "Vâng ạ.", low, "vâng ạ.")):
        reader.read(text, {"a": 1}, 1.25, up)
        assert reader.said[-1] == said  # câu dài, giọng khác, hoặc không thấy chỗ cắt thì đọc một mình như thường
    assert tts_worker.ALONE <= 9 < len(tts_worker.TAIL.split()) and "," not in tts_worker.TAIL


def test_repeated_word_is_read_again():
    """Mô hình thỉnh thoảng đọc lặp một tiếng ("sách giáo khoa khoa"): phải nhận ra và đọc lại, giọng nào cũng vậy."""
    assert tts_worker.twice([0, 2, 5, 5, 3, 6]) and not tts_worker.twice([0, 2, 5, 4, 6]) and not tts_worker.twice([])
    low, tail = config.SOFT["ngoc_huyen"], len(tts_worker.TAIL.split())
    for text, up in (("Mẹ ơi, về nhà thôi!", low), ("Mẹ ơi, về nhà thôi!", 1), ("Một hai ba bốn năm sáu bảy tám chín.", low)):
        right = len(Fake().read(text, {"a": 1}, 1.25, up))
        for bad, times in ((0, 1), (1, 2), (3, 4)):
            r = Fake(bad=bad, word=1)
            assert len(r.read(text, {"a": 1}, 1.25, up)) == right and len(r.said) == times, (text, up, bad)
        assert len(Fake(bad=99, word=1).read(text, {"a": 1}, 1.25, up)) > right  # lần nào cũng lặp thì thà lặp còn hơn mất câu
    r = Fake(bad=99, word=5 + tail - 3)  # lặp ở phần sẽ bị cắt bỏ thì kệ
    r.read("Mẹ ơi, về nhà thôi!", {"a": 1}, 1.25, low)
    assert len(r.said) == 1


REAL = tts_worker.model_dir(config.MODELS)


@pytest.mark.skipif(not REAL.exists(), reason="chưa tải giọng đọc")
def test_real_voice_speaks(tmp_path):
    hello, kid, sad = "Xin chào, hôm nay trời đẹp quá.", config.KIDS["be_miu"], config.MOODS["adam"]["buồn"][0]
    todo = [{"key": "a", "text": hello, "voice": {"quynh_nhu": 1}, "speed": 1.1, "up": 1}, {"key": "b", "text": "Vâng.", "voice": {"quynh_nhu": 1}, "speed": 1.1, "up": 1},
            {"key": "c", "text": hello, "voice": kid[0], "speed": 1.1, "up": kid[1]}, {"key": "d", "text": "Vâng.", "voice": kid[0], "speed": 1.6, "up": kid[1]},
            {"key": "e", "text": hello, "voice": {"ngoc_huyen": 1}, "speed": 1.1, "up": config.SOFT["ngoc_huyen"]}, {"key": "f", "text": hello, "voice": sad, "speed": 1.1, "up": 1, "firm": True}]
    (tmp_path / "t.json").write_text(json.dumps(todo), "utf-8")
    for mode, out in (("length", tmp_path / "o.json"), ("read", tmp_path)):
        subprocess.run([sys.executable, "-m", "app.tts_worker", mode, str(tmp_path / "t.json"), str(out), str(REAL.parent)], check=True, cwd=config.ROOT, capture_output=True)
    want = json.loads((tmp_path / "o.json").read_text())
    for r in todo:
        x = voice._pcm(tmp_path / f"{r['key']}.wav")
        assert np.abs(x).max() > .1 and .1 < len(x) / RATE < want[r["key"]] + .4
    for k, name in (("a", "quynh_nhu"), ("c", "be_miu"), ("e", "ngoc_huyen"), ("f", "adam")):
        assert abs(len(voice._pcm(tmp_path / f"{k}.wav")) / RATE - voice._len(want[k], 1.1, name)) < .4


def test_swallowed_word_is_read_again():
    """Mô hình thỉnh thoảng nuốt một tiếng ("cháu gái bà lớn" thành "cháu gái lớn"): phải nhận ra và đọc lại."""
    text = "một ở - hai."
    assert not tts_worker.skipped([0, 2, 4, 8], text) and tts_worker.skipped([0, 2, 8], text) and tts_worker.skipped([], text) and not tts_worker.skipped([], "- 1.")
    for up in (config.SOFT["ngoc_huyen"], 1):
        r, right = Fake(bad=2, word=1, times=0), Fake()
        assert len(r.read("Cháu gái bà lớn rồi.", {"a": 1}, 1.25, up)) == len(right.read("Cháu gái bà lớn rồi.", {"a": 1}, 1.25, up)) and len(r.said) == 3
