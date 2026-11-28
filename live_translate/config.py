"""Cấu hình: dataclass + đọc TOML. Mọi tham số chạy đều ở đây, không rải trong code."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path


@dataclass
class AudioCfg:
    capture: str = "auto"              # auto = thu theo từng app (không cần driver); không được thì VB-Cable nếu đã cài
                                       # "tap" = ép thu theo app | "CABLE Output" = ép VB-Cable | "loopback:<tên loa>"
    tap_level: float = 0.01            # thu theo app: hạ tiếng gốc phát thẳng của app nguồn còn bấy nhiêu (rồi nhân bù khi thu)
    output: str = "auto"               # "auto" = loa mặc định hiện tại (trước khi định tuyến)
    cable_render: str = "CABLE Input"  # đầu phát của cáp ảo: app đặt nó làm mặc định khi chạy
    auto_route: bool = True            # tự đổi loa mặc định sang cáp ảo, thoát thì trả lại
    hide_cable_when_off: bool = True   # không dịch thì ẩn cáp ảo khỏi danh sách loa của Windows
    original_volume: float = 0.2       # tiếng gốc khi đang dịch (0 = chỉ nghe tiếng Việt)
    duck: float = 0.35                 # nhân thêm vào tiếng gốc lúc đang đọc bản dịch
    tts_volume: float = 1.0
    block_ms: int = 20                 # cỡ block thu âm


@dataclass
class VadCfg:
    threshold: float = 0.5             # xác suất có tiếng nói (Silero)
    end_silence: float = 0.30          # lặng bao lâu thì chốt câu (giây)
    pre_roll: float = 0.3              # giữ lại trước điểm bắt đầu nói
    start_frames: int = 2              # số khung liên tiếp có tiếng để mở câu


@dataclass
class AsrCfg:
    backend: str = "auto"              # auto = máy GPU nếu có, không thì CPU laptop | engine | local
    model: str = "nemo-parakeet-tdt-0.6b-v2"
    quantization: str = "int8"         # chỉ cho bản CPU
    threads: int = 6                   # chỉ cho bản CPU
    decode_interval: float = 0.4       # giãn cách giữa 2 lần giải mã dở khi chạy CPU (giây)
    remote_interval: float = 0.2       # như trên, khi nhận giọng trên máy GPU (giải mã nhanh nên dày hơn)
    context_keep: float = 5.0          # luôn giải mã kèm bấy nhiêu giây âm thanh thật liền trước (dưới 4 s: model hay ra rỗng)
    max_buffer: float = 6.0            # quá bấy nhiêu giây tiếng nói mà chưa chốt được từ nào thì ép chốt


@dataclass
class ChunkCfg:
    min_words: int = 3                 # đoạn ngắn hơn thì chờ gộp
    clause_words: int = 4              # gặp dấu phẩy và đủ số từ này thì đẩy đi dịch
    eager_words: int = 8               # đủ số từ này mà chưa gặp dấu: cắt trước từ nối (and, which, how...)
    max_words: int = 24                # dài quá thì ép cắt
    max_wait: float = 2.5              # từ cũ nhất chờ quá số giây này thì ép đẩy
    hold: float = 0.8                  # mẩu quá ngắn (người nói ngừng giữa câu) chờ thêm bấy nhiêu giây để gộp
    hold_open: float = 1.2             # người nói ngừng khi câu còn dở ("... similar in some regards to"): chờ gộp


@dataclass
class MtCfg:
    backends: list[str] = field(default_factory=lambda: ["engine", "google"])  # thử lần lượt
    timeout: float = 2.5


@dataclass
class TtsCfg:
    backends: list[str] = field(default_factory=lambda: ["engine"])
    voice: str = "Trúc Ly"             # 1 giọng cố định (người dùng chọn 2026-11-28: gọn nhất). "auto" = theo người nói:
                                       # nam đọc voice_male, nữ đọc voice_female
    voice_female: str = "Trúc Ly"
    voice_male: str = "Xuân Vĩnh"
    rate: float = 5.0                  # âm tiết / giây của giọng đọc khi chưa đo được (app tự đo lại lúc chạy)
    prebuffer_ms: int = 60             # gom đủ chừng này rồi mới phát (bộ đọc gửi gói đầu 160 ms, sinh nhanh gấp 4 lần phát)
    base_speed: float = 1.06           # tốc độ đọc khi phát sớm nhất có thể (nhanh nhẹ để bớt dồn). Khớp hình: luôn 1.0
    max_speed: float = 1.3             # tốc độ tối đa (câu Việt dài hơn câu gốc, hoặc đang trễ)
    fit_slack: float = 0.25            # câu Việt được dài hơn câu gốc bấy nhiêu giây trước khi phải đọc nhanh lên
    speedup_from: float = 0.5          # đang dồn (giây) bao nhiêu thì bắt đầu tăng tốc. Dồn ít hơn: cứ đọc nối tiếp
    speedup_full: float = 2.5          # dồn (giây) bao nhiêu thì đạt tốc độ tối đa
    speed_step: float = 0.1            # đang đọc liền mạch: mẩu sau chỉ nhanh / chậm hơn mẩu trước bấy nhiêu (nghe đều)
    max_lag: float = 6.0               # trễ quá mức này thì bỏ câu
    timeout: float = 4.0


@dataclass
class SyncCfg:
    """Khớp hình. Extension trình duyệt giữ HÌNH của video trễ `delay` giây; app giữ tiếng gốc trễ theo và hẹn giờ
    phát tiếng Việt, nên người trong video mở miệng là nghe tiếng Việt của đúng câu đó. Chỉ chạy khi extension
    báo đang giữ trễ hình (video trong Chrome / Edge); nguồn khác (Zoom, VLC) vẫn phát sớm nhất có thể."""
    enabled: bool = True
    delay: float = 4.0                 # giây. Đo 2026-11-28: 4.0 s -> 80-92 % mẩu kịp giờ; 3.2 s -> 59-78 %
    delay_local: float = 5.0           # như trên, khi model chạy trên máy này (chậm hơn ~1 giây nên phải giữ hình lâu hơn)
    trim_ms: int = 0                   # chỉnh tay: dương = tiếng ra muộn hơn hình (vd tai nghe Bluetooth: -150)


@dataclass
class LocalCfg:
    """Chạy 3 model ngay trên máy này, chỉ cần CPU (`engine.mode = "local"`). Model tự tải ở lần chạy đầu (~2 GB)."""
    port: int = 8027                   # cổng nội bộ của máy chủ model tại chỗ (chỉ nghe ở 127.0.0.1)
    mt_model: str = "quickmt"          # quickmt = quickmt-en-vi (tự tải). Hoặc đường dẫn 1 thư mục model CTranslate2 kiểu mBART
    tts_precision: str = "int8"        # int8 (nhanh, cần CPU có VNNI: Intel đời 11+, AMD Zen 4+) | fp32 (tiếng bị méo thì đổi sang đây)
    asr_threads: int = 0               # số luồng CPU cho từng model; 0 = tự chọn theo số nhân mạnh
    mt_threads: int = 0
    tts_threads: int = 0
    prebuffer_ms: int = 250            # bộ đọc trên CPU sinh tiếng không đều: gom nhiều hơn rồi mới phát
    context_keep: float = 4.0          # ngữ cảnh khi nhận giọng trên CPU (máy GPU dùng asr.context_keep = 5). Đo: 4 s vẫn 0 % ra rỗng,
                                       # mỗi lần giải mã 461 -> 384 ms


@dataclass
class EngineCfg:
    """Nơi chạy 3 model. local = máy này. remote = máy GPU riêng, nối qua đường hầm SSH (xem server/)."""
    mode: str = "auto"                 # auto = máy GPU nếu đã khai ssh_host (không tới được thì về máy này), không thì máy này | local | remote
    url: str = "http://127.0.0.1:8017"
    tunnel: str = "auto"               # auto | key | password | off
    ssh_host: str = ""                 # máy GPU của bạn (để trống = không dùng máy GPU)
    ssh_port: int = 22
    ssh_user: str = ""
    remote_port: int = 8017
    password_env: str = "GPU_SSH_PASS"  # mật khẩu chỉ đọc từ biến môi trường, không lưu file


@dataclass
class ControlCfg:
    hotkey_toggle: str = "ctrl+alt+t"  # bật / tắt dịch (tắt = nghe bình thường, app nhả hẳn âm thanh)
    tray: bool = True                  # biểu tượng ở khay hệ thống
    floating_button: bool = True       # nút nổi trên màn hình (khi chạy nền bằng lệnh `tray`)
    start_on: bool = False             # chạy nền: vừa mở đã bật dịch luôn hay chờ bấm nút
    http_port: int = 8765              # cổng điều khiển cục bộ cho extension trình duyệt (0 = tắt)


@dataclass
class Config:
    audio: AudioCfg = field(default_factory=AudioCfg)
    vad: VadCfg = field(default_factory=VadCfg)
    asr: AsrCfg = field(default_factory=AsrCfg)
    chunk: ChunkCfg = field(default_factory=ChunkCfg)
    mt: MtCfg = field(default_factory=MtCfg)
    tts: TtsCfg = field(default_factory=TtsCfg)
    sync: SyncCfg = field(default_factory=SyncCfg)
    local: LocalCfg = field(default_factory=LocalCfg)
    engine: EngineCfg = field(default_factory=EngineCfg)
    control: ControlCfg = field(default_factory=ControlCfg)
    log_dir: str = "logs"
    path: str = ""                     # file cấu hình đã nạp bằng --config (để tiến trình con nạp đúng file đó)


def _apply(obj, data: dict, path: str = "") -> None:
    names = {f.name: f for f in fields(obj)}
    for k, v in data.items():
        if k not in names:
            raise ValueError(f"config: không có khoá '{path}{k}'")
        cur = getattr(obj, k)
        if is_dataclass(cur):
            if not isinstance(v, dict):
                raise ValueError(f"config: '{path}{k}' phải là bảng")
            _apply(cur, v, f"{path}{k}.")
        else:
            if isinstance(cur, float) and isinstance(v, int):
                v = float(v)
            if not isinstance(v, type(cur)):
                raise ValueError(f"config: '{path}{k}' sai kiểu, cần {type(cur).__name__}")
            setattr(obj, k, v)


def load(path: str | Path | None = None) -> Config:
    """Đọc config.toml (nếu có) rồi config.local.toml (ghi đè, không commit)."""
    cfg = Config()
    paths = [Path(path)] if path else [Path("config.toml"), Path("config.local.toml")]
    for p in paths:
        if p.exists():
            with open(p, "rb") as f:
                _apply(cfg, tomllib.load(f))
    cfg.path = str(Path(path).resolve()) if path else ""
    return cfg
