"""Chữ rải khắp hình (lời thoại trên đầu nhân vật, lời kể, bảng tên, tiêu đề): gộp những dòng mà scan.py bám được thành câu,
mỗi câu có chỗ đứng, kiểu chữ và vai trò riêng. Phần tính toán thuần, không đụng tới file."""
from __future__ import annotations

import bisect
import statistics
from collections import Counter, defaultdict

from .detect import CJK, norm, similar, tidy
from .scan import overlap, units

HIDE = .7  # giây: chữ khuất đi chưa tới từng này (con mèo chạy ngang) thì vẫn là một câu
BLINK = .25  # giây: chữ hiện chưa tới từng này thì bỏ


def box_at(a: dict, t: float) -> tuple:
    """Khung của dòng chữ lúc t."""
    p = a["path"]
    _, dx, dy = p[max(0, min(len(p), bisect.bisect_right(p, t + 1e-4, key=lambda q: q[0])) - 1)]
    x0, y0, x1, y1 = a["box"]
    return x0 + dx, y0 + dy, x1 + dx, y1 + dy


# ---------- watermark trôi ----------

def follow(hits: list[tuple], tol: float) -> list[tuple]:
    """Bớt các điểm (t, x, y) của một đường đi, sao cho nối thẳng những điểm còn lại thì không lệch quá tol."""
    if len(hits) < 3:
        return hits
    (t0, x0, y0), (t1, x1, y1) = hits[0], hits[-1]
    off = [max(abs(x0 + (x1 - x0) * (t - t0) / (t1 - t0) - x), abs(y0 + (y1 - y0) * (t - t0) / (t1 - t0) - y)) for t, x, y in hits]
    i = max(range(len(hits)), key=off.__getitem__)
    return [hits[0], hits[-1]] if off[i] <= tol else follow(hits[:i + 1], tol)[:-1] + follow(hits[i:], tol)


def tracks(hits: list[tuple], duration: float, wide: float) -> list[dict]:
    """Đường đi của từng watermark từ những lần nhìn thấy (giây, khung, số thứ tự): [{k, w, h, path: [đoạn liền [(t, x, y)]]}]. wide: cạnh dài của hình."""
    out = []
    for k in sorted({k for *_, k in hits}):
        mine = sorted((t, b) for t, b, n in hits if n == k)
        w, h = (statistics.median(b[i + 2] - b[i] for _, b in mine) for i in (0, 1))
        ps, pieces = _whole(mine, w, h, wide), []
        for p in ps:
            last = pieces[-1][-1] if pieces else None
            if last and p[0] - last[0] < 12 and max(abs(p[1] - last[1]), abs(p[2] - last[2])) < .012 * wide + .1 * wide * (p[0] - last[0]):
                if p[0] > last[0]:
                    pieces[-1].append(p)
            else:
                pieces.append([p])
        pieces = _rejoin([p for p in pieces if len(p) > 1 or len(pieces) > 1], wide)
        for i, p in enumerate(pieces):  # chỗ nhảy sang nơi khác: che cả hai nơi trong khoảng giữa hai lần nhìn; sát đầu hay cuối video thì kéo dài ra
            a = pieces[i - 1][-1][0] if i else 0.
            b = pieces[i + 1][0][0] if i + 1 < len(pieces) else duration
            for end, edge, near in ((0, max(a, p[0][0] - 1.5), 1), (-1, min(b, p[-1][0] + 1.5), -2)):
                (t0, x0, y0), (t1, x1, y1) = p[near] if len(p) > 1 else p[end], p[end]
                v = (edge - t1) / (t1 - t0) if t1 != t0 else 0.
                p.insert(0 if end == 0 else len(p), (edge, x1 + (x1 - x0) * v, y1 + (y1 - y0) * v))
        if pieces:
            out.append({"k": k, "w": w, "h": h, "path": [follow(sorted(set(p)), .003 * wide) for p in pieces]})
    return out


def _whole(mine: list[tuple], w: float, h: float, wide: float) -> list[tuple]:
    """Góc trên trái (giây, x, y) của watermark ở mỗi lần nhìn thấy. Lần nào khung bị hụt (chữ khác che mất một đầu) hay dính thêm chữ khác
    thì chỉ một mép là đúng: lấy mép nào khớp với đường đi trước và sau đó."""
    ok = [(t, (b[0] + b[2] - w) / 2, (b[1] + b[3] - h) / 2) for t, b in mine if abs(b[2] - b[0] - w) < .12 * w]
    out = list(ok)
    for t, b in mine:
        i = bisect.bisect_left(ok, t, key=lambda p: p[0])
        if i < len(ok) and ok[i][0] == t:
            continue
        near = [p for p in (ok[i - 1:i] + ok[i:i + 1]) if abs(p[0] - t) < 12]
        if not near or len(near) == 2 and near[1][0] - near[0][0] < 1.6:
            continue  # ngay trước và ngay sau đều nhìn rõ rồi
        (t0, x0, y0), (t1, x1, y1) = near[0], near[-1]
        f = (t - t0) / (t1 - t0) if t1 > t0 else 0.
        x, y, slack = x0 + (x1 - x0) * f, y0 + (y1 - y0) * f, .012 * wide + .04 * wide * min(abs(t - t0), abs(t - t1))
        q = min((b[0], b[2] - w), key=lambda v: abs(v - x)), (b[1] + b[3] - h) / 2
        if max(abs(q[0] - x), abs(q[1] - y)) < slack:
            out.append((t, *q))
    return sorted(out)


