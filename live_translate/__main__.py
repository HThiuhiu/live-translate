"""Live Translate EN -> VI.

  python -m live_translate            chạy trong terminal, bật dịch ngay (mặc định)
  python -m live_translate tray       chạy nền: nút nổi + khay hệ thống, bấm mới dịch
  python -m live_translate devices    liệt kê thiết bị âm thanh
  python -m live_translate doctor     kiểm tra mọi thứ đã sẵn sàng chưa
  python -m live_translate bench --wav a.wav [--out b.wav]   chạy thử bằng file, đo trễ
  python -m live_translate route --restore | --status       trả loa mặc định / xem trạng thái
  python -m live_translate engine start|stop|status         máy chủ trên máy GPU
"""
from __future__ import annotations

import argparse
import sys
import threading
import time

from . import config as config_mod
from .log import log


def _utf8() -> None:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _needs_engine(cfg) -> bool:
    return "engine" in cfg.mt.backends or "engine" in cfg.tts.backends


def _connect_engine(cfg):
    """Nối tới máy chủ model (máy này hoặc máy GPU, theo engine.mode). Trả về (đường nối, trạng thái máy chủ)."""
    from .remote.link import LOCAL, Link
    link = Link(cfg)
    st = link.connect(need_asr=cfg.asr.backend != "local")
    log("CPU" if link.mode == LOCAL else "GPU", link.describe())
    return link, st


def _load_models(cfg, engine_status=None, url=None):
    from .asr import recognizer
    from .asr.vad import SileroVad
    log("ASR", "đang nạp bộ nhận giọng ...")
    t = time.time()
    rec, where = recognizer.build(cfg, engine_status, url)
    if where == "máy GPU":
        cfg.asr.decode_interval = cfg.asr.remote_interval
    if engine_status and engine_status.get("local"):
        cfg.tts.prebuffer_ms = cfg.local.prebuffer_ms
        cfg.asr.context_keep = cfg.local.context_keep
    vad = SileroVad()
    log("ASR", f"sẵn sàng sau {time.time() - t:.1f}s: Parakeet chạy ở {where}, giải mã mỗi {cfg.asr.decode_interval}s")
    return rec, vad


def _on_console_close(fn) -> None:
    """Đóng cửa sổ console / tắt máy: vẫn kịp trả loa mặc định."""
    import ctypes
    HandlerRoutine = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)

    def handler(event):
        if event in (2, 5, 6):       # CLOSE, LOGOFF, SHUTDOWN
            fn()
        return 0

    _on_console_close.ref = HandlerRoutine(handler)   # giữ tham chiếu
    ctypes.windll.kernel32.SetConsoleCtrlHandler(_on_console_close.ref, 1)


# ---------------------------------------------------------------------------- run
def cmd_run(cfg, args) -> int:
    """Chạy trong terminal, bật dịch ngay. Ctrl+C để thoát."""
    from . import control
    from .app import App
    app = App(cfg)
    app.start()
    _on_console_close(app.shutdown)
    if not app.turn_on():
        app.shutdown()
        return 1
    control.start_hotkey(cfg.control.hotkey_toggle, app.toggle, app.stop)
    control.start_http(app, cfg.control.http_port)
    if cfg.control.tray:
        control.start_tray(app)
    log("RUN", "Sẵn sàng. Mở video / audio tiếng Anh. Ctrl+Alt+T bật / tắt dịch. Ctrl+C để thoát.")
    t_end = time.time() + args.duration if getattr(args, "duration", 0) else None
    try:
        while not app.stop.wait(0.5):
            if t_end and time.time() >= t_end:
                log("RUN", f"hết {args.duration}s chạy thử, tự dừng")
                break
    except KeyboardInterrupt:
        pass
    finally:
        app.shutdown()
    return 0


def _single_instance() -> bool:
    """Chỉ cho 1 bản chạy nền (bấm lối tắt 2 lần / tự chạy cùng Windows không sinh 2 bản tranh nhau loa)."""
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _single_instance.handle = k32.CreateMutexW(None, False, r"Local\LiveTranslateENVI")
    return ctypes.get_last_error() != 183          # ERROR_ALREADY_EXISTS


