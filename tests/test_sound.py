"""Tốc độ của video và nhạc nền: xuất ra đúng giờ, đúng độ to; kho nhạc."""
import json
import sqlite3
import subprocess
import threading
import time
import wave

import cv2
import numpy as np
import pytest

from app import config, db, fetch, jobs, media, music, render, voice
from tests.conftest import seg
from tests.test_voice import PID, RATE, amp, film, make, one, place, rows, sound, tone, worker  # noqa: F401 (có cả fixture)


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


def beeps(d, sec=12, extra=(), audio=True):
    """Video 25 hình/giây sáng dần theo giờ (8 nấc mỗi giây), giây lẻ nào cũng có tiếng tít 440 Hz dài 0,2 giây."""
    snd = ["-f", "lavfi", "-i", f"aevalsrc='.4*sin(2*PI*440*t)*between(mod(t,2),1,1.2)':s=44100:d={sec},pan=stereo|c0=c0|c1=c0", "-c:a", "aac", "-b:a", "192k"] if audio else []
    ff("-f", "lavfi", "-i", f"color=black:s=320x180:r=25:d={sec}", *snd, "-vf", "geq=lum='floor(N/25*8)*2+20':cb=128:cr=128", "-c:v", "libx264", "-preset", "ultrafast",
       "-qp", 4, "-pix_fmt", "yuv420p", *extra, d / "source.mp4")
    return media.probe(d / "source.mp4")


def film2(info, segments=(), on=False, tune=None, **k):
    """tune: cài đặt nhạc nền muốn đổi so với mặc định."""
    return {**film(list(segments), on=on, **k), "info": info, "style": db.DEFAULT_STYLE, "regions": [], "music": {**config.DEFAULT_MUSIC, **(tune or {})}}


