"""Phần tính toán thuần: tìm vùng phụ đề, watermark, logo và gộp chữ thành phụ đề. Tọa độ đều theo tỉ lệ 0..1."""
from __future__ import annotations

import re
import statistics
import unicodedata
from collections import Counter
from difflib import SequenceMatcher

import cv2
import numpy as np

CJK = re.compile(r"[\u3400-\u9fff]")


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).lower()
    return "".join(c for c in s if c.isalnum())


def tidy(s: str) -> str:
    """Dấu “……” của tiếng Trung luôn rộng hai ô chữ; bộ đọc hay thấy nó thành một dãy số 8 hoặc chỉ một dấu “…”."""
    return re.sub(r"…+|(?<=[\u3400-\u9fff，！？!?])8{2,}(?!\d)", "……", s).strip(" |_")


def similar(a: str, b: str) -> float:
    a, b = norm(a), norm(b)
    if not a or not b:
        return 0.0
    return 1.0 if a == b else SequenceMatcher(None, a, b, autojunk=False).ratio()


def clamp_box(x0, y0, x1, y1) -> dict:
    x0, y0 = max(0.0, float(x0)), max(0.0, float(y0))
    x1, y1 = min(1.0, float(x1)), min(1.0, float(y1))
    return {"x": round(x0, 4), "y": round(y0, 4), "w": round(max(0.0, x1 - x0), 4), "h": round(max(0.0, y1 - y0), 4)}


def merge_ranges(times: list[tuple[float, float]], gap: float) -> list[list[float]]:
    out: list[list[float]] = []
    for a, b in sorted(times):
        if out and a - out[-1][1] <= gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [[round(a, 3), round(b, 3)] for a, b in out]


# ---------- watermark dạng chữ ----------

def find_text_marks(frames: list[dict], duration: float) -> tuple[list[dict], list[str]]:
    """frames: [{t, hits:[{box:(x0,y0,x1,y1), text}]}]. Cùng một chữ lặp ở nhiều khung = watermark, dù nó nhảy chỗ."""
    n = len(frames)
    if n < 5:
        return [], []
    step = duration / n
    clusters: list[dict] = []
    for f in frames:
        for h in f["hits"]:
            if len(norm(h["text"])) < 2:
                continue
            c = next((c for c in clusters if similar(c["text"], h["text"]) >= 0.75), None)
            if c is None:
                c = {"text": h["text"], "hits": []}
                clusters.append(c)
            c["hits"].append((f["t"], h["box"]))
    regions, texts = [], []
    for c in clusters:
        seen = len({t for t, _ in c["hits"]})
        ts = [t for t, _ in c["hits"]]
        # Câu phụ đề trong video ngắn cũng có thể chiếm nhiều khung, nhưng không trải suốt video như watermark.
        if seen < max(4, 0.3 * n) or max(ts) - min(ts) < 0.6 * duration:
            continue
        texts.append(c["text"])
        spots: list[list] = []
        for t, b in c["hits"]:
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            for s in spots:
                sb = s[0][1]
                if abs((sb[0] + sb[2]) / 2 - cx) < 0.06 and abs((sb[1] + sb[3]) / 2 - cy) < 0.04:
                    s.append((t, b))
                    break
            else:
                spots.append([(t, b)])
        spots = [s for s in spots if len(s) >= 2 or len(spots) > 1][:16]
        for s in spots:
            bs = np.array([b for _, b in s])
            x0, y0, x1, y1 = bs[:, 0].min(), bs[:, 1].min(), bs[:, 2].max(), bs[:, 3].max()
            px, py = 0.012, max(0.006, 0.25 * (y1 - y0))
            always = len(spots) == 1 and len({t for t, _ in s}) >= 0.6 * n
            regions.append({"kind": "logo", "label": c["text"][:30], **clamp_box(x0 - px, y0 - py, x1 + px, y1 + py),
                            "ranges": None if always else merge_ranges(
                                [(max(0, t - step), min(duration, t + step)) for t, _ in s], step)})
    regions = _merge_marks(regions, duration)
    if sum(r["w"] * r["h"] for r in regions) > .35:  # cả trang chữ (văn bản, bảng, slide) thì không phải watermark
        regions = [r for r in regions if r["ranges"] is None and r["w"] < .45]
    return regions, texts


