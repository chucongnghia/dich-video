"""Khung dọc có tiêu đề: chỗ đặt hình, chữ, màu, dải đen, và tiêu đề do LLM viết."""
import io
import json
import shutil
import sqlite3
import subprocess
import threading
import time

import cv2
import numpy as np
import pytest
from PIL import Image

from app import canvas, config, db, jobs, llm, media, render, title
from tests.conftest import region, seg
from tests.test_app import KEY, cfg

PID = "0123456789ab"
JS = config.ROOT / "frontend/src/canvas.js"
VIET = "aàáảãạăằắẳẵặâầấẩẫậbcdđeèéẻẽẹêềếểễệghiìíỉĩịklmnoòóỏõọôồốổỗộơờớởỡợpqrstuùúủũụưừứửữựvxyỳýỷỹỵfjzw0123456789"


def frame(**k):
    return {**config.DEFAULT_CANVAS, "on": True, **k}


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


# ---------- chỗ đặt hình ----------

LAYOUTS = [frame(**k) for k in ({}, {"zoom": 150}, {"zoom": 60, "y": 0}, {"y": 100}, {"y": 20, "cut_top": 12.5, "cut_bottom": 8}, {"zoom": 250, "cut_bottom": 45})]


def test_picture_sits_in_the_frame():
    at = lambda w, h, **k: [round(v, 1) for v in canvas.place(frame(**k), w, h)]
    assert at(1920, 1080) == [0, 656.2, 1080, 607.5]  # phim ngang: vừa bề ngang, nằm giữa
    assert at(1920, 1080, y=0)[1] == 0 and at(1920, 1080, y=100)[1] == 1920 - 607.5
    assert at(1920, 1080, zoom=150) == [-270, 504.4, 1620, 911.2]  # phóng to thì lố đều hai bên
    assert at(1920, 1080, cut_top=10, cut_bottom=10) == [0, 717, 1080, 486]
    assert at(1080, 1920) == [135, 480, 810, 1440]  # video dọc: chừa phần trên cho tiêu đề, hình nằm sát đáy


@pytest.mark.skipif(not shutil.which("node"), reason="máy không có node")
def test_browser_uses_the_same_numbers():
    sizes = [(1920, 1080), (1080, 1920), (442, 854), (1000, 1000), (2560, 1080)]
    code = f"""import({json.dumps(JS.as_uri())}).then((m) => console.log(JSON.stringify({{
        same: [m.W, m.H, m.SAFE, m.GAP, m.DIM, m.RICH], place: {json.dumps(LAYOUTS)}.map((c) => {json.dumps(sizes)}.map(([w, h]) => m.place(c, w, h))),
        pc: [m.seat("pc", 9 / 16), m.seat("pc", 16 / 9)], phone: [m.seat("phone", 9 / 16), m.seat("phone", 16 / 9)] }})))"""
    got = json.loads(subprocess.run(["node", "-e", code], check=True, capture_output=True, text=True).stdout)
    assert got["same"] == [canvas.W, canvas.H, canvas.SAFE, canvas.GAP, canvas.DIM, canvas.RICH]
    for c, row in zip(LAYOUTS, got["place"]):
        for size, mine in zip(sizes, row):
            assert np.allclose(mine, canvas.place(c, *size)), (c, size)
    # Đo trên trang tiktok.com thật, cửa sổ 1440x900: video dọc và video ngang nằm ở đâu.
    assert np.allclose(got["pc"], [[355, 16, 488, 868], [280, 270, 639, 359]], atol=1)
    (x, _, w, h), wide = got["phone"]
    assert w / h == 9 / 16 and x < 0 and w + 2 * x == pytest.approx(390) and wide[0] == 0 and wide[2] == 390


# ---------- tiêu đề ----------

def ink(im, color=None):
    """Khung chữ nhật (trái, trên, phải, dưới) của phần có chữ, hoặc của đúng một màu."""
    a = np.asarray(im)
    on = a[..., 3] > 128 if color is None else (np.abs(a[..., :3].astype(int) - [int(color[i:i + 2], 16) for i in (1, 3, 5)]).max(-1) < 8) & (a[..., 3] > 200)
    ys, xs = np.flatnonzero(on.any(1)), np.flatnonzero(on.any(0))
    return (xs[0], ys[0], xs[-1] + 1, ys[-1] + 1) if len(xs) else None


