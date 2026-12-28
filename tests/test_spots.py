"""Chữ rải khắp hình: đặt chữ Việt đúng chỗ chữ gốc, xóa chữ gốc, dịch theo vai, và lưu lại đầy đủ."""
import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading

import cv2
import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from app import canvas, config, db, detect, jobs, lettering, llm, media, render, spots, translate, voice
from tests.conftest import region, seg

JS = config.ROOT / "frontend/src/lettering.js"
SAY = ["Ông ơi…", "Vậy tối nay tôi đi canh mộ cho cha, xem rốt cuộc là chuyện gì", "Không được khóc! Ngày hạ huyệt mà khóc thì ông không nỡ đi đâu", "Tôi", "Thợ nề Trần",
       "Nghiêngngảnghiêngngảnghiêngngả", "Một\nhai ba bốn, năm sáu bảy tám chín mười", "  Có khoảng   trắng\n\n thừa ", "Ế Ỗ Ử Ẵ gỵ qự?"]


def spot(role="talk", box=(.3, .3, .3, .1), room=(.02, .02, .96, .9), **k):
    return {"role": role, "who": "", "box": list(box), "room": list(room), "cell": .05, "fill": "#fede00", "edge": "#000000", "bord": .12, "plate": None, "cover": [], "path": None, "most": 60, **k}


def said(i, a, b, vi="Xin chào", zh="你好", **k):
    return {**seg(i, a, b, zh, vi), "spot": spot(**k)}


# ---------- hình trong trình duyệt ----------

@pytest.mark.skipif(not shutil.which("node"), reason="máy không có node")
@pytest.mark.parametrize("dark, ink, sky", [(False, "#fff6d0", (20, 60, 110)), (True, "#101010", (230, 200, 160)), (False, "#ffffff", (0, 0, 0))])
def test_browser_finds_the_same_backdrop(tmp_path, dark, ink, sky):
    """Màu lấp vùng che trong trình duyệt phải giống bộ lọc median của ffmpeg lúc xuất."""
    w, h = 170, 32
    rough = np.clip(np.array(sky) + np.linspace(-20, 20, w)[None, :, None] + np.random.default_rng(3).normal(0, 6, (h, w, 1)), 0, 255).astype(np.uint8)
    im = Image.fromarray(rough)
    ImageDraw.Draw(im).text((20, 9), "Ngay mai se khac 2026", ink, ImageFont.truetype(str(config.FONTS / "BeVietnamPro-Bold.ttf"), 12))
    im.save(tmp_path / "a.png")
    want = np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", tmp_path / "a.png", "-vf", f"format=yuv444p,median=radius=6:planes=1:percentile={.7 if dark else .3},median=radius=6:planes=6,gblur=sigma=3",
                                         "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], check=True, capture_output=True).stdout, np.uint8).reshape(h, w, 3).astype(int)
    code = f"""import {{ readFileSync }} from "fs"; import {{ backdrop }} from {json.dumps((JS.parent / "backdrop.js").as_uri())};
    const px = new Uint8ClampedArray(readFileSync(0)); backdrop(px, {w}, {h}, {str(dark).lower()}); process.stdout.write(px);"""
    got = np.frombuffer(subprocess.run(["node", "--input-type=module", "-e", code], input=im.convert("RGBA").tobytes(), check=True, capture_output=True).stdout, np.uint8).reshape(h, w, 4)[..., :3].astype(int)
    assert np.abs(got - want).mean() < 3 and np.abs(got - want)[6:-6, 6:-6].max() < 16
    assert np.abs(got - rough)[8:24, 20:140].mean() < 14  # không còn vệt chữ


# ---------- xếp chữ ----------

def cases(n=400):
    r = random.Random(7)
    for _ in range(n):
        role, cell = r.choice(["talk", "tale", "name", "title"]), r.uniform(.02, .16)
        x, y, w, h = r.uniform(0, .6), r.uniform(0, .7), r.uniform(.05, .4), cell * r.choice([1.3, 2.6, 4])
        left, top = r.uniform(0, x), r.uniform(0, y)
        k = spot(role, (x, y, w, h), (left, top, r.uniform(x + w - left, 1 - left), r.uniform(y + h - top, 1.1 - top)), cell=cell, bord=r.uniform(0, .3), edge=r.choice([None, "#123456"]))
        if r.random() < .3:
            k["plate"] = [x, y, w, h]
        if r.random() < .3:
            k["at"] = [r.random(), r.random()]
        if r.random() < .3:
            k["size"] = r.uniform(.3, 3)
        yield {"text": r.choice(SAY), "k": k, "w": r.choice([1440, 1080, 442]), "h": r.choice([1080, 1920, 854]), "zoom": r.uniform(.4, 2)}


