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
from unicodedata import normalize

import numpy as np

REPO, REV, BYTES = "dogenthq/KorvaTTS", "e5c8c218e93c1d8daa53bfe0e62b8fbc5a5e991d", 4.05e8
NETS = ("duration_predictor", "text_encoder", "vector_estimator", "vocoder")
RATE, HOP = 44100, 3072  # một khung của mô hình là 3072 mẫu, gần 70 ms
STEPS = 8  # nghe lại 70 câu phim: 8 bước đúng ngang 32 bước
SPARE = .12  # giây cộng thêm để chữ cuối không bị cụt khi đọc nhanh
SHORT = {1: 2., 2: 1.7, 3: 1.4}  # số tiếng → tốc độ ít nhất: câu ngắn mà thừa thời gian thì mô hình đọc lặp ("vâng vâng") hoặc im
CALM = 1.05  # mô hình đọc chậm hơn nhịp này thì hay nói lặp, nuốt chữ; cần chậm hơn thì đọc ở nhịp này rồi giãn tiếng ra
LOUD = .05  # mọi câu cùng độ to này (RMS), đủ nhỏ để không bao giờ chạm trần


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
    return re.sub(r"</?en>", "", _norm.normalize(text))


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
    on = np.flatnonzero(rms > max(.004, .02 * rms.max()))
    if not len(on):
        return np.zeros(0, np.float32)
    pcm = pcm[max(0, on[0] - 2) * size:(on[-1] + 7) * size]
    pcm = pcm * (LOUD / np.sqrt((rms[rms > .1 * rms.max()] ** 2).mean()))
    pcm[:size] *= np.linspace(0, 1, size)
    pcm[-4 * size:] *= np.linspace(1, 0, 4 * size)
    return pcm


def calm(speed: float, up: float = 1.) -> float:
    """Nhịp mô hình phải đọc để tiếng ra đúng tốc độ speed sau khi đã nâng giọng lên up lần."""
    return max(speed / up, CALM)


def stretch(pcm: np.ndarray, by: float) -> np.ndarray:
    """Kéo dài tiếng nói mà giữ nguyên cao độ: chép từng mẩu 24 ms, mẩu sau dời tới chỗ khớp sóng nhất với phần nối tiếp của mẩu trước."""
    if by < 1.01 or not len(pcm):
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


class Reader:
    def __init__(self, home: Path, nets: tuple = NETS):
        import openvino as ov

        # Không ghim lõi: nhiều tiến trình chạy cùng lúc sẽ tranh đúng mấy lõi đầu. Phải từ 2 luồng, 1 luồng thì OpenVINO báo lỗi.
        conf = {"PERFORMANCE_HINT": "LATENCY", "NUM_STREAMS": "1", "INFERENCE_NUM_THREADS": "2",
                "INFERENCE_PRECISION_HINT": "f32", "ENABLE_CPU_PINNING": "NO"}
        core = ov.Core()
        self.net = {k: core.compile_model(home / f"{k}.xml", "CPU", conf).create_infer_request() for k in nets}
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

    def _encode(self, text: str) -> tuple[np.ndarray, np.ndarray]:
        ids = [self.index[ord(c)] for c in f"<vi>{normalize('NFKD', text)}</vi>" if ord(c) < len(self.index)]
        ids = [i for i in ids if i >= 0]
        n = _up(len(ids), 32)  # làm tròn độ dài: ít cỡ khác nhau thì OpenVINO đỡ phải dựng lại
        return np.array([ids + [0] * (n - len(ids))], np.int64), (np.arange(n) < len(ids)).astype(np.float32)[None, None]

    def length(self, text: str, voice: dict) -> float:
        out = 0.
        for part in pieces(spoken(text)):
            ids, mask = self._encode(part)
            out += float(self._run("duration_predictor", text_ids=ids, style_dp=self._style(voice)[1], text_mask=mask)[0])
        return out

    def _wave(self, text: str, voice: dict, speed: float, seed: int) -> np.ndarray:
        ttl, dp = self._style(voice)
        ids, mask = self._encode(text)
        sec = float(self._run("duration_predictor", text_ids=ids, style_dp=dp, text_mask=mask)[0]) / speed + SPARE
        emb = self._run("text_encoder", text_ids=ids, style_ttl=ttl, text_mask=mask)
        n = _up(round(sec * RATE), HOP) // HOP
        m = _up(n + 1, 16)  # luôn có khung đệm ở cuối, thiếu nó thì cuối câu có tiếng rè
        real = (np.arange(m) < n).astype(np.float32)[None, None]
        x = np.random.default_rng(seed).standard_normal((1, 144, m), dtype=np.float32) * real
        for i in range(STEPS):
            x = self._run("vector_estimator", noisy_latent=x, text_emb=emb, style_ttl=ttl, text_mask=mask, latent_mask=real,
                          current_step=np.array([i], np.float32), total_step=np.array([STEPS], np.float32))
        return self._run("vocoder", latent=x)[0, :n * HOP]

    def read(self, text: str, voice: dict, speed: float, up: float = 1.) -> np.ndarray:
        out, pace = [], calm(speed, up)
        for part in pieces(spoken(text)):
            v = max(pace, SHORT.get(len(part.split()), 0))
            for seed in range(1, 5):  # hiếm khi ra im lặng, đọc lại với nhiễu khác là được
                pcm = self._wave(part, voice, v, seed)
                if np.abs(pcm).max() > .15:
                    break
            out += [np.zeros(RATE // 7, np.float32), pcm] if out else [pcm]
        return shrink(stretch(tidy(np.concatenate(out)), pace * up / speed), up) if out else np.zeros(0, np.float32)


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
        pcm = r.read(row["text"], row["voice"], row["speed"], row["up"])
        tmp = Path(out) / f"{row['key']}.tmp"
        with wave.open(str(tmp), "wb") as w:
            w.setparams((1, 2, RATE, 0, "NONE", ""))
            w.writeframes((pcm * 32767).astype("<i2").tobytes())
        tmp.replace(tmp.with_suffix(".wav"))  # có file .wav là chắc chắn đã đọc xong
        done += len(row["text"])
        emit(done / total, "Đang đọc")


if __name__ == "__main__":
    main()