def _merge_marks(regions: list[dict], duration: float) -> list[dict]:
    """Một watermark bị OCR đọc thành vài kiểu chữ sẽ ra vài khung chồng nhau: gộp lại."""
    out: list[dict] = []
    for r in sorted(regions, key=lambda r: (r["ranges"] is not None, -r["w"] * r["h"])):
        for o in out:
            iw = min(r["x"] + r["w"], o["x"] + o["w"]) - max(r["x"], o["x"])
            ih = min(r["y"] + r["h"], o["y"] + o["h"]) - max(r["y"], o["y"])
            if iw > 0 and ih > 0 and iw * ih > .6 * min(r["w"] * r["h"], o["w"] * o["h"]):
                o.update(clamp_box(min(r["x"], o["x"]), min(r["y"], o["y"]), max(r["x"] + r["w"], o["x"] + o["w"]),
                                   max(r["y"] + r["h"], o["y"] + o["h"])))
                if o["ranges"] is not None:
                    o["ranges"] = merge_ranges([*o["ranges"], *r["ranges"]], .5)
                    if sum(b - a for a, b in o["ranges"]) > .8 * duration:
                        o["ranges"] = None
                break
        else:
            out.append(r)
    return out


# ---------- logo dạng hình ----------

def find_static_logo(grays: list[np.ndarray], avoid: list[dict]) -> tuple[list[dict], bool]:
    """Nét của logo đứng yên trong khi nền thay đổi. Trả (vùng, cảnh_gần_như_tĩnh)."""
    if len(grays) < 8:
        return [], False
    h, w = grays[0].shape
    sgx = np.zeros((h, w), np.float32)
    sgy, smag = sgx.copy(), sgx.copy()
    for g in grays:
        gx, gy = cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1)
        sgx += gx
        sgy += gy
        smag += cv2.magnitude(gx, gy)
    n = len(grays)
    mean_mag = cv2.magnitude(sgx, sgy) / n
    ratio = .75 if n >= 40 else .85  # ít khung thì dễ trùng hợp ngẫu nhiên hơn
    steady = ((mean_mag > 40) & (mean_mag / (smag / n + 1e-3) > ratio)).astype(np.uint8)
    # Mép giữa hình và dải nền trên/dưới (hay hai bên) là đường kẻ dài, không phải logo hay cảnh tĩnh.
    rows, cols = steady.mean(axis=1) > .5, steady.mean(axis=0) > .5
    if rows.mean() > .1 or cols.mean() > .1:
        return [], True  # quá nhiều đường thì đúng là cả cảnh đứng yên
    steady[rows, :] = 0
    steady[:, cols] = 0
    centre = steady[int(h * .25):int(h * .75), int(w * .25):int(w * .75)]
    if centre.mean() > 0.02:
        return [], True
    for r in avoid:
        steady[int(r["y"] * h):int((r["y"] + r["h"]) * h) + 1, int(r["x"] * w):int((r["x"] + r["w"]) * w) + 1] = 0
    k = max(3, int(w * 0.02)) | 1
    blob = cv2.morphologyEx(steady, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8))
    cnt, _, st, _ = cv2.connectedComponentsWithStats(blob)
    boxes = []
    for i in range(1, cnt):
        x, y, bw, bh, _ = (int(v) for v in st[i])
        pixels = int(steady[y:y + bh, x:x + bw].sum())
        if pixels > 6:
            boxes.append([x, y, x + bw, y + bh, pixels])
    # Logo có viền rỗng hoặc nhiều chữ rời bị tách thành nhiều mảnh: gộp các mảnh gần nhau.
    gap, i = .05 * w, 0
    while i < len(boxes):
        a = boxes[i]
        j = next((j for j in range(i + 1, len(boxes)) if a[0] - gap <= boxes[j][2] and boxes[j][0] - gap <= a[2]
                  and a[1] - gap <= boxes[j][3] and boxes[j][1] - gap <= a[3]), None)
        if j is None:
            i += 1
            continue
        b = boxes.pop(j)
        boxes[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]), a[4] + b[4]]
        i = 0
    out = []
    for x0, y0, x1, y1, pixels in boxes:
        cx, cy = (x0 + x1) / 2 / w, (y0 + y1) / 2 / h
        edge = cx < .3 or cx > .7 or cy < .2 or cy > .8
        if edge and .015 < (x1 - x0) / w < .4 and .012 < (y1 - y0) / h < .3 and pixels > 25:
            out.append((pixels, {"kind": "logo", "label": "Logo", "ranges": None,
                                 **clamp_box(x0 / w - .008, y0 / h - .008, x1 / w + .008, y1 / h + .008)}))
    return [r for _, r in sorted(out, key=lambda p: -p[0])[:4]], False