@pytest.mark.skipif(not shutil.which("node"), reason="máy không có node")
@pytest.mark.parametrize("bold", [True, False])
def test_browser_lays_text_out_the_same(bold):
    wide, all_ = lettering.ruler(bold), list(cases())
    table = {c: wide(c) for c in set("".join(SAY)) if not c.isspace()} | {" ": wide(" ")}
    assert all(abs(sum(map(table.get, t)) - wide(t)) < 1e-6 for s in SAY for t in s.split())  # không co kéo khoảng cách giữa hai chữ, như trong trình duyệt
    way, times = [[1, .1, .2], [2, .5, .2], [4, .5, -.6]], [0, 1, 1.5, 2, 3.9, 4, 9]
    style = {**db.DEFAULT_STYLE, "outline": 4.5}
    code = f"""import {{ readFileSync }} from "fs"; import * as m from {json.dumps(JS.as_uri())};
    const {{ all, table, way, times, style }} = JSON.parse(readFileSync(0)), wide = (t) => [...t].reduce((n, c) => n + table[c], 0);
    console.log(JSON.stringify({{ same: [m.LEAD, m.BIG, m.STEP, m.STEPS, m.STOPS, m.SIDE, m.HEAD, m.ROUND], fit: all.map((a) => m.fit(a.text, a.k, a.w, a.h, a.zoom, wide)),
      colors: [true, false].map((own) => all.map((a) => m.colors(a.k, {{ ...style, own }}))), shift: times.map((t) => m.shift(way, t)) }}));"""
    got = json.loads(subprocess.run(["node", "--input-type=module", "-e", code], input=json.dumps({"all": all_, "table": table, "way": way, "times": times, "style": style}), check=True, capture_output=True, text=True).stdout)
    assert got["same"] == [getattr(lettering, n) for n in ("LEAD", "BIG", "STEP", "STEPS", "STOPS", "SIDE", "HEAD", "ROUND")]
    for a, js in zip(all_, got["fit"]):
        py = lettering.fit(a["text"], a["k"], a["w"], a["h"], a["zoom"], wide)
        assert [r[0] for r in py["rows"]] == [r[0] for r in js["rows"]], a
        assert np.allclose([py["size"], *py["hull"], *(py["plate"] or []), *(v for r in py["rows"] for v in r[1:])], [js["size"], *js["hull"], *(js["plate"] or []), *(v for r in js["rows"] for v in r[1:])]), a
    for own, rows in zip((True, False), got["colors"]):
        for a, js in zip(all_, rows):
            py = lettering.colors(a["k"], {**style, "own": own})
            assert list(py[:2]) == js[:2] and py[2] == pytest.approx(js[2])
    assert np.allclose(got["shift"], [spots.shift(way, t) for t in times])


def test_rows_are_few_even_and_never_too_long():
    r = random.Random(1)
    for _ in range(3000):
        wide, space = [r.uniform(.2, 4) for _ in range(r.randint(1, 14))], r.uniform(.1, .4)
        limit, stops = r.uniform(1, 9), [r.random() < .2 for _ in wide]
        rows = lettering.split(wide, space, stops, limit)
        assert [i for row in rows for i in row] == list(range(len(wide)))
        assert all(len(row) == 1 or sum(wide[i] for i in row) + space * (len(row) - 1) <= limit + 1e-5 for row in rows)
    assert lettering.split([1] * 6, .1, [False] * 6, 3.3) == [[0, 1, 2], [3, 4, 5]]
    assert lettering.split([1] * 6, .1, [False, True, *[False] * 4], 4.5) == [[0, 1], [2, 3, 4, 5]]  # xuống dòng ở dấu phẩy


def test_text_stays_where_the_original_was():
    wide, w, h = lettering.ruler(True), 1440, 1080
    go = lambda text, k, zoom=1: lettering.fit(text, k, w, h, zoom, wide)
    for text in SAY:
        for role in ("talk", "tale", "name", "title"):
            k = spot(role, room=(.1, .1, .8, .7))
            x, y, a, b = go(text, k)["hull"]
            assert x >= .1 * w - 1 and x + a <= .9 * w + 1 and y >= .1 * h - 1 and y + b <= .8 * h + 1, (text, role)
            assert role == "talk" or abs(x + a / 2 - .45 * w) < 1
    low = lambda role: sum(go(SAY[1], spot(role, room=(.1, .1, .8, .7)))["hull"][1::2])
    assert low("talk") == pytest.approx(.4 * h) and low("tale") > .4 * h  # lời thoại mọc lên từ mép dưới của chữ gốc, không đè lên mặt người nói
    assert go("Bác cả", spot("name", (.9, .8, .09, .05), (.5, .7, .49, .29)))["hull"][0] + go("Bác cả", spot("name", (.9, .8, .09, .05), (.5, .7, .49, .29)))["hull"][2] <= .99 * w + 1
    k = spot("title", (.3, .02, .4, .1), plate=[.3, .02, .4, .1])
    px, py, pw, ph = go("Ngắn", k)["plate"]
    assert px <= .3 * w and py <= .02 * h and px + pw >= .7 * w - 1 and py + ph >= .12 * h - 1  # tấm nền mới phủ kín tấm nền cũ
    moved = go("Ngắn", {**k, "at": [.5, .5]})
    assert abs(moved["hull"][0] + moved["hull"][2] / 2 - .5 * w) < 1 and moved["plate"][2] < pw  # kéo đi chỗ khác thì tấm nền ôm vừa chữ
    assert go("Xin chào", spot(size=2))["size"] == pytest.approx(2 * go("Xin chào", spot())["size"])