@pytest.mark.parametrize("font", canvas.FACES)
def test_title_is_never_cut_off(font):
    side = canvas.W * (1 - canvas.SAFE) / 2
    for size in (3, 8, 16):
        for text in ("Ế Ỗ Ử Ẵ gỵ qự", "Người đàn ông *khó tính nhất* phố và chuyện chưa ai kể", "Nghiêngngảnghiêngngảnghiêngngả"):
            im = canvas.draw(frame(font=font, size=size, text=text))
            x0, y0, x1, y1 = ink(im)
            assert im.width == canvas.W and x0 >= side * .7 and x1 <= canvas.W - side * .7, (size, text)
            assert y0 > 0 and y1 < im.height, (size, text)  # dấu chồng ở trên và đuôi chữ ở dưới còn nguyên
            box = canvas.draw(frame(font=font, size=size, text=text, box="hug", edge="#ffffff", color="#111111", accent="#111111"))
            a, b = ink(box, "#ffffff"), ink(box, "#111111")
            assert a[0] >= 0 and a[2] <= canvas.W and a[0] < b[0] and a[1] < b[1] and b[2] < a[2] and b[3] < a[3], (size, text)  # chữ nằm trọn trong ô nền


@pytest.mark.parametrize("font", canvas.FACES)
def test_fonts_have_every_vietnamese_letter(font):
    f = canvas._font(font, 60)
    hole = bytes(f.getmask("\uffff"))
    for ch in VIET + VIET.upper() + "?!.,:;()\"'“”…-–%":
        assert bytes(f.getmask(ch)) != hole, ch


def test_title_lines_and_colors():
    draw = lambda t, **k: canvas.draw(frame(text=t, color="#ffe600", accent="#00ff00", edge="#000000", **k))
    assert all(draw(t) is None for t in ("", "  \n "))
    one, two = draw("Ông lão"), draw("Ông lão\nkhó tính")
    assert two.height > one.height * 1.6 and draw("Ông\n\n\nlão").height == two.height  # dòng trống thì bỏ qua
    assert ink(one, "#ffe600") and not ink(one, "#00ff00")
    part = draw("Ông lão *khó tính*")
    assert ink(part, "#ffe600")[2] < ink(part, "#00ff00")[0]  # chỉ chữ nằm giữa hai dấu sao đổi màu
    assert canvas._wrap([300, 300, 300, 100, 100], 20, 1000) == [[0, 1], [2, 3, 4]]  # ít dòng nhất, và hai dòng dài gần bằng nhau
    band = np.asarray(draw("Ông lão", box="band"))
    assert (band[0, :, 3] == 255).all() and (band[-1, :, :3] == 0).all()  # dải ngang phủ hết bề rộng


def test_emoji_is_drawn_or_left_out(monkeypatch):
    if canvas._emoji():
        a = np.asarray(canvas.draw(frame(text="Buồn 😢", color="#ffffff"))).astype(int)
        assert (np.ptp(a[..., :3], axis=-1)[a[..., 3] > 200] > 80).any()  # có màu của emoji
        assert canvas.draw(frame(text="😢")) is not None
    monkeypatch.setattr(canvas, "_emoji", lambda: None)  # máy không có phông emoji
    assert canvas.draw(frame(text="😢")) is None
    assert canvas.png(canvas.draw(frame(text="Buồn 😢"))) == canvas.png(canvas.draw(frame(text="Buồn")))


# ---------- khung hình thật ----------

BLUE = (32, 48, 160)


@pytest.fixture()
def studio(data):
    """studio(khung, các màu từ trên xuống, …) dựng dự án có video gồm những dải màu cao bằng nhau, trả (dự án, thư mục)."""
    def build(c=None, colors=(BLUE,), size=(1280, 720), sec=1, args=(), **k):
        d = config.PROJECTS / PID
        d.mkdir(parents=True, exist_ok=True)
        n, std = len(colors), "bt709" if min(size) >= 720 else "smpte170m"
        parts = "".join(f"color=0x{'%02x%02x%02x' % v}:s={size[0]}x{size[1] // n}:r=25:d={sec},format=gbrp[v{i}];" for i, v in enumerate(colors))
        ff("-f", "lavfi", "-i", parts + "".join(f"[v{i}]" for i in range(n)) + (f"vstack={n}," if n > 1 else "") + f"scale=out_color_matrix={std}:out_range=tv,format=yuv420p",
           *args, "-c:v", "libx264", "-preset", "ultrafast", "-qp", 4, d / "source.mp4")
        return {"info": media.probe(d / "source.mp4"), "source": "source.mp4", "segments": [], "style": db.DEFAULT_STYLE, "voice": config.DEFAULT_VOICE, "music": config.DEFAULT_MUSIC,
                "canvas": c or config.DEFAULT_CANVAS, "rate": 1, "cuts": [], "regions": [], **k}, d
    return build