def _rejoin(pieces: list[list[tuple]], wide: float) -> list[list[tuple]]:
    """Watermark trôi thì không tự biến mất: khuất rất lâu sau dòng phụ đề mà trước và sau vẫn cùng một tốc độ thì vẫn là một đường đi."""
    def speed(p: list[tuple]) -> tuple:
        (t0, x0, y0), (t1, x1, y1) = p[0], p[-1]
        return ((x1 - x0) / (t1 - t0), (y1 - y0) / (t1 - t0)) if t1 > t0 else (0., 0.)
    out: list[list[tuple]] = []
    for p in pieces:
        if out and 12 <= p[0][0] - out[-1][-1][0] < 40:
            a, b = [q for q in out[-1] if q[0] > out[-1][-1][0] - 4], [q for q in p if q[0] < p[0][0] + 4]
            v = speed([a[-1], b[0]])
            if max(map(abs, v)) > .004 * wide and all(abs(x - y) < .006 * wide for u in (speed(a), speed(b)) for x, y in zip(u, v)):
                out[-1] += p
                continue
        out.append(p)
    return out


def mark_at(track: dict, t: float) -> tuple | None:
    for p in track["path"]:
        if p[0][0] <= t <= p[-1][0]:
            i = min(len(p) - 1, max(1, bisect.bisect_left(p, t, key=lambda q: q[0])))
            (t0, x0, y0), (t1, x1, y1) = p[i - 1], p[i]
            f = (t - t0) / (t1 - t0) if t1 > t0 else 0
            x, y = x0 + (x1 - x0) * f, y0 + (y1 - y0) * f
            return x, y, x + track["w"], y + track["h"]
    return None


# ---------- lọc và nối dòng ----------

def peel(x: dict, tracks_: list[dict], marks: list[str]) -> dict | None:
    """Watermark trôi sát câu chữ nên bị đọc dính vào đầu hoặc cuối câu: bóc ra. Trả None nếu dòng này chỉ là watermark."""
    for tr in tracks_:
        m, at = marks[tr["k"]], mark_at(tr, x["t"])
        if not at or overlap(x["box"], at)[0] <= 0:
            continue
        text, (x0, y0, x1, y1) = x["text"], x["box"]
        each = (x1 - x0) / units(text)
        for left in (True, False):
            n = 0
            while n < len(text) and text[n if left else -1 - n] in m:
                n += 1
            if n < 2:
                continue
            cut = (text[:n] if left else text[-n:])
            wide = units(cut) * each
            mid = x0 + wide / 2 if left else x1 - wide / 2
            if not at[0] - each < mid < at[2] + each or cut not in m and m not in cut:
                continue
            if n == len(text):
                return None
            text = text[n:] if left else text[:-n]
            x0, x1 = (x0 + wide, x1) if left else (x0, x1 - wide)
        if text != x["text"]:
            if at[0] <= (x0 + x1) / 2 <= at[2]:
                return None  # phần còn lại cũng nằm trong watermark: chỉ là watermark đọc nhầm vài chữ
            x = {**x, "text": text, "box": (x0, y0, x1, y1), "dirty": True}
        elif overlap(x["box"], at)[1] > .5 and (similar(text, m) >= .5 and norm(m) not in norm(text) or x["score"] < .85):
            return None  # chính là watermark, đang bị che mất một phần
    return x


def lines(d: dict, tracks_: list[dict], marks: list[str]) -> tuple[list[dict], list[dict]]:
    """Các dòng chữ đáng tin: đã chọn cách đọc, bóc watermark, nối những mảnh của cùng một dòng; và những dòng đọc rõ nhưng chỉ lóe lên vài khung."""
    out: list[dict] = []
    raw = []
    for part, _ in d["parts"]:
        for x in part:
            votes: Counter = Counter()
            for text, score in x["read"]:
                votes[tidy(text)] += score
            if not votes:
                continue
            text = max(votes, key=lambda k: (votes[k], len(k)))
            score = max(s for k, s in x["read"] if tidy(k) == text)
            if score < .6 or not CJK.search(text):
                continue
            x = peel({**{k: x[k] for k in ("start", "end", "box", "path", "looks", "t")}, "text": text, "score": score, "dirty": False}, tracks_, marks)
            if x:
                raw.append(x)
    step = 1 / d["fps"]
    for x in sorted(raw, key=lambda x: (x["start"], x["t"])):
        host = next((a for a in reversed(out) if a["end"] > x["start"] - HIDE and _same(a, x, step)), None)
        if host:
            _merge(host, x)
        else:
            out.append({**{k: x[k] for k in ("text", "score", "dirty", "start", "end")}, "parts": [x]})
    keep, blink = [], []
    for a in out:
        a["end"] += step  # khung cuối cùng còn chữ cũng phải tính
        x0, y0, x1, y1 = a["parts"][0]["box"]
        if a["end"] - a["start"] < BLINK:
            if a["score"] > .8 and len(CJK.findall(a["text"])) > 1:
                blink.append({**{k: a[k] for k in ("text", "start", "end")}, "box": (x0, y0, x1, y1)})
        elif not (len(norm(a["text"])) == 1 and a["score"] < .9) and not (y1 - y0 > 1.6 * (x1 - x0) and a["score"] < .85):  # chữ dọc đọc không rõ: bùa, biển hiệu
            keep.append(a)
    dress(keep)
    for a in keep:
        _settle(a)
    return keep, blink


