"""Tiến trình con: đọc chữ Việt thành tiếng bằng KorvaTTS (giấy phép Apache-2.0), chạy trên CPU.

    python -m app.tts_worker length việc.json kết_quả.json thư_mục_model   # mỗi câu dài bao lâu ở tốc độ 1
    python -m app.tts_worker read việc.json thư_mục_ra thư_mục_model       # đọc ra {key}.wav
"""
from __future__ import annotations

import json
import re
import shutil
import sys
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unicodedata import combining, normalize

import numpy as np

REPO, REV, BYTES = "dogenthq/KorvaTTS", "e5c8c218e93c1d8daa53bfe0e62b8fbc5a5e991d", 4.05e8
NETS = ("duration_predictor", "text_encoder", "vector_estimator", "vocoder")
RATE, HOP = 44100, 3072  # một khung của mô hình là 3072 mẫu, gần 70 ms
STEPS = 8  # nghe lại 70 câu phim: 8 bước đúng ngang 32 bước
SPARE = .12  # giây cộng thêm để chữ cuối không bị cụt khi đọc nhanh
SHORT = {1: 2., 2: 1.7, 3: 1.4}  # số tiếng → tốc độ ít nhất: câu ngắn mà thừa thời gian thì mô hình đọc lặp ("vâng vâng") hoặc im
CALM, RUSH = 1.05, 1.85  # mô hình đọc chậm hơn 1,05 thì hay nói lặp, nhanh hơn 1,85 thì ríu chữ; ngoài khoảng này thì đọc ở mức đó rồi giãn hay rút tiếng
LOUD = .05  # mọi câu cùng độ to này (RMS), đủ nhỏ để không bao giờ chạm trần
WARM = ((60, 1.5), (300, 1.5), (500, 0), (800, -4), (1300, -4), (2500, -5), (4000, -3.5), (6000, -1), (9000, 0))  # Hz, dB: bớt dải gắt cho tiếng ấm và mềm
FIRM = ((60, 1), (140, 2), (350, -2), (700, 1.5), (1500, 3), (3000, .5), (5000, 4), (9000, 6), (15000, 4))  # bớt ù, thêm nét cho giọng nam trầm nghe chắc và rõ

# Câu dưới 9 chữ mà đọc một mình thì mô hình lên giọng cao hơn 3 nửa cung và đổi cả chất giọng. Đọc liền câu này theo sau thì nó giữ
# giọng kể như trong đoạn văn dài. Câu này không ai nghe thấy: tiếng của nó bị cắt bỏ ở chỗ nghỉ giữa hai câu.
TAIL, ALONE = "chiếc điện thoại gập này có màn hình rất lớn và pin dùng được lâu.", 9

LOOK, HEAD = "/model/main_blocks.15/attn/Softmax", 6  # chỗ này trong mô hình cho biết nó đang nhìn vào chữ cái nào để đọc


def emit(p: float, msg: str) -> None:
    print(json.dumps({"p": round(p, 4), "msg": msg}, ensure_ascii=False), flush=True)


def model_dir(root: str | Path) -> Path:
    return Path(root) / f"korva-{REV[:8]}"


def fetch_model(root: str) -> Path:
    """Thư mục model, đã đổi sang dạng gọn của OpenVINO: nửa dung lượng, bớt 30% RAM mà tiếng y như cũ."""
    home = model_dir(root)
    if home.exists():
        return home
    import openvino as ov
    from huggingface_hub import snapshot_download

    raw, new = home.with_suffix(".tai"), home.with_suffix(".moi")
    with ThreadPoolExecutor(1) as ex:
        job = ex.submit(snapshot_download, REPO, revision=REV, allow_patterns=["onnx/*", "voice_styles/*"], local_dir=raw)
        while not job.done():
            emit(min(.99, sum(f.stat().st_size for f in raw.rglob("*") if f.is_file()) / BYTES),
                 "Đang tải giọng đọc về máy (400 MB), chỉ lần đầu")
            time.sleep(1)
        job.result()
    shutil.rmtree(new, ignore_errors=True)
    new.mkdir()
    core = ov.Core()
    for k in NETS:
        ov.save_model(core.read_model(raw / "onnx" / f"{k}.onnx"), new / f"{k}.xml", compress_to_fp16=True)
    shutil.copy(raw / "onnx" / "unicode_indexer.json", new)
    shutil.copytree(raw / "voice_styles", new / "voices")
    new.rename(home)
    shutil.rmtree(raw)
    return home


