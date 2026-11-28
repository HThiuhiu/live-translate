"""Chạy tại chỗ + thu theo app: test bằng model giả và Windows giả (không cần model, mạng, thiết bị)."""
import json
import threading
from http.server import ThreadingHTTPServer

import numpy as np
import pytest
import requests

from live_translate import local_engine
from live_translate.audio import session as session_mod
from live_translate.audio import tap
from live_translate.config import Config
from live_translate.remote import link as link_mod


# ------------------------------------------------------------------ máy chủ model tại chỗ (HTTP)
class FakeAsr(local_engine.Asr):
    name = "giả"

    def __init__(self):
        self.lock = threading.Lock()
        self.sessions = {}
        self.seen = []

    def recognize(self, x):
        self.seen.append(len(x))
        return [" hello", " world"], [0.1, 0.5]


class FakeMt:
    name = "giả"

    def __call__(self, text):
        return "VI:" + text


class FakeTts:
    name = "giả"
    active = 0

    def voices(self):
        return [{"id": "A", "name": "A"}]

    def stream(self, text, voice):
        for k in range(3):
            yield np.full(4800, 0.1 * (k + 1), np.float32)


@pytest.fixture()
def engine_url():
    eng = local_engine.Engine(Config())
    eng.asr, eng.mt, eng.tts, eng.loading = FakeAsr(), FakeMt(), FakeTts(), ""
    srv = ThreadingHTTPServer(("127.0.0.1", 0), local_engine.make_handler(eng))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", eng
    srv.shutdown()


def test_local_engine_speaks_the_same_protocol_as_the_gpu_server(engine_url):
    url, eng = engine_url
    st = requests.get(url + "/v1/engine", timeout=5).json()
    assert st["local"] and st["ready"] and st["asr"]["ok"] and st["asr"]["sessions"] and st["mt"]["ok"]
    assert requests.post(url + "/v1/translate", json={"text": "Hello."}, timeout=5).json()["text"] == "VI:Hello."
    # đọc: PCM 16-bit trả theo luồng, đủ 3 khối
    r = requests.post(url + "/v1/audio/speech", json={"input": "xin chào", "voice": "A"}, stream=True, timeout=5)
    pcm = b"".join(r.iter_content(chunk_size=None))
    x = np.frombuffer(pcm, "<i2").astype(np.float32) / 32768
    assert len(x) == 3 * 4800 and abs(x[0] - 0.1) < 1e-3 and abs(x[-1] - 0.3) < 1e-3
    assert requests.post(url + "/v1/audio/speech", json={"input": " "}, timeout=5).status_code == 400


def test_local_engine_asr_session_keeps_the_buffer(engine_url):
    """Gửi theo phiên: lần sau chỉ gửi phần mới; máy chủ mất phần đầu thì trả 409."""
    url, eng = engine_url
    pcm = lambda n: (np.zeros(n, "<i2")).tobytes()    # noqa: E731
    h = {"X-LT-Session": "s1", "X-LT-Start": "0", "X-LT-From": "0", "Content-Type": "application/octet-stream"}
    d = requests.post(url + "/v1/asr", data=pcm(16000), headers=h, timeout=5).json()
    assert d["tokens"] == [" hello", " world"]
    requests.post(url + "/v1/asr", data=pcm(3200), headers={**h, "X-LT-From": "16000"}, timeout=5)
    assert eng.asr.seen[-1] == 19200                                   # 1 s cũ + 0.2 s mới
    requests.post(url + "/v1/asr", data=pcm(3200), headers={**h, "X-LT-Start": "8000", "X-LT-From": "19200"}, timeout=5)
    assert eng.asr.seen[-1] == 14400                                   # cắt 0.5 s đầu, thêm 0.2 s
    bad = requests.post(url + "/v1/asr", data=pcm(3200), headers={**h, "X-LT-Session": "khác", "X-LT-From": "16000"}, timeout=5)
    assert bad.status_code == 409
    requests.post(url + "/v1/asr", data=pcm(8000), headers={**h, "X-LT-Start": "8000", "X-LT-From": "22400", "X-LT-Pad-End": "1.0"}, timeout=5)
    assert eng.asr.seen[-1] == 22400 + 16000                           # 1.4 s đệm + 1 s lặng thêm ở cuối


def test_local_engine_reports_model_that_failed_to_load(engine_url):
    url, eng = engine_url
    eng.tts, eng.errors["tts"] = None, "ImportError: vieneu"
    assert requests.post(url + "/v1/audio/speech", json={"input": "a"}, timeout=5).status_code == 503
    assert "vieneu" in requests.get(url + "/v1/engine", timeout=5).json()["tts"]["error"]


def test_thread_split_follows_performance_cores(monkeypatch):
    cfg = Config()
    monkeypatch.setattr(local_engine, "perf_cores", lambda: 6)
    assert local_engine.threads_for(cfg.local) == {"asr": 4, "mt": 2, "tts": 4}
    monkeypatch.setattr(local_engine, "perf_cores", lambda: 4)
    assert local_engine.threads_for(cfg.local) == {"asr": 3, "mt": 2, "tts": 3}
    monkeypatch.setattr(local_engine, "perf_cores", lambda: 2)
    assert local_engine.threads_for(cfg.local) == {"asr": 2, "mt": 2, "tts": 2}
    cfg.local.tts_threads = 4
    assert local_engine.threads_for(cfg.local)["tts"] == 4


