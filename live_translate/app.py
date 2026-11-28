"""Bộ điều khiển chế độ: TẮT <-> BẬT.

- TẮT: app không đụng vào âm thanh. Windows phát thẳng ra tai nghe như bình thường (loa mặc định là tai nghe,
  không thu, không phát, không dùng máy GPU). Đường hầm và model đã nạp được giữ lại để bật lại cho nhanh.
- BẬT: đặt cáp ảo làm loa mặc định, thu -> nhận giọng -> dịch -> đọc -> phát ra tai nghe.

Mọi nút (nút nổi, khay hệ thống, phím tắt) đều gọi `toggle()`.

Khớp hình (đang BẬT + extension trình duyệt báo nó đang giữ trễ hình của 1 video): app giữ tiếng gốc trễ theo và hẹn
giờ phát tiếng Việt (`Pipeline.set_sync`). Extension thôi báo (đóng tab, hết video, bị gỡ) thì sau vài giây app tự về
cách phát sớm nhất có thể.
"""
from __future__ import annotations

import threading
import time
from typing import Callable

from .config import Config
from .log import log

OFF, STARTING, ON, ERROR = "off", "starting", "on", "error"
SYNC_ALIVE = 3.5        # giây: extension không báo lại trong chừng này thì coi như hết giữ trễ hình


