"""Tiến trình con: đọc chữ trên hình, tìm logo. Dùng: python -m app.ocr_worker VIDEO OUT.json '{"duration":.., "mode":"auto"}'
mode: band là chỉ đọc dải phụ đề, all là đọc mọi chữ trên hình, auto là tự chọn."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

from . import detect, media, scan, spots

os.environ["OPENVINO_TELEMETRY_OPTOUT"] = "1"  # mặc định OpenVINO gọi về Google Analytics mỗi lần được nạp
FPS = 8  # nhịp xem hình khi dò phụ đề; chỉ đọc chữ khi nét chữ đổi nên xem dày mà vẫn rẻ
NONE = ("", None, 0.0, [], False)


def frames(path: str, start: float, count: int, fps: float, w: int, h: int, crop: str = "", fast: bool = False):
    """Đọc `count` khung cách đều nhau 1/fps giây, bắt đầu từ `start`. Qua pipe, không ghi ảnh ra đĩa."""
    # round=up: khung thứ i đúng là hình tại thời điểm start + i/fps (mặc định lệch nửa nhịp)
    vf = f"fps={fps:.6f}:round=up:start_time=0,{crop}scale={w}:{h}"
    skip = ["-skip_frame", "noref", "-skip_loop_filter", "all"] if fast else []  # nhanh gấp rưỡi, mốc thời gian lệch 1-2 khung
    p = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-threads", "2", *skip, "-ss", f"{start:.3f}", "-i", path,
                          "-map", "0:v:0", "-vf", vf, "-frames:v", str(count), "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                         stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
    size = w * h * 3
    try:
        for i in range(count):
            buf = p.stdout.read(size)
            if len(buf) < size:
                break
            yield start + i / fps, np.frombuffer(buf, np.uint8).reshape(h, w, 3)
    finally:
        p.stdout.close()
        p.kill()
        p.wait()


def ocr_params() -> dict:
    # limit_type=max và bỏ chèn lề: mặc định RapidOCR phóng dải phụ đề hẹp lên rất lớn, chậm gấp nhiều lần mà không đúng hơn.
    par = {"Global.log_level": "error", "Global.use_cls": False, "Global.width_height_ratio": -1,
           "Det.limit_type": "max", "Det.limit_side_len": 960,
           "EngineConfig.onnxruntime.intra_op_num_threads": 1, "EngineConfig.onnxruntime.inter_op_num_threads": 1}
    if importlib.util.find_spec("openvino"):  # dò chữ nhanh gấp 4 lần onnxruntime trên CPU Intel/AMD
        from rapidocr import EngineType
        par |= {"Det.engine_type": EngineType.OPENVINO, "Rec.engine_type": EngineType.OPENVINO,
                "EngineConfig.openvino.inference_num_threads": 1, "EngineConfig.openvino.enable_cpu_pinning": False}
    return par


def warm(par: dict) -> None:
    """Tải model và đọc thử một dòng khi còn đúng một luồng. OpenVINO dựng bảng kiểu dữ liệu ở lần đọc đầu tiên; nếu nhiều luồng cùng đọc lần đầu
    thì luồng đang dựng đợi khóa GIL, luồng giữ GIL lại đợi bảng dựng xong, và tiến trình kẹt mãi (đo được 3 trên 43 lần chạy)."""
    from rapidocr import RapidOCR
    img = np.full((96, 320, 3), 255, np.uint8)
    cv2.putText(img, "THU 123", (24, 64), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (0, 0, 0), 4, cv2.LINE_AA)
    engine = RapidOCR(params=par)
    engine(img)
    engine.recognize_txt([img])  # dò không ra dòng nào thì ở trên chưa đọc, nên gọi thẳng cho chắc


def read_all(path: str, opt: dict, par: dict, shots: list[dict], regions: list[dict], marks: list[str], tick) -> dict:
    """Đọc mọi chữ trên hình: mỗi câu có chỗ đứng riêng. Logo nằm yên giữ nguyên khung che của lượt 1, logo trôi thì che theo đường đi của nó."""
    vw, vh = opt["width"], opt["height"]
    regions, marks = detect.true_marks(shots, regions, marks, vw, vh)
    tall = sorted((h["box"][3] - h["box"][1]) * vh / max(vw, vh) for s in shots for h in s["hits"] if detect.CJK.search(h["text"]))
    side = 22 / tall[len(tall) // 5] if tall else 960  # ảnh lúc dò chữ: chữ nhỏ cũng phải cao chừng 22 điểm ảnh
    side = int(min(1280, max(640, side))) // 32 * 32
    space = media.space(Path(path))
    hd = min(vw, vh) >= 720 if space == "unknown" else space in ("bt709", "gbr") or space.startswith("bt2020")
    segs, drift, head = spots.build(scan.run(path, opt, hd, side, par, marks, tick), marks, opt["duration"])
    fixed = {r["label"] for r in regions if r["ranges"] is None}
    moving = [r for r in drift if r["label"] not in fixed]
    names = {r["label"] for r in moving}
    return {"all": True, "segments": segs, "head": head, "regions": [r for r in regions if r["label"] not in names] + moving}


def main() -> None:
    path, out, opt = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])
    dur, vw, vh = opt["duration"], opt["width"], opt["height"]
    from rapidocr import RapidOCR
    # Nhiều engine một luồng chạy song song nhanh gấp vài lần một engine nhiều luồng.
    workers = max(1, min(8, (os.cpu_count() or 2) * 2 // 3))
    par, local, lock, done = ocr_params(), threading.local(), threading.Lock(), [0.0]
    warm(par)
    pool = ThreadPoolExecutor(workers)

    def tick(x: float, msg: str) -> None:
        with lock:
            done[0] += x
            print(json.dumps({"p": round(min(1, done[0]), 4), "msg": msg}, ensure_ascii=False), flush=True)

    def read(img, min_score):
        if not hasattr(local, "engine"):
            local.engine = RapidOCR(params=par)
        r = local.engine(img)
        if r is None or r.boxes is None:
            return []
        ih, iw = img.shape[:2]
        res = []
        for b, t, s in zip(r.boxes, r.txts, r.scores):
            if s >= min_score and detect.norm(t):
                b = np.asarray(b)
                res.append({"box": (float(b[:, 0].min() / iw), float(b[:, 1].min() / ih),
                                    float(b[:, 0].max() / iw), float(b[:, 1].max() / ih)), "text": t, "score": float(s)})
        return res

    # Lượt 1: vài chục khung rải đều, đọc cả hình để biết chữ nào là watermark, chữ nào là phụ đề.
    n = int(min(48, max(16, dur / 1.5)))
    step = dur / n
    per = 1 if step > 6 else -(-n // workers)  # khung cách xa nhau thì nhảy thẳng tới, gần nhau thì giải mã liền một mạch
    scale = min(1.0, 960 / max(vw, vh))
    w, h = max(2, int(vw * scale) // 2 * 2), max(2, int(vh * scale) // 2 * 2)
    gs = min(1, 480 / max(w, h))

    def look(k: int) -> list[tuple]:
        res = []
        for t, img in frames(path, (k + .5) * step, min(per, n - k), 1 / step, w, h, fast=True):
            gray = cv2.cvtColor(cv2.resize(img, None, fx=gs, fy=gs, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
            res.append((t, read(img, .6), gray))
            tick(.35 / n, "Đang tìm logo và vùng phụ đề")
        return res

    seen = [x for part in pool.map(look, range(0, n, per)) for x in part]
    if len(seen) < 2:
        raise RuntimeError("Không giải mã được hình của video này")
    shots = [{"t": t, "hits": hits} for t, hits, _ in seen]
    regions, marks = detect.find_text_marks(shots, dur)
    band = detect.find_subtitle_band(shots, marks)
    mode = opt.get("mode", "auto")
    all_ = mode == "all" or mode == "auto" and detect.scattered(shots, band, marks, regions)
    avoid = list(regions)
    if band and not all_:
        avoid.append(detect.clamp_box(0, band["y0"] - .01, 1, band["y1"] + .01))
    logos, still = detect.find_static_logo([g for *_, g in seen], avoid)
    regions += logos
    for r in regions:
        votes = [detect.dark_text(g, (r["x"] * g.shape[1], r["y"] * g.shape[0], (r["x"] + r["w"]) * g.shape[1], (r["y"] + r["h"]) * g.shape[0]))
                 for t, _, g in seen if r["ranges"] is None or any(a <= t <= b for a, b in r["ranges"])]
        r["dark"] = sum(votes) > len(votes) / 2

    if all_:
        pool.shutdown()  # bộ đọc của lượt 1 trả lại RAM trước khi mở các tiến trình quét
        found = read_all(path, opt, par, shots, regions, marks, lambda x: tick(.65 * x, "Đang đọc mọi chữ trên hình"))
        with open(out, "w", encoding="utf-8") as f:
            json.dump({**found, "still": still, "band": None}, f, ensure_ascii=False)
        tick(1, "Đọc hình xong")
        return

    # Lượt 2: chỉ xem dải phụ đề, dày hơn để có mốc thời gian chuẩn.
    segs = []
    if band:
        lh = band["line"]
        y0, y1 = max(0, band["y0"] - 1.4 * lh), min(1, band["y1"] + 1.4 * lh)  # đủ chỗ cho dòng thứ hai
        cw, ch = vw // 2 * 2, max(16, int((y1 - y0) * vh) // 2 * 2)
        cy = min(int(y0 * vh) // 2 * 2, vh - ch)
        s = min(1.0, 1280 / cw, 28 / max(1, lh * vh))  # chữ cao ~28px là đủ để đọc đúng
        ow, oh = max(64, int(cw * s) // 2 * 2), max(16, int(ch * s) // 2 * 2)
        pre = f"scale={vw}:{vh}," if opt.get("scale") else ""
        total = max(1, int(dur * FPS))
        size = int(min(60, max(12, dur / workers / 2)) * FPS)

        def line(img, gray) -> tuple[str, tuple | None, float, list, bool]:
            """(chữ, khung bao theo tỉ lệ cả hình, điểm, khung từng mảnh theo điểm ảnh của dải, chữ tối?)."""
            hits = []
            for x in read(img, .55):
                a, b, c, d = x["box"]
                if not any(detect.similar(x["text"], m) >= .7 for m in marks):
                    hits.append((a, (cy + b * ch) / vh, c, (cy + d * ch) / vh, x["text"], x["score"], (a * ow, b * oh, c * ow, d * oh)))
            main = [x for x in hits if x[2] > band["x0"] - .05 and x[0] < band["x1"] + .05 and x[3] - x[1] > .55 * lh]
            if not any(x[1] < band["y1"] and x[3] > band["y0"] for x in main):
                return NONE  # chỉ có chữ lạ ở gần, không có chữ trong dải phụ đề
            text = detect.rows(main, lh)
            top, bottom = min(x[1] for x in main), max(x[3] for x in main)
            left, right = min(x[0] for x in main), max(x[2] for x in main)
            # Dòng chữ nhỏ (thường là tiếng Anh) sát trên hoặc dưới: không dịch nhưng phải che.
            main += [x for x in hits if x not in main and x[1] < bottom + .6 * lh and x[3] > top - .6 * lh and x[0] < right and x[2] > left]
            size_ = sum(len(x[4]) for x in main)
            dark = sum(len(x[4]) for x in main if detect.dark_text(gray, x[6])) > size_ / 2
            return text, (min(x[0] for x in main), min(x[1] for x in main), max(x[2] for x in main), max(x[3] for x in main)), \
                sum(x[5] * len(x[4]) for x in main) / size_, [x[6] for x in main], dark

        top, bottom = int(max(0, (band["y0"] - .2 * lh) * vh - cy) * s), int(((band["y1"] + .2 * lh) * vh - cy) * s) + 1

        def scan(k: int) -> list[tuple]:
            """Xem một đoạn: (t, chữ, khung, chữ tối?, điểm, nét chữ cũ đã mất?)."""
            res: list[tuple] = []
            cur, eye, age, seen_row, skipped, quota = NONE, None, 0, None, [], 4.0
            for t, img in frames(path, k / FPS, min(size, total - k), FPS, ow, oh, f"{pre}crop={cw}:{ch}:0:{cy},"):
                gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
                grad = cv2.Sobel(gray, cv2.CV_32F, 1, 0), cv2.Sobel(gray, cv2.CV_32F, 0, 1)
                row = cv2.resize(gray[top:bottom], (240, 24), interpolation=cv2.INTER_AREA).astype(np.int16)
                gone, quota = False, min(4.0, quota + .5)
                if eye:  # đang có chữ: chỉ đọc lại khi nét chữ đổi, hoặc thỉnh thoảng cho chắc
                    age += 1
                    gone = eye.kept(grad) < .75
                    need = gone or age in (2, 10) or age % 24 == 0 or eye.grew(grad)
                else:  # đang trống: đọc cách hai khung, bỏ qua nếu hàng chữ y như lần đọc trước
                    need = (seen_row is None or np.abs(row - seen_row).mean() >= 1.2) and (len(skipped) >= 2 or not res)
                if need and quota >= 1:  # trần 4 lần mỗi giây, phòng khi chữ chạy liên tục
                    quota -= 1
                    new = line(img, gray)
                    look_ = detect.Strokes(grad, new[3]) if new[0] else None
                    if look_ and not eye:  # chữ có thể đã hiện từ những khung vừa bỏ qua
                        for i, old in enumerate(reversed(skipped), 1):
                            if look_.kept(old) < .75:
                                break
                            res[-i] = (res[-i][0], new[0], new[1], new[4], new[2], False)
                    if not eye or new[0] != cur[0]:
                        age = 0
                    cur, eye, seen_row, skipped = new, look_, row, []
                elif not eye:
                    skipped = [*skipped[-1:], grad]
                res.append((t, cur[0], cur[1], cur[4], cur[2], gone))
                if len(res) % 16 == 0:
                    tick(.65 * 16 / total, "Đang đọc phụ đề trên hình")
            return res

        samples = [x for part in pool.map(scan, range(0, total, size)) for x in part]
        segs = detect.group_ocr([(t, text, score, gone) for t, text, _, _, score, gone in samples], 1 / FPS, dur)
        segs, fit = detect.drop_scene_text(segs, detect.fit_boxes(segs, [x[:4] for x in samples], lh, vh / vw, dur))
        if fit:
            regions.append(detect.subtitle_region(fit))
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"all": False, "segments": segs, "regions": regions, "still": still, "head": 0,
                   "band": band and [round(band["y0"], 4), round(band["y1"], 4)]}, f, ensure_ascii=False)
    tick(1, "Đọc hình xong")


if __name__ == "__main__":
    main()