def _same(a: dict, b: dict, step: float) -> bool:
    """a và b (hiện ra sau) có phải là một dòng chữ bị theo dõi thành nhiều mảnh không."""
    x, y = sorted((norm(a["text"]), norm(b["text"])), key=len)
    twin, part = similar(x, y) >= .75, x in y or len(x) > 1 and not Counter(x) - Counter(y)
    if not twin and not part:
        return False
    for z in reversed(a["parts"]):
        if z["end"] < b["start"] - HIDE:
            continue
        t = max(b["start"], z["start"])
        p, q = box_at(z, min(t, z["end"])), box_at(b, t)
        inside, sizes = overlap(p, q)[1], sorted((p[3] - p[1], q[3] - q[1]))
        if inside < .6 or sizes[1] > 1.3 * sizes[0] and not any(near(i["fill"], j["fill"]) for i in z["looks"] for j in b["looks"]):
            continue  # chỗ khác, hoặc cùng lời nhưng khác hẳn kiểu chữ
        if twin or a["end"] > b["start"] + step and (inside > .8 or a["dirty"] or b["dirty"]):
            return True  # cùng lúc trên hình: một cái là cách đọc thiếu, hoặc câu đang hiện dần từng chữ
        if y.startswith(x) and x == norm(a["text"]) and z["end"] - z["start"] < .5 and b["start"] - a["end"] < 3 * step:
            return True  # hiện dần từ giữa ra hai bên: mỗi lần dài thêm là một dòng mới, chỉ sống trong chốc lát
    return False


def _merge(a: dict, b: dict) -> None:
    longer = max(len(norm(a["text"])), len(norm(b["text"]))) if norm(a["text"]) in norm(b["text"]) or norm(b["text"]) in norm(a["text"]) else 0

    def rank(x: dict) -> tuple:  # dòng sạch hơn, đủ chữ hơn, đọc rõ hơn, sống lâu hơn thì lấy chữ của nó
        return not x["dirty"], len(norm(x["text"])) == longer, round(x["score"], 1), x["end"] - x["start"]
    if rank(b) > rank(a):
        a.update({k: b[k] for k in ("text", "score", "dirty")})
    a["start"], a["end"] = min(a["start"], b["start"]), max(a["end"], b["end"])
    a["parts"].append(b)


def _settle(a: dict) -> None:
    """Chọn mảnh có khung vừa với cỡ chữ nhất làm chỗ đứng của cả dòng, rồi nối đường đi của các mảnh còn lại vào."""
    c, n = a["style"]["cell"], units(a["text"])

    def off(x: dict) -> float:
        x0, y0, x1, y1 = x["box"]
        return abs(x1 - x0 - (n + .3) * c) / c + abs(y1 - y0 - 1.4 * c) / c - .1 * min(3, x["end"] - x["start"])
    same = [x for x in a["parts"] if norm(x["text"]) == norm(a["text"]) and x["dirty"] == a["dirty"]] or a["parts"]
    top = min(same, key=off)
    look = max(top["looks"], key=lambda k: k["sure"], default={})
    a.update(box=top["box"], path=top["path"], ink=look.get("ink"), plate=look.get("plate"), top=top)
    tall = top["box"][3] - top["box"][1]
    for x in sorted(a["parts"], key=lambda x: x["box"][0] - x["box"][2]):
        if x is not top and .8 < (x["box"][3] - x["box"][1]) / tall < 1.25:  # chữ đang phóng to dần thì khác cỡ, không phải là trôi
            a["path"] = _extend(a, x)


def _extend(a: dict, b: dict) -> list[tuple]:
    """Đường đi của a, nối thêm những lúc chỉ theo dõi được b (chữ còn khuất một phần sau mép hình thì b ngắn hơn a)."""
    first, last = a["path"][0][0], a["path"][-1][0]
    head, tail = [p for p in b["path"] if p[0] < first], [p for p in b["path"] if p[0] > last]
    out = list(a["path"])
    for part, t in ((head, first), (tail, last)):
        if not part:
            continue
        p, q = box_at(a, t), box_at(b, min(max(t, b["path"][0][0]), b["path"][-1][0]))
        # Hai khung của cùng một chữ: so mép trái, trừ khi b chỉ thấy được phần đuôi.
        side = 0 if norm(a["text"]).startswith(norm(b["text"])) or abs(p[0] - q[0]) < abs(p[2] - q[2]) else 2
        ox, oy = q[side] - p[side], (q[1] + q[3] - p[1] - p[3]) / 2
        if t < b["path"][0][0] or t > b["path"][-1][0]:
            ox = oy = 0.  # không có lúc nào thấy cả hai: coi như chúng ở cùng một chỗ
        more = [(u, b["box"][side] + dx - ox - a["box"][side], (b["box"][1] + b["box"][3]) / 2 + dy - oy - (a["box"][1] + a["box"][3]) / 2) for u, dx, dy in part]
        out = [*more, *out] if part is head else [*out, *more]
    return out


