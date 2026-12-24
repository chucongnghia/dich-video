"""Tiến trình con: lời thoại thành chữ. Tách riêng để VRAM được trả hết khi xong."""
from __future__ import annotations

import json
import sys
import wave
from pathlib import Path

import numpy as np

from . import detect

RATE = 16000
HINT = "以下是普通话的句子，请加上标点。"


def level(pcm: np.ndarray) -> np.ndarray:
    """Đưa tiếng về cùng một độ to. Bản thu quá to (talk show, video bán hàng) làm bộ lọc tiếng nói tưởng là nhạc rồi bỏ mất câu."""
    half = RATE // 2
    k = len(pcm) // half
    loud = float(np.percentile(np.sqrt((pcm[:k * half].reshape(k, half) ** 2).mean(1)), 90)) if k else 0
    return pcm * np.float32(.065 / loud) if loud > 1e-3 else pcm


def language(model, pcm: np.ndarray) -> str:
    """Nghe thử 5 đoạn rải đều rồi mới kết luận: đoạn đầu video thường là nhạc hay lời chào bằng tiếng khác."""
    votes: dict[str, float] = {}
    size, k = 30 * RATE, 5 if len(pcm) > 90 * RATE else 1
    for i in range(k):
        at = int(max(0, min(len(pcm) - size, (i + .5) * len(pcm) / k - size / 2)))
        for lang, p in model.detect_language(pcm[at:at + size])[2]:
            votes["zh" if lang == "yue" else lang] = votes.get("zh" if lang == "yue" else lang, 0) + p / k
    top = max(votes, key=votes.get)
    return top if votes.get("zh", 0) < .3 and votes[top] > .7 else "zh"  # app dịch từ tiếng Trung, phải chắc mới đổi


def emit(p: float, msg: str) -> None:
    print(json.dumps({"p": round(p, 4), "msg": msg}, ensure_ascii=False), flush=True)


def fetch_model(name: str, root: str) -> str:
    """Thư mục chứa model; đã có trên máy thì không gọi ra mạng nữa."""
    from faster_whisper.utils import download_model
    try:
        path = download_model(name, cache_dir=root, local_files_only=True)
        if (Path(path) / "model.bin").exists():
            return path
    except (FileNotFoundError, ValueError):
        pass
    emit(0, "Đang tải model nhận giọng nói về máy, chỉ lần đầu nên có thể lâu")
    return download_model(name, cache_dir=root)


def main() -> None:
    audio, out, model_name, root, device, dur = *sys.argv[1:6], float(sys.argv[6])
    from faster_whisper import WhisperModel

    try:
        path = fetch_model(model_name, root)
    except Exception as e:
        print(json.dumps({"error": f"Không tải được model nhận giọng nói từ huggingface.co. Kiểm tra mạng rồi bấm chạy lại. ({type(e).__name__})"}, ensure_ascii=False), flush=True)
        raise
    emit(0, "Đang nạp model nhận giọng nói")
    model = WhisperModel(path, device=device, compute_type="int8_float16" if device == "cuda" else "int8")
    with wave.open(audio) as w:  # tự đọc WAV 16 kHz mono; bộ giải mã PyAV của faster-whisper kén phiên bản
        pcm = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    pcm = level(pcm)
    lang = language(model, pcm) if len(pcm) else "zh"
    # hotwords được nhắc lại ở mọi đoạn 30 giây; initial_prompt chỉ có tác dụng ở đoạn đầu nên về sau chữ lẫn lộn giản thể, phồn thể
    segments, _ = model.transcribe(pcm, language=lang, beam_size=5, vad_filter=True, vad_parameters={"threshold": .3},
                                   word_timestamps=True, condition_on_previous_text=False,
                                   hotwords=HINT if lang == "zh" else None)
    res = []
    for s in segments:
        if s.avg_logprob > -1:  # thấp hơn là model đoán bừa trên nền nhạc; no_speech_prob của bản turbo luôn bằng 0 nên không dùng được
            res += detect.split_words([(w.start, w.end, w.word) for w in s.words or []] or [(s.start, s.end, s.text)],
                                      22 if lang in ("zh", "ja", "ko") else 48)
        emit(min(1, s.end / max(dur, .1)), "Đang nghe lời thoại")
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"segments": detect.drop_bogus(res), "language": lang}, f, ensure_ascii=False)
    emit(1, "Nghe xong")


if __name__ == "__main__":
    main()