def spoken(text: str) -> str:
    """Đổi số, ngày giờ, đơn vị, chữ viết tắt thành chữ đọc được."""
    from sea_g2p import Normalizer
    global _norm
    _norm = globals().get("_norm") or Normalizer()
    out = re.sub(r"</?en>", "", _norm.normalize(text))
    # Tên nước ngoài bị bộ này viết thường và tách rời: "iPhone" thành "i phone", "AI" thành "a i", đọc lên là "i phôn", "a a". Trả lại cách viết gốc.
    for w in sorted(set(re.findall(r"\b[A-Za-z]{2,}\b", text)), key=lambda w: -sum(map(str.isupper, w))):
        out = re.sub(rf"\b{' ?'.join(w.lower())}\b", lambda m: w if " " in m[0] else m[0], out)
    return out


def pieces(text: str, size: int = 240) -> list[str]:
    """Câu quá dài thì tách ở dấu câu: mô hình chỉ quen với đoạn dưới 300 chữ cái."""
    out = [""]
    for part in re.findall(r"[^.!?,;:]*[.!?,;:]*\s*", text):
        for i in range(0, len(part), size):
            if len(out[-1]) + len(part[i:i + size]) > size:
                out.append("")
            out[-1] += part[i:i + size]
    return [s.strip() for s in out if s.strip()]