# ------------------------------------------------------------------ chọn nơi chạy model
def test_link_picks_local_unless_a_gpu_box_is_configured():
    cfg = Config()
    assert link_mod.Link(cfg).wanted() == "local"
    cfg.engine.ssh_host = "gpu.example"
    assert link_mod.Link(cfg).wanted() == "remote"
    cfg.engine.mode = "local"
    assert link_mod.Link(cfg).wanted() == "local"


def test_link_falls_back_to_this_machine_when_gpu_box_is_unreachable(monkeypatch):
    cfg = Config()
    cfg.engine.ssh_host = "gpu.example"
    lk = link_mod.Link(cfg)
    monkeypatch.setattr(lk, "_remote", lambda need_asr: (_ for _ in ()).throw(RuntimeError("không tới được")))

    def local():
        lk.mode, lk.url, lk.status = "local", "http://127.0.0.1:1", {"local": True}
        return lk.status

    monkeypatch.setattr(lk, "_local", local)
    assert lk.connect()["local"] and lk.mode == "local"
    cfg.engine.mode = "remote"                       # người dùng ép dùng máy GPU: không tự chuyển, báo lỗi
    with pytest.raises(RuntimeError):
        lk.connect()


# ------------------------------------------------------------------ thu theo app: âm lượng app nguồn
class FakeVolume:
    def __init__(self, v):
        self.v = v

    def GetMasterVolume(self):
        return self.v

    def SetMasterVolume(self, v, ctx):
        self.v = v


class FakeSession:
    def __init__(self, ident, pid, vol):
        self.Identifier, self.ProcessId, self.State, self.Process = ident, pid, 1, None
        self.SimpleAudioVolume = FakeVolume(vol)


def test_ducker_lowers_source_app_and_gives_volume_back(monkeypatch, tmp_path):
    monkeypatch.setattr(tap, "STATE_FILE", tmp_path / "ducked.json")
    chrome, zoom = FakeSession("chrome", 11, 0.8), FakeSession("zoom", 22, 1.0)
    d = tap.Ducker(0.01)
    d.duck(chrome)
    d.duck(zoom)
    d.duck(chrome)                                   # gọi lại (mỗi 0.3 s): không được lấy mức đã hạ làm "mức cũ"
    assert abs(chrome.SimpleAudioVolume.v - 0.008) < 1e-9 and abs(zoom.SimpleAudioVolume.v - 0.01) < 1e-9
    assert json.loads(tap.STATE_FILE.read_text(encoding="utf-8"))["chrome"]["volume"] == 0.8
    d.restore()
    assert chrome.SimpleAudioVolume.v == 0.8 and zoom.SimpleAudioVolume.v == 1.0
    assert not tap.STATE_FILE.exists()


def test_stale_ducked_volume_is_restored_after_a_crash(monkeypatch, tmp_path):
    """App chết khi app nguồn đang ở 1 %: lần mở sau phải trả lại, kể cả khi app nguồn đã khởi động lại (phiên mới)."""
    monkeypatch.setattr(tap, "STATE_FILE", tmp_path / "ducked.json")
    d = tap.Ducker(0.01)
    d.duck(FakeSession("chrome", 11, 0.6))           # rồi app chết: không gọi restore()
    again = FakeSession("chrome", 99, 0.006)         # Windows nhớ mức 0.6 % cho chrome
    other = FakeSession("spotify", 5, 0.5)
    monkeypatch.setattr(tap, "_sessions", lambda: [again, other])
    assert tap.restore_stale() == ["11"]
    assert again.SimpleAudioVolume.v == 0.6 and other.SimpleAudioVolume.v == 0.5
    assert tap.restore_stale() == []


def test_tap_mixes_sources_and_undoes_the_ducking_gain():
    """Tiếng thu về nhỏ đi đúng bằng mức đã hạ: nhân bù lại. Hai app cùng phát: cộng lại theo nhịp của app giữ nhịp."""
    got = []
    t = tap.TapCapture(48000, 960, got.append, level=0.01)
    t._queues = {1: tap.Fifo(2), 2: tap.Fifo(2)}
    a = np.full((480, 2), 0.002, np.float32).tobytes()      # app 1 phát 0.2, bị hạ còn 1 %
    b = np.full((480, 2), 0.001, np.float32).tobytes()      # app 2 phát 0.1
    for _ in range(4):
        t._on_data(1, a)
        t._on_data(2, b)
    assert len(got) == 2 and got[0].shape == (960, 2)
    assert abs(float(got[0][0, 0]) - 0.2) < 1e-4            # block đầu: app 2 chưa có gì trong hàng chờ
    assert abs(float(got[1].mean()) - 0.3) < 0.01           # sau đó: 0.2 + 0.1


def test_capture_auto_prefers_per_app_capture_then_cable(monkeypatch):
    monkeypatch.setattr(tap, "available", lambda: "")
    assert session_mod.resolve_capture("auto") == "tap"
    assert session_mod.resolve_capture("CABLE Output") == "CABLE Output"
    monkeypatch.setattr(tap, "available", lambda: "cần Windows 10 bản 2004 trở lên")
    monkeypatch.setattr(session_mod.devices, "sd_input_index", lambda name: (3, {"name": name}))
    assert session_mod.resolve_capture("auto") == "CABLE Output"

    def none(name):
        raise SystemExit("không thấy")

    monkeypatch.setattr(session_mod.devices, "sd_input_index", none)
    with pytest.raises(RuntimeError):
        session_mod.resolve_capture("auto")