def cmd_tray(cfg, args) -> int:
    """Chạy nền như 1 tiện ích: nút nổi + khay hệ thống + phím tắt. Mặc định TẮT, bấm nút mới dịch."""
    from pathlib import Path

    from . import control, ui
    from .app import App
    if not _single_instance():
        return 0
    if sys.stdout is None or not sys.stdout.isatty():      # pythonw: không có terminal -> ghi log ra file
        d = Path(cfg.log_dir)
        d.mkdir(parents=True, exist_ok=True)
        f = d / "app.log"
        if f.exists() and f.stat().st_size > 2_000_000:
            f.replace(d / "app.old.log")
        sys.stdout = sys.stderr = open(f, "a", encoding="utf-8", buffering=1)
    app = App(cfg)
    app.start()
    btn = None
    if cfg.control.floating_button:
        btn = ui.FloatingButton(app)
        app.ask_password = btn.ask_password
    else:
        app.ask_password = ui.ask_password_standalone
    control.start_hotkey(cfg.control.hotkey_toggle, app.toggle, app.stop)
    control.start_http(app, cfg.control.http_port)
    if cfg.control.tray:
        control.start_tray(app)
    log("RUN", "chạy nền. Bấm nút VI / biểu tượng khay / Ctrl+Alt+T để bật dịch.")
    if args.on or cfg.control.start_on:
        app.toggle()
    if args.duration:
        threading.Timer(args.duration, app.request_quit).start()
    try:
        if btn is not None:
            btn.run()
        else:
            app.stop.wait()
    except KeyboardInterrupt:
        pass
    finally:
        app.shutdown()
    return 0


# ---------------------------------------------------------------------------- bench
def cmd_bench(cfg, args) -> int:
    """Đưa 1 file WAV tiếng Anh vào thay cho thu âm, chạy đúng nhịp thật, đo trễ. Không đụng thiết bị âm thanh."""
    from . import mt, tts
    from .audio.io import FileCapture, WavSink
    from .audio.mixer import Mixer
    from .metrics import Metrics
    from .pipeline import Pipeline

    if args.mode:
        cfg.engine.mode = args.mode
    link, est = _connect_engine(cfg) if _needs_engine(cfg) else (None, None)
    url = link.url if link is not None else None
    rec, vad = _load_models(cfg, est, url)
    sr = 48000
    mixer = Mixer(sr, 2, cfg.audio.original_volume, cfg.audio.duck, cfg.audio.tts_volume)
    sink = WavSink(mixer, args.out)
    metrics = Metrics(cfg.log_dir)
    pipe = Pipeline(cfg, mixer, rec, vad, mt.build(cfg, url), tts.build(cfg, url), metrics)
    cap = FileCapture(args.wav, sr, int(sr * cfg.audio.block_ms / 1000), pipe.on_block)
    if args.sync:
        auto = cfg.sync.delay_local if est and est.get("local") else cfg.sync.delay
        pipe.set_sync(auto if args.sync < 0 else args.sync)
        log("RUN", f"khớp hình: hẹn phát {pipe.sync_delay:.1f}s sau lúc câu gốc bắt đầu")
    usage: list[tuple[float, float]] = []
    watching = threading.Event()
    if link is not None and link.local is not None and link.local.proc is not None:
        def watch() -> None:            # model chạy trên máy này: đo luôn nó tốn bao nhiêu CPU / RAM (cả cây tiến trình)
            import psutil
            seen: dict[int, psutil.Process] = {}
            n = psutil.cpu_count()
            while not watching.wait(1.0):
                cpu = ram = 0.0
                for p in link.local.tree():
                    try:
                        if p.pid not in seen:
                            seen[p.pid] = p
                            p.cpu_percent(None)          # lần đầu chỉ để mồi
                            continue
                        cpu += seen[p.pid].cpu_percent(None)
                        ram += seen[p.pid].memory_info().rss
                    except psutil.Error:
                        pass
                if ram:
                    usage.append((cpu / n, ram / 2 ** 20))
        threading.Thread(target=watch, name="usage", daemon=True).start()
    sink.start()
    pipe.start()
    cap.start()
    try:
        cap.done.wait()
        t0 = time.time()
        time.sleep(1.5)
        while not pipe.idle() and time.time() - t0 < 30:
            time.sleep(0.2)
        time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        watching.set()
        cap.stop()
        pipe.stop()
        sink.stop()
        if link is not None:
            link.stop()
    if usage:
        cpu = sorted(u[0] for u in usage)
        log("SUM", f"máy chủ model tại chỗ: CPU trung bình {sum(cpu) / len(cpu):.0f} % cả máy, đỉnh {cpu[-1]:.0f} % | "
                   f"RAM {max(u[1] for u in usage):.0f} MB")
    d = pipe.transcriber.decode_ms
    if d:
        log("SUM", f"giải mã ASR: {len(d)} lần gần nhất, trung vị {sorted(d)[len(d) // 2]} ms, lớn nhất {max(d)} ms"
                   f" | thử lại vì nghi ra rỗng: {pipe.transcriber.retries}")
    log("SUM", "\n" + metrics.summary())
    if args.out:
        log("SUM", f"âm thanh trộn (gốc + dịch): {args.out}")
    metrics.close()
    return 0