def starts(x, hz=440, rate=48000):
    """Các lúc tiếng tít bắt đầu."""
    n = rate // 200
    level = np.array([amp(x, hz, i * n / rate, (i + 4) * n / rate) for i in range(len(x) // n - 4)])
    on = level > level.max() / 2
    return [round(i * n / rate + .01, 3) for i in np.flatnonzero(on[1:] & ~on[:-1])]


# ---------- tốc độ ----------

def test_times_follow_cuts_and_speed():
    assert [render.shift(t, [[1, 2], [5, 8]], .5) for t in (0, 1.5, 3, 6, 10)] == [0, 2, 4, 8, 12]
    out = render.shift_segments([seg(1, 1.1, 1.9), seg(2, 4, 9)], [[1, 2]], 2)
    assert [(s["id"], s["start"], s["end"]) for s in out] == [(2, 1.5, 4)]
    assert type(render.shift(1, [])) is int  # tốc độ 1 thì không đổi gì, kẻo mã của mọi giọng đọc cũ sẽ khác đi


@pytest.mark.parametrize("rate, cut, fps", [(.8, False, 40), (.95, True, 23.75), (1.25, True, 31.25), (.5, False, 25), (2, False, 50)])
def test_export_speed(place, rate, cut, fps):
    p = film2(beeps(place), rate=rate, cuts=[[4, 6]] if cut else [])
    render.render(p, place, lambda *_: None, threading.Event())
    out, sec = media.probe(place / "output.mp4"), (10 if cut else 12) / rate
    assert abs(out["duration"] - sec) < .1 and out["fps"] == pytest.approx(fps, rel=.01) and 23 <= out["fps"] <= 60
    times = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "packet=pts_time", "-of", "csv=p=0", str(place / "output.mp4")], capture_output=True, text=True).stdout.split()
    gaps = np.diff(sorted(float(t.strip(",")) for t in times))
    assert gaps.max() - gaps.min() < .002  # hình nào cũng hiện lâu như nhau
    x = sound(place / "output.mp4")[0]
    want = [render.shift(t, [[4, 6]] if cut else [], rate) for t in ((1, 3, 7, 9, 11) if cut else (1, 3, 5, 7, 9, 11))]
    assert starts(x) == pytest.approx(want, abs=.03 if rate > .6 else .045)  # vẫn đúng 440 Hz: nhanh chậm mà không đổi cao độ
    v = cv2.VideoCapture(str(place / "output.mp4"))
    for t in np.arange(.4, sec - .3, .7):  # hình đúng giờ
        v.set(cv2.CAP_PROP_POS_FRAMES, round(t * out["fps"]))
        src, seen = t * rate + (2 if cut and t * rate >= 4 else 0), v.read()[1].mean() * 219 / 255 - 4
        low, high = ((np.floor(src * 25) + k) / 25 * 8 // 1 * 2 for k in (-1, 1))  # sớm muộn không quá một hình
        assert low - 1 <= seen <= high + 1, t


def test_speed_works_without_sound_and_leaves_single_frames_alone(client, place):
    info = beeps(place, 6, audio=False)
    render.render(film2(info, rate=.8), place, lambda *_: None, threading.Event())
    out = media.probe(place / "output.mp4")
    assert abs(out["duration"] - 7.5) < .1 and not out["has_audio"]
    for rate in (1, .5):
        render.preview(film2(info, rate=rate), place, 3, place / "k.jpg")
        assert cv2.imread(str(place / "k.jpg")).mean() == pytest.approx((24 * 2 + 4) * 255 / 219, abs=3)
    db.create(PID, "Phim", "source.mp4", {"duration": 6., "has_audio": False, "width": 320, "height": 180})
    db.update(PID, status="ready", segments=[seg(1, 1, 3)], rate=.5)
    assert "00:00:02,000 --> 00:00:06,000" in client.get(f"/api/projects/{PID}/srt").text


def test_slower_video_lets_the_narrator_breathe():
    def ask(rs, total, rate=1.):
        return voice.calm(rs, total, 1.1, "quynh_nhu", rate)
    dense = rows(*[(i * 2, 2.8) for i in range(40)])
    r, wide = ask(dense, 80), lambda r: [{**x, "start": x["start"] / r} for x in dense]
    rushed = lambda r: sum(v >= voice.RUSH for v in voice.pace(wide(r), 80 / r, 1.1, "quynh_nhu"))
    assert .7 < r < 1 and rushed(r) <= 2 < rushed(r + .05)  # vừa đúng tốc độ nhanh nhất mà không phải đọc vội
    assert ask(rows((1, 1), (10, 2)), 30) == 1 and ask(rows((1, 1), (10, 2)), 30, 1.5) == 1.5
    assert ask(wide(r), 80 / r, r) == r and ask(rows(*[(i * .5, 5) for i in range(40)]), 20) == .7 and ask(dense, 80, .5) == .5


def test_speed_makes_the_narration_out_of_date(one, worker):
    p = db.get(PID)
    voice.make(p, jobs.folder(PID), worker, lambda *_: None, media.Stop())
    get = lambda: one.get(f"/api/projects/{PID}").json()
    db.update(PID, voice={**p["voice"], "on": True})
    assert get()["voice_ready"] and get()["rate"] == 1
    assert one.patch(f"/api/projects/{PID}", json={"rate": .8}).json()["voice_ready"] is False and get()["rate"] == .8
    voice.make(db.get(PID), jobs.folder(PID), worker, lambda *_: None, media.Stop())
    plan = one.get(f"/api/projects/{PID}/voice").json()
    assert get()["voice_ready"] and [x["at"] for x in plan["lines"]] == [1.25, 6.25] and plan["rate"] == .8 == plan["calm"]
    assert one.patch(f"/api/projects/{PID}", json={"rate": 1}).json()["voice_ready"] is False
    assert [one.patch(f"/api/projects/{PID}", json={"rate": r}).status_code for r in (.4, 2.1, "nan")] == [422] * 3


# ---------- trộn nhạc ----------

@pytest.fixture()
def tune(data):
    """Bản nhạc 7 giây: một tiếng 2500 Hz ở đúng độ to chung, đầu cuối khớp nhau."""
    (config.DATA / "music").mkdir()
    ff("-f", "lavfi", "-i", f"aevalsrc='{music.LEVEL * 2 ** .5}*sin(2*PI*2500*t)':s=48000:d=7,pan=stereo|c0=c0|c1=c0", "-c:a", "aac", "-b:a", "192k", config.DATA / "music" / "thu.m4a")
    return db.add_tune("thu", "Thử")["id"]


@pytest.mark.parametrize("voiced, audio, rate, cut", [(False, True, 1, False), (False, False, 1, False), (True, True, .8, True), (True, False, 1.25, False)])
def test_music_is_right_at_every_moment(worker, place, tune, voiced, audio, rate, cut):
    info = beeps(place, audio=audio)
    p = film2(info, [seg(1, 2, 3, vi="Đây là câu đầu tiên."), seg(2, 7, 8, vi="Đây là câu thứ hai.")], on=voiced, rate=rate, cuts=[[4, 6]] if cut else [],
              tune={"on": True, "track": tune, "volume": .5, "source": .5})
    plan = make(p, place, worker) if voiced else {}
    render.render(p, place, lambda *_: None, threading.Event())
    assert not [f.name for f in place.iterdir() if f.name not in ("source.mp4", "output.mp4", "voice")]
    total, (x, right) = (10 if cut else 12) / rate, sound(place / "output.mp4")
    assert abs(len(x) / 48000 - total) < .1 and max(np.abs(x).max(), np.abs(right).max()) < .97
    want = .5 * 2 ** .5 * (render.voice_level(plan["level"]) if voiced else .14)  # một nửa độ to của giọng đọc
    got = [amp(x, 2500, t, t + .2) for t in np.arange(1.1, total - 3.2, .1)]
    assert got == pytest.approx([want] * len(got), rel=.08)  # đều cả ở chỗ nối vòng
    assert amp(x, 2500, 0, .1) < .15 * want and amp(x, 2500, total - .2, total - .05) < .1 * want
    assert amp(x, 2500, total - 1.6, total - 1.4) == pytest.approx(want / 2, rel=.12)
    if audio:
        tits = [render.shift(t, [[4, 6]] if cut else [], rate) for t in (1, 9)]
        assert [amp(x, 440, t + .05, t + .15) for t in tits] == pytest.approx([.2, .2], rel=.1)  # tiếng gốc còn một nửa
    if voiced:
        a, b = plan["lines"][1]["at"], plan["lines"][1]["end"]
        assert a == render.shift(7, [[4, 6]] if cut else [], rate) and amp(x, 1500, a + .1, b - .1) == pytest.approx(want * 2, rel=.08)


def test_source_volume_alone(place):
    p = film2(beeps(place, 4), tune={"source": .25})
    render.render(p, place, lambda *_: None, threading.Event())
    assert amp(sound(place / "output.mp4")[0], 440, 1.05, 1.15) == pytest.approx(.1, rel=.08)


def test_missing_tune_is_reported(place):
    with pytest.raises(media.MediaError, match="bản khác"):
        render.render(film2(beeps(place, 2), tune={"on": True, "track": "mat"}), place, lambda *_: None, threading.Event())
    assert [f.name for f in place.iterdir()] == ["source.mp4"]


def test_long_tune_is_cut_and_short_one_is_repeated(tune, place):
    for total in (2.5, 6.9, 7, 31.3):
        music.fill(tune, place / "o.raw", total)
        x = np.fromfile(place / "o.raw", "<i2").reshape(-1, 2)
        assert len(x) == round(total * 48000) and np.abs(np.diff(x[:, 0].astype(int))).max() < 1700, total  # không có tiếng nổ ở chỗ nối
        assert [f.name for f in place.iterdir()] == ["o.raw"]


def test_repeats_carry_on_from_where_the_seam_ends(data, place):
    """Trang sửa cũng tính theo đúng quy luật này để nghe thử: giây t của video là giây t % (dài - đoạn nối) của bản nhạc."""
    (config.DATA / "music").mkdir()
    ff("-f", "lavfi", "-i", "aevalsrc='.2*sin(2*PI*(500+300*floor(t))*t)':s=48000:d=8,pan=stereo|c0=c0|c1=c0", "-c:a", "aac", "-b:a", "192k", config.DATA / "music" / "bac.m4a")  # mỗi giây một nốt
    music.fill("bac", place / "o.raw", 24)
    x = np.fromfile(place / "o.raw", "<i2").reshape(-1, 2)[:, 0] / 32768
    for t in (1.5, 4.5, 8.5, 10.5, 11.5, 15.5, 17.5, 21.5, 23.5):
        note = int(t % 6)
        assert note >= 2 or t < 6  # hai giây đầu mỗi vòng là chỗ nối
        assert amp(x, 500 + 300 * note, t - .3, t + .3) == pytest.approx(.2, rel=.1), t


# ---------- kho nhạc ----------

def loudness(f):
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-af", "ebur128=metadata=1,ametadata=print:key=lavfi.r128.I:file=-", "-f", "null", "-"], capture_output=True, text=True).stdout
    return float(out.strip().rpartition("=")[2])


def test_ready_made_tunes():
    note = (config.TUNES / "NGUON.md").read_text("utf-8")
    assert {f.stem for f in config.TUNES.glob("*.m4a")} == set(config.MUSIC) and config.DEFAULT_MUSIC["track"] in config.MUSIC
    assert all(f"`{i}.m4a`" in note and abs(loudness(config.tune(i)) + 20) < .5 for i in config.MUSIC)


@pytest.mark.parametrize("gain", [.02, .9])
def test_added_music_is_trimmed_and_levelled(data, tmp_path, gain):
    rng = np.random.default_rng(1)
    x = np.convolve(rng.standard_normal(RATE * 20), np.ones(20) / 4.5, "same") * .25 * gain  # tiếng rì rào trầm: nén AAC không làm mất phần nào
    x[:RATE * 10] /= 4  # nửa đầu nhỏ hơn hẳn
    x = np.concatenate([np.zeros(RATE * 2), x, np.zeros(RATE * 3)])
    with wave.open(str(tmp_path / "a.wav"), "wb") as w:
        w.setparams((1, 2, RATE, 0, "NONE", ""))
        w.writeframes((x.clip(-1, 1) * 32767).astype("<i2").tobytes())
    t = music.add(tmp_path / "a.wav", "  Nhạc hay ")
    f = config.tune(t["id"])
    assert t["name"] == "Nhạc hay" and t["mine"] and len(sound(f)[0]) / 48000 == pytest.approx(20, abs=.25)
    assert loudness(f) == pytest.approx(-20, abs=.7) and [x.name for x in f.parent.iterdir()] == [f.name]
    y = sound(f)[0]
    assert gain < .1 or .6 < y[48000:48000 * 6].std() / y[48000 * 14:48000 * 19].std() < 1.1  # đã san cho gần đều nhau (trừ khi bản gốc nhỏ quá mức)


def test_library_api(one, tmp_path, monkeypatch):
    listing = lambda: one.get("/api/settings").json()["tunes"]
    ready = listing()
    assert [t["id"] for t in ready] == list(config.MUSIC) and one.get("/api/music/dem_khuya").headers["content-type"] == "audio/mp4"
    assert one.get("/api/music/khong_co").status_code == one.get("/api/music/..%2Fapp").status_code == 404
    beeps(tmp_path)  # video cũng được: lấy phần tiếng
    mine = one.post("/api/music?name=B%C3%A0i%20c%E1%BB%A7a%20t%C3%B4i.mp4", content=(tmp_path / "source.mp4").read_bytes()).json()
    assert mine["name"] == "Bài của tôi" and listing()[0] == mine and one.get(f"/api/music/{mine['id']}").content[4:8] == b"ftyp"
    ff("-f", "lavfi", "-i", "color=s=64x64:d=4", tmp_path / "cam.mp4")
    ff("-f", "lavfi", "-i", "sine=d=1", tmp_path / "ngan.wav")
    ff("-f", "lavfi", "-i", "anullsrc=d=5", tmp_path / "lang.wav")
    for name, why in (("cam.mp4", "không có tiếng"), ("ngan.wav", "quá ngắn"), ("lang.wav", "Không thấy tiếng nhạc")):
        r = one.post(f"/api/music?name={name}", content=(tmp_path / name).read_bytes())
        assert r.status_code == 422 and why in r.json()["detail"], name
    assert one.post("/api/music?name=x.mp3", content=b"khong phai nhac").status_code == 422

    def fake(url, folder, progress, cancel, sound=False):
        assert url == "https://vt.tiktok.com/abc" and sound
        ff("-f", "lavfi", "-i", "sine=d=6", folder / "source.m4a")
        return folder / "source.m4a", "Nhạc từ link"
    monkeypatch.setattr(fetch, "download", fake)
    assert one.post("/api/music/link", json={"text": "xem nè https://vt.tiktok.com/abc nha"}).json()["name"] == "Nhạc từ link"
    assert one.post("/api/music/link", json={"text": "không có gì"}).status_code == 422
    assert len(list((config.DATA / "music").iterdir())) == 2 and not list(config.DATA.glob("nhac-*"))

    use = lambda **k: one.patch(f"/api/projects/{PID}", json={"music": {**config.DEFAULT_MUSIC, "on": True, "track": mine["id"], **k}}).status_code
    assert use(track="bia") == 422 and use() == 200
    r = one.delete(f"/api/music/{mine['id']}")
    assert r.status_code == 409 and "Phim" in r.json()["detail"]
    one.put("/api/settings", json={"music": {**config.DEFAULT_MUSIC, "track": mine["id"], "volume": .4}})
    assert db.create("b" * 12, "Mới", "", {})["music"]["volume"] == .4 == one.get("/api/settings").json()["music"]["volume"]
    assert use(on=False) == 200 and one.delete(f"/api/music/{mine['id']}").status_code == 200
    assert one.get(f"/api/projects/{PID}").json()["music"]["track"] == "dem_khuya" and config.load()["music"] == {}  # bản đã xóa thì trở về mặc định
    assert one.delete(f"/api/music/{mine['id']}").status_code == one.delete("/api/music/dem_khuya").status_code == 404
    assert len(listing()) == len(ready) + 1


def test_new_fields_make_the_export_old(one):
    d = jobs.folder(PID)
    (d / "output.mp4").write_bytes(b"x")
    for body in ({"rate": .9}, {"music": {**config.DEFAULT_MUSIC, "source": .5}}):
        db.update(PID, output_at=time.time())
        assert not one.get(f"/api/projects/{PID}").json()["stale"]
        assert one.patch(f"/api/projects/{PID}", json=body).json()["stale"]


def test_database_from_before_music(data):
    with sqlite3.connect(config.DATA / "app.db") as c:
        c.execute("DROP TABLE music")
        c.execute("ALTER TABLE projects DROP COLUMN music")
        c.execute("ALTER TABLE projects DROP COLUMN rate")
        c.execute("INSERT INTO projects(id,name,source,created,info) VALUES('a','Cũ','source.mp4',1,?)", (json.dumps({"duration": 5}),))
    db.init()
    p = db.get("a")
    assert p["rate"] == 1 and p["music"] == config.DEFAULT_MUSIC and not p["music"]["on"] and db.tunes() == []