def _up(n: int, step: int) -> int:
    return -(-n // step) * step


def tidy(pcm: np.ndarray) -> np.ndarray:
    """Bỏ khoảng lặng hai đầu, đưa về cùng độ to."""
    size = RATE // 100
    k = len(pcm) // size
    rms = np.sqrt((pcm[:k * size].reshape(k, size) ** 2).mean(1))
    on = np.flatnonzero(rms > max(.004, .02 * rms.max(initial=0)))
    if not len(on):
        return np.zeros(0, np.float32)
    pcm = pcm[max(0, on[0] - 2) * size:(on[-1] + 7) * size]
    pcm = pcm * (LOUD / np.sqrt((rms[rms > .1 * rms.max()] ** 2).mean()))
    pcm[:size] *= np.linspace(0, 1, size)
    pcm[-4 * size:] *= np.linspace(1, 0, 4 * size)
    return pcm


def tone(pcm: np.ndarray, curve: tuple) -> np.ndarray:
    """Tăng giảm từng dải tần theo curve: ((Hz, dB), ...)."""
    if not len(pcm):
        return pcm
    gain = np.interp(np.fft.rfftfreq(len(pcm), 1 / RATE), *zip(*curve))
    return np.fft.irfft(np.fft.rfft(pcm) * 10 ** (gain / 20), len(pcm)).astype(np.float32)


def twice(path: list[int]) -> bool:
    """Có tiếng nào bị đọc lặp không ("sách giáo khoa khoa"): đã đọc tới chữ cái sau mà còn quay lại chữ cái trước.
    Thử 656 câu: bắt đúng cả 4 câu lặp, không báo nhầm câu nào."""
    return bool(len(path)) and int((np.maximum.accumulate(path) - path).max()) > 1


def skipped(path: list[int], letters: str) -> bool:
    """Có tiếng nào bị nuốt mất không ("cháu gái bà lớn" thành "cháu gái lớn"): mô hình không nhìn vào chữ cái nào của tiếng đó.
    Thử 2.552 tiếng: bắt đúng cả 2 tiếng bị nuốt, không báo nhầm tiếng nào."""
    return any(set(path).isdisjoint(range(*w.span())) for w in re.finditer(r"\S*[^\W\d_]\S*", letters))


def calm(speed: float, up: float = 1.) -> float:
    """Nhịp mô hình phải đọc để tiếng ra đúng tốc độ speed sau khi đã nâng giọng lên up lần."""
    return min(max(speed / up, CALM), RUSH)


def stretch(pcm: np.ndarray, by: float) -> np.ndarray:
    """Kéo dài (hoặc rút ngắn) tiếng nói mà giữ nguyên cao độ: chép từng mẩu 24 ms, mẩu sau dời tới chỗ khớp sóng nhất với phần nối tiếp của mẩu trước."""
    if abs(by - 1) < .01 or not len(pcm):
        return pcm
    hop, seek = RATE * 12 // 1000, RATE * 7 // 1000
    size, n = 2 * hop, round(len(pcm) * by)
    src, out = np.pad(pcm, (seek + hop, 3 * size + seek)), np.zeros(n + 3 * size, np.float32)
    fade, at = np.hanning(size + 1)[:size].astype(np.float32), seek
    for k in range(n // hop + 2):
        if k:
            near = seek + round(k * hop / by)
            part, want = src[near - seek:near + seek + size], src[at + hop:at + hop + size]
            power = np.convolve(part * part, np.ones(size, np.float32), "valid")
            at = near - seek + int(np.argmax(np.correlate(part, want, "valid") / np.sqrt(power + 1e-6)))
        out[k * hop:k * hop + size] += src[at:at + size] * fade
    return out[hop:hop + n]


def shrink(pcm: np.ndarray, by: float) -> np.ndarray:
    """Phát nhanh lên by lần: cao độ và cộng hưởng của ống giọng cùng cao lên, như người có cổ họng nhỏ hơn."""
    if by == 1 or not len(pcm):
        return pcm
    n = round(len(pcm) / by)
    return (np.fft.irfft(np.fft.rfft(pcm)[:n // 2 + 1], n) * (n / len(pcm))).astype(np.float32)


def soften(pcm: np.ndarray, by: float) -> np.ndarray:
    """Giọng vừa bị shrink hạ xuống by lần thì cộng hưởng của ống giọng cũng tụt theo, nghe già đi: kéo cộng hưởng về chỗ cũ rồi làm ấm tiếng."""
    size, hop, n = 2048, 512, len(pcm)
    win, bins = np.hanning(size + 1)[:size], np.arange(size // 2 + 1)
    x = np.pad(pcm, (size, 2 * size))
    spec = np.fft.rfft(np.lib.stride_tricks.sliding_window_view(x, size)[::hop] * win)
    log = top = np.log(np.abs(spec) + 1e-6)
    quef = np.minimum(np.arange(size), size - np.arange(size)) / (.0035 * RATE)  # 3,5 ms: đủ mịn để thấy cộng hưởng mà chưa lẫn cao độ
    lift = np.cos(np.pi / 2 * quef.clip(0, 1)) ** 2
    for _ in range(4):  # đường bao của phổ, vài vòng thì ôm sát đỉnh các hài
        env = np.fft.rfft(np.fft.irfft(top) * lift).real
        top = np.maximum(log, env)
    # Đường bao ước lượng bao giờ cũng tù hơn thật nên bù đúng by lần thì thiếu; mũ 1,4 đưa F2-F4 về cách chỗ cũ dưới 3%.
    gain = np.stack([np.interp(bins * by ** 1.4, bins, e) for e in env]) - env
    gain += np.interp(bins * RATE / size, *zip(*WARM)) * np.log(10) / 20
    out = np.zeros(len(x))
    for i, part in enumerate(np.fft.irfft(spec * np.exp(gain.clip(-2, 2))) * win):
        out[i * hop:i * hop + size] += part
    return (out[size:size + n] / 1.5).astype(np.float32)


def save(f: Path, pcm: np.ndarray) -> None:
    tmp = f.with_suffix(".tmp")
    with wave.open(str(tmp), "wb") as w:
        w.setparams((1, 2, RATE, 0, "NONE", ""))
        w.writeframes((pcm * 32767).astype("<i2").tobytes())
    tmp.replace(f)  # có file .wav là chắc chắn đã đọc xong


class Reader:
    def __init__(self, home: Path, nets: tuple = NETS):
        import openvino as ov

        # Không ghim lõi: nhiều tiến trình chạy cùng lúc sẽ tranh đúng mấy lõi đầu. Phải từ 2 luồng, 1 luồng thì OpenVINO báo lỗi.
        conf = {"PERFORMANCE_HINT": "LATENCY", "NUM_STREAMS": "1", "INFERENCE_NUM_THREADS": "2",
                "INFERENCE_PRECISION_HINT": "f32", "ENABLE_CPU_PINNING": "NO"}
        core = ov.Core()
        self.net = {}
        for k in nets:
            net = core.read_model(home / f"{k}.xml")
            if k == "vector_estimator":
                net.add_outputs(next(op.output(0) for op in net.get_ops() if op.get_friendly_name() == LOOK))
            self.net[k] = core.compile_model(net, "CPU", conf).create_infer_request()
        self.index = json.loads((home / "unicode_indexer.json").read_text("utf-8"))
        self.home, self.styles = home, {}

    def _run(self, net: str, **x) -> np.ndarray:
        self.net[net].infer(x)
        return self.net[net].get_output_tensor(0).data.copy()

    def _style(self, voice: dict) -> tuple[np.ndarray, np.ndarray]:
        """voice: {tên giọng: tỉ lệ}, một giọng hoặc pha vài giọng thành giọng mới."""
        key = tuple(voice.items())
        if key not in self.styles:
            raw = [(w, json.loads((self.home / "voices" / f"{name}.json").read_text("utf-8"))) for name, w in key]
            self.styles[key] = tuple(sum(np.float32(w) * np.asarray(d[k]["data"], np.float32).reshape(d[k]["dims"]) for w, d in raw) for k in ("style_ttl", "style_dp"))
        return self.styles[key]

    def _letters(self, text: str) -> str:
        return "".join(c for c in normalize("NFKD", text) if ord(c) < len(self.index) and self.index[ord(c)] >= 0)

    def _encode(self, text: str) -> tuple[np.ndarray, np.ndarray]:
        ids = [self.index[ord(c)] for c in f"<vi>{self._letters(text)}</vi>"]
        n = _up(len(ids), 32)  # làm tròn độ dài: ít cỡ khác nhau thì OpenVINO đỡ phải dựng lại
        return np.array([ids + [0] * (n - len(ids))], np.int64), (np.arange(n) < len(ids)).astype(np.float32)[None, None]

    def _sec(self, text: str, voice: dict) -> float:
        ids, mask = self._encode(text)
        return float(self._run("duration_predictor", text_ids=ids, style_dp=self._style(voice)[1], text_mask=mask)[0])

    def length(self, text: str, voice: dict) -> float:
        return sum(self._sec(part, voice) for part in pieces(spoken(text)))

    def _wave(self, text: str, voice: dict, speed: float, seed: int) -> tuple[np.ndarray, list[int]]:
        """(tiếng, ở từng khung tiếng thì đang đọc chữ cái thứ mấy)."""
        ttl, (ids, mask), letters = self._style(voice)[0], self._encode(text), self._letters(text)
        sec = self._sec(text, voice) / speed + SPARE
        emb = self._run("text_encoder", text_ids=ids, style_ttl=ttl, text_mask=mask)
        n = _up(round(sec * RATE), HOP) // HOP
        m = _up(n + 1, 16)  # luôn có khung đệm ở cuối, thiếu nó thì cuối câu có tiếng rè
        real = (np.arange(m) < n).astype(np.float32)[None, None]
        x = np.random.default_rng(seed).standard_normal((1, 144, m), dtype=np.float32) * real
        for i in range(STEPS):
            x = self._run("vector_estimator", noisy_latent=x, text_emb=emb, style_ttl=ttl, text_mask=mask, latent_mask=real,
                          current_step=np.array([i], np.float32), total_step=np.array([STEPS], np.float32))
            if i == STEPS - 2:
                look = self.net["vector_estimator"].get_output_tensor(1).data[HEAD, 0, :n, 4:4 + len(letters)]  # bỏ <vi> và </vi>
                path = [int(k) for k, sure in zip(look.argmax(1), look.max(1)) if sure > .12 and (letters[k].isalpha() or combining(letters[k]))]
        return self._run("vocoder", latent=x)[0, :n * HOP], path

    def _before_tail(self, text: str, voice: dict, speed: float, seed: int) -> tuple[np.ndarray, list[int]]:
        """Đọc text liền với TAIL rồi trả về riêng phần của text. Trả rỗng nếu không thấy chỗ nghỉ giữa hai câu."""
        # Câu còn nói tiếp kết bằng dấu hai chấm: giọng vẫn treo như dấu phẩy mà chỗ nghỉ đủ dài để cắt (dấu phẩy chỉ nghỉ 0,06 giây).
        text = text if text[-1] in ".!?…" else text.rstrip(" ,;:") + ":"
        both, size = f"{text} {TAIL}", RATE // 100
        pcm, path = self._wave(both, voice, speed, seed)
        rms = np.sqrt((pcm[:len(pcm) // size * size].reshape(-1, size) ** 2).mean(1))
        quiet = np.flatnonzero(np.diff(np.r_[0, rms < .03 * np.percentile(rms, 95), 0])).reshape(-1, 2)  # đầu và cuối từng khoảng lặng
        due = (self._sec(both, voice) - self._sec(TAIL, voice)) / speed * 100  # chỗ nghỉ phải ở quanh đây
        near = [(b - a - abs((a + b) / 2 - due) / 4, (a + b) // 2) for a, b in quiet if b - a > 5 and abs((a + b) / 2 - due) < 100]
        return pcm[:max(near)[1] * size] if near else pcm[:0], [k for k in path if k < len(self._letters(text))]

    def _part(self, text: str, voice: dict, pace: float, up: float) -> np.ndarray:
        n, spare, letters = len(text.split()), None, self._letters(text)
        ways = [lambda seed: self._wave(text, voice, max(pace, SHORT.get(n, 0)), seed)]
        if up < 1 and n < ALONE:  # 1-3 chữ mà theo đúng nhịp của cả đoạn thì lướt quá nhanh, nghe không ra chữ
            ways.insert(0, lambda seed: self._before_tail(text, voice, max(CALM, pace * .85) if n < 4 else pace, seed))
        for way in ways:
            for seed in range(1, 5):  # hiếm khi ra im lặng, đọc lặp hay nuốt mất một tiếng, đọc lại với nhiễu khác là được
                pcm, path = way(seed)
                if np.abs(pcm).max(initial=0) > .15:
                    if not twice(path) and not skipped(path, letters):
                        return pcm
                    spare = pcm if spare is None else spare
        return pcm if spare is None else spare

    def read(self, text: str, voice: dict, speed: float, up: float = 1., firm: bool = False) -> np.ndarray:
        out, pace = [], calm(speed, up)
        for part in pieces(spoken(text)):
            pcm = self._part(part, voice, pace, up)
            out += [np.zeros(RATE // 7, np.float32), pcm] if out else [pcm]
        if not out:
            return np.zeros(0, np.float32)
        pcm = np.concatenate(out)
        pcm = shrink(stretch(tidy(tone(pcm, FIRM) if firm else pcm), pace * up / speed), up)
        return soften(pcm, up) if up < 1 else pcm


def main() -> None:
    mode, todo, out, root = *sys.argv[1:4], sys.argv[4]
    rows = json.loads(Path(todo).read_text("utf-8"))
    try:
        home = fetch_model(root)
    except Exception as e:
        print(json.dumps({"error": f"Không tải được giọng đọc từ huggingface.co. Kiểm tra mạng rồi bấm chạy lại. ({type(e).__name__})"}, ensure_ascii=False), flush=True)
        raise
    if mode == "length":
        r = Reader(home, NETS[:1])
        Path(out).write_text(json.dumps({row["key"]: r.length(row["text"], row["voice"]) for row in rows}), "utf-8")
        return
    r, total, done = Reader(home), sum(len(row["text"]) for row in rows), 0
    for row in rows:
        save(Path(out) / f"{row['key']}.wav", r.read(row["text"], row["voice"], row["speed"], row["up"], row.get("firm", False)))
        done += len(row["text"])
        emit(done / total, "Đang đọc")


if __name__ == "__main__":
    main()