class App:
    def __init__(self, cfg: Config, ask_password: Callable[[str], str | None] | None = None):
        self.cfg = cfg
        self.ask_password = ask_password
        self.state = OFF
        self.message = "tắt: nghe bình thường"
        self.stop = threading.Event()
        self.original_volume = cfg.audio.original_volume
        self._lock = threading.RLock()
        self.link = None                           # đường tới 3 model: máy này hoặc máy GPU (remote/link.py)
        self.engine_status: dict | None = None
        self._base = (cfg.asr.decode_interval, cfg.tts.prebuffer_ms, cfg.asr.context_keep)     # giá trị gốc trong config
        self.rec = self.vad = self.translator = self.tts = None
        self.metrics = None
        self.mixer = self.pipe = self.audio = self.router = None
        self._vol_stop: threading.Event | None = None
        self._lost = False
        self._last_try = 0.0
        self._last_toggle = 0.0
        self.sync_enabled = cfg.sync.enabled       # người dùng cho phép khớp hình (menu)
        self.sync_on = False                       # đang khớp hình thật
        self._sync_seen = 0.0                      # lần cuối extension báo đang giữ trễ hình

    # ------------------------------------------------------------------ công khai
    def start(self) -> None:
        from .audio import devices, tap
        name = devices.Router.restore_if_stale()
        if name:
            log("DEV", f"lần trước thoát đột ngột: đã trả loa mặc định về '{name}'")
        back = tap.restore_stale()
        if back:
            log("DEV", f"lần trước thoát đột ngột: đã trả âm lượng cho {', '.join(back)}")
        if self.cfg.audio.auto_route:
            moved = devices.park_cable(self.cfg.audio.hide_cable_when_off)
            if moved:
                log("DEV", f"loa mặc định đang là cáp ảo (máy sẽ câm): đã đổi về '{moved}'")
        threading.Thread(target=self._monitor, name="monitor", daemon=True).start()

    def toggle(self) -> None:
        """Không chặn: dùng cho nút bấm / phím tắt.

        Đang bật dở (lần đầu mất 5-8 giây) mà bấm thêm thì bỏ qua: trước đây mỗi cú bấm thêm xếp hàng 1 lệnh
        tắt / bật, nên bật xong là tắt ngay, người dùng tưởng phím không ăn (gặp thật 2026-11-28)."""
        now = time.time()
        if self.state == STARTING or now - self._last_toggle < 0.6:
            return
        self._last_toggle = now
        on = self.state == ON
        threading.Thread(target=self.turn_off if on else self.turn_on, name="toggle", daemon=True).start()

    def turn_on(self) -> bool:
        with self._lock:
            if self.state == ON:
                return True
            self._set(STARTING, "đang bật ...")
            try:
                self._connect()
                self._open_audio()
            except (Exception, SystemExit) as e:   # noqa: BLE001
                self._close_audio()
                self._set(ERROR, str(e) or type(e).__name__)
                log("ERR", f"không bật được: {self.message}")
                return False
            self._set(ON, "đang dịch sang tiếng Việt")
            return True

    def turn_off(self) -> None:
        with self._lock:
            self.state, self.message = OFF, "đang tắt ..."     # các nút đổi màu ngay; dọn dẹp mất ~0.8 s
            self._close_audio()
            self._set(OFF, "tắt: nghe bình thường")

    def set_original_volume(self, v: float) -> None:
        self.original_volume = v
        if self.mixer is not None:
            self.mixer.original_volume = v

    def sync_delay(self) -> float:
        """Số giây giữ trễ khi khớp hình: model chạy trên máy này thì chậm hơn nên giữ lâu hơn."""
        local = self.link is not None and self.link.mode == "local"
        return self.cfg.sync.delay_local if local else self.cfg.sync.delay

    def set_sync_enabled(self, on: bool) -> None:
        self.sync_enabled = bool(on)
        self._apply_sync()

    def sync_heartbeat(self) -> None:
        """Extension báo: nó đang giữ trễ hình của 1 video (báo lại mỗi giây)."""
        self._sync_seen = time.time()
        self._apply_sync()

    def _apply_sync(self) -> None:
        pipe = self.pipe
        want = (self.sync_enabled and self.state == ON and pipe is not None
                and time.time() - self._sync_seen < SYNC_ALIVE)
        if want == self.sync_on:
            return
        self.sync_on = want
        if pipe is not None:
            pipe.set_sync(self.sync_delay() if want else 0.0)
        log("SYNC", f"khớp hình: BẬT, hình + tiếng gốc + tiếng Việt cùng trễ {self.sync_delay():.1f}s" if want
            else "khớp hình: TẮT, phát sớm nhất có thể")

    def request_quit(self) -> None:
        self.stop.set()

    def shutdown(self) -> None:
        self.stop.set()
        self.turn_off()
        if self.link is not None:
            self.link.stop()
            self.link = None
        if self.metrics is not None:
            log("SUM", "\n" + self.metrics.summary())
            if self.metrics.path:
                log("SUM", f"số đo từng câu: {self.metrics.path}")
            self.metrics.close()
            self.metrics = None
        log("BYE", "đã dừng, loa mặc định đã trả lại.")

    # ------------------------------------------------------------------ bên trong
    def _set(self, state: str, message: str) -> None:
        self.state, self.message = state, message
        log("MODE", f"{state.upper()}: {message}")

    def _needs_engine(self) -> bool:
        c = self.cfg
        return "engine" in c.mt.backends or "engine" in c.tts.backends or c.asr.backend != "local"

    def _connect(self) -> None:
        """Nối tới 3 model (máy này hoặc máy GPU) + dựng các khâu. Lần đầu mất vài giây, các lần sau gần như tức thì."""
        from . import mt, tts
        from .asr import recognizer
        from .asr.vad import SileroVad
        from .remote.link import LOCAL, Link
        cfg = self.cfg
        before = self.link.mode if self.link is not None else ""
        if self._needs_engine():
            if self.link is None:
                self.link = Link(cfg, ask=(lambda p: self.ask_password(p)) if self.ask_password else None)
            st = self.link.connect(need_asr=cfg.asr.backend != "local")
            if self.engine_status is None or self.link.mode != before:
                log("CPU" if self.link.mode == LOCAL else "GPU", self.link.describe())
            self.engine_status = st
        if self.rec is None or (self.link is not None and self.link.mode != before):
            url = self.link.url if self.link is not None else None
            local = self.link is not None and self.link.mode == LOCAL
            if local:
                from .winperf import high_qos
                high_qos(priority=False)         # app cũng không để Windows hãm: CPU đang bị 3 model tranh
            self.rec, where = recognizer.build(cfg, self.engine_status, url)
            # Máy GPU giải mã nhanh nên giải mã dày hơn; bộ đọc trên CPU sinh tiếng không đều nên đệm nhiều hơn.
            cfg.asr.decode_interval = cfg.asr.remote_interval if where == "máy GPU" else self._base[0]
            cfg.tts.prebuffer_ms = cfg.local.prebuffer_ms if local else self._base[1]
            cfg.asr.context_keep = cfg.local.context_keep if local else self._base[2]
            self.vad = self.vad or SileroVad()
            self.translator = mt.build(cfg, url)
            self.tts = tts.build(cfg, url)
            log("ASR", f"nhận giọng: Parakeet chạy ở {where}, giải mã mỗi {cfg.asr.decode_interval}s")

    def _open_audio(self) -> None:
        import sounddevice as sd

        from . import control
        from .audio import devices
        from .audio.mixer import Mixer
        from .audio.session import AudioSession, resolve_capture
        from .metrics import Metrics
        from .pipeline import Pipeline
        cfg = self.cfg
        sd._terminate()                      # làm mới danh sách thiết bị (tai nghe có thể vừa được nối)
        sd._initialize()
        if cfg.audio.auto_route:
            moved = devices.park_cable(hide=False)       # trạng thái kẹt từ trước: tự đổi về loa thật rồi làm tiếp
            if moved:
                log("DEV", f"loa mặc định đang là cáp ảo: đã đổi về '{moved}'")
        if cfg.audio.output == "auto":
            out_ep = devices.default_render()
            if devices.is_cable(out_ep):
                raise RuntimeError("không có loa thật nào (tai nghe / loa máy) để phát ra")
            out_name = out_ep.name
        else:
            out_name = cfg.audio.output
        _, out_info = devices.sd_output_index(out_name)
        sr = int(out_info["default_samplerate"])
        if self.metrics is None:
            self.metrics = Metrics(cfg.log_dir)
        self.mixer = Mixer(sr, 2, self.original_volume, cfg.audio.duck, cfg.audio.tts_volume)
        self.vad.reset()
        self.pipe = Pipeline(cfg, self.mixer, self.rec, self.vad, self.translator, self.tts, self.metrics)
        spec = resolve_capture(cfg.audio.capture)
        self.audio = AudioSession(self.mixer, out_info["name"], spec, cfg.audio.block_ms,
                                  self.pipe.on_block, cfg.audio.tap_level)
        self.audio.open()
        self.pipe.out_latency = self.audio.player.latency
        self.pipe.start()
        log("DEV", f"thu: {self.audio.cap_name}  ->  phát: {out_info['name']} ({sr} Hz)")
        if cfg.audio.auto_route and self.audio.kind == "cable":
            self.router = devices.Router(cfg.audio.cable_render, cfg.audio.hide_cable_when_off)
            self.router.engage()
            cable = devices.find_render(cfg.audio.cable_render)
            self._vol_stop = threading.Event()
            control.start_volume_follower(cable.id, self.mixer, self._vol_stop)
        self._lost = False
        self.sync_on = False

    def _close_audio(self) -> None:
        """Trả loa mặc định TRƯỚC (để tiếng về tai nghe ngay), rồi mới đóng các luồng."""
        if self.router is not None:
            try:
                self.router.release()
            except Exception as e:   # noqa: BLE001
                log("ERR", f"trả loa mặc định lỗi: {e}")
            self.router = None
        if self._vol_stop is not None:
            self._vol_stop.set()
            self._vol_stop = None
        if self.audio is not None:
            self.audio.close()
            self.audio = None
        if self.pipe is not None:
            self.pipe.stop()
            self.pipe = None
        self.mixer = None
        self.sync_on = False
        if self.cfg.audio.auto_route:
            # Bất kể vừa xảy ra gì: không dịch thì loa mặc định không được là cáp ảo, và cáp phải ẩn.
            try:
                from .audio import devices
                devices.park_cable(self.cfg.audio.hide_cable_when_off)
            except Exception as e:   # noqa: BLE001
                log("ERR", f"không cất được cáp ảo: {e}")

    def _monitor(self) -> None:
        """Đang BẬT: tai nghe rớt thì nhả cáp ảo, chờ nó về rồi nối lại; đường hầm rớt thì nối lại."""
        while not self.stop.wait(0.5):
            if self.state != ON or not self._lock.acquire(blocking=False):
                continue
            try:
                if self.state != ON or self.audio is None:
                    continue
                self._apply_sync()
                now = time.time()
                if not self._lost and not self.audio.alive():
                    self._lost = True
                    self.audio.close()
                    back = self.router.suspend() if self.router is not None else None
                    log("WARN", f"mất thiết bị âm thanh '{self.audio.out_name}'. "
                                + (f"Tạm trả loa mặc định về '{back}'. " if back else "") + "Chờ thiết bị trở lại ...")
                if self._lost and now - self._last_try >= 2.0:
                    self._last_try = now
                    if (self.router is None or self.router.target_active()) and self.audio.reopen():
                        if self.router is not None:
                            self.router.engage()
                        self.pipe.out_latency = self.audio.player.latency
                        if self.sync_on:
                            self.pipe.set_sync(self.sync_delay())
                        self._lost = False
                        log("DEV", f"đã nối lại '{self.audio.out_name}', dịch tiếp")
                if self.link is not None and self.link.broken() and now - self._last_try >= 2.0:
                    self._last_try = now
                    log("WARN", "mất đường tới máy chủ model. Đang nối lại ...")
                    try:
                        self.link.repair()
                    except Exception as e:   # noqa: BLE001
                        log("WARN", f"chưa nối lại được: {e}")
            finally:
                self._lock.release()