def test_events_follow_moving_text_and_keep_the_style():
    p = {"segments": [said(1, 1, 3, path=[[1, 0, 0], [2, .1, 0], [3, .1, .2]]), said(2, 0, 1, vi=""), seg(3, 0, 1)], "style": db.DEFAULT_STYLE, "info": {"width": 1000, "height": 500, "fps": 25}}
    rows = lettering.events(p)
    assert len(rows) == 2 and all("\\move(" in r and "\\bord" in r for r in rows)  # hai chặng; chữ một dòng thì viền và ruột đi chung
    long = lettering.events({**p, "segments": [said(1, 1, 3, SAY[1], room=(.2, .1, .5, .8))]})
    under, over = ([r for r in long if r.startswith(f"Dialogue: {k}")] for k in (1, 2))
    assert len(under) == len(over) > 1 and long == under + over and "\\bord" in under[0] and "\\bord" not in over[0]  # nhiều dòng: viền của mọi dòng nằm dưới ruột chữ
    at = [[float(v) for v in re.search(r"\\move\(([^)]*)\)", r)[1].split(",")] for r in rows if r.startswith("Dialogue: 2")]
    assert at[0][2] - at[0][0] == pytest.approx(100, abs=.2) and at[1][3] - at[1][1] == pytest.approx(100, abs=.2) and at[0][2:] == at[1][:2]
    assert "0:00:00.98,0:00:01.98" in rows[0]  # sớm nửa khung hình để không hụt khung nào
    assert "&H0000DEFE&" in "".join(rows)
    assert "&H0000DEFE&" not in "".join(lettering.events({**p, "style": {**db.DEFAULT_STYLE, "own": False}}))
    assert all("\\clip(0,10,99,200)" in r for r in lettering.events(p, clip=(0, 10, 99, 200)))
    assert lettering.escape("a{\\b1}b") == "a\\{\\\u2060b1\\}b"


# ---------- xuất hình thật ----------

KINDS = {"HD bt709": ((1280, 720), "bt709", "tv", "yuv420p", True), "HD không ghi": ((1280, 720), "bt709", "tv", "yuv420p", False), "nhỏ bt601": ((640, 480), "smpte170m", "tv", "yuv420p", True),
         "nhỏ không ghi": ((640, 480), "smpte170m", "tv", "yuv420p", False), "đủ dải": ((1280, 720), "bt709", "pc", "yuv420p", True), "10 bit": ((1280, 720), "bt709", "tv", "yuv420p10le", True),
         "4:4:4": ((1280, 720), "bt709", "tv", "yuv444p", True), "RGB": ((640, 480), "gbr", "pc", "gbrp", True)}
GOLD = (254, 222, 0)


@pytest.fixture()
def scene(data, tmp_path):
    """Dựng video có tấm biển vàng, một dòng chữ đứng yên và một dòng chữ trôi ngang trên nền mượt: (dự án, thư mục, nền không chữ, hàm vị trí chữ trôi)."""
    def build(kind="HD bt709", **k):
        (w, h), space, rng, pix, tag = KINDS[kind]
        sec, fps, gen = 2, 25, np.random.default_rng(5)
        bg = cv2.GaussianBlur(cv2.resize(gen.integers(40, 170, (5, 8, 3), np.uint8), (w, h), interpolation=cv2.INTER_CUBIC), (0, 0), 20)
        still, (tw, th), c = bg.copy(), (round(.3 * w), round(.09 * h)), .06 * h
        cv2.rectangle(still, (round(.3 * w), round(.05 * h)), (round(.7 * w), round(.15 * h)), GOLD[::-1], -1)

        def put(im, text, x, y):
            scale = c / 22
            for color, thick in (((0, 0, 0), 9), ((250, 250, 250), 3)):
                cv2.putText(im, text, (round(x), round(y)), 0, scale, color, max(1, round(thick * scale)), cv2.LINE_AA)
        put(still, "CHU GOC", .33 * w, .13 * h)
        put(still, "DUNG YEN", .1 * w, .5 * h)
        at = lambda t: (.1 + .25 * t, .75)
        n = sec * fps
        frames = b"".join((put(im := still.copy(), "TROI", at(i / fps)[0] * w, at(i / fps)[1] * h), im)[1].tobytes() for i in range(n))
        d = config.PROJECTS / "0123456789ab"
        d.mkdir(parents=True, exist_ok=True)
        conv = "format=gbrp" if pix == "gbrp" else f"scale=out_color_matrix={space}:out_range={rng},format={pix}"
        codec = ["libx264rgb", "-pix_fmt", "bgr24"] if pix == "gbrp" else ["libx264", "-pix_fmt", pix]
        tags = ["-colorspace", space, "-color_range", rng] if tag and pix != "gbrp" else ["-bsf:v", "h264_metadata=matrix_coefficients=2"] if pix != "gbrp" else []
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-vf", conv, "-c:v", *codec, "-preset", "ultrafast", "-qp", "6", *tags, str(d / "source.mp4")], input=frames, check=True)
        far = [[t, *(v - o for v, o in zip(at(t), at(0)))] for t in (0, sec)]
        rect = lambda x, y, a, b: [a, b, [[0, x, y], [sec, x, y]]]
        lines = [said(1, 0, sec, "Biển mới", role="title", box=(.3, .05, .4, .1), room=(.1, .02, .8, .16), cell=.06, fill="#000000", edge="#%02x%02x%02x" % GOLD, plate=[.3, .05, .4, .1], cover=[rect(.29, .04, .42, .12)]),
                 said(2, 0, sec, "", role="tale", cover=[rect(.08, .42, .36, .12)]),
                 said(3, 0, sec, "", role="name", cover=[[.24, .12, [[t, .08 + dx, .67 + dy] for t, dx, dy in far]]])]
        p = {"info": media.probe(d / "source.mp4"), "source": "source.mp4", "segments": lines, "style": db.DEFAULT_STYLE, "voice": config.DEFAULT_VOICE, "music": config.DEFAULT_MUSIC,
             "canvas": config.DEFAULT_CANVAS, "rate": 1, "cuts": [], "regions": [], **k}
        return p, d, bg[..., ::-1].astype(int), at
    return build