def look(p, d, t=.5):
    """Khung hình đúng như khi xuất, theo thứ tự màu RGB."""
    render.preview(p, d, t, d / "o.jpg")
    assert sorted(f.name for f in d.iterdir() if f.is_file()) == ["o.jpg", "source.mp4"]
    return cv2.imread(str(d / "o.jpg"))[..., ::-1].astype(int)


def near(got, want, by=8):
    return np.abs(np.asarray(got).reshape(-1, 3).mean(0) - want).max() <= by


def edges(im, color):
    """Hàng đầu và hàng cuối (tính cả) của màu này ở giữa khung."""
    rows = np.flatnonzero((np.abs(im[:, 500:580].mean(1) - color).max(-1) < 12))
    return rows[0], rows[-1] + 1


def test_picture_background_and_title_places(studio):
    p, d = studio(frame(back="#ff8000", text="Tiêu đề", color="#ffffff", pos=100))
    im = look(p, d)
    assert im.shape == (1920, 1080, 3) and near(im[900:1000], BLUE) and near(im[:200], (255, 128, 0)) and near(im[1400:], (255, 128, 0))
    assert np.allclose(edges(im, BLUE), (656, 1264), atol=2)
    im = look({**p, "canvas": frame(back="#ff8000", text="Tiêu đề", box="band", edge="#c8102e", pos=0)}, d)
    assert near(im[5:15], (200, 16, 46))  # màu của tiêu đề cũng phải đúng
    for pos in (0, 50, 100):
        im = look({**p, "canvas": {**p["canvas"], "pos": pos}}, d)
        rows = np.flatnonzero((im[:656] > 235).all(-1).any(1))
        high = canvas.draw(p["canvas"]).height
        assert abs((rows[0] + rows[-1]) / 2 - ((656 - high) * pos / 100 + high / 2)) < 12, pos  # tiêu đề chạy từ mép khung tới mép hình
    im = look({**p, "canvas": frame(back="#ff8000", zoom=50, y=0)}, d)
    assert near(im[10:290, 280:800], BLUE) and near(im[:300, :260], (255, 128, 0)) and near(im[320:], (255, 128, 0))


def test_title_taller_than_the_gap_starts_at_the_top(studio):
    p, d = studio(frame(back="#ff8000", text="Một tiêu đề rất dài để thử khi chữ cao hơn cả khoảng trống ở phía trên", size=16, color="#ffffff"))
    rows, high = np.flatnonzero((look(p, d) > 235).all(-1).any(1)), canvas.draw(p["canvas"]).height
    assert high > 700 and rows[0] < 110 and rows[-1] > high - 80  # không dòng nào trôi ra ngoài mép trên


@pytest.mark.parametrize("c", LAYOUTS)
def test_right_part_of_the_picture_is_shown(studio, clip, c):
    p, d = studio()
    shutil.copy(clip, d / "source.mp4")
    p.update(info=media.probe(clip), canvas=c | {"back": "#000000"})
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", "0.5", "-i", clip, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], capture_output=True, check=True).stdout
    src, (x, y, w, h) = np.frombuffer(raw, np.uint8).reshape(360, 640, 3)[..., ::-1], canvas.place(c, 640, 360)
    want, k = np.zeros((1920, 1080, 3)), w / 640  # tự dựng lại khung bằng cách khác rồi so
    m = np.float32([[k, 0, x], [0, k, y - 360 * c["cut_top"] / 100 * k]])
    cv2.warpAffine(src.astype(np.float32), m, (1080, 1920), want := want.astype(np.float32), cv2.INTER_LINEAR)
    want[:max(0, round(y))] = want[round(y + h):] = 0
    assert np.abs(look(p, d) - want).mean() < 6


