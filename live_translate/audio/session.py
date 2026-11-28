"""Phiên âm thanh: mở thu + phát theo TÊN thiết bị, tự phục hồi khi tai nghe ngắt rồi nối lại.

Ba cách thu tiếng máy (`audio.capture`):
- "tap"            thu theo từng app, không cần driver, không đổi loa mặc định (mặc định khi dùng được) -> tap.py
- "CABLE Output"   cáp ảo VB-Cable: app đổi loa mặc định sang cáp trong lúc dịch -> devices.Router
- "loopback:<loa>" thu loopback của 1 loa khác loa đang phát

Khi tai nghe Bluetooth rớt, danh sách thiết bị của PortAudio bị cũ (mở lại bằng chỉ số cũ báo
"Insufficient memory"). Phải khởi tạo lại PortAudio rồi tìm lại thiết bị theo tên.
"""
from __future__ import annotations

from ..log import log
from . import devices
from .io import Capture, LoopbackCapture, Player
from .mixer import Mixer


def resolve_capture(spec: str, cable: str = "CABLE Output") -> str:
    """`auto` -> "tap" nếu máy thu theo app được, không thì cáp ảo nếu đã cài. Giá trị khác: giữ nguyên."""
    if spec.lower() != "auto":
        return spec
    from . import tap
    why = tap.available()
    if not why:
        return "tap"
    try:
        devices.sd_input_index(cable)
        return cable
    except SystemExit:
        raise RuntimeError(f"không thu được tiếng của máy: thu theo app không dùng được ({why}), và chưa cài VB-Cable "
                           "(scripts/install-vbcable.ps1)") from None


class AudioSession:
    def __init__(self, mixer: Mixer, out_name: str, capture_spec: str, block_ms: int, on_block, tap_level: float = 0.01):
        self.mixer = mixer
        self.out_name = out_name
        self.capture_spec = capture_spec
        self.block = int(mixer.sr * block_ms / 1000)
        self.on_block = on_block
        self.tap_level = tap_level
        self.player: Player | None = None
        self.cap = None
        self.cap_name = ""

    @property
    def loopback(self) -> bool:
        return self.capture_spec.lower().startswith("loopback:")

    @property
    def kind(self) -> str:
        """tap | loopback | cable"""
        return "tap" if self.capture_spec.lower() == "tap" else "loopback" if self.loopback else "cable"

    def open(self) -> None:
        out_idx, out_info = devices.sd_output_index(self.out_name)
        if int(out_info["default_samplerate"]) != self.mixer.sr:
            raise RuntimeError(f"thiết bị phát đổi tần số lấy mẫu ({out_info['default_samplerate']} Hz), cần chạy lại app")
        self.player = Player(self.mixer, out_idx)
        self.player.start()
        if self.kind == "tap":
            from .tap import TapCapture
            self.cap = TapCapture(self.mixer.sr, self.block, self.on_block, self.tap_level)
            self.cap_name = "tiếng của các app đang phát (thu theo app, không cần cáp ảo)"
        elif self.loopback:
            src = self.capture_spec.split(":", 1)[1]
            if src.lower() in out_info["name"].lower():
                raise SystemExit("Thu loopback của chính tai nghe đang phát -> bản dịch bị thu lại (vòng lặp). Dùng VB-Cable.")
            self.cap = LoopbackCapture(src, self.mixer.sr, self.block, self.on_block)
            self.cap_name = f"loopback của '{src}'"
        else:
            cap_idx, cap_info = devices.sd_input_index(self.capture_spec)
            self.cap = Capture(cap_idx, self.mixer.sr, self.block, self.on_block)
            self.cap_name = cap_info["name"]
        self.cap.start()

    def close(self) -> None:
        for x in (self.cap, self.player):
            if x is not None:
                try:
                    x.stop()
                except Exception:
                    pass
        self.cap = None
        self.player = None

    def alive(self) -> bool:
        return self.player is not None and self.player.alive() and self.cap is not None and self.cap.alive()

    def reopen(self) -> bool:
        """Đóng hết, khởi tạo lại PortAudio (để thấy thiết bị mới), mở lại. Trả về True nếu được."""
        import sounddevice as sd
        self.close()
        try:
            sd._terminate()
            sd._initialize()
            self.mixer.clear_tts()
            self.open()
            return True
        except (Exception, SystemExit) as e:   # noqa: BLE001
            log("DEV", f"chưa mở lại được âm thanh: {e}")
            self.close()
            return False
