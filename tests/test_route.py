"""Định tuyến loa mặc định: test bằng Windows giả (không đụng thiết bị thật)."""
from live_translate.audio import devices as d

SPK = d.Endpoint("spk", "Speakers (Realtek(R) Audio)")
HP = d.Endpoint("hp", "Headphones (Bose QuietComfort 45)")
CABLE = d.Endpoint("cab", "CABLE Input (VB-Audio Virtual Cable)")


class FakeWindows:
    """Giả lập đúng thói quen đã gặp thật của Windows: loa vừa được hiện lại sẽ tự thành loa mặc định."""

    def __init__(self, monkeypatch, tmp_path, real, default):
        self.real = list(real)
        self.default = default
        self.visible = False
        monkeypatch.setattr(d, "STATE_FILE", tmp_path / "route_state.json")
        monkeypatch.setattr(d, "render_endpoints", self.render_endpoints)
        monkeypatch.setattr(d, "default_render", lambda: self.default)
        monkeypatch.setattr(d, "set_visible", self.set_visible)
        monkeypatch.setattr(d, "set_default_render", self.set_default)

    def render_endpoints(self, include_disabled=False):
        return self.real + ([CABLE] if self.visible or include_disabled else [])

    def set_visible(self, endpoint_id, visible):
        self.visible = bool(visible)
        if visible:
            self.default = CABLE
        elif self.default is CABLE:
            self.default = self.real[0]

    def set_default(self, endpoint_id):
        self.default = next(e for e in self.real + [CABLE] if e.id == endpoint_id)


def test_engage_remembers_real_speaker_before_unhiding_cable(monkeypatch, tmp_path):
    w = FakeWindows(monkeypatch, tmp_path, [SPK], SPK)
    r = d.Router("CABLE Input")
    assert r.engage().id == "spk"                 # lỗi cũ: tưởng loa thật là cáp ảo rồi báo lỗi
    assert w.default is CABLE and w.visible
    r.release()
    assert w.default is SPK and not w.visible     # tắt: loa về như cũ, cáp ảo ẩn đi
    assert not d.STATE_FILE.exists()


def test_release_when_headphones_gone_falls_back_to_real_speaker(monkeypatch, tmp_path):
    w = FakeWindows(monkeypatch, tmp_path, [SPK, HP], HP)
    r = d.Router("CABLE Input")
    assert r.engage().id == "hp"
    w.real.remove(HP)                             # tai nghe ngắt Bluetooth lúc đang dịch
    assert r.suspend() == SPK.name
    assert w.default is SPK and not w.visible     # máy không bị câm, cáp ảo không còn là lựa chọn
    w.real.append(HP)
    assert r.target_active()
    r.engage()
    assert w.default is CABLE
    r.release()
    assert w.default is HP and not w.visible


def test_park_cable_fixes_stuck_default(monkeypatch, tmp_path):
    w = FakeWindows(monkeypatch, tmp_path, [SPK, HP], HP)
    w.visible, w.default = True, CABLE            # trạng thái kẹt: app chết lúc đang dịch
    assert d.park_cable() == HP.name              # ưu tiên tai nghe
    assert w.default is HP and not w.visible
    assert d.park_cable() is None                 # gọi lại không đổi gì


def test_toggle_ignores_presses_while_starting(monkeypatch):
    """Bấm thêm lúc app đang bật dở không được xếp hàng lệnh tắt (lỗi cũ: bật xong là tắt ngay)."""
    import threading
    import time

    from live_translate import app as app_mod
    from live_translate.config import Config
    a = app_mod.App(Config())
    gate = threading.Event()
    calls = []

    def slow_on():
        calls.append("on")
        a.state = app_mod.STARTING
        gate.wait(2)
        a.state = app_mod.ON
        return True

    monkeypatch.setattr(a, "turn_on", slow_on)
    monkeypatch.setattr(a, "turn_off", lambda: calls.append("off"))
    a.toggle()
    time.sleep(0.1)
    for _ in range(5):                 # sốt ruột bấm thêm 5 lần trong lúc nút còn vàng
        a.toggle()
        time.sleep(0.02)
    gate.set()
    time.sleep(0.2)
    assert calls == ["on"] and a.state == app_mod.ON
    time.sleep(0.6)
    a.toggle()                         # bật xong rồi bấm: tắt như thường
    time.sleep(0.1)
    assert calls == ["on", "off"]
