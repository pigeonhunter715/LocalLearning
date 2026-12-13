import subprocess

import numpy as np
from settings import ROOT, SETTINGS


def ocr():
    from rapidocr import ModelType, OCRVersion, RapidOCR

    p = {
        "Global.use_cls": False,
        "Global.log_level": "error",
        "EngineConfig.onnxruntime.intra_op_num_threads": 3,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
    }
    for key in ["Det", "Rec"]:
        p[key + ".model_path"] = str(
            ROOT / SETTINGS.models.ocr_dir / f"ch_PP-OCRv5_{key.lower()}_mobile.onnx"
        )
        p[key + ".ocr_version"] = OCRVersion.PPOCRV5
        p[key + ".model_type"] = ModelType.MOBILE
    engine = RapidOCR(params=p)

    def read(image):
        res = engine(image, use_cls=False)
        return list(res.txts or ())

    return read


def asr():
    import sherpa_onnx as s

    folder = ROOT / SETTINGS.models.asr
    if not (folder / ".complete").exists():
        raise FileNotFoundError(str(folder))
    rec = s.OfflineRecognizer.from_qwen3_asr(
        conv_frontend=str(folder / "conv_frontend.onnx"),
        encoder=str(folder / "encoder.int8.onnx"),
        decoder=str(folder / "decoder.int8.onnx"),
        tokenizer=str(folder / "tokenizer"),
        num_threads=SETTINGS.models.worker_threads,
        max_new_tokens=192,
    )

    def recognize(audio, lang=None):
        stream = rec.create_stream()
        stream.accept_waveform(16000, audio)
        rec.decode_stream(stream)
        return stream.result.text.strip()

    return recognize


def vad(path, start_ms=0):
    import sherpa_onnx as s

    c = s.VadModelConfig()
    c.silero_vad.model = str(ROOT / "models/asr/silero_vad.onnx")
    c.silero_vad.min_silence_duration = 0.68
    c.silero_vad.min_speech_duration = 0.2
    c.silero_vad.max_speech_duration = 24
    c.sample_rate = 16000
    c.num_threads = 1
    if not c.validate():
        raise RuntimeError("Silero VAD config invalid")
    model = s.VoiceActivityDetector(c, buffer_size_in_seconds=60)
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        *(["-ss", str(start_ms / 1000)] if start_ms else []),
        "-i",
        str(path),
        "-vn",
        "-ar",
        "16000",
        "-ac",
        "1",
        "-f",
        "s16le",
        "pipe:1",
    ]
    from collections import deque

    history = deque(maxlen=1000)
    cursor = 0
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        try:
            while True:
                pcm = proc.stdout.read(c.silero_vad.window_size * 2)
                if pcm:
                    block = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
                    history.append((cursor, block))
                    cursor += len(block)
                    model.accept_waveform(block)
                else:
                    model.flush()
                while not model.empty():
                    seg = model.front
                    start = int(seg.start)
                    samples = np.asarray(seg.samples, dtype="float32").copy()
                    model.pop()
                    # Keep up to 450 ms of pre-roll to prevent clipped initial consonants.
                    left = max(0, start - 7200)
                    right = min(cursor, start + len(samples) + 2880)
                    if history and left >= history[0][0]:
                        samples = np.concatenate(
                            [
                                raw[max(0, left - pos) : right - pos]
                                for pos, raw in history
                                if pos < right and pos + len(raw) > left
                            ]
                        )
                        start = left
                    for k in range(0, len(samples), 400000):
                        a = samples[k : k + 400000]
                        yield (
                            start_ms + round((start + k) / 16),
                            start_ms + round((start + k + len(a)) / 16),
                            a,
                        )
                if not pcm:
                    break
            if proc.wait() != 0:
                raise RuntimeError("ffmpeg音频解码失败")
        finally:
            if proc.poll() is None:
                proc.terminate()


def scenes(path):
    import scenedetect as d

    return [
        (round(a.get_seconds() * 1000), round(b.get_seconds() * 1000))
        for a, b in d.detect(str(path), d.AdaptiveDetector(min_scene_len=5), start_in_scene=True)
        if b > a
    ]


def frames(path, spans, edge=640):
    import cv2

    cap = cv2.VideoCapture(str(path))
    try:
        if not cap.isOpened():
            raise RuntimeError("不能解码视频")
        for a, b in spans:
            out = []
            for fraction in [0.1, 0.5, 0.9]:
                cap.set(cv2.CAP_PROP_POS_MSEC, a + (b - a) * fraction)
                ok, img = cap.read()
                if not ok:
                    continue
                h, w = img.shape[:2]
                scale = min(1, edge / max(h, w))
                if scale < 1:
                    img = cv2.resize(
                        img, (round(scale * w), round(scale * h)), interpolation=cv2.INTER_AREA
                    )
                out.append(cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes())
            if out:
                yield a, b, out
    finally:
        cap.release()
