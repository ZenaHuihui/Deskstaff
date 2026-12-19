"""Optional on-device recognition. No WAV files or third-party recognition requests."""
from __future__ import annotations

import base64
import hashlib
import re
import threading
from pathlib import Path

_LOCK = threading.Lock()
_MODEL = None
_ROOT = Path(__file__).resolve().parents[1] / "data" / "sensevoice"


def _load():
    global _MODEL
    import sherpa_onnx
    if _MODEL is None:
        model = _ROOT / "model.int8.onnx"
        tokens = _ROOT / "tokens.txt"
        if not model.is_file() or not tokens.is_file():
            raise RuntimeError("请先配置本机 SenseVoice")
        for file, digest in ((model, "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51"),
                             (tokens, "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc")):
            checksum = hashlib.sha256()
            with file.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    checksum.update(block)
            if checksum.hexdigest() != digest:
                raise RuntimeError("SenseVoice 文件不完整")
        _MODEL = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(model), tokens=str(tokens), num_threads=3, use_itn=True)


def prewarm():
    if not _ROOT.is_dir():
        return
    try:
        with _LOCK:
            _load()
    except (OSError, RuntimeError, ImportError) as exc:
        print(f"本机转写器未就绪: {exc}")


def transcribe(encoded, codec="pcm16"):
    if codec not in ("pcm16", "ima4"):
        raise ValueError("不支持的通话音频编码")
    if not isinstance(encoded, str) or len(encoded) > 1_024_000:
        raise ValueError("仅支持不超过 24 秒的 16kHz 单声道 PCM16")
    pcm = base64.b64decode(encoded, validate=True)
    if codec == "ima4":
        # Public N1X runs Python 3.10. Local PCM clients need no audioop module.
        if not 800 <= len(pcm) <= 192000:
            raise ValueError("压缩语音片段长度无效")
        import audioop
        pcm, _ = audioop.adpcm2lin(pcm, 2, None)
    if not 3200 <= len(pcm) <= 768000 or len(pcm) % 2:
        raise ValueError("语音片段长度无效")
    with _LOCK:
        import numpy as np
        _load()
        stream = _MODEL.create_stream()
        stream.accept_waveform(16000, np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768)
        _MODEL.decode_stream(stream)
        text = re.sub(r"<\|.*?\|>", "", stream.result.text).strip()
        return re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", text)[:512]