def test_blurred_background_is_a_dim_copy(studio):
    p, d = studio(frame(), [(120, 90, 60)])
    im = look(p, d)
    assert near(im[800:1100], (120, 90, 60))
    for part in (im[:600], im[1320:], im[:, :40][:600]):  # đều khắp, mép không tối hơn
        r, g, b = part.reshape(-1, 3).mean(0)
        assert 38 <= g <= 50 and 60 <= r <= 75 and 15 <= b <= 30  # tối bằng nửa, màu đậm hơn


@pytest.mark.parametrize("tag", [(), ("-bsf:v", "h264_metadata=matrix_coefficients=2")], ids=["ghi chuẩn màu", "không ghi"])
@pytest.mark.parametrize("size", [(1280, 720), (640, 360)], ids=["HD", "nhỏ"])
def test_colors_stay_true(studio, size, tag):
    """Video HD và video nhỏ dùng hai chuẩn màu; đặt vào khung, xuất ra hay chụp ảnh thì màu đều phải như gốc."""
    colors = [BLUE, (200, 60, 40), (40, 160, 90)]
    p, d = studio(None, colors, size, args=tag, regions=[region()])
    same = lambda im: [near(im[round(len(im) * (i + .4) / 3):round(len(im) * (i + .6) / 3), -40:], v) for i, v in enumerate(colors)] == [True] * 3
    assert same(look(p, d)), "ảnh xem thử"
    p["canvas"] = frame()
    assert same(look(p, d)[656:1264]), "ảnh xem thử có khung"
    render.render(p, d, lambda *_: None, threading.Event())
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", "0.5", "-i", d / "output.mp4", "-frames:v", "1", "-vf", "crop=100:608:900:656,scale=in_color_matrix=bt709:in_range=tv,format=rgb24",
                          "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    assert same(np.frombuffer(raw, np.uint8).reshape(608, 100, 3)), "video đã xuất"


@pytest.mark.parametrize("back", ["blur", "#ff8000"])
@pytest.mark.parametrize("pix", ["yuv420p10le", "yuv444p", "yuvj420p"])
def test_unusual_sources_look_like_ordinary_ones(studio, pix, back):
    """Video 10 bit, video giữ đủ màu 4:4:4, video dải màu đầy đủ như máy ảnh hay quay."""
    c, colors = frame(text="Tiêu đề", box="band", edge="#c8102e", back=back), [BLUE, (200, 60, 40)]
    plain = look(*studio(c, colors))
    p, d = studio(c, colors, args=("-pix_fmt", pix))
    assert np.abs(look(p, d) - plain).mean() < 2
    render.render(p, d, lambda *_: None, threading.Event())
    tags = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=pix_fmt,color_range,color_space", "-of", "csv=p=0", d / "output.mp4"], capture_output=True, text=True).stdout
    assert tags.strip() == "yuv420p,tv,bt709"


def test_subtitles_in_or_below_the_picture(studio):
    def rows(subs, vi="Phụ đề", **k):
        p, d = studio(frame(back="#000000", subs=subs, **k), segments=[seg(1, 0, 1, vi=vi)])
        im = look(p, d)
        y = np.flatnonzero((im > 225).all(-1).any(1))
        x = np.flatnonzero((im > 225).all(-1).any(0))
        assert x[0] > 60 and x[-1] < 1020
        return y[0], y[-1]
    a, b = rows("in")
    assert 1100 < a < b < 1264
    a, b = rows("below")
    assert 1264 < a < b < 1400
    c, e = rows("below", vi="Một dòng phụ đề dài tới mức phải xuống hàng thứ hai mới đủ chỗ")
    assert abs(c - a) < 20 and e > b + 40  # câu một dòng và câu hai dòng cùng bắt đầu một chỗ
    a, b = rows("in", cut_bottom=20)  # cắt phía dưới mà phụ đề nằm trong phần bị cắt thì kéo lên lại trong hình
    assert b < 1202
    a, b = rows("below", y=100)
    assert b < 1920  # hình sát đáy thì vẫn không rơi ra ngoài khung


def test_covers_and_cuts_happen_before_framing(studio):
    p, d = studio(frame(back="#ff8000", cut_top=25), regions=[region(mode="box", x=0, y=0, w=1, h=.5)])
    im = look(p, d)
    top, vh = canvas.place(p["canvas"], 1280, 720)[1::2]
    assert near(im[round(top) + 8:round(top + vh / 3) - 12], (0, 0, 0)) and near(im[round(top + vh / 3) + 12:round(top + vh) - 8], BLUE)  # còn che 1/3 phía trên của phần giữ lại


