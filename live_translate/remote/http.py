"""Gửi yêu cầu tới máy chủ GPU qua kết nối giữ sẵn (keep-alive)."""
from __future__ import annotations

import requests


def post(session: requests.Session, url: str, **kw) -> requests.Response:
    """POST; lỗi kết nối thì gửi lại đúng 1 lần.

    Máy chủ đóng kết nối đã im quá 5 giây. Nếu nó đóng đúng lúc ta gửi (người nói vừa im vài giây rồi nói tiếp),
    yêu cầu chết với ConnectionError dù máy chủ vẫn khoẻ; gửi lại thì requests mở kết nối mới và xong."""
    try:
        return session.post(url, **kw)
    except requests.ConnectionError:
        return session.post(url, **kw)
