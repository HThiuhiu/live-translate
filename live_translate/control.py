"""Điều khiển khi đang chạy: phím tắt toàn cục, biểu tượng khay hệ thống, bám âm lượng hệ thống."""
from __future__ import annotations

import threading
import time
from typing import Callable

from .log import log

MODS = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8}


def start_hotkey(combo: str, fn: Callable[[], None], stop: threading.Event) -> None:
    """Đăng ký phím tắt toàn cục (vd "ctrl+alt+t"). Chạy vòng nhận thông điệp trong thread riêng."""
    parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    if not parts:
        return
    mods = 0
    for p in parts[:-1]:
        if p not in MODS:
            log("WARN", f"phím tắt '{combo}': không hiểu '{p}'")
            return
        mods |= MODS[p]
    key = parts[-1]
    vk = ord(key.upper()) if len(key) == 1 else {"f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B}.get(key, 0)
    if not vk:
        log("WARN", f"phím tắt '{combo}': không hiểu phím '{key}'")
        return

    def run() -> None:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        if not user32.RegisterHotKey(None, 1, mods | 0x4000, vk):
            log("WARN", f"không đăng ký được phím tắt {combo} (app khác đang giữ?)")
            return
        log("CTL", f"phím tắt {combo.upper()}: bật / tắt dịch")
        msg = wintypes.MSG()
        while not stop.is_set():
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                if msg.message == 0x0312:
                    try:
                        fn()
                    except Exception as e:   # noqa: BLE001
                        log("ERR", f"phím tắt: {e}")
            time.sleep(0.05)
        user32.UnregisterHotKey(None, 1)

    threading.Thread(target=run, name="hotkey", daemon=True).start()


def start_volume_follower(endpoint_id: str, mixer, stop: threading.Event) -> None:
    """Tiếng gốc đi qua cáp ảo đã theo âm lượng hệ thống; cho tiếng dịch theo cùng mức đó (kể cả tắt tiếng)."""

    def run() -> None:
        from .audio.devices import endpoint_volume
        while not stop.is_set():
            try:
                amp, mute = endpoint_volume(endpoint_id)
                mixer.master = 0.0 if mute else amp
            except Exception:
                pass
            time.sleep(0.3)

    threading.Thread(target=run, name="volume", daemon=True).start()


TRAY_COLORS = {"off": (120, 120, 120), "starting": (240, 170, 30), "on": (0, 150, 110), "error": (210, 50, 40)}


def icon_image(state: str, size: int = 64):
    """Hình tròn có chữ VI; màu theo chế độ (xám tắt, vàng đang bật, xanh đang dịch, đỏ lỗi)."""
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    m = size // 16
    d.ellipse((m, m, size - m, size - m), fill=TRAY_COLORS.get(state, TRAY_COLORS["off"]) + (255,))
    d.text((size * 0.27, size * 0.31), "VI", fill="white", font_size=int(size * 0.38))
    return img


def start_tray(app) -> None:
    """Biểu tượng ở khay hệ thống. Bấm trái = bật / tắt dịch. Bấm phải = chỉnh tiếng gốc, thoát."""

    def run() -> None:
        try:
            import pystray
        except ImportError:
            return

        def set_orig(v: float):
            return lambda icon, item: app.set_original_volume(v)

        menu = pystray.Menu(
            pystray.MenuItem("Dịch sang tiếng Việt", lambda icon, item: app.toggle(),
                             checked=lambda i: app.state in ("on", "starting"), default=True),
            pystray.MenuItem("Tiếng gốc khi đang dịch", pystray.Menu(*[
                pystray.MenuItem(f"{int(v * 100)} %", set_orig(v), radio=True,
                                 checked=lambda i, v=v: abs(app.original_volume - v) < 0.01)
                for v in (0.0, 0.1, 0.2, 0.35, 0.5)])),
            pystray.MenuItem("Khớp hình video (cần extension trình duyệt)",
                             lambda icon, item: app.set_sync_enabled(not app.sync_enabled),
                             checked=lambda i: app.sync_enabled),
            pystray.MenuItem("Thoát", lambda icon, item: app.request_quit()))
        icon = pystray.Icon("live-translate", icon_image(app.state), "Live Translate EN → VI", menu)

        def watch() -> None:
            last = None
            while not app.stop.is_set():
                if app.state != last:
                    last = app.state
                    icon.icon = icon_image(last)
                    icon.title = f"Live Translate: {app.message}"[:120]
                    if last == "error":
                        try:
                            icon.notify(app.message[:200], "Live Translate: không bật được")
                        except Exception:
                            pass
                time.sleep(0.2)
            icon.stop()

        threading.Thread(target=watch, name="tray-watch", daemon=True).start()
        try:
            icon.run()
        except Exception as e:   # noqa: BLE001
            log("WARN", f"khay hệ thống lỗi: {e}")

    threading.Thread(target=run, name="tray", daemon=True).start()


def start_http(app, port: int) -> None:
    """Cổng điều khiển cục bộ cho extension trình duyệt (chỉ nghe ở 127.0.0.1).

      GET  /status                 -> {"state": "off|starting|on|error", "message": "...",
                                       "sync": {"enabled": bool, "delay": giây, "active": bool}}
      POST /toggle | /on | /off    -> như trên, sau khi ra lệnh
      POST /sync/beat              -> extension báo đang giữ trễ hình 1 video (mỗi giây); app khớp tiếng theo
      POST /sync/on | /sync/off    -> cho phép / không cho phép khớp hình

    Chỉ nhận yêu cầu có header `X-Live-Translate: 1` và không đến từ trang web (Origin http/https): trang web
    không tự gắn được header này mà không bị trình duyệt chặn, nên không trang nào bật / tắt hộ được.
    """
    if not port:
        return
    import json
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, obj: dict) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _allowed(self) -> bool:
            origin = self.headers.get("Origin", "")
            return self.headers.get("X-Live-Translate") == "1" and not origin.startswith(("http://", "https://"))

        def _status(self) -> dict:
            return {"state": app.state, "message": app.message, "original_volume": app.original_volume,
                    "sync": {"enabled": app.sync_enabled, "delay": app.sync_delay(), "active": app.sync_on}}

        def do_GET(self) -> None:
            if not self._allowed():
                return self._send(403, {"error": "forbidden"})
            if self.path == "/status":
                return self._send(200, self._status())
            self._send(404, {"error": "not found"})

        def do_POST(self) -> None:
            if not self._allowed():
                return self._send(403, {"error": "forbidden"})
            on = app.state in ("on", "starting")
            if self.path == "/sync/beat":
                app.sync_heartbeat()
                return self._send(200, self._status())
            if self.path in ("/sync/on", "/sync/off"):
                app.set_sync_enabled(self.path == "/sync/on")
                return self._send(200, self._status())
            if self.path == "/toggle" or (self.path == "/on" and not on) or (self.path == "/off" and on):
                app.toggle()
                time.sleep(0.15)             # chờ chế độ kịp đổi để trả về trạng thái mới
            elif self.path not in ("/on", "/off"):
                return self._send(404, {"error": "not found"})
            self._send(200, self._status())

        def log_message(self, *args) -> None:
            pass

    try:
        srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError as e:
        log("WARN", f"không mở được cổng điều khiển {port} (extension sẽ không bấm được): {e}")
        return
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, name="http", daemon=True).start()
    log("CTL", f"cổng điều khiển cho extension: http://127.0.0.1:{port}")