# ---------- dải phụ đề ----------

def find_subtitle_band(frames: list[dict], marks: list[str]) -> dict | None:
    hits = [(i, h["box"], h["text"]) for i, f in enumerate(frames) for h in f["hits"]
            if CJK.search(h["text"]) and .25 < (h["box"][0] + h["box"][2]) / 2 < .75
            and .012 < h["box"][3] - h["box"][1] < .16 and not any(similar(h["text"], m) >= .7 for m in marks)]
    best, best_score = None, 0.0
    for _, b, _ in hits:
        yc, bh = (b[1] + b[3]) / 2, b[3] - b[1]
        grp = [x for x in hits if abs((x[1][1] + x[1][3]) / 2 - yc) < .6 * bh and .6 < (x[1][3] - x[1][1]) / bh < 1.7]
        nf = len({i for i, _, _ in grp})
        off = statistics.mean(abs((x[1][0] + x[1][2]) / 2 - .5) for x in grp)
        score = nf * (1.0 if yc > .5 else .4) * (1 - 2 * off)
        if score > best_score:
            best, best_score = grp, score
    if not best:
        return None
    nf, nt = len({i for i, _, _ in best}), len({norm(t) for _, _, t in best})
    # Cả trang chữ (văn bản cuộn, slide) thì không có phụ đề để đọc theo dòng.
    pages = sum(sum(h["box"][2] - h["box"][0] > .5 for h in frames[i]["hits"]) >= 5 for i in {i for i, _, _ in best})
    if pages > nf / 2:
        return None
    if nt < 3 or nf < max(3, .06 * len(frames)):
        return None
    a = np.array([b for _, b, _ in best])
    y0, y1 = np.percentile(a[:, 1], 5), np.percentile(a[:, 3], 95)
    half = max(.5 - a[:, 0].min(), a[:, 2].max() - .5, .25)
    lh = float(np.median(a[:, 3] - a[:, 1]))
    return {"y0": float(y0), "y1": float(y1), "x0": max(0., .5 - half), "x1": min(1., .5 + half), "line": lh}


def scattered(frames: list[dict], band: dict | None, marks: list[str], regions: list[dict]) -> bool:
    """Chữ Trung nằm rải khắp hình (lời thoại trên đầu nhân vật, lời kể, bảng tên) chứ không chỉ ở một dải phụ đề?
    Không tính watermark, kể cả những lần đọc nhầm: chữ nằm trong khung của nó."""
    count, texts = 0, []
    for f in frames:
        found = []
        for h in f["hits"]:
            x, y = (h["box"][0] + h["box"][2]) / 2, (h["box"][1] + h["box"][3]) / 2
            if len(CJK.findall(h["text"])) > 1 and not any(similar(h["text"], m) >= .7 for m in marks) \
                    and not (band and band["y0"] - 1.6 * band["line"] < y < band["y1"] + 1.6 * band["line"]) \
                    and not any(r["ranges"] is None and r["x"] < x < r["x"] + r["w"] and r["y"] < y < r["y"] + r["h"] for r in regions):
                found.append(h["text"])
        count += bool(found)
        texts += [t for t in found if not any(similar(t, o) >= .6 for o in texts)]
    return count >= .25 * len(frames) and len(texts) >= 5


