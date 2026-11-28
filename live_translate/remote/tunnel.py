"""Đường hầm SSH tới máy GPU: cổng 127.0.0.1:<local> trên laptop -> 127.0.0.1:<remote> trên máy GPU.

Hai cách đăng nhập:
- key:      dùng ssh.exe + khoá SSH (nên dùng; không cần mật khẩu).
- password: dùng paramiko, mật khẩu CHỈ đọc từ biến môi trường (mặc định GPU_SSH_PASS), không lưu ra file.
`auto` = có mật khẩu trong biến môi trường thì dùng luôn; không thì thử khoá; không được nữa thì hỏi mật khẩu.
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
from urllib.parse import urlparse

from ..config import EngineCfg
from ..log import log


class TunnelError(RuntimeError):
    pass


def _port_open(port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


class Tunnel:
    def __init__(self, cfg: EngineCfg, ask=None):
        self.cfg = cfg
        self.ask = ask                     # hàm hỏi mật khẩu (app chạy nền dùng hộp thoại); None = hỏi ở terminal
        self.local_port = urlparse(cfg.url).port or 80
        self.mode = cfg.tunnel
        self._proc: subprocess.Popen | None = None
        self._client = None
        self._lock = threading.Lock()
        self._asked: str | None = None     # mật khẩu người dùng gõ tay, chỉ nằm trong bộ nhớ

    # ------------------------------------------------------------ chung
    def _ssh_base(self) -> list[str]:
        c = self.cfg
        return ["ssh", "-p", str(c.ssh_port), "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
                "-o", "StrictHostKeyChecking=accept-new", "-o", "ServerAliveInterval=15",
                "-o", "ServerAliveCountMax=3", f"{c.ssh_user}@{c.ssh_host}"]

    def _key_works(self) -> bool:
        try:
            r = subprocess.run(self._ssh_base() + ["true"], capture_output=True, timeout=15,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return r.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def start(self) -> None:
        if self.mode == "off":
            return
        if self._proc is not None and self._proc.poll() is None:
            return                                   # đường hầm của chính mình còn sống
        if _port_open(self.local_port):
            log("NET", f"cổng {self.local_port} đã mở sẵn (đường hầm có từ trước), dùng luôn")
            self.mode = "external"
            return
        mode = self.mode
        if mode == "auto":
            # Đã có mật khẩu (biến môi trường / vừa gõ) thì dùng luôn, khỏi mất vài giây thử khoá.
            has_pw = bool(os.environ.get(self.cfg.password_env) or self._asked)
            mode = "password" if has_pw or not self._key_works() else "key"
        if mode == "key":
            self._start_key()
        else:
            self._start_password()
        self.mode = mode
        for _ in range(40):
            if _port_open(self.local_port):
                log("NET", f"đường hầm SSH ({mode}) tới {self.cfg.ssh_host} đã thông")
                return
            time.sleep(0.1)
        raise TunnelError("mở đường hầm rồi nhưng cổng cục bộ không lên")

    def alive(self) -> bool:
        if self.mode in ("off", "external"):
            return True
        return self._proc is not None and self._proc.poll() is None

    def restart(self) -> None:
        self.stop()
        self.mode = self.cfg.tunnel
        self.start()

    def stop(self) -> None:
        if self._proc is not None:
            self._proc.terminate()
            self._proc = None
        if self._client is not None:
            self._client.close()
            self._client = None

    def exec(self, cmd: str, timeout: float = 60) -> str:
        """Chạy 1 lệnh trên máy GPU (vd bật máy chủ)."""
        if self._client is None and (self.mode == "key" or self._key_works()):
            r = subprocess.run(self._ssh_base() + [cmd], capture_output=True, timeout=timeout,
                               encoding="utf-8", errors="replace",
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return (r.stdout or "") + (r.stderr or "")
        if self._client is None:
            self._client = self._connect_password()
        _, o, e = self._client.exec_command(cmd, timeout=timeout)
        return o.read().decode("utf-8", "replace") + e.read().decode("utf-8", "replace")

    # ------------------------------------------------------------ ssh.exe + khoá
    def _start_key(self) -> None:
        c = self.cfg
        cmd = self._ssh_base()
        cmd[1:1] = ["-N", "-o", "ExitOnForwardFailure=yes",
                    "-L", f"127.0.0.1:{self.local_port}:127.0.0.1:{c.remote_port}"]
        self._proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    # ------------------------------------------------------------ paramiko + mật khẩu (biến môi trường)
    def _connect_password(self):
        import logging

        import paramiko
        logging.getLogger("paramiko").setLevel(logging.CRITICAL)   # lỗi kênh đã được log ở Handler
        c = self.cfg
        pw = os.environ.get(c.password_env) or self._asked
        prompt = f"Mật khẩu SSH của {c.ssh_user}@{c.ssh_host} (chỉ giữ trong phiên này): "
        if not pw and self.ask is not None:
            pw = self._asked = self.ask(prompt) or None
        elif not pw and sys.stdin is not None and sys.stdin.isatty():
            import getpass
            pw = self._asked = getpass.getpass(prompt)
        if not pw:
            raise TunnelError(
                f"Chưa đăng nhập được máy GPU: không có khoá SSH hợp lệ và biến môi trường {c.password_env} trống. "
                f"Cách 1 (nên): thêm khoá SSH vào máy GPU. Cách 2: đặt biến môi trường {c.password_env}.")
        cl = paramiko.SSHClient()
        cl.load_system_host_keys()
        cl.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            cl.connect(c.ssh_host, port=c.ssh_port, username=c.ssh_user, password=pw, timeout=15,
                       look_for_keys=False, allow_agent=False)
        except paramiko.AuthenticationException:
            self._asked = None                       # lần sau hỏi lại
            raise TunnelError("sai mật khẩu SSH máy GPU") from None
        cl.get_transport().set_keepalive(15)
        return cl

    def _start_password(self) -> None:
        """Chuyển tiếp cổng chạy ở TIẾN TRÌNH CON (xem forwarder.py) để không tranh CPU với khâu nhận giọng."""
        c = self.cfg
        pw = os.environ.get(c.password_env) or self._asked
        if not pw:
            self._client = self._connect_password()      # hỏi mật khẩu / báo lỗi rõ ràng
            pw = os.environ.get(c.password_env) or self._asked
        env = dict(os.environ)
        env[c.password_env] = pw
        self._proc = subprocess.Popen(
            [sys.executable, "-m", "live_translate.remote.forwarder", c.ssh_host, str(c.ssh_port), c.ssh_user,
             str(self.local_port), str(c.remote_port), c.password_env],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        line = self._proc.stdout.readline().strip()
        if not line.startswith("FORWARDER_READY"):
            raise TunnelError(f"không mở được đường hầm: {line or 'tiến trình con thoát sớm'}")
