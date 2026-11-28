"""Thiết bị âm thanh Windows: liệt kê, tìm theo tên, đổi loa mặc định (định tuyến qua cáp ảo)."""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

STATE_FILE = Path(os.environ.get("LOCALAPPDATA", ".")) / "live-translate" / "route_state.json"


@dataclass
class Endpoint:
    id: str
    name: str


def _com():
    import warnings

    import comtypes
    warnings.filterwarnings("ignore", module=r"pycaw\..*")     # pycaw cảnh báo khi 1 thuộc tính loa không đọc được
    try:
        comtypes.CoInitialize()
    except OSError:
        pass


def render_endpoints(include_disabled: bool = False) -> list[Endpoint]:
    """Loa đang dùng được. `include_disabled`: kể cả loa đang bị ẩn (cáp ảo lúc app TẮT)."""
    import warnings
    _com()
    from pycaw.constants import DEVICE_STATE, EDataFlow
    from pycaw.pycaw import AudioUtilities
    mask = DEVICE_STATE.ACTIVE.value | (DEVICE_STATE.DISABLED.value if include_disabled else 0)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")              # pycaw cảnh báo khi đọc thuộc tính của loa đang ẩn
        devs = AudioUtilities.GetAllDevices(EDataFlow.eRender.value, mask)
    return [Endpoint(d.id, d.FriendlyName) for d in devs if d is not None]


def is_cable(e: Endpoint) -> bool:
    return "VB-AUDIO" in e.name.upper() or e.name.upper().startswith("CABLE")


def set_visible(endpoint_id: str, visible: bool) -> None:
    """Hiện / ẩn 1 loa (như Disable trong bảng Sound của Windows; không cần quyền admin)."""
    _com()
    import comtypes
    from pycaw.api.policyconfig import IPolicyConfig
    from pycaw.constants import CLSID_CPolicyConfigClient
    pc = comtypes.CoCreateInstance(CLSID_CPolicyConfigClient, IPolicyConfig, comtypes.CLSCTX_ALL)
    pc.SetEndpointVisibility(endpoint_id, 1 if visible else 0)


def pick_real(prefer_id: str | None = None) -> Endpoint | None:
    """Loa thật tốt nhất đang có: `prefer_id` nếu còn, rồi tai nghe, rồi loa máy, rồi cái nào cũng được."""
    real = [e for e in render_endpoints() if not is_cable(e)]
    tests = (lambda e: e.id == prefer_id, lambda e: "headphone" in e.name.lower(),
             lambda e: "speaker" in e.name.lower() or "realtek" in e.name.lower(), lambda e: True)
    for t in tests:
        for e in real:
            if t(e):
                return e
    return None


def park_cable(hide: bool = True) -> str | None:
    """App không dịch thì cáp ảo không được làm loa mặc định (máy sẽ câm) và nên ẩn đi, để khi tai nghe ngắt
    Windows không tự chọn nó. Trả về tên loa thật vừa được đặt làm mặc định (nếu phải đổi)."""
    moved = None
    if is_cable(default_render()):
        pick = pick_real()
        if pick is not None:
            set_default_render(pick.id)
            moved = pick.name
    if hide:
        for e in render_endpoints():
            if is_cable(e):
                try:
                    set_visible(e.id, False)
                except Exception:
                    pass
    return moved


def default_render() -> Endpoint:
    _com()
    from pycaw.pycaw import AudioUtilities
    d = AudioUtilities.GetSpeakers()
    return Endpoint(d.id, d.FriendlyName)


def set_default_render(endpoint_id: str) -> None:
    """Đặt loa mặc định (vai Console + Multimedia; không đụng vai Communications)."""
    _com()
    from pycaw.constants import ERole
    from pycaw.pycaw import AudioUtilities
    AudioUtilities.SetDefaultDevice(endpoint_id, roles=[ERole.eConsole, ERole.eMultimedia])


def endpoint_volume(endpoint_id: str) -> tuple[float, bool]:
    """(hệ số biên độ 0..1, đang tắt tiếng?) của 1 thiết bị phát."""
    _com()
    from pycaw.pycaw import AudioUtilities
    dev = AudioUtilities.GetDeviceEnumerator().GetDevice(endpoint_id)
    vol = AudioUtilities.CreateDevice(dev).EndpointVolume
    db = vol.GetMasterVolumeLevel()
    return float(10.0 ** (db / 20.0)), bool(vol.GetMute())


def find_render(name: str, include_disabled: bool = False) -> Endpoint | None:
    low = name.lower()
    for e in render_endpoints(include_disabled):
        if low in e.name.lower():
            return e
    return None


# ---- chỉ số thiết bị của sounddevice (PortAudio, host API WASAPI) ----
def _wasapi_devices():
    import sounddevice as sd
    apis = sd.query_hostapis()
    for i, d in enumerate(sd.query_devices()):
        if "WASAPI" in apis[d["hostapi"]]["name"]:
            yield i, d