# ---------- kiểu chữ ----------

def _rgb(c: str) -> tuple:
    return tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))


def near(a: str | None, b: str | None, tol: float = 80) -> bool:
    return bool(a and b) and sum((p - q) ** 2 for p, q in zip(_rgb(a), _rgb(b))) < tol ** 2


def _pair(k: dict, g: dict, tol: float = 80) -> bool:
    return any(near(k["fill"], g["pair"][i], tol) and near(k["edge"], g["pair"][1 - i], tol) for i in (0, 1))


def dress(rows: list[dict]) -> None:
    """Video chỉ dùng vài kiểu chữ, nên những dòng nhìn không rõ màu (viền chìm vào nền tối) thì theo kiểu của nhóm giống nó nhất.
    Ghi style = {fill, edge, bord (theo cỡ chữ), cell, plate, kin: số dòng cùng kiểu, kind: số thứ tự của kiểu} cho từng dòng."""
    kinds: list[dict] = []
    for k in sorted(({**k, "row": i} for i, a in enumerate(rows) for x in a["parts"] for k in x["looks"] if k["edge"] and k["sure"] >= .5), key=lambda k: -k["sure"]):
        g = next((g for g in kinds if _pair(k, g) and abs(k["cell"] / g["cell"] - 1) < .1 and bool(k["plate"]) == g["plate"]), None)
        if g is None:
            g = {"pair": (k["fill"], k["edge"]), "cell": k["cell"], "plate": bool(k["plate"]), "looks": []}
            kinds.append(g)
        g["looks"].append(k)
        g["cell"] = statistics.median(x["cell"] for x in g["looks"])
    kinds.sort(key=lambda g: -len(g["looks"]))
    for g in kinds[::-1]:  # nhóm lẻ tẻ mà màu y như một nhóm đông: chỉ là đo sai cỡ hay nhận ngược ruột với viền
        big = next((b for b in kinds if len(b["looks"]) >= 4 * len(g["looks"]) and b["plate"] == g["plate"] and _pair({"fill": g["pair"][0], "edge": g["pair"][1]}, b)
                    and abs(g["cell"] / b["cell"] - 1) < .35), None)
        if big:
            kinds.remove(g)
    for g in kinds:
        front = [k for k in g["looks"] if near(k["fill"], g["pair"][0])]
        if len(front) * 2 < len(g["looks"]):  # đa số thấy ngược lại: ruột mới là viền
            front = [k for k in g["looks"] if k not in front]
        g["fill"], g["edge"] = (_mid([k[c] for k in front]) for c in ("fill", "edge"))
        g["bord"] = sorted(k["bord"] / k["cell"] for k in front)[len(front) * 3 // 10]  # nền trùng màu viền thì đo thừa, nên lấy số nhỏ
        if g["bord"] > .21 and not g["plate"]:
            g["bord"] = .07  # viền dày hết tầm đo: chữ không viền nằm trên nền một màu
    for a in rows:
        best, looks = None, [k for x in a["parts"] for k in x["looks"]]
        for k in looks:
            for i, g in enumerate(kinds):
                seen = [c for c in (k["fill"], k["edge"]) if c]
                if bool(k["plate"]) == g["plate"] and abs(k["cell"] / g["cell"] - 1) < .35 and any(near(c, p) for c in seen for p in g["pair"]):
                    # Đúng cả hai màu thì hơn đúng một màu; rồi tới đúng cỡ; nhóm đông thì đáng tin hơn.
                    fit = _pair(k, g) if k["edge"] else .5
                    fit = fit - 2 * abs(k["cell"] / g["cell"] - 1) + .15 * min(4, len(g["looks"]) ** .5) + .2 * k["sure"]
                    if best is None or fit > best[0]:
                        best = fit, i, k
        if best and best[0] > .7:
            _, i, k = best
            a["style"] = {c: kinds[i][c] for c in ("fill", "edge", "bord", "cell")} | {"kin": len({k["row"] for k in kinds[i]["looks"]}), "kind": i, "firm": bool(k["edge"]) and near(k["fill"], kinds[i]["fill"]) and near(k["edge"], kinds[i]["edge"])}
        else:
            k = max(looks, key=lambda k: k["sure"], default=None) or {"fill": "#ffffff", "edge": "#000000", "cell": .74 * (a["parts"][0]["box"][3] - a["parts"][0]["box"][1]), "bord": 2}
            a["style"] = {"fill": k["fill"], "edge": k["edge"], "bord": k["bord"] / k["cell"], "cell": k["cell"], "kin": 1, "kind": -1, "firm": False}


def _mid(colors: list[str]) -> str:
    return "#" + "".join(f"{round(statistics.median(c)):02x}" for c in zip(*map(_rgb, colors)))


# ---------- gộp thành câu ----------

def blocks(rows: list[dict]) -> list[dict]:
    """Những dòng cùng kiểu, cùng hiện cùng mất, xếp chồng nhau là một câu: [{start, end, rows (từ trên xuống), style}]."""
    out: list[dict] = []
    for a in sorted(rows, key=lambda a: (a["box"][1], a["box"][0])):
        c = a["style"]["cell"]
        for b in out:
            z = b["rows"][-1]
            p, q = z["box"], a["box"]
            long = max(a["end"], b["end"]) - min(a["start"], b["start"])
            if (a["style"]["kind"] == z["style"]["kind"] or min(a["style"]["kin"], z["style"]["kin"]) < 3) and abs(c / z["style"]["cell"] - 1) < .2 \
                    and .7 * c < (q[1] + q[3] - p[1] - p[3]) / 2 < 1.9 * c and min(p[2], q[2]) - max(p[0], q[0]) > .5 * c \
                    and (abs(p[0] + p[2] - q[0] - q[2]) / 2 < .8 * c or abs(p[0] - q[0]) < .6 * c) \
                    and abs(a["start"] - b["start"]) < .12 and (abs(a["end"] - b["end"]) < .12 or abs(a["end"] - b["end"]) < .15 * long):
                b["rows"].append(a)
                b["start"], b["end"] = min(a["start"], b["start"]), max(a["end"], b["end"])
                break
        else:
            out.append({"start": a["start"], "end": a["end"], "rows": [a], "style": a["style"]})
    for b in out:
        b["style"] = max((a["style"] for a in b["rows"]), key=lambda k: k["kin"])
        b["text"] = " ".join(a["text"] for a in b["rows"])
        b["box"], b["score"] = _hull([a["box"] for a in b["rows"]]), min(a["score"] for a in b["rows"])
    return sorted(out, key=lambda b: (b["start"], b["box"][1]))


def _hull(boxes: list[tuple]) -> tuple:
    return min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)


