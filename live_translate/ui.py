"""Nút nổi trên màn hình: bấm để BẬT / TẮT dịch (giống nút của 1 extension, nhưng dùng cho mọi ứng dụng).

- Bấm trái: bật / tắt. Kéo: dời nút (vị trí được nhớ). Bấm phải: chỉnh tiếng gốc, ẩn nút, thoát.
- Màu: xám = tắt (nghe bình thường), vàng = đang bật, xanh = đang dịch, đỏ = lỗi (rê chuột / bấm phải để xem).
- Cũng lo hộp hỏi mật khẩu SSH khi app chạy nền không có terminal.

Tk phải chạy ở thread chính; các thread khác gửi yêu cầu qua hàng đợi.
"""
from __future__ import annotations

import json
import os
import queue
import threading
from pathlib import Path

UI_FILE = Path(os.environ.get("LOCALAPPDATA", ".")) / "live-translate" / "ui.json"
LOOK = {"off": ("#5f6368", "VI  TẮT"), "starting": ("#e69500", "VI  ..."),
        "on": ("#0f9d58", "VI  BẬT"), "error": ("#d93025", "VI  LỖI")}


def _dpi_aware() -> None:
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


def ask_password_standalone(prompt: str) -> str | None:
    """Hộp hỏi mật khẩu khi không có nút nổi (tạo cửa sổ Tk tạm trong thread gọi)."""
    import tkinter as tk
    from tkinter import simpledialog
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        return simpledialog.askstring("Live Translate", prompt, show="*", parent=root)
    finally:
        root.destroy()


class FloatingButton:
    def __init__(self, app, visible: bool = True):
        import tkinter as tk
        _dpi_aware()
        self.app = app
        self.tk = tk
        self.requests: queue.Queue = queue.Queue()
        self.root = r = tk.Tk()
        r.title("Live Translate")
        r.overrideredirect(True)
        r.attributes("-topmost", True)
        r.attributes("-alpha", 0.92)
        self.label = tk.Label(r, text="", fg="white", font=("Segoe UI", 10, "bold"), padx=14, pady=6, cursor="hand2")
        self.label.pack()
        self._state = None
        self._drag = None
        self._moved = False
        self.label.bind("<ButtonPress-1>", self._press)
        self.label.bind("<B1-Motion>", self._motion)
        self.label.bind("<ButtonRelease-1>", self._release)
        self.label.bind("<Button-3>", self._menu)
        self._paint()
        r.update_idletasks()
        x, y = self._load_pos()
        r.geometry(f"+{x}+{y}")
        if not visible:
            r.withdraw()

    # ------------------------------------------------------------------ vị trí
    def _load_pos(self) -> tuple[int, int]:
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w, h = self.root.winfo_width(), self.root.winfo_height()
        try:
            d = json.loads(UI_FILE.read_text(encoding="utf-8"))
            x, y = int(d["x"]), int(d["y"])
            if 0 <= x <= sw - w and 0 <= y <= sh - h:
                return x, y
        except Exception:
            pass
        return sw - w - 24, sh - h - 96            # mặc định: góc dưới phải, trên thanh tác vụ

    def _save_pos(self) -> None:
        try:
            UI_FILE.parent.mkdir(parents=True, exist_ok=True)
            UI_FILE.write_text(json.dumps({"x": self.root.winfo_x(), "y": self.root.winfo_y()}), encoding="utf-8")
        except OSError:
            pass

    # ------------------------------------------------------------------ chuột
    def _press(self, e) -> None:
        self._drag = (e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y(), e.x_root, e.y_root)
        self._moved = False

    def _motion(self, e) -> None:
        if self._drag is None:
            return
        dx, dy, x0, y0 = self._drag
        if abs(e.x_root - x0) > 4 or abs(e.y_root - y0) > 4:
            self._moved = True
        if self._moved:
            self.root.geometry(f"+{e.x_root - dx}+{e.y_root - dy}")

    def _release(self, e) -> None:
        if self._moved:
            self._save_pos()
        else:
            self.app.toggle()
        self._drag = None

    def _menu(self, e) -> None:
        tk = self.tk
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label=self.app.message[:90], state="disabled")
        m.add_separator()
        on = self.app.state in ("on", "starting")
        m.add_command(label="Tắt dịch (nghe bình thường)" if on else "Bật dịch sang tiếng Việt", command=self.app.toggle)
        sub = tk.Menu(m, tearoff=0)
        for v in (0.0, 0.1, 0.2, 0.35, 0.5):
            mark = "●  " if abs(self.app.original_volume - v) < 0.01 else "     "
            sub.add_command(label=f"{mark}{int(v * 100)} %", command=lambda v=v: self.app.set_original_volume(v))
        m.add_cascade(label="Tiếng gốc khi đang dịch", menu=sub)
        mark = "✓  " if self.app.sync_enabled else "     "
        m.add_command(label=f"{mark}Khớp hình video (cần extension trình duyệt)",
                      command=lambda: self.app.set_sync_enabled(not self.app.sync_enabled))
        m.add_command(label="Ẩn nút này (vẫn dùng khay hoặc Ctrl+Alt+T)", command=self.root.withdraw)
        m.add_separator()
        m.add_command(label="Thoát Live Translate", command=self.app.request_quit)
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    # ------------------------------------------------------------------ vòng lặp
    def _paint(self) -> None:
        if self.app.state != self._state:
            self._state = self.app.state
            color, text = LOOK.get(self._state, LOOK["off"])
            self.label.configure(text=text, bg=color)
            self.root.configure(bg=color)

    def _tick(self) -> None:
        if self.app.stop.is_set():
            self.root.destroy()
            return
        self._paint()
        try:
            while True:
                fn = self.requests.get_nowait()
                fn()
        except queue.Empty:
            pass
        self.root.attributes("-topmost", True)       # giữ nút nổi trên cả video toàn màn hình
        self.root.after(200, self._tick)

    def ask_password(self, prompt: str) -> str | None:
        """Gọi từ thread khác: mở hộp nhập mật khẩu ở thread chính, chờ kết quả."""
        from tkinter import simpledialog
        done = threading.Event()
        box: dict = {}

        def show() -> None:
            try:
                box["v"] = simpledialog.askstring("Live Translate", prompt, show="*", parent=self.root)
            finally:
                done.set()

        self.requests.put(show)
        done.wait(300)
        return box.get("v")

    def run(self) -> None:
        """Chặn tới khi app thoát."""
        self.root.after(200, self._tick)
        self.root.mainloop()