def trace(im, before, ink):
    """Còn thấy bao nhiêu phần nét chữ: so những chi tiết nhỏ ở đúng chỗ có nét (ink)."""
    fine = lambda x: np.abs(x - cv2.GaussianBlur(x.astype(np.float32), (0, 0), .02 * len(im)))[ink].mean()
    return fine(im) / fine(before)


def shown(f, t, w, h):
    """Khung hình lúc t của một video, đổi màu như trình phát vẫn làm."""
    space, rng = (subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", f"stream={k}", "-of", "csv=p=0", str(f)], capture_output=True, text=True).stdout.strip() for k in ("color_space", "color_range"))
    vf = "format=rgb24" if space == "gbr" else f"scale=in_color_matrix={'bt709' if space == 'bt709' or space in ('', 'unknown') and min(w, h) >= 720 else 'bt601'}:in_range={'pc' if rng == 'pc' else 'tv'}:out_range=pc,format=rgb24"
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(f), "-frames:v", "1", "-vf", vf, "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(h, w, 3).astype(int)


@pytest.mark.parametrize("kind", KINDS)
def test_original_text_is_gone_and_nothing_else_changes(scene, kind):
    p, d, bg, at = scene(kind)
    w, h = p["info"]["width"], p["info"]["height"]
    render.render(p, d, lambda *_: None, threading.Event())
    assert sorted(f.name for f in d.iterdir()) == ["output.mp4", "source.mp4"]
    for t in (.4, 1.52):
        before = shown(d / "source.mp4", t, w, h)
        render.preview(p, d, t, d / "o.jpg")
        ways = {"bản xuất": shown(d / "output.mp4", t, w, h), "xem khung thật": cv2.imread(str(d / "o.jpg"))[..., ::-1].astype(int)}
        (d / "o.jpg").unlink()
        ink = np.abs(before - bg).max(-1) > 90
        ink[:round(.18 * h)] = False
        assert ink[round(.4 * h):round(.55 * h)].sum() > 500 and ink[round(.65 * h):].sum() > 300
        far = np.ones((h, w), bool)
        for x, y, a, b in ((.25, .01, .5, .2), (.05, .4, .42, .16), (at(t)[0] - .06, .63, .32, .2)):
            far[round(y * h):round((y + b) * h), max(0, round(x * w)):round((x + a) * w)] = False
        for name, im in ways.items():
            left = np.abs(im - bg)[ink].mean() / np.abs(before - bg)[ink].mean()
            assert left < .2 and trace(im, before, ink) < .06, (name, t, left, trace(im, before, ink))
            assert np.abs(im - before)[far].mean() < 2.5, (name, t)  # ngoài chỗ che thì y như cũ
            sign = np.median(im[round(.055 * h):round(.075 * h), round(.35 * w):round(.65 * w)].reshape(-1, 3), 0)
            assert np.abs(sign - GOLD).max() <= 7, (name, t, sign)  # màu vàng vẫn là vàng


def test_drifting_logo_and_black_box(scene):
    p, d, bg, at = scene("nhỏ bt601")
    way = p["segments"][2]["spot"]["cover"][0][2]
    p["segments"], logo = p["segments"][:2], region(span="path", w=.24, h=.12, path=[way])
    w, h = p["info"]["width"], p["info"]["height"]

    def look(t, **k):
        render.preview({**p, "regions": [logo | k]}, d, t, d / "o.jpg")
        assert sorted(f.name for f in d.iterdir()) == ["o.jpg", "source.mp4"]
        return cv2.imread(str(d / "o.jpg"))[..., ::-1].astype(int)
    for t in (.2, 1.6):
        x = round((at(t)[0] - .01) * w)
        part = np.s_[round(.69 * h):round(.76 * h), x:x + round(.18 * w)]
        bare = look(t, enabled=False)
        ink = np.zeros((h, w), bool)
        ink[part] = (np.abs(bare - bg).max(-1) > 90)[part]
        assert ink.sum() > 100 and trace(look(t), bare, ink) < .1 and look(t, mode="box")[part].mean() < 12


def test_text_on_the_picture_moves_into_the_tall_frame(scene):
    p, d, bg, at = scene("HD bt709", canvas={**config.DEFAULT_CANVAS, "on": True, "back": "#000000", "zoom": 130})
    render.preview(p, d, .5, d / "o.jpg")
    im = cv2.imread(str(d / "o.jpg"))[..., ::-1].astype(int)
    x, y, w, h = canvas.place(p["canvas"], 1280, 720)
    sign = im[round(y + .055 * h):round(y + .075 * h), round(x + .4 * w):round(x + .6 * w)].reshape(-1, 3)
    assert np.abs(np.median(sign, 0) - GOLD).max() <= 7
    assert im[:round(y) - 3].max() < 12  # không có gì tràn ra ngoài hình


def test_two_filters_share_the_drawing(scene):
    p, d, bg, at = scene("nhỏ bt601")
    p["segments"] += [said(4, 0, 2, SAY[1], room=(.2, .3, .5, .4)), seg(5, 0, 2, "", "Phụ đề thường")]
    graphs = render.picture(p, d, "sub.ass")
    low, top = ((d / f).read_text("utf-8") for f in ("sub-low.ass", "sub.ass"))
    lines = lambda s: [x for x in s.splitlines() if x.startswith("Dialogue")]
    assert sorted(lines(low) + lines(top)) == sorted(lines(render.ass(p))) and max(x[:11] for x in lines(low)) < min(x[:11] for x in lines(top))
    assert low.split("Dialogue")[0] == top.split("Dialogue")[0] and "=sub-low.ass" in graphs[-2] and "=sub.ass" in graphs[-1]
    p["segments"] = p["segments"][-1:]
    assert sum("sub" in g for g in render.picture(p, d, "sub.ass")) == 1  # chỉ có phụ đề thường thì một bộ lọc là đủ


def test_tiny_cover_image_cut_is_kept():
    assert render.clean_cuts([[0, .017], [1, 1.005], [2, 3]], 10) == [[0, .017], [2, 3]]


# ---------- đọc chữ từ hình ----------

ZH = "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"
STORY = [("去世的爷爷去哪了", "title", (.5, .08), 0, 8), ("我读大四那年爷爷去世了", "tale", (.5, .25), 0, 3), ("后来村里出了怪事", "tale", (.5, .25), 4, 8), ("今晚我去守坟", "talk", (.68, .42), 1, 3), ("什么古怪", "talk", (.3, .42), 4, 5.6),
         ("你们快去找先生来看看", "talk", (.68, .42), 5.8, 8)]
TAGS = [("大伯", .68, 0, 3), ("陈泥匠", .3, 0, 3), ("大伯", .68, 4, 8), ("陈泥匠", .3, 4, 8)]


@pytest.fixture(scope="module")
def story(tmp_path_factory):
    """Video có tiêu đề trên nền vàng, lời kể, lời thoại, bảng tên dưới chân nhân vật và watermark trôi."""
    w, h, fps, sec, d = 960, 720, 15, 8, tmp_path_factory.mktemp("kể")
    font = {s: ImageFont.truetype(ZH, s) for s in (26, 34, 40, 46)}
    bg = cv2.GaussianBlur(cv2.resize(np.random.default_rng(2).integers(60, 150, (6, 9, 3), np.uint8), (w + 60, h), interpolation=cv2.INTER_CUBIC), (0, 0), 9)
    ff = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-colorspace", "bt709",
                           "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", str(d / "source.mp4")], stdin=subprocess.PIPE)
    for i in range(sec * fps):
        t = i / fps
        im = Image.fromarray(np.ascontiguousarray(bg[:, (s := round(4 * t)):s + w]))
        e = ImageDraw.Draw(im)
        for text, role, (x, y), a, b in STORY:
            if a <= t < b:
                if role == "title":
                    e.rounded_rectangle((.27 * w, .03 * h, .73 * w, .13 * h), 10, "#fede00")
                size, fill, edge = {"title": (46, "#000000", None), "tale": (40, "#ffe000", "#000000"), "talk": (34, "#000000", "#ffffff")}[role]
                e.text((x * w, y * h), text, fill, font[size], "mm", stroke_width=0 if edge is None else 4, stroke_fill=edge)
        for text, x, a, b in TAGS:
            if a <= t < b:
                e.text((x * w, .86 * h), text, "#f0e010", font[34], "mm", stroke_width=3, stroke_fill="#000000")
        e.text((.05 * w + t * .08 * w, .62 * h), "惊奇故事", "#e8e8e8", font[26], "lm")
        ff.stdin.write(im.tobytes())
    ff.stdin.close()
    assert ff.wait() == 0
    subprocess.run([sys.executable, "-m", "app.ocr_worker", str(d / "source.mp4"), str(d / "out.json"), json.dumps({**media.probe(d / "source.mp4"), "mode": "all"})], cwd=config.ROOT, check=True, capture_output=True)
    return d / "source.mp4", json.loads((d / "out.json").read_text("utf-8"))


