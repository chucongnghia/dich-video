"""Phần tính toán thuần của nhận diện: OCR, logo, câu nói."""
import json
import types
import wave

import cv2
import numpy as np
import pytest

from app import asr_worker, detect


def ocr(*rows):  # (t, chữ) hoặc (t, chữ, nét chữ đã đổi?)
    return [(r[0], r[1], .9, len(r) > 2 and r[2]) for r in rows]


def words(text, step=.3, at=0.0):
    return [(at + i * step, at + (i + 1) * step, c) for i, c in enumerate(text)]


# ---------- gộp chữ đọc được thành câu ----------

def test_group_ocr_merges_noise_and_keeps_boundaries():
    s = ocr((0, ""), (.25, "你好世界"), (.5, "你好世畀"), (.75, "你好世界"), (1, ""), (1.25, "再见朋友"), (1.5, "再见朋友"), (3, "闪"))
    out = detect.group_ocr(s, .25, 5)
    assert [x["zh"] for x in out] == ["你好世界", "再见朋友"]  # chữ chỉ lóe lên một khung thì bỏ
    assert out[0]["end"] <= out[1]["start"] and abs(out[0]["start"] - .125) < 1e-6


def test_group_ocr_splits_similar_lines_only_when_strokes_change():
    a = [(i / 8, "你好吗") for i in range(8)]
    b = [(1 + i / 8, "你好啊") for i in range(8)]
    assert len(detect.group_ocr(ocr(*a, *b), 1 / 8, 3)) == 1  # nét chữ không đổi: chỉ là đọc nhầm một chữ
    assert [x["zh"] for x in detect.group_ocr(ocr(*a, (*b[0], True), *b[1:]), 1 / 8, 3)] == ["你好吗", "你好啊"]


def test_bilingual_rows_keep_only_chinese():
    line = .04
    hits = [(.3, .84, .7, .87, "I will wait for you"), (.5, .80, .7, .84, "等你"), (.3, .80, .5, .84, "我会")]
    assert detect.rows(hits, line) == "我会 等你"
    assert detect.rows(hits[:1], line) == "I will wait for you"


def grad(img):
    return cv2.Sobel(img, cv2.CV_32F, 1, 0), cv2.Sobel(img, cv2.CV_32F, 0, 1)


def test_strokes_follow_text_not_background():
    rng = np.random.default_rng(0)

    def shot(*texts):
        g = cv2.GaussianBlur(rng.integers(0, 160, (60, 400), np.uint8), (0, 0), 3)
        for i, t in enumerate(texts):
            cv2.putText(g, t, (20, 28 + 26 * i), 0, .8, 0, 5)
            cv2.putText(g, t, (20, 28 + 26 * i), 0, .8, 255, 2)
        return grad(g)

    eye = detect.Strokes(shot("HELLO WORLD"), [(18, 5, 200, 34)])
    assert eye.kept(shot("HELLO WORLD")) > .85 and not eye.grew(shot("HELLO WORLD"))  # nền đổi, chữ còn
    assert eye.kept(shot()) < .4 and eye.kept(shot("GOODBYE MOON")) < .75
    assert eye.grew(shot("HELLO WORLD", "SECOND LINE"))


def test_text_tone():
    white = np.full((40, 200), 40, np.uint8)
    cv2.putText(white, "TEXT", (20, 30), 0, 1, 255, 3)
    assert not detect.dark_text(white, (15, 4, 110, 36)) and detect.dark_text(255 - white, (15, 4, 110, 36))


# ---------- vùng che phụ đề ----------

def test_covers_hug_each_line():
    segs = [{"start": 0, "end": 2, "zh": "一行的字幕"}, {"start": 3, "end": 5, "zh": "两行的字幕 上面还有"}]
    samples = [(1, "一行的字幕", (.35, .88, .65, .93), False), (4, "两行的字幕 上面还有", (.1, .82, .85, .93), True), (6, "", None, False)]
    fit = detect.fit_boxes(segs, samples, .05, 9 / 16, 10)
    one, two = fit
    assert one[:2] == [0, 2.15] and one[2] > .3 and one[3] > .86 and one[6] is False
    assert two[:2] == [2.85, 5.15] and two[2] < .1 and two[2] + two[4] > .85 and two[3] < .82 and two[6] is True
    r = detect.subtitle_region(fit)
    assert r["span"] == "fit" and r["x"] == two[2] and r["y"] == two[3] and r["ranges"] == [[0, 2.15], [2.85, 5.15]]
    assert detect.subtitle_region([]) is None