def test_export_with_cuts_speed_and_title(studio):
    p, d = studio(frame(text="Tiêu đề *lạ*"), sec=4, args=("-f", "lavfi", "-i", "sine=d=4", "-c:a", "aac"), cuts=[[1, 2]], rate=1.5, segments=[seg(1, 0, 4)], regions=[region()])
    render.render(p, d, lambda *_: None, threading.Event())
    out = media.probe(d / "output.mp4")
    assert (out["width"], out["height"], out["scale"], out["has_audio"]) == (1080, 1920, False, True) and abs(out["duration"] - 2) < .1
    assert sorted(f.name for f in d.iterdir()) == ["output.mp4", "source.mp4"]


def test_no_frame_means_nothing_changes(studio):
    p, d = studio(config.DEFAULT_CANVAS | {"text": "Có chữ", "zoom": 200, "cut_top": 30})
    assert look(p, d).shape == (720, 1280, 3) and not any("k4" in g or "title" in g for g in render.picture(p, d, "sub.ass"))
    assert "PlayResX: 1280" in render.ass(p)


# ---------- dải đen có sẵn ----------

def movie(f, draw, src="testsrc2="):
    ff("-f", "lavfi", "-i", f"{src}s=640x360:r=10:d=6", "-vf", f"{draw},format=yuv420p", "-c:v", "libx264", "-preset", "ultrafast", "-qp", 12, f)
    return media.bars(f, media.probe(f))


def test_black_bars_are_found(tmp_path):
    f = tmp_path / "a.mp4"
    bar = "drawbox=c=black:t=fill:w=iw"
    top, low = movie(f, f"{bar}:h=45,{bar}:h=54:y=306")
    assert 12.5 <= top <= 13.5 and 15 <= low <= 16  # cắt lố một chút cho hết mép nhòe
    lit = "drawbox=c=white:t=fill"  # logo sát mép phải của dải trên, phụ đề dài ở dải dưới
    assert movie(f, f"{bar}:h=45,{bar}:h=54:y=306,{lit}:x=500:y=10:w=130:h=20,{lit}:x=100:y=320:w=440:h=20:enable='lt(mod(t,2),1)'") == (top, low)
    top, low = movie(f, f"{bar}:h=2")
    assert 0 < top < 1.2 and low == 0  # vài hàng điểm ảnh đen ở mép cũng bỏ


def test_ordinary_video_keeps_its_edges(tmp_path):
    f = tmp_path / "a.mp4"
    assert movie(f, "null") == (0, 0)
    assert movie(f, "drawbox=c=black:t=fill:w=200:h=ih,drawbox=c=black:t=fill:w=200:h=ih:x=440") == (0, 0)  # video dọc đặt giữa hai dải đen trái phải
    assert movie(f, "drawbox=c=black:t=fill:h=130:w=iw:enable='lt(t,3)'") == (0, 0)  # chỉ đen trong vài cảnh
    assert movie(f, "null", src="color=c=0x050505:") == (0, 0)  # phim tối đen
    assert movie(f, "drawbox=c=black:t=fill:w=iw:h=45,drawbox=c=black:t=fill:w=iw:h=ih:enable='gt(t,1)'") == (0, 0)  # quá ít cảnh sáng để biết chắc


def test_bars_do_not_wait_forever(tmp_path, monkeypatch):
    def stuck(*a, **k):
        raise subprocess.TimeoutExpired("ffmpeg", k["timeout"])
    monkeypatch.setattr(media.subprocess, "run", stuck)
    assert media.bars(tmp_path / "a.mp4", {"height": 360, "duration": 9}) == (0, 0)


# ---------- LLM viết tiêu đề ----------

STORY = {"name": "一个倔老头", "context": {"summary": "Ông lão goá vợ."}, "segments": [seg(1, 0, 1, vi="Ông Ove sống một mình."), seg(2, 1, 2, vi=" ")]}


@pytest.fixture()
def writer(monkeypatch):
    """LLM giả: writer.reply là câu trả lời, writer.asked là những gì đã hỏi."""
    class W:
        reply, asked = {"titles": ["Ông lão *khó tính*"]}, []

    def ask(cfg, system, user, schema, stop=None):
        W.asked.append(user)
        if isinstance(W.reply, Exception):
            raise W.reply
        return W.reply(stop) if callable(W.reply) else W.reply
    W.asked = []
    monkeypatch.setattr(llm, "ask_json", ask)
    return W