def sd_output_index(name: str) -> tuple[int, dict]:
    low = name.lower()
    for i, d in _wasapi_devices():
        if d["max_output_channels"] > 0 and (low in d["name"].lower() or d["name"].lower() in low):
            return i, d
    raise SystemExit(f"Không thấy thiết bị phát '{name}'. Chạy lệnh `devices` để xem tên.")


def sd_input_index(name: str) -> tuple[int, dict]:
    low = name.lower()
    for i, d in _wasapi_devices():
        if d["max_input_channels"] > 0 and low in d["name"].lower():
            return i, d
    raise SystemExit(f"Không thấy thiết bị thu '{name}'. Đã cài VB-Cable chưa? (scripts\\install-vbcable.ps1)")


def list_devices() -> str:
    lines = ["== Thiết bị phát =="]
    cur = default_render()
    active = {e.id for e in render_endpoints()}
    for e in render_endpoints(include_disabled=True):
        if e.id in active or is_cable(e):
            hidden = "" if e.id in active else "   (đang ẩn: app chỉ hiện nó khi dịch)"
            lines.append(f"  {'*' if e.id == cur.id else ' '} {e.name}{hidden}")
    lines.append("== Thiết bị thu (WASAPI) ==")
    for _, d in _wasapi_devices():
        if d["max_input_channels"] > 0:
            lines.append(f"    {d['name']}  ({int(d['default_samplerate'])} Hz)")
    lines.append("(* = loa mặc định hiện tại)")
    return "\n".join(lines)


class Router:
    """Đổi loa mặc định sang cáp ảo khi chạy, trả lại khi thoát.

    Ghi trạng thái ra file để lần chạy sau tự khôi phục nếu lần trước chết đột ngột.
    """

    def __init__(self, cable_render: str, hide_when_off: bool = True):
        self.cable_name = cable_render
        self.hide_when_off = hide_when_off
        self.prev: Endpoint | None = None      # loa thật ban đầu
        self.engaged = False

    @staticmethod
    def restore_if_stale() -> str | None:
        """Nếu còn file trạng thái (lần trước chưa kịp trả loa) thì trả lại ngay. Trả về tên loa đã khôi phục."""
        if not STATE_FILE.exists():
            return None
        try:
            st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            ids = {e.id for e in render_endpoints()}
            if st.get("id") in ids:
                set_default_render(st["id"])
                return st.get("name")
            return park_cable(hide=False)
        finally:
            STATE_FILE.unlink(missing_ok=True)

    def engage(self) -> Endpoint:
        """Đặt cáp ảo làm loa mặc định. Trả về loa thật (loa mặc định trước khi đổi) để app phát ra đó."""
        cable = find_render(self.cable_name, include_disabled=True)
        if cable is None:
            raise SystemExit(f"Không thấy '{self.cable_name}'. Cài VB-Cable: scripts/install-vbcable.ps1")
        # Ghi nhớ loa thật TRƯỚC khi hiện cáp: vừa hiện lại là Windows có thể tự đặt cáp làm loa mặc định.
        if self.prev is None:
            cur = default_render()
            if is_cable(cur):
                cur = pick_real()
            if cur is None:
                raise RuntimeError("không có loa thật nào (tai nghe / loa máy) để phát ra")
            self.prev = cur
            STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            STATE_FILE.write_text(json.dumps({"id": cur.id, "name": cur.name}), encoding="utf-8")
        if find_render(self.cable_name) is None:         # đang ẩn (app vừa ở chế độ TẮT): hiện lại, chờ nó lên
            set_visible(cable.id, True)
            for _ in range(40):
                if find_render(self.cable_name) is not None:
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError(f"đã bật lại '{self.cable_name}' nhưng Windows chưa cho dùng")
        set_default_render(cable.id)
        self.engaged = True
        return self.prev

    def suspend(self) -> str | None:
        """Tai nghe mất: tạm trả loa mặc định về 1 thiết bị thật để máy không bị câm. Trả về tên thiết bị."""
        self.engaged = False
        pick = pick_real(self.prev.id if self.prev else None)
        if pick is None:
            return None
        set_default_render(pick.id)
        if self.hide_when_off:
            park_cable()
        return pick.name

    def target_active(self) -> bool:
        return self.prev is not None and any(e.id == self.prev.id for e in render_endpoints())

    def release(self) -> None:
        """Thoát app: trả loa mặc định về loa thật ban đầu (nếu nó còn đó)."""
        if self.prev is not None:
            try:
                if self.target_active():
                    set_default_render(self.prev.id)
                elif self.engaged:
                    self.suspend()
                if self.hide_when_off:
                    park_cable()
            finally:
                STATE_FILE.unlink(missing_ok=True)
                self.prev = None
                self.engaged = False