@pytest.mark.skipif(not os.path.exists(ZH), reason="máy không có phông chữ Hán")
def test_every_text_is_found_where_it_stands(story):
    _, out = story
    segs = out["segments"]
    assert out["all"] and out["band"] is None
    lines = {(s["zh"], round(s["start"])): s for s in segs}
    assert len(segs) == len(STORY) + len(TAGS), [(s["zh"], s["start"], s["end"], s["spot"]["role"]) for s in segs]
    for text, role, (x, y), a, b in [*STORY, *((t, "name", (x, .86), a, b) for t, x, a, b in TAGS)]:
        s = lines[text, round(a)]
        k = s["spot"]
        assert k["role"] == role and abs(s["start"] - a) < .1 and abs(s["end"] - b) < .1, (text, k["role"], s["start"], s["end"])
        assert abs(k["box"][0] + k["box"][2] / 2 - x) < .02 and abs(k["box"][1] + k["box"][3] / 2 - y) < .02, (text, k["box"])
        assert (k["plate"] is not None) == (role == "title")
    assert {lines["今晚我去守坟", 1]["spot"]["who"], lines["你们快去找先生来看看", 6]["spot"]["who"]} == {"大伯"} and lines["什么古怪", 4]["spot"]["who"] == "陈泥匠"
    assert spots.near(lines["后来村里出了怪事", 4]["spot"]["fill"], "#ffe000") and spots.near(lines["今晚我去守坟", 1]["spot"]["edge"], "#ffffff")
    (r,) = out["regions"]
    assert r["span"] == "path" and all(abs(spots.shift([[t, *q] for t, *q in r["path"][0]], t)[0] - (.05 + .08 * t)) < .02 for t in (.5, 3, 7))


