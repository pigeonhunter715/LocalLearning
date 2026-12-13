"""Cache identities shared by writers, retrieval and the UI. No model imports."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from settings import SETTINGS

# Frozen compatibility signatures for existing v4/v5 materials. Never follow new defaults here.
_ORIGINAL_AUDIO = ("qwen3-asr-0.6b-int8", "models/asr/sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25")
_ORIGINAL_TEXT = ("qwen3-emb-0.6b-q8-06507c7b", "models/emb/Qwen3-Embedding-0.6B-Q8_0.gguf", 1024)
_ORIGINAL_OCR = ("ppocr-v5", "models/ocr")
_ORIGINAL_VISION = (
    "qwen3.5-4b-q4",
    "models/vlm4/Qwen3.5-4B-Q4_K_M.gguf",
    "models/vlm4/mmproj-F16.gguf",
)


def _digest(parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()[:20]


@dataclass(frozen=True)
class ModelKeys:
    audio: str
    embedding: str
    ocr: str
    vision: str

    @classmethod
    def from_config(cls, m):
        def identify(original, *current):
            return original[0] if current == original else current[0] + "-" + _digest(current)

        return cls(
            identify(_ORIGINAL_AUDIO, m.asr_revision, m.asr),
            identify(_ORIGINAL_TEXT, m.embedding_revision, m.embedding, m.embedding_dims),
            identify(_ORIGINAL_OCR, m.ocr_revision, m.ocr_dir),
            identify(_ORIGINAL_VISION, m.vlm_revision, m.vlm, m.projector),
        )

    @property
    def deep(self):
        return "deep3" if self.vision == _ORIGINAL_VISION[0] else "deep3." + _digest(self.vision)

    def focus(self, goal):
        version = (
            "focus-v2" if self.vision == _ORIGINAL_VISION[0] else "focus-v2." + _digest(self.vision)
        )
        return "focus-" + hashlib.sha256((version + ":" + goal).encode()).hexdigest()[:16]

    def media(self, skip_audio, ocr, vision, groups, *, image=False):
        """Return the current import key and an optional compatible legacy lookup."""
        flags = f"{skip_audio}-{ocr}-{vision}-{groups}"
        profile = (
            self.audio if not (skip_audio or image) else _ORIGINAL_AUDIO[0],
            self.ocr if ocr or image else _ORIGINAL_OCR[0],
            self.vision if vision else _ORIGINAL_VISION[0],
        )
        base = f"pilot-v5-{flags}-"
        if profile == (_ORIGINAL_AUDIO[0], _ORIGINAL_OCR[0], _ORIGINAL_VISION[0]):
            return base + _ORIGINAL_AUDIO[0], "pilot-v4-" + flags
        # Only a digest is used in staging paths, never untrusted config strings.
        return base + _digest(profile), None


KEYS = ModelKeys.from_config(SETTINGS.models)
