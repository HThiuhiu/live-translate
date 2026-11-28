"""Kiểu dữ liệu đi giữa các khâu (hợp đồng dữ liệu)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Word:
    text: str
    start: float      # giây, theo đồng hồ luồng âm thanh
    end: float


@dataclass
class Unit:
    """Một mẩu câu đi từ chốt chữ -> dịch -> đọc -> phát. Các mốc thời gian là giờ máy (time.time)."""
    id: int
    text: str                 # tiếng Anh
    t_first: float            # lúc từ đầu tiên được nói
    t_last: float             # lúc từ cuối cùng dứt
    t_commit: float           # lúc mẩu được chốt và đẩy đi dịch
    final: bool               # chốt do người nói ngừng (True) hay cắt giữa dòng (False)
    vi: str = ""
    mt_backend: str = ""
    mt_ms: int = 0
    tts_ttfa_ms: int = 0      # từ lúc gửi yêu cầu đọc tới lúc có tiếng đầu tiên
    speed: float = 1.0
    t_play: float = 0.0       # lúc bắt đầu ra tai nghe (ước lượng = lúc xếp hàng + backlog + trễ thiết bị)
    status: str = "ok"        # ok | skip-lag | skip-filler | mt-fail | tts-fail | empty
    voice: str = ""           # giọng đọc đã chọn cho mẩu này
    f0: float = 0.0           # cao độ trung vị của người nói trong mẩu (Hz); 0 = không đo được
    slot: float = 0.0         # chế độ khớp hình: giờ máy mẩu này hẹn bắt đầu phát (0 = phát sớm nhất có thể)