def roles(bs: list[dict], w: int, h: int, duration: float) -> list[dict]:
    """Ghi role (title: tiêu đề treo suốt video, name: bảng tên, text: còn lại) và who: bảng tên của người đang nói. Trả danh sách đã bỏ chữ lạ."""
    count: dict = defaultdict(list)
    for b in bs:
        b["role"], b["who"] = "text", ""
        size = len(CJK.findall(b["text"]))
        if b["end"] - b["start"] > .6 * duration and size >= 4:
            b["role"] = "title"
        elif len(b["rows"]) == 1 and size <= 5 and size == len(norm(b["text"])) == len(b["text"]):  # bảng tên không có dấu câu
            count[b["style"]["kind"], b["text"]].append(b)
    # Bảng tên lặp lại ở nhiều cảnh. Kiểu chữ nào đa số là bảng tên thì chữ ngắn cùng kiểu, dù chỉ xuất hiện một lần, cũng là bảng tên.
    total = Counter(b["style"]["kind"] for b in bs if b["role"] == "text")
    for kind in total:
        short = {t: v for (k, t), v in count.items() if k == kind}
        again = sum(len(v) for v in short.values() if len(v) > 1)
        if total[kind] >= 4 and kind >= 0 and again > .5 * total[kind]:
            for v in short.values():
                for b in v:
                    b["role"] = "name"
    names = Counter(b["text"] for b in bs if b["role"] == "name")
    if names:
        plain = Counter((b["style"]["kind"], b["style"]["cell"]) for b in bs if b["role"] == "name").most_common(1)[0][0]
        plain = next(b["style"] for b in bs if b["role"] == "name" and (b["style"]["kind"], b["style"]["cell"]) == plain)
        for b in bs:
            k = b["style"]
            if b["role"] == "text" and b["text"] in names and abs(k["cell"] / plain["cell"] - 1) < .6 and (not k["firm"] or k["kin"] < 4 or near(k["fill"], plain["fill"])):
                b["role"], b["style"] = "name", plain  # nền trùng màu chữ nên lúc nãy nhìn nhầm kiểu
    out = []
    for b in bs:
        t, c = b["text"], b["style"]["cell"]
        two = next(((t[:i], t[i:]) for i in range(1, len(t)) if t[:i] in names and t[i:] in names and names[t] < min(names[t[:i]], names[t[i:]])), None) if len(b["rows"]) == 1 else None
        if two and b["box"][2] - b["box"][0] > (len(t) + .6) * plain["cell"] and near(b["style"]["fill"], plain["fill"]):
            out += [x for x in _halves({**b, "role": "name", "style": plain}, *two)
                    if not any(y["text"] == x["text"] and y is not b and y["start"] < x["end"] and x["start"] < y["end"] and overlap(x["box"], y["box"])[1] > .5 for y in bs)]
            continue
        if b["role"] == "name":  # bảng tên đang trôi vào từ mép hình, hay có con vật che, nên đọc thiếu một chữ: lấy tên hay gặp có chứa nó
            b["text"] = next((n for n, k in names.most_common() if k > 2 * names[t] and len(t) > 1 and len(n) == len(t) + 1 and t in n), t)
        elif len(norm(t)) == 1 and b["style"]["kin"] < 4 or b["style"]["kin"] < 4 and b["score"] < .8:
            continue  # chữ trên đồ vật
        out.append(b)
    speakers(out, w, h)
    return out


