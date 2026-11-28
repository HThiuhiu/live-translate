"""Dịch Anh -> Việt. Nhiều đường, thử lần lượt; đường nào lỗi thì nghỉ 1 lúc rồi mới thử lại.

- engine: model dịch tự chạy trên máy GPU (nhanh, không phụ thuộc bên ngoài).
- google: Google Dịch (công cụ web, không phải API AI) làm dự phòng khi máy GPU không tới được.
"""
from __future__ import annotations

import time

import requests

from ..config import Config
from ..log import log
from ..remote.http import post


class EngineTranslator:
    name = "engine"

    def __init__(self, url: str, timeout: float):
        self.url = url.rstrip("/") + "/v1/translate"
        self.timeout = (1.0, timeout)
        self.s = requests.Session()

    def __call__(self, text: str) -> str:
        r = post(self.s, self.url, json={"text": text}, timeout=self.timeout)
        r.raise_for_status()
        return r.json()["text"].strip()


class GoogleTranslator:
    name = "google"
    URL = "https://translate.googleapis.com/translate_a/single"

    def __init__(self, timeout: float):
        self.timeout = (1.5, timeout)
        self.s = requests.Session()

    def __call__(self, text: str) -> str:
        r = self.s.get(self.URL, params={"client": "gtx", "sl": "en", "tl": "vi", "dt": "t", "q": text},
                       timeout=self.timeout)
        r.raise_for_status()
        return "".join(p[0] for p in r.json()[0] if p[0]).strip()


class Chain:
    """Thử các đường dịch theo thứ tự. Trả về (bản dịch, tên đường đã dùng)."""

    COOLDOWN = 6.0

    def __init__(self, backends: list):
        self.backends = backends
        self._down_until: dict[str, float] = {}

    def __call__(self, text: str) -> tuple[str, str]:
        last: Exception | None = None
        now = time.time()
        order = [b for b in self.backends if self._down_until.get(b.name, 0) <= now] or self.backends
        for b in order:
            try:
                out = b(text)
                if out:
                    return out, b.name
                last = RuntimeError("bản dịch rỗng")
            except Exception as e:   # noqa: BLE001
                last = e
                self._down_until[b.name] = time.time() + self.COOLDOWN
                log("MT", f"đường '{b.name}' lỗi ({type(e).__name__}), nghỉ {self.COOLDOWN:.0f}s")
        raise RuntimeError(f"không dịch được: {last}")


def build(cfg: Config, url: str | None = None) -> Chain:
    out = []
    for name in cfg.mt.backends:
        if name == "engine":
            out.append(EngineTranslator(url or cfg.engine.url, cfg.mt.timeout))
        elif name == "google":
            out.append(GoogleTranslator(cfg.mt.timeout))
        else:
            raise ValueError(f"mt.backends: không biết '{name}'")
    return Chain(out)
