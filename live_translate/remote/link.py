"""Đường tới 3 model (nhận giọng, dịch, đọc): máy này, hoặc máy GPU qua đường hầm SSH. Cùng một giao thức HTTP.

`engine.mode`:
- local   chạy model ngay trên máy này (CPU). Không cần gì khác. App tự mở `live_translate serve` ở tiến trình con.
- remote  dùng máy GPU đã khai ở `[engine]` (nhanh hơn ~1 giây, máy này gần như không tốn CPU).
- auto    đã khai `engine.ssh_host` thì dùng máy GPU; không tới được máy GPU thì tự chuyển về máy này.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

from ..config import Config
from ..log import log
from . import engine as remote_engine

LOCAL, REMOTE = "local", "remote"


class LocalEngine:
    """Máy chủ model tại chỗ: tiến trình con của app, tự thoát khi app thoát."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.url = f"http://127.0.0.1:{cfg.local.port}"
        self.proc: subprocess.Popen | None = None
        self._log = None

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _spawn(self) -> None:
        d = Path(self.cfg.log_dir)
        d.mkdir(parents=True, exist_ok=True)
        self._log = open(d / "engine.log", "a", encoding="utf-8", buffering=1)
        base = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "live_translate"]
        if self.cfg.path:
            base += ["--config", self.cfg.path]
        cmd = base + ["serve", "--port", str(self.cfg.local.port), "--parent", str(os.getpid())]
        env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(cmd, stdout=self._log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     env=env, creationflags=flags)

    def ensure(self, wait: float = 1800.0) -> dict:
        """Bật (nếu chưa chạy) và chờ nạp xong model. Lần đầu phải tải ~2 GB nên cho chờ lâu."""
        st = remote_engine.health(self.url, timeout=1.0)
        if not (st and st.get("local")):
            if st is not None:
                raise RuntimeError(f"cổng {self.cfg.local.port} đang có chương trình khác dùng. Đổi `local.port` trong config.toml.")
            if not self.alive():
                log("CPU", "bật máy chủ model trên máy này (lần đầu tải ~2 GB model, các lần sau ~20 giây) ...")
                self._spawn()
        t0 = time.time()
        shown = ""
        while time.time() - t0 < wait:
            st = remote_engine.health(self.url, timeout=1.0)
            if st and st.get("local"):
                if st.get("loading") and st["loading"] != shown:
                    shown = st["loading"]
                    log("CPU", shown + " ...")
                if st.get("ready"):
                    bad = {k: st[k].get("error") for k in ("asr", "mt", "tts") if st[k].get("error")}
                    if bad:
                        raise RuntimeError("model chạy tại chỗ lỗi: " + "; ".join(f"{k}: {v}" for k, v in bad.items())
                                           + f". Xem {Path(self.cfg.log_dir) / 'engine.log'}. Thiếu gói thì cài: pip install -e .[local]")
                    return st
            elif self.proc is not None and self.proc.poll() is not None:
                raise RuntimeError(f"máy chủ model tại chỗ thoát ngay khi bật (mã {self.proc.returncode}). "
                                   f"Xem {Path(self.cfg.log_dir) / 'engine.log'}")
            time.sleep(0.5)
        raise RuntimeError("máy chủ model tại chỗ không lên trong thời gian chờ (mạng tải model quá chậm?)")

    def tree(self) -> list:
        """Tiến trình máy chủ model và mọi tiến trình con của nó (python.exe trong .venv chỉ là bộ khởi chạy)."""
        import psutil
        if self.proc is None or self.proc.poll() is not None:
            return []
        try:
            p = psutil.Process(self.proc.pid)
            return [p] + p.children(recursive=True)
        except psutil.Error:
            return []

    def stop(self) -> None:
        import psutil
        procs = self.tree()
        for p in reversed(procs):
            try:
                p.terminate()
            except psutil.Error:
                pass
        _, alive = psutil.wait_procs(procs, timeout=3)
        for p in alive:
            try:
                p.kill()
            except psutil.Error:
                pass
        self.proc = None
        if self._log is not None:
            self._log.close()
            self._log = None


class Link:
    def __init__(self, cfg: Config, ask: Callable[[str], str | None] | None = None):
        self.cfg = cfg
        self.ask = ask
        self.tunnel = None
        self.local: LocalEngine | None = None
        self.mode = ""                      # đang nối kiểu nào: local | remote
        self.url = ""
        self.status: dict | None = None

    def wanted(self) -> str:
        m = self.cfg.engine.mode
        if m in (LOCAL, REMOTE):
            return m
        return REMOTE if self.cfg.engine.ssh_host else LOCAL

    def connect(self, need_asr: bool = True) -> dict:
        """Bảo đảm có máy chủ model sẵn sàng. Trả về trạng thái của nó."""
        if self.wanted() == REMOTE:
            try:
                return self._remote(need_asr)
            except Exception as e:   # noqa: BLE001
                if self.cfg.engine.mode != "auto":
                    raise
                log("WARN", f"không dùng được máy GPU ({e}). Chuyển sang chạy model trên máy này.")
        return self._local()

    def _remote(self, need_asr: bool) -> dict:
        from .tunnel import Tunnel
        c = self.cfg.engine
        if self.tunnel is None:
            self.tunnel = Tunnel(c, ask=self.ask)
        elif not self.tunnel.alive():
            self.tunnel.stop()
            self.tunnel.mode = c.tunnel
        st = remote_engine.ensure(c, self.tunnel, need_asr=need_asr)
        self.mode, self.url, self.status = REMOTE, c.url, st
        return st

    def _local(self) -> dict:
        if self.local is None:
            self.local = LocalEngine(self.cfg)
        st = self.local.ensure()
        self.mode, self.url, self.status = LOCAL, self.local.url, st
        return st

    def describe(self) -> str:
        st = self.status or {}
        if self.mode == LOCAL:
            c = st.get("cpu", {})
            return (f"model chạy trên máy này: nhận giọng {st['asr'].get('model')}, dịch {st['mt'].get('model')}, "
                    f"đọc {st['tts'].get('backend')} | {c.get('perf_cores', '?')} nhân mạnh, luồng {c.get('threads')}")
        g = st.get("gpu", {})
        return (f"máy GPU sẵn sàng: đọc={st.get('tts', {}).get('backend')}, dịch={st.get('mt', {}).get('device')}, "
                f"nhận giọng={'có' if st.get('asr', {}).get('ok') else 'không'}, {g.get('name', '?')} còn trống {g.get('free_mb', '?')} MB")

    def broken(self) -> bool:
        """Đường đang dùng có bị đứt không (đường hầm rớt / máy chủ tại chỗ chết)."""
        if self.mode == REMOTE:
            return self.tunnel is not None and not self.tunnel.alive()
        if self.mode == LOCAL:
            return self.local is not None and self.local.proc is not None and not self.local.alive()
        return False

    def repair(self) -> None:
        if self.mode == REMOTE and self.tunnel is not None:
            self.tunnel.restart()
        elif self.mode == LOCAL and self.local is not None:
            self.local.ensure()

    def stop(self) -> None:
        if self.tunnel is not None:
            self.tunnel.stop()
            self.tunnel = None
        if self.local is not None:
            self.local.stop()
            self.local = None
        self.mode = ""
