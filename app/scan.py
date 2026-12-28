"""Quét chữ trên cả hình: dò chữ mỗi nửa giây, ở giữa thì bám nét chữ qua từng khung, nên biết đúng khung nào chữ hiện ra, trôi đi và biến mất.
Bám nét là mã Python nên nhiều luồng phải đợi nhau; vì vậy mỗi đoạn video chạy trong một tiến trình riêng."""
from __future__ import annotations

import ctypes
import fcntl
import multiprocessing
import os
import re
import signal
import subprocess
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from . import detect

EVERY = .5  # giây giữa hai lần dò chữ; chữ hiện chưa tới nửa giây thì không ai kịp đọc
ZOOMS = (1., .8, 1.15)  # mỗi lần dò thu nhỏ hình một kiểu: chữ lọt ở cỡ này thì cỡ kia bắt được (đo trên 1000 chữ: 98,7% thành 99,8%)
FADE = .2  # chữ mờ dần: nét còn từng này vẫn coi là còn chữ
SIDE = 1920  # hình to hơn thế này thì thu nhỏ trước khi quét; không thì để nguyên, vì ffmpeg thu nhỏ còn tốn hơn giải mã nhiều lần
DRIFT = .1  # watermark trôi nhanh nhất chừng này cạnh dài hình mỗi giây
RUN = 1.35  # bảng tên chạy theo nhân vật thì nhanh hơn nhiều: chừng này cạnh dài hình mỗi giây, và chạy hay dừng đều đột ngột
LATE = 5.  # giây: dò trượt mấy lần liền thì lần ngược về trước xa nhất chừng này để tìm lúc chữ hiện ra


# ---------- bám nét chữ ----------