def _halves(b: dict, left: str, right: str) -> list[dict]:
    """Hai bảng tên sát nhau bị đọc thành một dòng."""
    a, c = b["rows"][0], b["style"]["cell"]
    x0, y0, x1, y1 = a["box"]
    m = max(0., min(.15 * c, (x1 - x0 - (len(left) + len(right)) * c) / 4))
    boxes = (x0, y0, x0 + len(left) * c + 2 * m, y1), (x1 - len(right) * c - 2 * m, y0, x1, y1)
    return [{**b, "text": t, "box": q, "rows": [{**a, "text": t, "box": q, "ink": None}]} for t, q in zip((left, right), boxes)]


def speakers(bs: list[dict], w: int, h: int) -> None:
    """Chia chữ thường thành lời kể (tale) và lời thoại (talk): lời kể luôn căn giữa hình, xét cả nhóm cùng kiểu chữ.
    Người nói đứng dưới câu thoại, bảng tên ở dưới chân: ghi vào who."""
    names, groups = [b for b in bs if b["role"] == "name"], defaultdict(list)
    for b in bs:
        if b["role"] == "text":
            groups[b["style"]["kind"]].append(abs((b["box"][0] + b["box"][2]) / 2 / w - .5) < .015)
    for b in bs:
        if b["role"] != "text":
            continue
        b["role"] = "tale" if statistics.mean(groups[b["style"]["kind"]]) > .6 else "talk"
        if b["role"] == "tale":
            continue
        x, low, t = (b["box"][0] + b["box"][2]) / 2, b["box"][3], (b["start"] + b["end"]) / 2
        best = None
        for n in names:
            if n["start"] - .1 <= t <= n["end"] + .1:
                q = box_at(n["rows"][0], t)
                dx, dy = abs((q[0] + q[2]) / 2 - x) / w, (q[1] - low) / h
                far = 2 * dx + .6 * max(0, .2 - dy) + .4 * max(0, dy - .35)  # bảng tên ngay sát dưới câu thoại thì là của người khác, nằm giữa hai bên
                if -.02 < dy < .5 and dx < .17 and (best is None or far < best[0]):
                    best = far, n["text"]
        b["who"] = best[1] if best else ""


# ---------- chỗ che và chỗ đặt chữ Việt ----------

def tight(box: tuple, text: str, ink: tuple | None, style: dict) -> tuple:
    """Khung vừa đủ che một dòng chữ kể cả viền. box là khung bộ dò trả ra, thường rộng hơn nét chữ một chút."""
    c, n, (x0, y0, x1, y1) = style["cell"], units(text), box
    m = (style["bord"] + .05) * c + 4
    x0, y0, x1, y1 = x0 + .1 * c, y0 + .2 * c, x1 - .1 * c, y1 - .2 * c
    if ink:
        a, b, d, e = (v + o for v, o in zip(box, ink))
        if .6 * c < e - b < 1.3 * c:  # đo trúng nét của cả dòng
            y0, y1 = b, e
            if (n - 1) * c < d - a < (n + .6) * c:
                x0, x1 = min(a, x0 + .3 * c), max(d, x1 - .3 * c)
    return x0 - m, y0 - m, x1 + m, y1 + m


def _run(box: tuple, path: list[tuple], t0: float, t1: float, wide: float) -> tuple[tuple, list[tuple] | None]:
    """(khung, đường đi [(t, dx, dy)] trong khoảng t0..t1); chữ gần như đứng yên thì khung nới ra cho đủ và đường đi là None."""
    p = [q for q in path if t0 < q[0] < t1]
    first, last = (max((q for q in path if q[0] <= t0 + 1e-4), default=path[0], key=lambda q: q[0]), min((q for q in path if q[0] >= t1 - 1e-4), default=path[-1], key=lambda q: q[0]))
    p = [(t0, *first[1:]), *p, (t1, *last[1:])]
    (ax, bx), (ay, by) = ((min(q[i] for q in p), max(q[i] for q in p)) for i in (1, 2))
    x0, y0, x1, y1 = box
    if max(bx - ax, by - ay) < .006 * wide:
        return (x0 + ax, y0 + ay, x1 + bx, y1 + by), None
    return (x0 - 1, y0 - 1, x1 + 1, y1 + 1), follow(p, .001 * wide)