def test_scene_text_is_not_a_subtitle():
    segs = [{"start": i * 2, "end": i * 2 + 1.5, "zh": f"正常的字幕第{i}句"} for i in range(9)]
    fit = [[s["start"], s["end"], .3, .85, .4, .05, False] for s in segs]
    sign, shop = {"start": 20, "end": 22, "zh": "米店"}, {"start": 24, "end": 26, "zh": "好的"}
    out, boxes = detect.drop_scene_text([*segs, sign, shop], [*fit, [20, 22, .7, .85, .1, .05, False], [24, 26, .45, .85, .1, .05, False]])
    assert [s["zh"] for s in out[9:]] == ["好的"] and len(boxes) == 10  # chữ ngắn lệch hẳn sang bên là biển hiệu


# ---------- watermark, logo, dải phụ đề ----------

def test_marks_vs_subtitles():
    frames = [{"t": float(i), "hits": [
        {"box": (.7, .05, .95, .1) if i % 10 < 5 else (.05, .7, .3, .75), "text": "抖音号abc"},
        {"box": (.3, .85, .7, .92), "text": f"第{'一二三四五六七八九十'[i // 3 % 10]}句不同的话{chr(0x4e00 + i // 3 * 7)}{chr(0x5e00 + i // 3 * 9)}"}]} for i in range(30)]
    regions, marks = detect.find_text_marks(frames, 30)
    assert marks == ["抖音号abc"] and len(regions) == 2 and all(r["ranges"] for r in regions)
    band = detect.find_subtitle_band(frames, marks)
    assert band and abs(band["y0"] - .85) < .01


def test_long_line_in_short_video_is_not_a_watermark():
    frames = [{"t": i * .5, "hits": [{"box": (.7, .05, .95, .1), "text": "抖音号abc"},
                                     {"box": (.3, .6, .7, .64), "text": "这是第一句话" if i < 7 else "然后说第二句" if i < 13 else "最后再见各位"}]} for i in range(18)]
    regions, marks = detect.find_text_marks(frames, 9)
    assert marks == ["抖音号abc"] and regions[0]["ranges"] is None
    assert detect.find_subtitle_band(frames, marks)


def test_watermark_read_two_ways_is_one_region():
    frames = [{"t": float(i), "hits": [{"box": (.02, .03, .3, .06), "text": ["冻僵の冰凌bilibili", "东疆水凌 bilibili"][i % 2]}]} for i in range(20)]
    regions, _ = detect.find_text_marks(frames, 20)
    assert len(regions) == 1 and regions[0]["ranges"] is None


