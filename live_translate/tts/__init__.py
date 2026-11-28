"""Đọc tiếng Việt, trả âm thanh theo luồng (có tiếng tới đâu phát tới đó).

- engine: VieNeu-TTS v3 Turbo tự chạy trên máy GPU (API kiểu OpenAI /v1/audio/speech, PCM 48 kHz).
"""
from __future__ import annotations

from typing import Iterator

import numpy as np
import requests

from ..config import Config
from ..remote.http import post


class EngineTts:
    name = "engine"
    sr = 48000

    def __init__(self, url: str, voice: str, timeout: float):
        self.url = url.rstrip("/") + "/v1/audio/speech"
        self.voice = voice
        self.timeout = (1.5, timeout)
        self.s = requests.Session()

    def stream(self, text: str, voice: str | None = None) -> Iterator[np.ndarray]:
        """Sinh các mảng float32 mono @48 kHz, ngay khi máy chủ gửi về."""
        body = {"model": "vieneu-v3-turbo", "input": text, "voice": voice or self.voice,
                "response_format": "pcm", "sample_rate": self.sr}
        with post(self.s, self.url, json=body, stream=True, timeout=self.timeout) as r:
            r.raise_for_status()
            carry = b""
            for chunk in r.iter_content(chunk_size=None):
                data = carry + chunk
                n = len(data) // 2 * 2
                carry = data[n:]
                if n:
                    yield np.frombuffer(data[:n], dtype="<i2").astype(np.float32) / 32768.0


def build(cfg: Config, url: str | None = None):
    name = cfg.tts.backends[0]
    if name == "engine":
        voice = cfg.tts.voice_female if cfg.tts.voice == "auto" else cfg.tts.voice
        return EngineTts(url or cfg.engine.url, voice, cfg.tts.timeout)
    raise ValueError(f"tts.backends: không biết '{name}'")