def _piece(box: tuple, path: list[tuple], t0: float, t1: float, w: int, h: int) -> list:
    """Một khung che [rộng, cao, [[giây, x, y]]], nối thẳng giữa các mốc; mọi số đo là phần của hình."""
    (x0, y0, x1, y1), way = _run(box, path, t0, t1, max(w, h))
    way = way or [(t0, 0, 0), (t1, 0, 0)]
    return [round((x1 - x0) / w, 4), round((y1 - y0) / h, 4), [[round(max(0, t), 3), round((x0 + dx) / w, 4), round((y0 + dy) / h, 4)] for t, dx, dy in way]]


def covers(b: dict, w: int, h: int, step: float) -> list[list]:
    """Mọi khung phải che của một câu, kể cả những lúc chữ còn đang phóng to dần hay đang bị che một phần."""
    out = []
    for a in b["rows"]:
        main = tight(a["box"], a["text"], a["ink"], b["style"])
        out.append(_piece(main, a["path"], a["start"] - step, a["end"] + step, w, h))
        for x in a["parts"]:
            if x is a["top"]:
                continue
            look = max(x["looks"], key=lambda k: k["sure"], default={})
            style = {**b["style"], "cell": look.get("cell", b["style"]["cell"])}
            box = tight(x["box"], x["text"], look.get("ink"), style)
            tol = .12 * style["cell"]
            for t in (x["start"], (x["start"] + x["end"]) / 2, x["end"]):
                (_, dx, dy), (_, ex, ey) = (p[max(0, bisect.bisect_right(p, t + 1e-4, key=lambda q: q[0]) - 1)] for p in (x["path"], a["path"]))
                if box[0] + dx < main[0] + ex - tol or box[1] + dy < main[1] + ey - tol or box[2] + dx > main[2] + ex + tol or box[3] + dy > main[3] + ey + tol:
                    out.append(_piece(box, x["path"], x["start"] - step, x["end"] + 2 * step, w, h))
                    break
    return out


def flashes(blink: list[dict], bs: list[dict], step: float, w: int, h: int) -> float:
    """Chữ hiệu ứng phóng từ to về đúng cỡ thì những khung đầu là một dòng khác cỡ, chỉ lóe lên: che thêm cho câu đó (ghi vào flash).
    Trả số giây cần cắt ở đầu video: nhiều video có vài khung đầu là ảnh bìa, chữ trên đó không thuộc câu nào."""
    head = 0.
    for x in blink:
        near = [(gap, b, a) for b in bs for a in b["rows"] if similar(a["text"], x["text"]) >= .75
                for gap in (b["start"] - x["end"], x["start"] - b["end"]) if -.3 < gap < .8]
        if near:
            _, b, a = min(near, key=lambda n: n[0])
            t0, t1 = (x["start"], b["start"]) if x["start"] < b["start"] else (b["end"], x["end"])
            b.setdefault("flash", []).append(_piece(_hull([x["box"], a["box"]]), [(0, 0, 0)], t0 - step, t1 + step, w, h))
        elif x["start"] < step:
            head = max(head, x["end"])
    return round(head, 3)


def rooms(bs: list[dict], w: int, h: int) -> None:
    """Chỗ trống mà chữ Việt được dùng: từ khung chữ gốc (area) nới ra tới giữa khoảng cách với những chữ khác cùng lúc trên hình, ghi vào room."""
    def span(b: dict, t0: float, t1: float) -> tuple:
        x0, y0, x1, y1 = b["area"]
        p = [q for q in b["way"] or [] if t0 <= q[0] <= t1] + [(0, *shift(b["way"], t)) for t in (t0, t1)] if b["way"] else [(0, 0, 0)]
        return x0 + min(q[1] for q in p), y0 + min(q[2] for q in p), x1 + max(q[1] for q in p), y1 + max(q[2] for q in p)

    for b in bs:
        b["area"] = b.get("plate") or _hull([tight(a["box"], a["text"], a["ink"], b["style"]) for a in b["rows"]])
        long = max(b["rows"], key=lambda a: len(a["text"]))
        _, b["way"] = _run(b["area"], long["path"], b["start"], b["end"], 3 * max(w, h))  # chỉ đi theo khi trôi xa thật sự
    for b in bs:
        room = [.015 * w, .012 * h, .985 * w, .988 * h]
        for o in bs:
            t0, t1 = max(b["start"], o["start"]), min(b["end"], o["end"])
            if o is b or t1 - t0 < .1:
                continue
            p, q = span(b, t0, t1), span(o, t0, t1)
            gaps = p[0] - q[2], p[1] - q[3], q[0] - p[2], q[1] - p[3]  # chữ kia nằm bên trái, trên, phải, dưới
            i = max(range(4), key=gaps.__getitem__)
            edge = (p[i] + q[(i + 2) % 4]) / 2
            room[i] = max(room[i], edge) if i < 2 else min(room[i], edge)
        x0, y0, x1, y1 = b["area"]
        if b["way"]:  # chữ di chuyển thì chỉ cần biết được rộng, cao tới đâu
            room = [x0 - (x1 - x0), y0 - .3 * (y1 - y0), x1 + (x1 - x0), y1 + .3 * (y1 - y0)]
        c = b["style"]["cell"]
        b["room"] = min(room[0], x0 + .3 * c), min(room[1], y0 + .3 * c), max(room[2], x1 - .3 * c), max(room[3], y1 - .3 * c)