def test_page_of_text_has_no_band_and_no_marks():
    lines = [chr(0x4e00 + k * 37) * 3 + chr(0x5000 + k * 91) * 5 + chr(0x6000 + k * 53) * 6 for k in range(40)]
    frames = [{"t": float(i), "hits": [{"box": (.1, .1 + .1 * k, .9, .15 + .1 * k), "text": lines[(i // 5 + k) % 40]} for k in range(8)]}
              for i in range(40)]
    regions, marks = detect.find_text_marks(frames, 40)
    assert regions == [] and detect.find_subtitle_band(frames, marks) is None


def test_letterbox_edges_do_not_look_like_a_still_scene():
    rng = np.random.default_rng(1)
    fr = []
    for _ in range(40):
        g = np.full((480, 270), 40, np.uint8)
        g[160:320] = 90 + np.kron(rng.integers(0, 120, (16, 27), np.uint8), np.ones((10, 10), np.uint8))
        fr.append(g)
    assert detect.find_static_logo(fr, []) == ([], False)


def test_static_logo_found_and_still_scene_skipped():
    rng = np.random.default_rng(0)
    fr = []
    for _ in range(20):
        g = np.kron(rng.integers(0, 120, (27, 48), np.uint8), np.ones((10, 10), np.uint8))
        g[20:50, 20:70] = 0
        g[24:46, 24:66] = 255
        fr.append(g)
    logos, still = detect.find_static_logo(fr, [])
    assert not still and len(logos) == 1 and logos[0]["x"] < .06 and logos[0]["y"] < .1
    assert detect.find_static_logo([fr[0]] * 20, []) == ([], True)


# ---------- lời thoại ----------

def test_split_words_on_punctuation_and_length():
    assert [s["zh"] for s in detect.split_words(words("今天天气很好。我们去公园玩吧！"))] == ["今天天气很好。", "我们去公园玩吧！"]
    parts = detect.split_words(words("字" * 60, .1))
    assert all(len(s["zh"]) <= 22 for s in parts) and sum(len(s["zh"]) for s in parts) == 60
    assert all(a["end"] <= b["start"] for a, b in zip(parts, parts[1:]))


def test_split_words_keeps_decimals_and_pulls_back_strays():
    text = detect.split_words(words("价格是") + [(.9, 1.2, "6."), (1.2, 1.5, "4"), (1.5, 1.8, "块钱")])
    assert [s["zh"] for s in text] == ["价格是6.4块钱"]
    stray = detect.split_words([(0, .2, "我"), *words("们一起走吧", at=5)])  # chữ đầu bị đặt sớm 5 giây
    assert len(stray) == 1 and stray[0]["zh"] == "我们一起走吧" and stray[0]["start"] > 4.5


def test_bogus_lines_are_dropped():
    s = lambda *t: [{"start": i, "end": i + 1, "zh": x} for i, x in enumerate(t)]
    assert [x["zh"] for x in detect.drop_bogus(s("真的话", "请不吝点赞 订阅 转发", "谢谢观看"))] == ["真的话"]
    assert detect.drop_bogus(s("啦啦啦", "啦啦啦", "啦啦啦", "啦啦啦", "再说")) == [{"start": 4, "end": 5, "zh": "再说"}]
    assert len(detect.drop_bogus(s("好的", "好的", "走吧"))) == 3  # người ta vẫn nói lặp vài lần


def test_language_needs_strong_evidence_to_leave_chinese():
    class Model:
        def __init__(self, *votes):
            self.votes, self.i = votes, 0

        def detect_language(self, _):
            v = self.votes[self.i % len(self.votes)]
            self.i += 1
            return max(v, key=v.get), max(v.values()), list(v.items())

    long, short = np.zeros(200 * 16000, np.float32), np.zeros(20 * 16000, np.float32)
    assert asr_worker.language(Model({"en": .95, "zh": .02}, {"zh": .9}, {"yue": .8}), long) == "zh"
    assert asr_worker.language(Model({"ja": .97, "zh": .01}), long) == "ja"
    assert asr_worker.language(Model({"ko": .5, "zh": .1}), short) == "zh"


def test_merge_prefers_ocr_and_fills_gap():
    out = detect.merge_sources([{"start": 0, "end": 2, "zh": "甲乙丙"}, {"start": 5, "end": 7, "zh": "丁戊己"}],
                               [{"start": .1, "end": 1.9, "zh": "甲乙饼"}, {"start": 3, "end": 4.5, "zh": "中间的话"}])
    assert [(s["zh"], s["src"]) for s in out] == [("甲乙丙", "ocr"), ("中间的话", "asr"), ("丁戊己", "ocr")]
    assert [s["id"] for s in out] == [1, 2, 3]


def test_sign_on_screen_does_not_hide_speech():
    talk = [{"start": 1 + 4 * i, "end": 4 + 4 * i, "zh": f"说的第{i}句话"} for i in range(4)]
    out = detect.merge_sources([{"start": 0, "end": 18, "zh": "本店今日特价"}], talk)
    assert [s["src"] for s in out] == ["asr"] * 4


def test_speech_level_and_doubtful_lines(tmp_path, monkeypatch):
    """Bản thu quá to được đưa về mức chuẩn trước khi lọc tiếng nói; câu model đoán bừa trên nền nhạc bị bỏ."""
    import faster_whisper
    tone = np.sin(np.arange(asr_worker.RATE * 4) / 9).astype(np.float32)
    rms = [float(np.sqrt((asr_worker.level(tone * k) ** 2).mean())) for k in (.02, .9)]
    assert rms[0] == pytest.approx(rms[1], rel=.01) and .03 < rms[0] < .1
    assert not asr_worker.level(np.zeros(9000, np.float32)).any() and len(asr_worker.level(np.zeros(10, np.float32))) == 10

    seen = {}

    def line(a, text, logprob):
        return types.SimpleNamespace(start=a, end=a + 1, text=text, words=None, avg_logprob=logprob, no_speech_prob=0)

    class Model:
        def __init__(self, *a, **k): pass

        def detect_language(self, pcm):
            return "zh", 1, [("zh", 1.0)]

        def transcribe(self, pcm, **k):
            seen.update(k, peak=float(abs(pcm).max()))
            return iter([line(0, "你好", -.3), line(2, "他又要均衡在一起", -3.07)]), None

    monkeypatch.setattr(faster_whisper, "WhisperModel", Model)
    monkeypatch.setattr(asr_worker, "fetch_model", lambda *a: "x")
    with wave.open(str(tmp_path / "a.wav"), "wb") as w:
        w.setparams((1, 2, asr_worker.RATE, 0, "NONE", ""))
        w.writeframes((tone * 32000).astype(np.int16).tobytes())
    monkeypatch.setattr("sys.argv", ["x", str(tmp_path / "a.wav"), str(tmp_path / "a.json"), "m", str(tmp_path), "cpu", "4"])
    asr_worker.main()
    assert [s["zh"] for s in json.loads((tmp_path / "a.json").read_text())["segments"]] == ["你好"]
    assert seen["peak"] < .2 and seen["hotwords"]