BRAND = re.compile(r"[a-z0-9@]{3}|抖音|快手|小红书|视频号|西瓜|微博|公众号|哔哩", re.I)


def true_marks(frames: list[dict], regions: list[dict], marks: list[str], width: int, height: int) -> tuple[list[dict], list[str]]:
    """Video có chữ khắp hình thì chữ lặp lại nhiều có khi là tiêu đề, hay bảng tên của nhân vật chính: phải dịch chứ không phải che.
    Trả (regions, marks) chỉ còn watermark thật: chữ có tên trang mạng, chữ có mặt gần như suốt video mà không nằm yên giữa hình."""
    keep = []
    for m in marks:
        at = [(i, h["box"]) for i, f in enumerate(frames) for h in f["hits"] if similar(h["text"], m) >= .75]
        if not at:
            continue
        xs, ys, n = [(b[0] + b[2]) / 2 for _, b in at], [(b[1] + b[3]) / 2 for _, b in at], len(CJK.findall(m))
        seen, still = len({i for i, _ in at}) / len(frames), max(xs) - min(xs) < .06 and max(ys) - min(ys) < .04
        x, y, tall = statistics.median(xs), statistics.median(ys), statistics.median(b[3] - b[1] for _, b in at) * height / min(width, height)
        title = still and n >= 4 and tall > .045 and .25 < x < .75
        tag = not BRAND.search(m) and (seen < (.6 if still else .75) or still and n <= 6 and .15 < x < .85 and .2 < y < .95)
        if not title and not tag:
            keep.append(m)
    return [r for r in regions if r["label"] == "Logo" or any(similar(r["label"], m) >= .7 for m in keep)], keep


def rows(hits: list[tuple], line: float) -> str:
    """Xếp các mảnh (x0, y0, x1, y1, chữ) thành dòng rồi nối lại. Phụ đề song ngữ: chỉ lấy dòng có chữ Trung."""
    out: list[tuple[float, list]] = []
    for h in sorted(hits, key=lambda h: h[1] + h[3]):
        c = (h[1] + h[3]) / 2
        if out and c - out[-1][0] < .5 * line:
            out[-1][1].append(h)
        else:
            out.append((c, [h]))
    texts = [" ".join(h[4].strip() for h in sorted(r)) for _, r in out]
    return " ".join([t for t in texts if CJK.search(t)] or texts)


class Strokes:
    """Nhớ nét của dòng chữ vừa đọc, để biết khung sau còn đúng chữ đó không mà khỏi đọc lại (đọc chữ rất tốn CPU)."""

    def __init__(self, grad: tuple[np.ndarray, np.ndarray], boxes: list[tuple]):
        gx, gy = grad
        mag = cv2.magnitude(gx, gy)
        inside = np.zeros(mag.shape, bool)
        for x0, y0, x1, y1 in boxes:
            inside[int(y0):int(y1) + 1, int(x0):int(x1) + 1] = True
        self.level = .5 * float(np.percentile(mag[inside], 95)) if inside.any() else 1e9
        self.at, self.around = inside & (mag > self.level), ~inside
        self.gx, self.gy = gx[self.at], gy[self.at]
        self.power = float((self.gx ** 2 + self.gy ** 2).sum()) or 1.
        self.others = int((mag[self.around] > self.level).sum())

    def kept(self, grad) -> float:
        """1 = nét cũ còn nguyên, 0 = đã mất. Chỉ xét chỗ có nét nên nền phía sau chuyển động không ảnh hưởng."""
        return float((grad[0][self.at] * self.gx + grad[1][self.at] * self.gy).sum()) / self.power

    def grew(self, grad) -> bool:
        """Có thêm nét đậm bên ngoài: câu dài thêm hoặc hiện thêm dòng."""
        mag = cv2.magnitude(*grad)
        return int((mag[self.around] > self.level).sum()) > self.others + max(20, .15 * len(self.gx))