def shift(way: list | None, t: float) -> tuple[float, float]:
    """Độ lệch (dx, dy) lúc t của một đường đi [(t, dx, dy)]."""
    if not way:
        return 0., 0.
    i = bisect.bisect_right(way, t, key=lambda q: q[0])
    if i == 0 or i == len(way):
        return tuple(way[min(i, len(way) - 1)][1:])
    (t0, x0, y0), (t1, x1, y1) = way[i - 1], way[i]
    f = (t - t0) / (t1 - t0) if t1 > t0 else 1.
    return x0 + (x1 - x0) * f, y0 + (y1 - y0) * f


def _most(b: dict, h: int) -> int:
    """Chỗ này chứa được chừng bao nhiêu chữ Việt mà không phải thu nhỏ hay tràn ra nhiều."""
    c, (x0, y0, x1, y1), (rx0, ry0, rx1, ry1) = b["style"]["cell"], b["area"], b["room"]
    size = .72 * c  # nhỏ hơn cỡ đẹp nhất một chút
    if b["role"] in ("name", "title"):
        wide, rows = rx1 - rx0, 1
    else:
        wide, rows = min(rx1 - rx0, max(1.35 * (x1 - x0), 11 * c)), min(len(b["rows"]) if c > .085 * h else 3, max(1, int((ry1 - ry0) / (1.2 * size))))
    return max(6, int(.9 * rows * wide / (.52 * size)))  # .52: bề ngang trung bình của một chữ cái, tính theo cỡ chữ


def build(d: dict, marks: list[str], duration: float) -> tuple[list[dict], list[dict], float]:
    """Từ kết quả của scan.run: (các câu kèm chỗ đứng trên hình, các khung che watermark trôi, số giây ảnh bìa ở đầu video)."""
    w, h, step = d["w"], d["h"], 1 / d["fps"]
    drift = tracks([x for _, seen in d["parts"] for x in seen], duration, max(w, h))
    rows, blink = lines(d, drift, marks)
    bs = twins(roles(blocks(rows), w, h, duration))
    head = flashes(blink, bs, step, w, h)
    for b in bs:
        edges = next((a["plate"] for a in b["rows"] if a.get("plate")), None)
        b["plate"] = tuple(v + o for v, o in zip(b["rows"][0]["box"], edges)) if edges and len(b["rows"]) == 1 else None
    rooms(bs, w, h)

    def frac(q: tuple) -> list[float]:
        return [round(v, 4) for v in (q[0] / w, q[1] / h, (q[2] - q[0]) / w, (q[3] - q[1]) / h)]
    segs = []
    for i, b in enumerate(sorted(bs, key=lambda b: (b["start"], b["area"][1])), 1):
        k = b["style"]
        cover = [_piece(tuple(v + s for v, s in zip(b["plate"], (-5, -5, 5, 5))), [(0, 0, 0)], b["start"] - step, b["end"] + step, w, h)] if b["plate"] else covers(b, w, h, step)
        cover += b.get("flash", [])
        segs.append({"id": i, "start": round(b["start"], 3), "end": round(min(duration, b["end"]), 3), "zh": b["text"], "vi": "", "src": "ocr", "spot": {
            "role": b["role"], "who": b["who"], "box": frac(b["area"]), "room": frac(b["room"]), "cell": round(k["cell"] / h, 4),
            "fill": k["fill"], "edge": k["edge"], "bord": round(k["bord"], 3), "plate": frac(b["plate"]) if b["plate"] else None, "cover": cover,
            "path": [[round(t, 3), round(dx / w, 4), round(dy / h, 4)] for t, dx, dy in b["way"]] if b["way"] else None, "most": _most(b, h)}})
    regions = []
    for t in drift:
        m = .06 * t["h"]
        cw, ch = t["w"] + 2 * m, t["h"] + 2 * m
        path = [[[round(s, 3), round((x - m) / w, 4), round((y - m) / h, 4)] for s, x, y in p] for p in t["path"]]
        regions.append({"kind": "logo", "label": marks[t["k"]][:30], "x": max(0, path[0][0][1]), "y": max(0, path[0][0][2]), "w": round(cw / w, 4), "h": round(ch / h, 4), "path": path, "ranges": None, "span": "path"})
    return segs, regions, head


def twins(bs: list[dict]) -> list[dict]:
    """Một chữ có khi bị theo dõi hai lần, lần sau khung đọc nhầm cao gấp đôi: giữ lại khung vừa cỡ chữ."""
    def odd(b: dict) -> float:
        return abs((b["box"][3] - b["box"][1]) / b["style"]["cell"] - 1.5 * len(b["rows"]))
    return [b for b in bs if not any(o is not b and o["text"] == b["text"] and odd(o) < odd(b) and min(o["end"], b["end"]) - max(o["start"], b["start"]) > .8 * (b["end"] - b["start"])
                                     and overlap(o["box"], b["box"])[1] > .5 for o in bs)]