def test_titles_are_cleaned(data, writer):
    writer.reply = {"titles": ['"Ông lão **khó tính** nhất phố"', "Ông lão *khó tính* nhất phố", 7, "", "**", "他 là ai", "dài " * 40, " Hai\n dòng ", "Ba", "Bốn", "Năm", "Sáu"]}
    assert title.suggest(STORY) == ["Ông lão *khó tính* nhất phố", "Hai dòng", "Ba", "Bốn", "Năm"]
    assert all(s in writer.asked[0] for s in ("一个倔老头", "Ông lão goá vợ.", "Ông Ove sống một mình."))
    for bad in ({"titles": []}, {"titles": "một chuỗi"}, {}):
        writer.reply = bad
        with pytest.raises(llm.BadOutput):
            title.suggest(STORY)


def test_long_film_sends_both_ends(data, writer):
    title.suggest({**STORY, "segments": [seg(i, i, i + 1, vi=f"Câu số {i} của phim.") for i in range(2000)]})
    assert len(writer.asked[0]) < 8000 and "Câu số 0 " in writer.asked[0] and "Câu số 1999 " in writer.asked[0]


def test_slow_writer_is_not_waited_for(data, writer, monkeypatch):
    def slow(stop):
        assert stop.wait(5)
        raise media.Cancelled()
    writer.reply = slow
    monkeypatch.setattr(title, "WAIT", .2)
    with pytest.raises(llm.LLMError):
        title.suggest(STORY)
    ev = threading.Event()
    ev.set()
    with pytest.raises(media.Cancelled):  # người dùng bấm Dừng thì dừng hẳn, không phải lỗi LLM
        title.suggest(STORY, ev)


class Rep:
    """Chỗ báo tiến độ, ở đây bỏ qua hết."""
    stage = __call__ = lambda *_: None


@pytest.fixture()
def auto(data, mock, writer, monkeypatch):
    """auto(khung): dịch xong một video đang bật khung, trả (dự án, bước kế tiếp)."""
    config.update({"provider": "custom", "base_url": mock, "api_key": KEY, "model": "mock-a", "auto_render": True})
    monkeypatch.setattr(jobs.translate, "build_context", lambda *_: {"summary": "Tóm tắt", "glossary": ""})
    monkeypatch.setattr(jobs.translate, "translate", lambda cfg, segs, want, ctx, on_batch, ev: on_batch({i: f"Câu {i}" for i in want}, 1.) or [])

    def run(c, **opt):
        with sqlite3.connect(config.DATA / "app.db") as con:
            con.execute("DELETE FROM projects")
        db.create(PID, "Phim", "source.mp4", {"duration": 5})
        db.update(PID, canvas=c, segments=[seg(1, 0, 1, vi="")])
        nxt = jobs._translate(PID, Rep(), threading.Event(), **{"auto": True, **opt})
        return db.get(PID), nxt
    return run


def test_new_video_gets_a_title(auto, writer):
    p, nxt = auto(frame())
    assert p["canvas"]["text"] == "Ông lão *khó tính*" and nxt == ("render", {}) and "Câu 1" in writer.asked[0] and "Tóm tắt" in writer.asked[0]
    assert auto(frame(text="Tôi tự viết"))[0]["canvas"]["text"] == "Tôi tự viết"
    assert auto(config.DEFAULT_CANVAS)[0]["canvas"]["text"] == "" == auto(frame(), auto=False)[0]["canvas"]["text"]
    assert len(writer.asked) == 1  # chỉ hỏi khi cần


def test_missing_title_does_not_stop_the_video(auto, writer):
    writer.reply = llm.LLMError("mất mạng")
    p, nxt = auto(frame())
    assert p["canvas"]["text"] == "" and nxt == ("render", {}) and any("tiêu đề" in w for w in p["warnings"])