def dark_text(gray: np.ndarray, box: tuple) -> bool:
    """Chữ tối trên nền sáng? Viền khung chữ là nền, nên xem viền thuộc nhóm điểm sáng hay nhóm điểm tối."""
    x0, y0, x1, y1 = (int(max(0, v)) for v in box)
    c = gray[y0:y1 + 1, x0:x1 + 1]
    if min(c.shape) < 5:
        return False
    b = cv2.threshold(c, 0, 1, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    return float(np.concatenate([b[0], b[-1], b[:, 0], b[:, -1]]).mean()) > .6


def group_ocr(samples: list[tuple], step: float, duration: float) -> list[dict]:
    """samples: (t, chữ, điểm tin cậy, nét chữ cũ đã mất?), chữ '' = trống. Gộp các mẫu liền nhau cùng nội dung thành câu."""
    segs: list[dict] = []
    cur = None
    for t, text, score, changed in samples:
        if not norm(text):
            continue
        # Nét chữ đã đổi thì phải giống gần hết mới là một câu (你好吗 và 你好啊 là hai câu); còn nét cũ mà đọc hơi khác là do OCR.
        if cur and t - cur["last"] <= .65 and similar(cur["texts"][-1][0], text) >= (.8 if changed else .6):
            cur["last"] = t
            cur["texts"].append((text, score))
        else:
            cur = {"start": t, "last": t, "texts": [(text, score)]}
            segs.append(cur)
    out = []
    for i, s in enumerate(segs):
        if s["last"] - s["start"] + step < .3:
            continue  # chỉ lóe lên: thường là OCR đọc nhầm nền
        end = min(duration, s["last"] + step / 2)
        if i + 1 < len(segs):
            end = min(end, segs[i + 1]["start"])
        votes: Counter = Counter()
        for text, score in s["texts"]:
            votes[text] += score
        text = max(votes, key=lambda x: (votes[x], len(x)))
        out.append({"start": round(max(0, s["start"] - step / 2), 3), "end": round(max(end, s["start"] + step / 2), 3),
                    "zh": text, "score": round(max(c for t, c in s["texts"] if t == text), 3)})
    for a, b in zip(out, out[1:]):
        a["end"] = min(a["end"], b["start"])
    return [s for s in out if s["end"] - s["start"] > .15 and CJK.search(s["zh"])]


def fit_boxes(segs: list[dict], samples: list[tuple], line: float, aspect: float, duration: float) -> list[list[float]]:
    """Khung che ôm sát từng câu: [từ, đến, x, y, w, h, chữ tối?], cùng thứ tự với segs.

    samples: (t, chữ, (x0, y0, x1, y1) | None, chữ tối?); line: chiều cao một dòng; aspect = cao/rộng của hình.
    """
    fit, px, py, k = [], .4 * line * aspect, .22 * line, 0
    for s in segs:
        while k < len(samples) and samples[k][0] < s["start"]:
            k += 1
        j, boxes, dark = k, [], 0
        while j < len(samples) and samples[j][0] <= s["end"]:
            if samples[j][2] and similar(samples[j][1], s["zh"]) >= .5:
                boxes.append(samples[j][2])
                dark += bool(samples[j][3])
            j += 1
        a = np.array(boxes)
        b = clamp_box(a[:, 0].min() - px, a[:, 1].min() - py, a[:, 2].max() + px, a[:, 3].max() + py)
        fit.append([round(max(0, s["start"] - .15), 3), round(min(duration, s["end"] + .15), 3), b["x"], b["y"], b["w"], b["h"],
                    dark > len(boxes) / 2])
    return fit


def drop_scene_text(segs: list[dict], fit: list[list[float]]) -> tuple[list[dict], list[list[float]]]:
    """Bỏ chữ trên cảnh vật (biển hiệu, bao bì) lọt vào dải phụ đề: rất ngắn mà lệch chỗ hoặc to hơn hẳn các câu khác."""
    if len(segs) < 8:
        return segs, fit
    off = [abs(r[2] + r[4] / 2 - .5) for r in fit]
    if statistics.median(off) > .02:
        return segs, fit  # phụ đề không căn giữa thì không so được
    tall, keep = 1.9 * statistics.median(r[5] for r in fit), []
    for i, s in enumerate(segs):
        short = len(CJK.findall(s["zh"])) <= 2
        odd = off[i] > .15 or fit[i][5] > tall or (off[i] > .02 and s["end"] - s["start"] < .5)
        if not (short and odd):
            keep.append(i)
    return [segs[i] for i in keep], [fit[i] for i in keep]


def subtitle_region(fit: list[list[float]]) -> dict | None:
    """Vùng che phụ đề cũ: fit là khung của từng câu, còn x, y, w, h là bao ngoài tất cả."""
    if not fit:
        return None
    a = np.array([r[:6] for r in fit])
    return {"kind": "subtitle", "label": "Phụ đề gốc", "span": "fit", "fit": fit,
            **clamp_box(a[:, 2].min(), a[:, 3].min(), (a[:, 2] + a[:, 4]).max(), (a[:, 3] + a[:, 5]).max()),
            "ranges": merge_ranges([(r[0], r[1]) for r in fit], .4)}


# ---------- giọng nói ----------

PUNCT = "，。！？；、,.!?;…"
BOGUS = re.compile(r"明镜与点点|请不吝点赞|字幕(由|志愿|提供|製作|制作|by)|amara\.org|中文字幕|(谢谢|感谢)(大家)?(的)?(观看|收看|收听)|下(期|集)再见|以下是普通话", re.I)


def split_words(words: list[tuple[float, float, str]], max_chars: int = 22, max_dur: float = 6.0) -> list[dict]:
    """Cắt một đoạn của Whisper (các từ kèm thời gian) thành câu phụ đề ngắn, ưu tiên cắt ở dấu câu hoặc chỗ nghỉ."""
    def size(ws):
        return sum(len(norm(w[2])) for w in ws)

    def stop(i, ws):  # dấu câu ngay sau từ i; dấu chấm giữa hai chữ số (6.4) thì không tính
        mark = ws[i][2].strip()[-1:]
        after = ws[i + 1][2].strip()[:1] if i + 1 < len(ws) else ""
        return "" if not mark or mark not in PUNCT or (mark in ".," and after.isdigit()) else mark

    ws = [list(w) for w in words if w[2].strip()]
    if len(ws) > 1:  # chữ đầu hay chữ cuối đoạn bị Whisper đặt cách cả vài giây: kéo về sát chữ bên cạnh
        if size(ws[:1]) <= 1 and ws[1][0] - ws[0][1] > .7:
            ws[0][:2] = max(ws[0][0], ws[1][0] - .25), ws[1][0]
        if size(ws[-1:]) <= 1 and ws[-1][0] - ws[-2][1] > .7:
            ws[-1][:2] = ws[-2][1], min(ws[-1][1], ws[-2][1] + .25)
    parts, cur = [], []
    for i, w in enumerate(ws):
        if cur and w[0] - cur[-1][1] > .7:
            parts.append(cur)
            cur = []
        cur.append(w)
        mark = stop(i, ws)
        if mark and (mark in "。！？!?；;…" or size(cur) >= 10):
            parts.append(cur)
            cur = []
    parts.append(cur)
    out = []
    while parts:
        cur = parts.pop(0)
        if not cur:
            continue
        if len(cur) > 1 and (size(cur) > max_chars or cur[-1][1] - cur[0][0] > max_dur):
            # Quá dài: chia đôi ở chỗ gần giữa nhất, thích dấu câu, chỗ nghỉ, rồi tới hư từ (thường là ranh giới từ).
            total, seen, cost = size(cur) or 1, 0, []
            for i in range(len(cur) - 1):
                seen += size([cur[i]])
                edge = cur[i][2].strip()[-1:] in tuple("的了吗呢吧啊呀嘛") or cur[i + 1][2].strip()[:1] in tuple("我你他她它这那就但而和与在是把被让从对向因所如")
                cost.append((abs(seen / total - .5) - (.25 if stop(i, cur) else .1 if edge else 0)
                             - min(.2, max(0, cur[i + 1][0] - cur[i][1])), i + 1))
            at = min(cost)[1]
            parts[:0] = [cur[:at], cur[at:]]
            continue
        text = "".join(w[2] for w in cur).strip().strip("，、,")
        if norm(text):
            out.append({"start": round(cur[0][0], 3), "end": round(max(cur[-1][1], cur[0][0] + .3), 3), "zh": text})
    return out


def drop_bogus(segs: list[dict]) -> list[dict]:
    """Bỏ câu Whisper tự bịa ở đoạn nhạc hay im lặng: câu quen thuộc của phụ đề mạng, hoặc một câu lặp từ 4 lần liền."""
    out, i = [], 0
    while i < len(segs):
        j = i
        while j < len(segs) and similar(segs[j]["zh"], segs[i]["zh"]) >= .8:
            j += 1
        j = max(j, i + 1)
        if j - i < 4:
            out += [s for s in segs[i:j] if not BOGUS.search(s["zh"])]
        i = j
    return out


def merge_sources(ocr: list[dict], asr: list[dict]) -> list[dict]:
    """Ưu tiên OCR; chỉ lấy câu ASR ở khoảng mà OCR để trống."""
    # Chữ nằm lì trên hình trong lúc người ta nói nhiều câu thì là bảng chữ, không phải phụ đề của lời thoại.
    ocr = [o for o in ocr if o["end"] - o["start"] < 12
           or sum(o["start"] <= a["start"] and a["end"] <= o["end"] for a in asr) < 3]
    out = [{**s, "src": "ocr"} for s in ocr]
    for a in asr:
        dur = max(.01, a["end"] - a["start"])
        cover = sum(max(0, min(a["end"], o["end"]) - max(a["start"], o["start"])) for o in ocr)
        near = any(abs(a["start"] - o["start"]) < 3 and similar(a["zh"], o["zh"]) >= .6 for o in ocr)  # xét giờ trước, so chữ rất tốn
        if cover / dur < .2 and not near:
            out.append({**a, "src": "asr"})
    out.sort(key=lambda s: (s["start"], s["end"]))
    for a, b in zip(out, out[1:]):
        if a["end"] > b["start"] > a["start"]:
            a["end"] = b["start"]
    return [{"id": i + 1, "start": s["start"], "end": s["end"], "zh": s["zh"], "vi": "", "src": s["src"]}
            for i, s in enumerate(out)]


def with_speech(seen: list[dict], asr: list[dict], duration: float) -> tuple[list[dict], bool]:
    """Video kể chuyện bằng chữ khắp hình (seen: các câu có spot): lời nghe được chỉ để lấp chỗ trống, và chỉ khi người ta đang đọc chính những chữ đó.
    Không trùng với chữ nào thì thường là lời bài hát nên bỏ qua. Trả (các câu, có nhiều lời nói bị bỏ qua không)."""
    said = [s for s in seen if s["spot"]["role"] in ("talk", "tale")]
    same = [a for a in asr if any(s["start"] - 3 < a["start"] < s["end"] + 3 and (similar(a["zh"], s["zh"]) >= .5 or norm(a["zh"]) in norm(s["zh"])) for s in said)]
    if len(same) <= .3 * len(asr):
        return seen, sum(a["end"] - a["start"] for a in asr) > .25 * duration
    more = [a for a in asr if a not in same and sum(max(0, min(a["end"], s["end"]) - max(a["start"], s["start"])) for s in said) < .2 * (a["end"] - a["start"])]
    out = sorted([*seen, *({"start": a["start"], "end": a["end"], "zh": a["zh"], "vi": "", "src": "asr"} for a in more)], key=lambda s: (s["start"], s["end"]))
    return [{**s, "id": i} for i, s in enumerate(out, 1)], False