# ---------------------------------------------------------------------------- lệnh phụ
def cmd_devices(cfg, args) -> int:
    from .audio import devices
    print(devices.list_devices())
    return 0


def cmd_route(cfg, args) -> int:
    from .audio import devices
    if args.restore:
        name = devices.Router.restore_if_stale() or devices.park_cable(cfg.audio.hide_cable_when_off)
        print(f"đã trả loa mặc định về: {name}" if name
              else f"không có gì phải trả. Loa mặc định: {devices.default_render().name}")
    else:
        print(devices.list_devices())
    return 0


def cmd_serve(cfg, args) -> int:
    """Máy chủ model tại chỗ (app tự gọi lệnh này ở tiến trình con; cũng chạy tay được để xem log)."""
    from . import local_engine
    return local_engine.serve(cfg, args.port, args.parent)


def cmd_engine(cfg, args) -> int:
    from .remote import engine
    from .remote.tunnel import Tunnel
    if not cfg.engine.ssh_host:
        print("Chưa khai máy GPU (engine.ssh_host). Lệnh này chỉ dùng cho máy GPU; model tại chỗ thì app tự bật.")
        return 1
    tunnel = Tunnel(cfg.engine)
    if args.action == "stop":
        print(tunnel.exec("bash ~/live_translate/stop.sh").strip())
        return 0
    if args.action == "start":
        st = engine.ensure(cfg.engine, tunnel)
    else:
        tunnel.start()
        st = engine.health(cfg.engine.url)
    print(st if st else "máy chủ chưa chạy (dùng: engine start)")
    tunnel.stop()
    return 0


