"""Log một dòng có giờ. Dùng chung cho mọi khâu."""
from __future__ import annotations

import sys
import threading
import time

_lock = threading.Lock()
_sinks: list = []          # hàm nhận (tag, msg), vd overlay / tray


def add_sink(fn) -> None:
    _sinks.append(fn)


def log(tag: str, msg: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} [{tag}] {msg}"
    with _lock:
        try:
            print(line, flush=True)
        except UnicodeEncodeError:
            sys.stdout.buffer.write((line + "\n").encode("utf-8", "replace"))
            sys.stdout.flush()
    for fn in _sinks:
        try:
            fn(tag, msg)
        except Exception:
            pass