@pytest.mark.skipif(not os.path.exists(ZH), reason="máy không có phông chữ Hán")
def test_no_original_text_is_left_after_covering(story, data):
    src, out = story
    d = config.PROJECTS / "0123456789ab"
    d.mkdir(parents=True)
    shutil.copy(src, d / "source.mp4")
    p = {"info": media.probe(src), "source": "source.mp4", "segments": out["segments"], "style": db.DEFAULT_STYLE, "voice": config.DEFAULT_VOICE, "music": config.DEFAULT_MUSIC, "canvas": config.DEFAULT_CANVAS, "rate": 1, "cuts": [],
         "regions": [{**r, "id": i + 1, "enabled": True, "mode": "blur"} for i, r in enumerate(out["regions"])]}
    render.render(p, d, lambda *_: None, threading.Event())
    subprocess.run([sys.executable, "-m", "app.ocr_worker", str(d / "output.mp4"), str(d / "left.json"), json.dumps({**p["info"], "mode": "all"})], cwd=config.ROOT, check=True, capture_output=True)
    assert json.loads((d / "left.json").read_text("utf-8"))["segments"] == []


# ---------- logo trôi ----------

def drift(t):  # trôi đều sang phải, 60 điểm ảnh mỗi giây
    return 50 + 60 * t, 700


def seen(t, left=0, right=0):
    x, y = drift(t)
    return t, (x + left, y, x + 200 - right, y + 60), 0


def test_logo_path_survives_being_hidden():
    whole = [seen(t / 2) for t in range(0, 40)]
    track = lambda hits: spots.tracks(hits, 20, 1440)[0]
    off = lambda tr: max((abs(a - b) for t in np.arange(0, 20, .1) if (at := spots.mark_at(tr, t)) for a, b in zip(at, (*drift(t), drift(t)[0] + 200, 760))), default=999)
    assert len(track(whole)["path"]) == 1 and len(track(whole)["path"][0]) == 2 and off(track(whole)) < 1  # trôi đều thì chỉ cần hai mốc
    half = [seen(t / 2, *((90, 0) if 12 < t < 24 else (0, 0))) for t in range(0, 40)]  # chữ khác che mất nửa đầu trong 6 giây
    assert len(track(half)["path"]) == 1 and off(track(half)) < 6
    gone = [h for h in whole if not 3 < h[0] < 17]  # khuất hẳn 14 giây
    assert len(track(gone)["path"]) == 1 and off(track(gone)) < 6
    jump = [seen(t / 2) for t in range(0, 16)] + [(t / 2, (900, 100, 1100, 160), 0) for t in range(16, 40)]  # nhảy sang góc khác: hai đường
    assert [p[0][0] < 1 or p[0][1] > 800 for p in track(jump)["path"]] == [True, True]


def test_logo_is_peeled_off_the_line_it_touches():
    tr, line = spots.tracks([seen(t / 2) for t in range(40)], 20, 1440), {"t": 5, "score": .95, "box": (350, 700, 950, 760)}  # logo đang ở 350..550
    cut = spots.peel({**line, "text": "惊奇爷爷今晚我去守坟吧"}, tr, ["惊奇爷爷"])
    assert cut["text"] == "今晚我去守坟吧" and cut["box"][0] > 500 and cut["dirty"]
    assert spots.peel({**line, "box": (350, 700, 550, 760), "text": "惊奇爷爷"}, tr, ["惊奇爷爷"]) is None
    assert spots.peel({**line, "box": (350, 700, 500, 760), "text": "惊奇爷"}, tr, ["惊奇爷爷"]) is None  # đọc thiếu một chữ
    far = {**line, "box": (350, 200, 550, 260), "text": "爷爷"}
    assert spots.peel(far, tr, ["惊奇爷爷"]) == far  # bảng tên có chữ giống logo nhưng ở chỗ khác


def test_effect_text_is_covered_while_it_zooms_in_and_cover_images_are_cut():
    b = {"start": 5., "end": 8., "rows": [{"text": "万鼠拜坟", "box": (400, 400, 900, 520)}]}
    flash = {"text": "万鼠拜坟", "start": 4.9, "end": 5., "box": (200, 300, 1100, 640)}
    assert spots.flashes([flash], [b], 1 / 30, 1440, 1080) == 0
    (wide, high, way), = b["flash"]
    assert wide * 1440 > 899 and high * 1080 > 339 and way[0][0] < 4.9 and way[-1][0] >= 5
    assert spots.flashes([{"text": "合集下葬", "start": 0., "end": .033, "box": (0, 0, 500, 200)}], [b], 1 / 30, 1440, 1080) == .033


# ---------- nhận ra kiểu video ----------

def hit(text, x, y, w=.12, h=.05):
    return {"text": text, "box": (x - w / 2, y - h / 2, x + w / 2, y + h / 2), "score": .95}