class Eye:
    """Nhớ nét của một dòng chữ để nhận ra nó ở khung khác, kể cả khi nó trôi đi."""

    def __init__(self, y: np.ndarray, box: tuple, reach: int):
        """reach: từ khung này sang khung kế chữ chạy xa nhất bao nhiêu điểm ảnh."""
        h, w = y.shape
        self.reach = reach
        x0, y0, x1, y1 = (int(v) for v in (max(1, box[0]), max(1, box[1]), min(w - 1, box[2]), min(h - 1, box[3])))
        self.box, self.w, self.h = (x0, y0, x1, y1), w, h
        self.patch = y[y0:y1, x0:x1].copy()
        a = y[y0 - 1:y1 + 1, x0 - 1:x1 + 1].astype(np.int16)
        gx, gy = a[1:-1, 2:] - a[1:-1, :-2], a[2:, 1:-1] - a[:-2, 1:-1]
        mag = np.abs(gx) + np.abs(gy)
        at = np.flatnonzero(mag > .5 * np.percentile(mag, 95)) if mag.size else np.zeros(0, int)
        at = at[::len(at) // 900 + 1]
        self.rows, self.cols = at // max(1, x1 - x0) + y0, at % max(1, x1 - x0) + x0
        self.gx, self.gy = gx.ravel()[at].astype(np.float32), gy.ravel()[at].astype(np.float32)
        self.power = float((self.gx ** 2 + self.gy ** 2).sum()) or 1.
        self.dx = self.dy = self.vx = self.vy = 0
        self.usual = 1.  # lúc đứng yên thường còn mấy phần nét: nền nhấp nháy sau chữ làm con số này thấp hơn 1

    def kept(self, y: np.ndarray, dx: int, dy: int) -> float:
        """1 là nét chữ còn nguyên ở chỗ lệch (dx, dy), 0 là không còn. Chỉ xét chỗ có nét nên nền đổi không ảnh hưởng."""
        x0, y0, x1, y1 = self.box
        if x0 + dx < 1 or y0 + dy < 1 or x1 + dx > self.w - 1 or y1 + dy > self.h - 1:
            return 0.
        i, f = (self.rows + dy) * self.w + self.cols + dx, y.ravel()
        gx, gy = f[i + 1].astype(np.float32) - f[i - 1], f[i + self.w].astype(np.float32) - f[i - self.w]
        return float(gx @ self.gx + gy @ self.gy) / self.power

    def look(self, y: np.ndarray) -> float:
        """Nét chữ còn mấy phần ở khung này; chữ trôi đi thì tìm theo và cập nhật chỗ lệch."""
        x0, y0, x1, y1 = self.box
        dx, dy = to = self.dx + self.vx, self.dy + self.vy
        best = self.kept(y, dx, dy), dx, dy
        if best[0] < self.usual - .05:
            best = max(best, *((self.kept(y, dx + a, dy + b), dx + a, dy + b) for a in (-2, -1, 0, 1, 2) for b in (-2, -1, 0, 1, 2) if a or b))
            self.usual = max(.55, min(best[0], 1.))
        if best[0] < .5:  # chạy nhanh, hoặc bỗng nhiên chạy: so cả mảng hình ở vùng rộng hơn
            a, b = max(0, x0 + dx - self.reach), max(0, y0 + dy - self.reach)
            zone = y[b:max(0, y1 + dy + self.reach), a:max(0, x1 + dx + self.reach)]
            if zone.shape[0] > self.patch.shape[0] and zone.shape[1] > self.patch.shape[1]:
                _, top, _, (px, py) = cv2.minMaxLoc(cv2.matchTemplate(zone, self.patch, cv2.TM_CCOEFF_NORMED))
                dx, dy = a + px - x0, b + py - y0
                if top > (.55 if max(abs(dx - self.dx), abs(dy - self.dy)) <= 24 else .65):
                    best = max(best, (self.kept(y, dx, dy), dx, dy))
        if best[0] < .5 and abs(self.vx) + abs(self.vy) > 3 and (x0 + to[0] < 1 or y0 + to[1] < 1 or x1 + to[0] > self.w - 1 or y1 + to[1] > self.h - 1):
            inside = min(x1 + to[0], self.w) - max(0, x0 + to[0]) > 0 and min(y1 + to[1], self.h) - max(0, y0 + to[1]) > 0
            best = (.5 if inside else 0.), *to  # đang chạy ra khỏi hình (hay từ ngoài chạy vào): không so được nữa thì cứ theo đà cũ
        if best[0] >= .5:
            self.vx, self.vy = best[1] - self.dx, best[2] - self.dy
            self.dx, self.dy = best[1:]
        return best[0]


class Line:
    """Một dòng chữ đang theo dõi trong một đoạn video."""

    def __init__(self, t: float, box: tuple, text: str, score: float, y: np.ndarray, look: dict | None, reach: int):
        self.start = self.end = self.born = t
        self.box, self.read, self.eye, self.looks = box, [(text, score)], Eye(y, box, reach), [look]
        self.path = [(t, 0, 0)]
        self.dead, self.last = False, 1.

    def now(self) -> tuple:
        x0, y0, x1, y1 = self.box
        return x0 + self.eye.dx, y0 + self.eye.dy, x1 + self.eye.dx, y1 + self.eye.dy

    def back(self, past) -> bool:
        """Lần ngược về những khung trước (giây, ảnh) để tìm đúng lúc chữ hiện ra. Trả True nếu hết khung mà vẫn còn thấy chữ."""
        eye, (_, *at), (_, *to) = self.eye, self.path[0], self.path[min(1, len(self.path) - 1)]
        keep, last, more = (eye.dx, eye.dy, eye.vx, eye.vy, eye.usual), 1., True
        eye.dx, eye.dy, eye.vx, eye.vy, eye.usual = *at, at[0] - to[0], at[1] - to[1], 1.
        for t, y in reversed(past):
            k = eye.look(y)
            if k < .5 and not FADE <= k < last:
                more = False
                break
            self.start, last = t, k if k < .5 else 1.
            self.path.insert(0, (t, eye.dx, eye.dy))
        eye.dx, eye.dy, eye.vx, eye.vy, eye.usual = keep
        return more

    def step(self, t: float, y: np.ndarray) -> None:
        k = self.eye.look(y)
        if k >= .5 or FADE <= k < self.last:
            self.end, self.last = t, 1. if k >= .5 else k
            self.path.append((t, self.eye.dx, self.eye.dy))
        else:
            self.dead = True


# ---------- khung chữ ----------

def overlap(a: tuple, b: tuple) -> tuple[float, float]:
    """(phần chung / phần gộp, phần chung / khung nhỏ hơn)."""
    iw, ih = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    if iw <= 0 or ih <= 0:
        return 0., 0.
    sa, sb, s = (a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]), iw * ih
    return s / (sa + sb - s), s / min(sa, sb)


