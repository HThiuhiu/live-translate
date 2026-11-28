"""Tiến trình con: chuyển tiếp cổng qua SSH (paramiko, đăng nhập bằng mật khẩu trong biến môi trường).

Chạy tách tiến trình để không tranh GIL / CPU với khâu nhận giọng (đo thật: chạy chung thì yêu cầu dịch
thỉnh thoảng khựng 0.5-4 giây). Tự thoát khi tiến trình cha đóng stdin.

  python -m live_translate.remote.forwarder <host> <port> <user> <local_port> <remote_port> <password_env>
"""
from __future__ import annotations

import logging
import os
import select
import socket
import socketserver
import sys
import threading


def main() -> int:
    host, port, user, lport, rport, env = sys.argv[1:7]
    port, lport, rport = int(port), int(lport), int(rport)
    import paramiko
    logging.getLogger("paramiko").setLevel(logging.CRITICAL)
    lock = threading.Lock()
    state = {"client": None}

    def connect():
        cl = paramiko.SSHClient()
        cl.load_system_host_keys()
        cl.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        cl.connect(host, port=port, username=user, password=os.environ[env], timeout=15,
                   look_for_keys=False, allow_agent=False)
        cl.get_transport().set_keepalive(15)
        return cl

    def transport():
        with lock:
            cl = state["client"]
            tr = cl.get_transport() if cl else None
            if tr is None or not tr.is_active():
                state["client"] = connect()
                tr = state["client"].get_transport()
            return tr

    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            try:
                self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                chan = transport().open_channel("direct-tcpip", ("127.0.0.1", rport), self.request.getpeername())
            except Exception:   # noqa: BLE001  (máy chủ chưa lên / mạng rớt: đóng kết nối, bên gọi sẽ thử lại)
                return
            try:
                while True:
                    r, _, _ = select.select([self.request, chan], [], [], 60)
                    if self.request in r:
                        data = self.request.recv(65536)
                        if not data:
                            break
                        chan.sendall(data)
                    if chan in r:
                        data = chan.recv(65536)
                        if not data:
                            break
                        self.request.sendall(data)
            except OSError:
                pass
            finally:
                chan.close()

    class Server(socketserver.ThreadingTCPServer):
        daemon_threads = True
        allow_reuse_address = True

    try:
        transport()
    except Exception as e:   # noqa: BLE001
        print(f"FORWARDER_FAIL {type(e).__name__}: {e}", flush=True)
        return 2
    srv = Server(("127.0.0.1", lport), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print("FORWARDER_READY", flush=True)
    try:
        sys.stdin.read()          # cha thoát -> stdin đóng -> con thoát
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
