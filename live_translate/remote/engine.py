"""Máy chủ dịch + đọc trên máy GPU: kiểm tra, tự bật nếu chưa chạy."""
from __future__ import annotations

import time

import requests

from ..config import EngineCfg
from ..log import log
from .tunnel import Tunnel


def health(url: str, timeout: float = 2.0) -> dict | None:
    try:
        r = requests.get(url + "/v1/engine", timeout=timeout)
        if r.status_code == 200:
            return r.json()
    except requests.RequestException:
        pass
    return None


def _ready(st: dict | None, need_asr: bool) -> bool:
    return bool(st and st.get("mt", {}).get("ok") and (not need_asr or st.get("asr", {}).get("ok")))


def ensure(cfg: EngineCfg, tunnel: Tunnel, wait: float = 150.0, need_asr: bool = True) -> dict:
    """Mở đường hầm, bật máy chủ nếu cần, chờ tới khi sẵn sàng. Trả về trạng thái.

    Phần nhận giọng nạp model lâu hơn phần dịch + đọc: chờ thêm tối đa 60 s; quá thì vẫn chạy
    (app sẽ nhận giọng bằng CPU laptop)."""
    tunnel.start()
    st = health(cfg.url)
    if _ready(st, need_asr):
        return st
    if not (st and st.get("mt", {}).get("ok")):
        log("GPU", "máy chủ trên máy GPU chưa chạy, đang bật (~1 phút để nạp model) ...")
    out = tunnel.exec("bash ~/live_translate/start.sh").strip()
    log("GPU", f"start.sh: {out[-200:] or '(không có gì in ra)'}")
    t0 = time.time()
    t_mt = None
    while time.time() - t0 < wait:
        st = health(cfg.url)
        if _ready(st, need_asr):
            return st
        if st and st.get("mt", {}).get("error"):
            raise RuntimeError(f"máy chủ lên nhưng model dịch lỗi: {st['mt']['error']}")
        if st and st.get("mt", {}).get("ok"):
            t_mt = t_mt or time.time()
            if time.time() - t_mt > 60:
                log("GPU", "phần nhận giọng trên máy GPU chưa lên (xem ~/live_translate/asr.log); tạm dùng CPU laptop")
                return st
        time.sleep(1.5)
    raise RuntimeError("máy chủ GPU không lên trong thời gian chờ. Xem ~/live_translate/engine.log trên máy GPU.")