def join_row(boxes: list[tuple]) -> list[tuple]:
    """Một dòng hay bị dò thành hai mảnh sát nhau, thường là ở dấu phẩy: nối lại. Hai bảng tên cạnh nhau thì cách xa hơn."""
    out: list[tuple] = []
    for b in sorted(boxes):
        h = b[3] - b[1]
        a = next((a for a in reversed(out) if abs(a[1] + a[3] - b[1] - b[3]) < .4 * h and .75 < (a[3] - a[1]) / h < 1.33 and b[0] - a[2] < .3 * h), None)
        if a:
            out.remove(a)
            b = a[0], min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])
        out.append(b)
    keep: list[tuple] = []  # khung nằm trọn trong khung khác là đọc hai lần một chữ
    for b in sorted(out, key=lambda b: (b[0] - b[2]) * (b[3] - b[1])):
        if not any(overlap(a, b)[1] > .8 for a in keep):
            keep.append(b)
    return keep


def split_wide(y: np.ndarray, box: tuple) -> list[tuple]:
    """Hai bảng tên cạnh nhau hay bị dò thành một dòng: có khoảng trống rộng gần một chữ thì tách ra."""
    x0, y0, x1, y1 = (int(v) for v in box)
    h = y1 - y0
    if x1 - x0 < 2.6 * h or h < 8:
        return [box]
    c = y[y0:y1, x0:x1].astype(np.int16)
    mag = np.abs(c[1:-1, 2:] - c[1:-1, :-2]) + np.abs(c[2:, 1:-1] - c[:-2, 1:-1])
    ink = (mag > .3 * np.percentile(mag, 95)).sum(axis=0) > .03 * h  # ngưỡng thấp để chữ 一 không bị coi là chỗ trống
    parts, start, blank = [], None, 0
    for i, on in enumerate([*ink, *[False] * h]):
        if on:
            start = i if start is None else start
            blank = 0
        elif start is not None:
            blank += 1
            if blank > .72 * h:  # khung dò cao hơn chữ chừng 1,35 lần, nên bằng một ô chữ
                parts.append((start, i - blank + 1))
                start = None
    pad = .12 * h
    out = [(max(x0, x0 + a - pad), y0, min(x1, x0 + b + 2 + pad), y1) for a, b in parts if b - a > .3 * h]
    return out if len(out) > 1 else [box]


# ---------- màu và cỡ chữ ----------

def units(text: str) -> float:
    """Bề ngang của dòng chữ tính theo số ô chữ Hán."""
    return max(.5, sum(0 if c.isspace() else 1. if ord(c) > 0x2e80 or c in "…—" else .53 for c in text))


def tones(px: np.ndarray, near: float = 34., most: int = 6) -> list[np.ndarray]:
    """Gom các điểm ảnh (n, 3) thành vài màu phẳng, màu nhiều nhất đứng trước."""
    left, out, n = px, [], len(px)
    for _ in range(most):
        if len(left) < .04 * n:
            break
        q = (left / 16).astype(np.int32)
        key = q[:, 0] * 1024 + q[:, 1] * 32 + q[:, 2]
        c = left[key == np.bincount(key).argmax()].mean(axis=0)
        for _ in range(3):
            hit = np.linalg.norm(left - c, axis=1) < near
            if not hit.any():
                break
            c = np.median(left[hit], axis=0)
        hit = np.linalg.norm(left - c, axis=1) < near
        if not hit.any():
            break
        out.append(c)
        left = left[~hit]
    return out