def test_mode_is_chosen_by_where_the_text_is():
    r, words = random.Random(3), "天地玄黄宇宙洪荒日月盈昃辰宿列张寒来暑往秋收冬藏闰余成岁律吕调阳云腾致雨露结为霜金生丽水玉出昆冈剑号巨阙珠称夜光果珍李柰菜重芥姜"
    line = lambda n=7: "".join(r.sample(words, n))
    band = {"y0": .86, "y1": .92, "x0": .1, "x1": .9, "line": .05}
    logo = region(x=.75, y=.02, w=.24, h=.1, label="惊奇故事")
    film = [{"t": i, "hits": [hit(line(), .5, .89, .4), hit("惊奇故事" if i % 3 else "惊寄故亊", .87, .07)]} for i in range(100)]
    assert not detect.scattered(film, band, ["惊奇故事"], [logo])  # phụ đề một dải và logo, kể cả lúc đọc nhầm logo
    shop = [{"t": i, "hits": [hit(line(), .5, .89, .4)] + [hit("老王面馆", .2, .3)] * (i % 2)} for i in range(100)]
    assert not detect.scattered(shop, band, [], [])  # một tấm biển hiệu trong cảnh thì chưa phải
    tale = [{"t": i, "hits": [hit(line(), r.uniform(.2, .8), r.uniform(.2, .6), .3), hit("大伯", .7, .85)]} for i in range(100)]
    assert detect.scattered(tale, None, [], []) and detect.scattered(tale, band, [], [])


def test_names_and_titles_are_not_taken_for_logos():
    r = random.Random(4)
    frames = [{"t": i, "hits": [hit("去世的爷爷去哪了", .5, .08, .4, .08), hit("惊奇爷爷", (i * .013) % 1, .6), hit("@故事会", .9, .95), *([hit("大伯", r.uniform(.3, .7), .85)] if i % 5 < 2 else [])]} for i in range(100)]
    marks = ["去世的爷爷去哪了", "惊奇爷爷", "大伯", "@故事会"]
    regions = [region(id=i, label=n) for i, n in enumerate([*marks, "Logo"], 1)]
    left, names = detect.true_marks(frames, regions, marks, 1440, 1080)
    assert names == ["惊奇爷爷", "@故事会"] and [q["label"] for q in left] == ["惊奇爷爷", "@故事会", "Logo"]


def test_speech_only_fills_gaps_when_people_read_the_screen():
    screen = [{**said(1, 0, 3, "", "我读大四那年爷爷去世了"), "vi": ""}, {**said(2, 5, 8, "", "爷爷的坟有古怪"), "vi": ""}, {**said(3, 0, 9, "", "大伯", role="name"), "vi": ""}]
    read = [{"start": .1, "end": 2.9, "zh": "我读大四那年,爷爷去世了"}, {"start": 5.2, "end": 7.8, "zh": "爷爷的坟有古怪"}, {"start": 9, "end": 11, "zh": "于是我们去找了先生"}]
    out, ignored = detect.with_speech(screen, read, 12)
    assert not ignored and [s["zh"] for s in out if s["src"] == "asr"] == ["于是我们去找了先生"] and [s["id"] for s in out] == [1, 2, 3, 4]
    song = [{"start": i * 2, "end": i * 2 + 1.9, "zh": z} for i, z in enumerate(["月亮代表我的心", "你问我爱你有多深", "我爱你有几分", "轻轻的一个吻", "已经打动我的心"])]
    out, ignored = detect.with_speech(screen, song, 12)
    assert out == screen and ignored  # lời bài hát thì bỏ, có báo
    assert detect.with_speech(screen, [], 12) == (screen, False)


# ---------- dịch ----------

def test_name_tags_are_translated_once_and_everyone_knows_who_speaks(monkeypatch):
    segs = [{**said(1, 0, 9, "", "去世的爷爷去哪了", role="title", most=20)}, said(2, 0, 2, "", "大伯", role="name", most=9), said(3, 0, 2, "", "这坟有古怪", who="大伯"), said(4, 2, 4, "", "那天晚上", role="tale"),
            said(5, 4, 6, "", "大伯", role="name", most=9), said(6, 4, 4.5, "", "爷爷si了", who="我"), seg(7, 6, 8, "再见", "")]
    asked = []

    def fake(cfg, system, user, schema, cancel=None):
        asked.append((system, user))
        if schema is translate.CONTEXT:
            return {"summary": "Truyện ma", "glossary": {"大伯": "Bác cả"}}
        return {"items": [{"id": i["id"], "vi": f"câu {i['zh']}".replace("câu 大伯", "Bác cả")} for i in json.loads(user.split("Dịch các câu sau:\n")[1])]}
    monkeypatch.setattr(llm, "ask_json", fake)
    ctx = translate.build_context({}, segs, name="爷爷去哪了 合集")
    text = asked[0][1]
    assert "Tên video: 爷爷去哪了 合集" in text and "Bảng tên treo dưới chân các nhân vật: 大伯\n" in text and "[大伯] 这坟有古怪" in text and "[lời kể] 那天晚上" in text and "\n再见" in text
    got = {}
    assert translate.translate({}, segs, {s["id"] for s in segs}, ctx, lambda g, _: got.update(g)) == []
    system, user = asked[1]
    items = {i["id"]: i for i in json.loads(user.split("Dịch các câu sau:\n")[1])}
    assert set(items) == {1, 2, 3, 4, 6, 7} and set(got) == {1, 2, 3, 4, 5, 6, 7} and got[2] == got[5] == "Bác cả"  # bảng tên thứ hai theo bảng tên đầu
    assert items[3]["who"] == "大伯" and items[3]["kind"] == "lời thoại" and items[2]["kind"] == "bảng tên" and items[2]["max"] == 9 and "kind" not in items[7]
    assert items[6]["max"] == 14 and items[1]["max"] == 20 and translate.SPOTS in system
    got.clear()
    translate.translate({}, segs, {5}, ctx, lambda g, _: got.update(g))  # dịch lại một bảng tên thì mọi bảng cùng tên đổi theo
    assert set(got) == {2, 5}
    translate.translate({}, [segs[-1]], {7}, {}, lambda g, _: None)
    assert translate.SPOTS not in asked[-1][0]  # video thường thì không kèm luật cho chữ trên hình


