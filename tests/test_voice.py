"""Thuyết minh: chọn câu, xếp giờ, đọc lại đúng câu đã sửa, trộn tiếng, chuỗi việc."""
import json
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path

import numpy as np
import pytest

from app import config, db, jobs, media, render, tts_worker, voice
from tests.conftest import seg
from tests.test_app import add, steps, until  # noqa: F401 (steps là fixture)

RATE = voice.RATE


def film(segments, duration=20., cuts=(), has_audio=True, **v):
    return {"info": {"duration": duration, "has_audio": has_audio}, "source": "source.mp4", "cuts": list(cuts), "segments": segments,
            "voice": {**config.DEFAULT_VOICE, "on": True, **v}}


# ---------- câu để đọc ----------

@pytest.mark.parametrize("text, want", [
    ("Xin chào", "Xin chào"), ("(cười) Đi thôi!", "Đi thôi!"), ("[tiếng cửa]", ""), ("♪ la la la ♪", ""), ("- Ai đó?\n- Tôi đây", "Ai đó? Tôi đây"),
    ("Hôm nay trời đẹp\nmình đi chơi", "Hôm nay trời đẹp, mình đi chơi"), ("……", ""), ("李明 Lý Minh", "Lý Minh"), ("30%", "30%"), ("  a \n b ", "a, b")])
def test_only_spoken_words_are_read(text, want):
    assert voice.clean(text) == want


def test_script_skips_and_shifts():
    s = [seg(1, 1, 2, vi="Câu một"), seg(2, 2.2, 3, vi="câu một nối tiếp"), seg(3, 5, 6, vi="Bị cắt"), seg(4, 9, 10, vi="Lặp"), seg(5, 10, 11, vi="Lặp"),
         {**seg(6, 12, 13, vi="Không đọc"), "mute": True}, seg(7, 14, 15, vi=" "), seg(8, 16, 17, vi="Hết!")]
    rows, total = voice.script(film(s, cuts=[[4, 7]]))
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
    """Bộ đọc giả: 15 chữ mỗi giây, mỗi câu là một tiếng tít 1500 Hz. worker.read là những câu đã phải đọc."""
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
            run.how = r["voice"], r["up"]
            with wave.open(str(Path(out) / f"{r['key']}.wav"), "wb") as w:
                w.setparams((1, 2, RATE, 0, "NONE", ""))
                w.writeframes((tone(1500, voice._len(len(r["text"]) / 15, r["speed"], r["up"]), .0707) * 32767).astype("<i2").tobytes())
        rep(1, "Đang đọc")
    run.read, run.measured = [], []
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
    for k, v in (("speed", 1.3), ("name", "gia_bao")):
        assert not voice.ready({**p, "voice": {**p["voice"], k: v}}, place)


@pytest.mark.parametrize("name", config.VOICES)
def test_every_voice_has_a_recipe_and_a_sample(worker, place, name):
    make(film([seg(1, 1, 2)], has_audio=False, name=name), place, worker)
    mix, up = worker.how
    assert set(mix) <= set(config.VOICES) - set(config.KIDS) and sum(mix.values()) == pytest.approx(1)
    assert 1.1 <= up <= 1.4 if name in config.KIDS else (mix, up) == ({name: 1}, 1)
    assert (config.ROOT / "frontend" / "public" / "giong" / f"{name}.m4a").stat().st_size > 20000


def test_voices_made_before_kids_are_still_valid():
    """Đổi cách tính hai mã này là mọi video đã có giọng đọc phải đọc lại từ đầu."""
    p = film([seg(1, 1, 2, vi="Câu một")], name="quynh_nhu", speed=1.2)
    assert voice._stamp(p, *voice.script(p)) == "8a083da1744dbaa3" and voice._hash("Câu một.", "quynh_nhu", 1.2) == "97036fe7a5e8124a"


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
    r = client.put("/api/settings", json={"voice": {**ON, "name": "gia_bao"}}).json()
    assert r["voice"]["name"] == "gia_bao" and {v["id"] for v in r["voices"]} == set(config.VOICES)
    assert db.create("a", "a", "", {})["voice"] == {**ON, "name": "gia_bao"}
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


# ---------- bộ đọc thật ----------

def test_numbers_become_words():
    t = tts_worker.spoken("Giá 5.000.000 đồng, giảm 30% từ 20/11.")
    assert not any(c.isdigit() for c in t) and "%" not in t and "<" not in t and "triệu" in t and "phần trăm" in t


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


@pytest.mark.parametrize("by", [1.1, 1.33, 1.8])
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


def test_kid_lines_take_as_long_as_promised():
    for v in (1.1, 1.5, 1.8):
        assert voice._len(3, v, 1.33) == pytest.approx(voice._len(3, v), abs=.3)  # cùng tốc độ thì trẻ con và người lớn đọc lâu như nhau


REAL = tts_worker.model_dir(config.MODELS)


@pytest.mark.skipif(not REAL.exists(), reason="chưa tải giọng đọc")
def test_real_voice_speaks(tmp_path):
    hello, kid = "Xin chào, hôm nay trời đẹp quá.", config.KIDS["be_na"]
    todo = [{"key": "a", "text": hello, "voice": {"ngoc_huyen": 1}, "speed": 1.1, "up": 1}, {"key": "b", "text": "Vâng.", "voice": {"gia_bao": 1}, "speed": 1.1, "up": 1},
            {"key": "c", "text": hello, "voice": kid[0], "speed": 1.1, "up": kid[1]}, {"key": "d", "text": "Vâng.", "voice": kid[0], "speed": 1.6, "up": kid[1]}]
    (tmp_path / "t.json").write_text(json.dumps(todo), "utf-8")
    for mode, out in (("length", tmp_path / "o.json"), ("read", tmp_path)):
        subprocess.run([sys.executable, "-m", "app.tts_worker", mode, str(tmp_path / "t.json"), str(out), str(REAL.parent)], check=True, cwd=config.ROOT, capture_output=True)
    want = json.loads((tmp_path / "o.json").read_text())
    for r in todo:
        x = voice._pcm(tmp_path / f"{r['key']}.wav")
        assert np.abs(x).max() > .1 and .1 < len(x) / RATE < want[r["key"]] + .4
    for k, up in (("a", 1), ("c", kid[1])):
        assert abs(len(voice._pcm(tmp_path / f"{k}.wav")) / RATE - voice._len(want[k], 1.1, up)) < .4