def paint(raw: np.ndarray, a: int, b: int, c: int, d: int, hd: bool) -> np.ndarray:
    """Màu thật (BGR, số thực) của ô (a, b)-(c, d) trong một khung I420. hd: video theo chuẩn màu bt709, không thì bt601."""
    h, w = raw.shape[0] * 2 // 3, raw.shape[1]
    y = (raw[b:d, a:c].astype(np.float32) - 16) * 1.164
    plane = raw[h:].reshape(2, h // 2, w // 2)
    u, v = (cv2.resize(p[b // 2:(d + 1) // 2, a // 2:(c + 1) // 2], None, fx=2, fy=2, interpolation=cv2.INTER_LINEAR)
            [b % 2:b % 2 + d - b, a % 2:a % 2 + c - a].astype(np.float32) - 128 for p in plane)
    kr, kgu, kgv, kb = (1.793, .213, .533, 2.112) if hd else (1.596, .391, .813, 2.018)
    return np.clip(np.dstack([y + kb * u, y - kgu * u - kgv * v, y + kr * v]), 0, 255)


def look(raw: np.ndarray, box: tuple, text: str, hd: bool) -> dict | None:
    """Kiểu của một dòng chữ: fill, edge là màu ruột và màu viền (#rrggbb, edge có khi None), bord là bề dày viền, cell là cỡ một chữ (điểm ảnh),
    ink, plate là bốn cạnh của khung ôm sát ruột chữ và của tấm nền một màu sau chữ, tính từ bốn cạnh của box (có khi None), sure là mức chắc chắn 0..1. Ruột chữ là màu mảnh như nét bút, trải đều theo bề ngang, không chạm mép khung và được một màu khác bao quanh."""
    x0, y0, x1, y1 = box
    high, wide = y1 - y0, x1 - x0
    m = int(.12 * high)
    a, b, c, d = max(0, int(x0) - m), max(0, int(y0) - m), min(raw.shape[1], int(x1) + m), min(raw.shape[0] * 2 // 3, int(y1) + m)
    if c - a < 10 or d - b < 10:
        return None
    n = units(text)
    cell = (wide - .18 * high) / n  # khung dò rộng hơn chữ một chút ở hai đầu, và cao hơn chữ chừng một phần tư
    if n < 5 or not .6 * high < cell < .95 * high:
        cell = min(cell, .8 * high)
    cut = paint(raw, a, b, c, d, hd)
    k = min(1., 40 / cell)  # chữ to thì thu nhỏ lại, xem màu cho nhanh
    if k < 1:
        cut = cv2.resize(cut, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    h, w = cut.shape[:2]
    cell, wide = cell * k, wide * k
    inside = np.zeros((h, w), bool)
    inside[int((y0 - b) * k):int((y1 - b) * k), int(max(0, x0 - a) * k):int((x1 - a) * k)] = True
    px = cut[inside]
    colors = tones(px[::len(px) // 5000 + 1])
    lab, near = np.full((h, w), -1, np.int8), np.full((h, w), 48., np.float32)
    for i, color in enumerate(colors):
        far = np.linalg.norm(cut - color, axis=2)
        lab[far < near] = i
        near = np.minimum(near, far)
    k3, best = np.ones((3, 3), np.uint8), None
    for i in range(len(colors)):
        mine = (lab == i).astype(np.uint8)
        core = cv2.morphologyEx(mine, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
        if mine.mean() < .05 or core.sum() < 20:
            continue
        thick = float(np.percentile(cv2.distanceTransform(core, cv2.DIST_L2, 3)[core > 0], 97)) / cell
        spread = np.mean([.05 < q.mean() < .72 for q in np.array_split(core[inside.any(axis=1)][:, inside.any(axis=0)], max(1, round(wide / cell)), axis=1)])
        ring = lab[(cv2.dilate(core, k3, iterations=3) - cv2.dilate(core, k3)) > 0]  # bỏ lớp sát nét vì ở đó hai màu trộn vào nhau
        ring = ring[ring >= 0] if (ring >= 0).mean() > .4 else ring
        part, who = max(((float((ring == j).mean()), j) for j in range(len(colors)) if j != i), default=(0., -1))
        rim = np.concatenate([mine[0], mine[-1], mine[:, 0], mine[:, -1]]).mean()
        sure = spread * float(np.clip((.24 - thick) / .1, 0, 1)) * (.25 + .75 * part) * (1 - min(1, 2 * rim))
        if best is None or sure > best[0]:
            best = sure, i, who if part > .5 else -1, core
    if best is None:
        return None
    sure, i, who, core = best
    ink = None
    _, _, st, _ = cv2.connectedComponentsWithStats((lab == i).astype(np.uint8))
    st = st[1:]
    st = st[(st[:, 0] > 0) & (st[:, 1] > 0) & (st[:, 0] + st[:, 2] < w) & (st[:, 1] + st[:, 3] < h) & (st[:, 4] > 3)]  # mảng chạm mép là nền cùng màu với chữ
    if len(st):
        x, y, right, low = st[:, 0].min(), st[:, 1].min(), (st[:, 0] + st[:, 2]).max(), (st[:, 1] + st[:, 3]).max()
        if right - x > .8 * (wide - .3 * high * k) and low - y > .5 * cell:
            ink = tuple(round(float(v), 1) for v in (a + x / k - x0, b + y / k - y0, a + right / k - x1, b + low / k - y1))
            size = [v for v in ((right - x) / (n - .08), (low - y) / .92)[n < 1.5:] if .72 < v / cell < 1.3]  # nét chữ Hán chiếm hơn chín phần mười ô chữ
            cell = float(size[0]) if size else cell
    bord = 0.
    if who >= 0:  # viền dày tới đâu: đi dần ra xa nét chữ tới khi màu viền không còn chiếm đa số
        far = cv2.distanceTransform(1 - core, cv2.DIST_L2, 3)
        for r in np.arange(1.5, .22 * cell + 1.5, .5):
            at = lab[(far > r - .5) & (far <= r)]
            at = at[(at >= 0) & (at != i)]
            if r > 2 and at.size and (at == who).mean() < .5:  # sát nét thì hai màu trộn vào nhau nên không xét
                break
            bord = float(r)
    return {"fill": _hex(colors[i]), "edge": _hex(colors[who]) if who >= 0 else None, "bord": round(bord / k, 1), "cell": round(cell / k, 1), "sure": round(float(sure), 3),
            "ink": ink, "plate": plate(raw, box, colors[who], cell / k, hd) if who >= 0 else None}


def plate(raw: np.ndarray, box: tuple, color: np.ndarray, cell: float, hd: bool) -> tuple | None:
    """Tấm nền một màu nằm sau chữ, như ô vàng của tiêu đề. None nếu chữ đứng thẳng trên hình."""
    x0, y0, x1, y1 = box
    m = int(2.5 * cell)
    a, b, c, d = max(0, int(x0) - m), max(0, int(y0) - m), min(raw.shape[1], int(x1) + m), min(raw.shape[0] * 2 // 3, int(y1) + m)
    k = min(1., 20 / cell)
    cut = cv2.resize(paint(raw, a, b, c, d, hd), None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    flat = (np.linalg.norm(cut - color, axis=2) < 40).astype(np.uint8)
    i0, j0, i1, j1 = (int(v * k) for v in (x0 - a, y0 - b, x1 - a, y1 - b))
    flat[max(0, j0):j1, max(0, i0):i1] = 1
    _, lab, st, _ = cv2.connectedComponentsWithStats(flat, connectivity=4)
    x, y, w, h, area = (int(v) for v in st[lab[min(flat.shape[0] - 1, (j0 + j1) // 2), min(flat.shape[1] - 1, (i0 + i1) // 2)]])
    if x == 0 or y == 0 or x + w == flat.shape[1] or y + h == flat.shape[0] or area < .9 * w * h:
        return None  # cả vùng quanh đó một màu (màn hình đen), hoặc chỉ là viền chữ
    p = a + x / k, b + y / k, a + (x + w) / k, b + (y + h) / k
    return tuple(round(float(v - w), 1) for v, w in zip(p, box)) if min(x0 - p[0], y0 - p[1], p[2] - x1, p[3] - y1) > .1 * cell else None


def _hex(bgr: np.ndarray) -> str:
    return "#%02x%02x%02x" % tuple(int(min(255, max(0, round(float(v))))) for v in bgr[::-1])


# ---------- xem một đoạn ----------

def scan(frames, n: int, fps: float, find: Callable, read: Callable, marks: list[str], hd: bool, before: Callable | None = None) -> tuple[list[dict], list[tuple]]:
    """Xem n khung liền nhau (giây, ảnh I420). find(BGR, thu phóng) → các khung chữ; read(BGR, các khung) → [(chữ, điểm)]; hd: xem paint;
    before(giây) → vài khung [(giây, ảnh)] ngay trước lúc đó, để tìm lúc hiện ra của những chữ dò trễ.
    Trả (các dòng chữ: khung box là ở giây t, path là độ lệch so với khung đó; và những lần thấy watermark [(giây, khung, số thứ tự trong marks)])."""
    lines: list[Line] = []
    done: list[Line] = []
    drift: list[tuple] = []
    seen: dict[int, tuple] = {}  # watermark nào vừa thấy lúc nào, ở đâu: lần sau ở gần đó thì khỏi đọc lại
    past: deque = deque(maxlen=max(4, round(EVERY * fps) + 2))
    late: list[Line] = []
    due, old, turn, rest = -1., None, 0, 0
    for i, (t, raw) in enumerate(frames):
        y = raw[:raw.shape[0] * 2 // 3]
        for a in lines:
            a.step(t, y)
        done += [a for a in lines if a.dead]
        lines = [a for a in lines if not a.dead]
        small = None
        if t >= due or i == n - 1:
            due = t + EVERY - .5 / fps
            small = cv2.resize(y, (160, 90), interpolation=cv2.INTER_AREA).astype(np.int16)
            rest = rest + 1 if old is not None and np.abs(small - old).max() <= 6 else 0
            old = small
        if small is not None and rest < len(ZOOMS):  # hình đứng yên thì dò đủ các cỡ là thôi
            zoom = ZOOMS[turn % len(ZOOMS)]
            turn += 1
            img = cv2.cvtColor(raw, cv2.COLOR_YUV2BGR_I420)
            boxes = [p for b in join_row(find(img, zoom)) for p in split_wide(y, b)]
            for k, (t0, m) in seen.items():
                def off(b: tuple) -> float:
                    same = abs(b[2] - b[0] - m[2] + m[0]) < .15 * (m[2] - m[0]) and abs(b[3] - b[1] - m[3] + m[1]) < .25 * (m[3] - m[1])
                    return max(abs(b[0] + b[2] - m[0] - m[2]), abs(b[1] + b[3] - m[1] - m[3])) / 2 if same and t - t0 < 1.2 else 1e9
                b = min(boxes, key=off, default=None)
                if b and off(b) < 8 + DRIFT * max(y.shape) * (t - t0):
                    boxes.remove(b)
                    seen[k] = t, b
                    drift.append((t, b, k))

            def same(a: Line, b: tuple) -> bool:  # khung dài thêm nửa chữ trở lên là câu đang hiện dần: theo dõi lại từ đầu
                o, h = a.now(), b[3] - b[1]
                return overlap(o, b)[0] > .55 and b[0] > o[0] - .45 * h and b[2] < o[2] + .45 * h
            doubt = [a for a in lines if len(a.read) < 4 and max(s for _, s in a.read) < .9]
            fresh = [b for b in boxes if not any(same(a, b) for a in lines)]
            got = [(detect.tidy(s), p) for s, p in read(img, [*(a.now() for a in doubt), *fresh])] if doubt or fresh else []
            for a, r in zip(doubt, got):
                a.read.append(r)
            for a in lines:
                if len(a.looks) < 2:  # lần đầu có khi chữ còn đang mờ dần lên, hoặc là ảnh bìa
                    a.looks.append(look(raw, a.now(), max(a.read, key=lambda r: r[1])[0], hd))
            for b, (text, score) in zip(fresh, got[len(doubt):]):
                if not detect.norm(text):
                    continue
                k = next((k for k, m in enumerate(marks) if detect.similar(text, m) >= .7), None)
                if k is not None:
                    seen[k] = t, b
                    drift.append((t, b, k))
                    continue
                run = round(RUN / fps * max(y.shape)) if b[3] - b[1] < .12 * min(y.shape) else 0  # chữ hiệu ứng to đùng thì đứng yên, con vật chạy ngang qua mới là thứ di chuyển
                a = Line(t, b, text, score, y, look(raw, b, text, hd), max(24, run))
                if a.back(past) and len(past) == past.maxlen and score > .8:
                    late.append(a)
                lines.append(a)
        past.append((t, y))
    old_: tuple = -1., []
    for a in sorted(late, key=lambda a: a.start) if before else ():
        while a.born - a.start < LATE and a.start > .5 / fps:
            if old_[0] != a.start:
                old_ = a.start, before(a.start)
            if not a.back(old_[1]) or not old_[1]:
                break
    return [{"start": a.start, "end": a.end, "t": a.born, "box": tuple(float(v) for v in a.box), "read": [(s, float(p)) for s, p in a.read if detect.norm(s)],
             "path": a.path, "looks": [k for k in a.looks if k]} for a in [*done, *lines]], [(t, tuple(float(v) for v in b), k) for t, b, k in drift]


# ---------- chia đoạn cho nhiều tiến trình ----------

class Reader:
    """Bộ đọc chữ của một tiến trình."""

    def __init__(self, par: dict, side: int):
        from rapidocr import RapidOCR
        self.engine, self.side = RapidOCR(params=par | {"Det.limit_side_len": 4096}), side  # tự thu nhỏ hình ở dưới: bộ đọc thu nhỏ bằng cách bỏ bớt điểm ảnh nên nét mảnh dễ mất

    def find(self, img: np.ndarray, zoom: float = 1) -> list[tuple]:
        h, w = img.shape[:2]
        k = min(1., self.side * zoom / max(h, w)) / 32  # mạng dò chữ cần cạnh chia hết cho 32
        tw, th = max(1, round(w * k)) * 32, max(1, round(h * k)) * 32
        r = self.engine(cv2.resize(img, (tw, th), interpolation=cv2.INTER_AREA), use_det=True, use_cls=False, use_rec=False)  # bộ đọc nhớ ba cờ này từ lần gọi trước nên lần nào cũng phải ghi đủ
        if r is None or r.boxes is None:
            return []
        return [(float(q[:, 0].min()) * w / tw, float(q[:, 1].min()) * h / th, float(q[:, 0].max()) * w / tw, float(q[:, 1].max()) * h / th) for q in map(np.asarray, r.boxes)]

    def read(self, img: np.ndarray, boxes: list[tuple]) -> list[tuple[str, float]]:
        crops, owner = [], []
        for i, (x0, y0, x1, y1) in enumerate(boxes):
            c = img[max(0, int(y0)):int(y1) + 1, max(0, int(x0)):int(x1) + 1]
            n = round(len(c) / max(1, c.shape[1])) if len(c) > 1.6 * c.shape[1] else 1  # chữ viết dọc: đọc từng chữ
            crops += np.array_split(c, n)
            owner += [i] * n
        r = self.engine.recognize_txt(crops)
        out: list[tuple[str, float]] = [("", 0.)] * len(boxes)
        for i, text, score in zip(owner, r.txts or (), r.scores or ()):
            out[i] = out[i][0] + text, min(out[i][1], score) if out[i][0] else score
        return out


def frames(path: str, start: float, count: int, fps: float, w: int, h: int, pre: str, ring: int):
    """Đọc count khung I420 vào một vòng đệm dùng lại: ảnh trả ra chỉ còn đúng trong ring khung tiếp theo."""
    # Tua tới trước khung cần tìm một phần tư khung: tua đúng giờ của nó thì vì làm tròn số, một phần ba số lần sẽ hụt mất khung đó.
    p = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-threads", "2", "-ss", f"{max(0, start - .25 / fps):.6f}", "-i", path, "-map", "0:v:0",
                          "-vf", f"{pre}fps={fps:.6f}:round=near:start_time=0", "-frames:v", str(count), "-f", "rawvideo", "-pix_fmt", "yuv420p", "-"],
                         stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, bufsize=0)
    try:
        fcntl.fcntl(p.stdout, fcntl.F_SETPIPE_SZ, 1 << 20)
    except OSError:
        pass  # hệ thống không cho ống to như vậy thì chỉ chậm hơn một chút
    room = np.empty((ring, h * 3 // 2, w), np.uint8)
    try:
        for i in range(count):
            view, got = memoryview(room[i % ring]).cast("B"), 0
            while got < len(view) and (n := p.stdout.readinto(view[got:])):
                got += n
            if got < len(view):
                break
            yield start + i / fps, room[i % ring]
    finally:
        p.stdout.close()
        p.kill()
        p.wait()


_reader: Reader | None = None


def _boot(par: dict, side: int) -> None:
    global _reader
    ctypes.CDLL(None).prctl(1, signal.SIGKILL)  # tiến trình mẹ tắt thì tắt theo
    cv2.setNumThreads(1)
    _reader = Reader(par, side)


def _part(path: str, start: float, count: int, fps: float, w: int, h: int, pre: str, marks: list[str], hd: bool):
    def before(t: float) -> list[tuple]:
        n = min(_ring(fps), round(t * fps))
        return [(a, raw[:h]) for a, raw in frames(path, t - n / fps, n, fps, w, h, pre, n)] if n else []
    return scan(frames(path, start, count, fps, w, h, pre, _ring(fps)), count, fps, _reader.find, _reader.read, marks, hd, before)


def _ring(fps: float) -> int:
    return round(EVERY * fps) + 5


def helpers(ring: float) -> int:
    """Số tiến trình: mỗi cái tốn chừng 350 MB và một vòng đệm ring MB; chừa chỗ cho Whisper đang nghe cùng lúc. Quá 6 thì không nhanh hơn nữa."""
    free = int(re.search(r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text())[1]) / 1e3
    return max(1, min(6, (os.cpu_count() or 2) // 2, int((free - 1500) / (350 + ring))))


def run(path: str, info: dict, hd: bool, side: int, par: dict, marks: list[str], tick: Callable[[float], None]) -> dict:
    """Quét cả video. side: cạnh dài của ảnh lúc dò chữ; hd: xem paint. Trả {w, h, fps, parts: [(các dòng, watermark)] theo thứ tự}; tọa độ tính theo hình w × h."""
    k = min(1., SIDE / max(info["width"], info["height"]))
    w, h = max(2, int(info["width"] * k) // 2 * 2), max(2, int(info["height"] * k) // 2 * 2)
    fps = min(60., info["fps"] or 30)
    total, n = max(1, int(info["duration"] * fps)), helpers(_ring(fps) * w * h * 1.5 / 1e6)
    size = int(min(40, max(8, info["duration"] / n / 3)) * fps)
    pre = f"scale={w}:{h}:flags=bilinear," if k < 1 or info.get("scale") else ""
    ctx = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(n, ctx, _boot, (par, side)) as pool:
        jobs = [pool.submit(_part, path, i / fps, min(size, total - i), fps, w, h, pre, marks, hd) for i in range(0, total, size)]
        for j in jobs:
            j.add_done_callback(lambda _: tick(1 / len(jobs)))
        try:
            parts = [j.result() for j in jobs]
        except BaseException:
            pool.shutdown(wait=False, cancel_futures=True)
            raise
    return {"w": w, "h": h, "fps": fps, "parts": parts}