# ---------- đi hết một vòng ----------

PID = "0123456789ab"


def test_spots_survive_saving(client):
    db.create(PID, "x", "a.mp4", {"width": 100, "height": 100, "duration": 9, "has_audio": False, "fps": 25})
    full = said(1, 0, 2, cover=[[.3, .1, [[0, .1, .2], [2, -.1, .2]]]], path=[[0, 0, 0], [2, -.2, 0]], edge=None)
    drift = region(span="path", path=[[[0, -.05, .1], [9, .9, .1]]])
    assert client.patch(f"/api/projects/{PID}", json={"segments": [full, seg(2, 3, 4)], "regions": [drift]}).status_code == 200
    p = client.get(f"/api/projects/{PID}").json()
    assert p["segments"][0]["spot"] == {**full["spot"], "at": None, "size": None} and "spot" not in p["segments"][1]
    assert p["regions"][0]["path"] == drift["path"] and p["regions"][0]["span"] == "path"
    k = p["segments"][0]["spot"]
    for bad in ({"role": "khác"}, {"cell": 0}, {"fill": "vàng"}, {"box": [0, 0, 9, 1]}, {"size": 50}, {"at": [.1]}):
        assert client.patch(f"/api/projects/{PID}", json={"segments": [{**p["segments"][0], "spot": {**k, **bad}}]}).status_code == 422, bad
    client.patch(f"/api/projects/{PID}", json={"context": {"summary": "a", "glossary": "b"}})
    assert db.get(PID)["context"] == {"summary": "a", "glossary": "b", "mine": True}


def test_only_spoken_lines_are_read_aloud_and_exported_as_srt():
    segs = [said(1, 0, 9, "Ông đi đâu?", role="title"), said(2, 0, 3, "Bác cả", role="name"), said(3, 0, 3, "Mộ có gì lạ"), said(4, 3, 5, "Tối hôm đó", role="tale"), seg(5, 6, 8)]
    p = {"segments": segs, "info": {"duration": 9, "width": 100, "height": 100}, "cuts": [], "rate": 1, "voice": {**config.DEFAULT_VOICE, "on": True, "subs": False}, "style": db.DEFAULT_STYLE, "canvas": config.DEFAULT_CANVAS}
    assert [r["id"] for r in voice.script(p)[0]] == [3, 4, 5]
    assert "Bác cả" not in (s := render.srt(segs)) and s.count("-->") == 3
    sheet = render.ass(p)
    assert "Bác cả" in sheet and "Ông đi đâu?" in sheet and "Mộ có gì lạ" not in sheet and "Xin chào" not in sheet  # có thuyết minh, không hiện phụ đề: tên và tiêu đề vẫn còn


def test_new_video_with_text_everywhere(data, monkeypatch):
    db.create(PID, "x", "a.mp4", {"width": 1440, "height": 1080, "duration": 20, "has_audio": True, "fps": 30, "vcodec": "h264", "acodec": "aac"})
    seen = {"segments": [{**said(1, 0, 3, "", "爷爷去世了", role="tale"), "vi": ""}], "regions": [{"kind": "logo", "label": "惊奇", "x": 0, "y": .1, "w": .1, "h": .1, "ranges": None, "span": "path", "path": [[[0, 0, .1], [20, .9, .1]]]}],
            "still": False, "band": None, "all": True, "head": .033}
    song = {"segments": [{"start": 4 * i, "end": 4 * i + 3, "zh": z} for i, z in enumerate("月亮代表我的心 你问我爱你有多深 轻轻的一个吻 已经打动我的心".split())], "language": "zh"}
    monkeypatch.setattr(jobs, "_together", lambda *_: {"Đọc hình": seen, "Nghe lời thoại": song})
    monkeypatch.setattr(media, "needs_proxy", lambda *_: False)
    jobs._analyze(PID, jobs.Reporter(PID), threading.Event())
    p = db.get(PID)
    assert p["cuts"] == [[0, .033]] and p["segments"][0]["spot"]["role"] == "tale" and p["regions"][0]["span"] == "path" and len(p["segments"]) == 1
    assert len(p["warnings"]) == 2 and "Chỉ nghe lời thoại" in p["warnings"][0]
    for mine in (False, True):
        db.update(PID, cuts=[[5, 6]], context={"summary": "Vlog du lịch", "glossary": "", "mine": mine})
        jobs._analyze(PID, jobs.Reporter(PID), threading.Event())
        p = db.get(PID)
        assert p["cuts"] == [[5, 6]] and bool(p["context"]) == mine  # người dùng đã tự cắt, tự viết bối cảnh thì không đụng vào; LLM đoán theo lời cũ thì bỏ