def test_new_video_drops_its_bars(data, monkeypatch):
    monkeypatch.setattr(jobs, "_together", lambda *_: {"Đọc hình": {"segments": [], "regions": [], "still": False, "band": None, "all": False, "head": 0}})
    monkeypatch.setattr(media, "needs_proxy", lambda *_: False)
    monkeypatch.setattr(media, "bars", lambda *_: (12.3, 4.5))
    for c, want in ((frame(), (12.3, 4.5)), (frame(cut_top=3.), (3, 0)), (config.DEFAULT_CANVAS, (0, 0))):
        with sqlite3.connect(config.DATA / "app.db") as con:
            con.execute("DELETE FROM projects")
        db.create(PID, "Phim", "source.mp4", {"duration": 5, "has_audio": False})
        db.update(PID, canvas=c)
        jobs._analyze(PID, Rep(), threading.Event())
        got = db.get(PID)["canvas"]
        assert (got["cut_top"], got["cut_bottom"]) == want


# ---------- API ----------

@pytest.fixture()
def one(client):
    db.create(PID, "Phim", "source.mp4", {"duration": 5., "has_audio": False, "width": 640, "height": 360})
    db.update(PID, status="ready", segments=[seg(1, 1, 3)])
    jobs.folder(PID).mkdir(parents=True)
    return client


def test_frame_is_saved_and_checked(one):
    url = f"/api/projects/{PID}"
    (jobs.folder(PID) / "output.mp4").write_bytes(b"x")
    db.update(PID, output_at=time.time())
    p = one.get(url).json()
    assert p["canvas"] == config.DEFAULT_CANVAS and not p["stale"]
    assert one.patch(url, json={"canvas": frame(text="Tiêu đề", y=30, back="#102030")}).json()["stale"]  # đổi khung thì bản đã xuất thành bản cũ
    assert one.get(url).json()["canvas"] == frame(text="Tiêu đề", y=30, back="#102030")
    for bad in ({"font": "arial"}, {"size": 40}, {"color": "đỏ"}, {"back": "red;"}, {"zoom": 10}, {"y": 120}, {"cut_top": 60}, {"subs": "trên"}, {"box": ""}, {"pos": -1}, {"text": "a" * 301}, {"on": None}):
        assert one.patch(url, json={"canvas": frame(**bad)}).status_code == 422, bad


def test_title_image(one):
    get = lambda **k: one.get("/api/title.png", params={"c": json.dumps(frame(**k))})
    r = get(text="Tiêu đề")
    assert r.headers["content-type"] == "image/png" and Image.open(io.BytesIO(r.content)).width == canvas.W
    assert get(text=" ").status_code == 404 and get(text="a", font="arial").status_code == 422 and one.get("/api/title.png?c=hỏng").status_code == 422


def test_title_ideas(one, mock, writer):
    url = f"/api/projects/{PID}/titles"
    assert one.post(url).status_code == 400  # chưa có LLM
    config.update({"provider": "custom", "base_url": mock, "api_key": KEY, "model": "mock-a"})
    assert one.post(url).json() == {"titles": ["Ông lão *khó tính*"]}
    writer.reply = llm.LLMError("mất mạng")
    r = one.post(url)
    assert r.status_code == 502 and r.json()["detail"] == "mất mạng"
    db.update(PID, segments=[seg(1, 1, 3, vi="")])
    assert one.post(url).status_code == 409  # chưa dịch thì AI không biết phim nói gì


def test_mock_writer_answers_like_a_real_one(data, mock, monkeypatch):
    monkeypatch.setattr(config, "active_llm", lambda: cfg(mock))
    assert len(title.suggest(STORY)) == 5


def test_bars_over_the_api(one, clip):
    shutil.copy(clip, jobs.folder(PID) / "source.mp4")
    assert one.get(f"/api/projects/{PID}/bars").json() == {"cut_top": 0, "cut_bottom": 0}


def test_saved_frame_is_used_for_new_videos(client):
    assert client.get("/api/settings").json()["canvas"] == config.DEFAULT_CANVAS
    assert client.put("/api/settings", json={"canvas": frame(font="anton")}).json()["canvas"] == frame(font="anton")
    assert db.create(PID, "Mới", "", {})["canvas"] == frame(font="anton")


def test_database_from_before_frames(data):
    with sqlite3.connect(config.DATA / "app.db") as c:
        c.execute("ALTER TABLE projects DROP COLUMN canvas")
        c.execute("INSERT INTO projects(id,name,source,created,info) VALUES('a','Cũ','source.mp4',1,?)", (json.dumps({"duration": 5}),))
    db.init()
    assert db.get("a")["canvas"] == config.DEFAULT_CANVAS