def cmd_doctor(cfg, args) -> int:
    from .audio import devices
    ok = True

    def check(name: str, good: bool, detail: str = "") -> None:
        nonlocal ok
        ok = ok and good
        print(f"  [{'OK' if good else '!!'}] {name}" + (f": {detail}" if detail else ""))

    print("Kiểm tra:")
    from .audio import tap
    from .audio.session import resolve_capture
    from .remote.link import LOCAL, Link
    from .winperf import perf_cores
    # ---- thu tiếng máy
    why = tap.available()
    try:
        spec = resolve_capture(cfg.audio.capture)
        how = {"tap": "thu theo từng app, không cần driver"}.get(spec, f"qua '{spec}'")
        check("Thu tiếng của máy", True, how)
    except RuntimeError as e:
        spec = ""
        check("Thu tiếng của máy", False, str(e))
    if spec and spec != "tap":
        cable = devices.find_render(cfg.audio.cable_render, include_disabled=True)
        hidden = cable is not None and devices.find_render(cfg.audio.cable_render) is None
        check("VB-Cable", cable is not None,
              (cable.name + (" (đang ẩn vì app không dịch: đúng)" if hidden else "")) if cable
              else "chưa cài: scripts/install-vbcable.ps1")
        if why:
            print(f"       (thu theo app không dùng được: {why})")
    cur = devices.default_render()
    check("Loa mặc định là loa thật", not devices.is_cable(cur), cur.name)
    # ---- model
    link = Link(cfg)
    want = link.wanted()
    print(f"  Nơi chạy model (engine.mode = {cfg.engine.mode}): {'máy này' if want == LOCAL else 'máy GPU ' + cfg.engine.ssh_host}")
    if want == LOCAL:
        import importlib.util
        for mod, pkg, what in (("onnx_asr", "onnx-asr", "nhận giọng"), ("ctranslate2", "ctranslate2", "dịch"),
                               ("sentencepiece", "sentencepiece", "dịch"), ("vieneu", "vieneu", "đọc")):
            check(f"Gói cho khâu {what}: {pkg}", importlib.util.find_spec(mod) is not None,
                  "" if importlib.util.find_spec(mod) else "chạy: scripts\\install.ps1 (hoặc pip install -e .[local] rồi pip install --no-deps vieneu)")
        p = perf_cores()
        check("CPU", p >= 4, f"{p} nhân mạnh" + ("" if p >= 6 else " (dưới 6: bộ đọc có thể không kịp thời gian thực; xem README mục máy yếu)"))
        try:
            from huggingface_hub import try_to_load_from_cache
            for repo, f, what, size in (("istupakov/parakeet-tdt-0.6b-v2-onnx", "vocab.txt", "nhận giọng", "~650 MB"),
                                        ("quickmt/quickmt-en-vi", "model.bin", "dịch", "~400 MB")):
                hit = isinstance(try_to_load_from_cache(repo, f), str)
                print(f"  [{'OK' if hit else '..'}] Model {what} {'đã tải' if hit else 'chưa tải: sẽ tự tải ở lần bật đầu (' + size + ')'}")
        except Exception as e:   # noqa: BLE001
            print(f"  [..] không xem được kho model: {e}")
    else:
        try:
            st = link.connect(need_asr=cfg.asr.backend != "local")
            where = "máy này (máy GPU không tới được)" if link.mode == LOCAL else cfg.engine.url
            check("Máy chủ model (dịch + đọc)", True, where)
            check("Máy chủ model (nhận giọng)", bool(st.get("asr", {}).get("ok")), "")
        except Exception as e:   # noqa: BLE001
            check("Máy chủ model", False, str(e))
        finally:
            link.stop()
    print("=> Sẵn sàng." if ok else "=> Còn việc phải làm (dòng có !!).")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    _utf8()
    ap = argparse.ArgumentParser(prog="live_translate", description="Âm thanh tiếng Anh trên máy -> tiếng Việt trong tai nghe")
    ap.add_argument("--config", help="file TOML (mặc định: config.toml rồi config.local.toml)")
    sub = ap.add_subparsers(dest="cmd")
    rn = sub.add_parser("run")
    rn.add_argument("--duration", type=float, default=0, help="tự dừng sau N giây (để chạy thử)")
    tr = sub.add_parser("tray")
    tr.add_argument("--on", action="store_true", help="vừa mở đã bật dịch")
    tr.add_argument("--duration", type=float, default=0, help="tự thoát sau N giây (để chạy thử)")
    sub.add_parser("devices")
    sub.add_parser("doctor")
    b = sub.add_parser("bench")
    b.add_argument("--wav", required=True)
    b.add_argument("--out")
    b.add_argument("--sync", type=float, nargs="?", const=-1.0, default=0.0,
                   help="đo chế độ khớp hình với độ trễ N giây (bỏ N = lấy sync.delay)")
    b.add_argument("--mode", choices=["local", "remote", "auto"], help="chạy model ở đâu (ghi đè engine.mode)")
    sv = sub.add_parser("serve", help="máy chủ model tại chỗ (app tự gọi)")
    sv.add_argument("--port", type=int, default=0)
    sv.add_argument("--parent", type=int, default=0, help="PID của app: app chết thì máy chủ này tự thoát")
    r = sub.add_parser("route")
    r.add_argument("--restore", action="store_true")
    r.add_argument("--status", action="store_true")
    e = sub.add_parser("engine")
    e.add_argument("action", choices=["start", "stop", "status"])
    args = ap.parse_args(argv)
    cfg = config_mod.load(args.config)
    fn = {"run": cmd_run, "tray": cmd_tray, "devices": cmd_devices, "doctor": cmd_doctor, "bench": cmd_bench,
          "route": cmd_route, "engine": cmd_engine, "serve": cmd_serve, None: cmd_run}[args.cmd]
    return fn(cfg, args)


if __name__ == "__main__":
    sys.exit(main())
