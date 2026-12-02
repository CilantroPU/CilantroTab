"""带测速与断点续传的下载器。

规则：起步宽限 GRACE 秒不判定；之后若最近 WINDOW 秒的平均速度低于
MIN_SPEED，抛 TooSlowError，由调用方切换到下一个下载源（已下载的 .part
保留，换源后断点续传）。调用方应保证最后一个源不再测速（再慢也下完）。
"""
from __future__ import annotations

import time
import urllib.request
from pathlib import Path

MIN_SPEED = 100 * 1024  # 100 KB/s
WINDOW = 5.0            # 测速观察窗（秒）
GRACE = 5.0             # 起步宽限（秒）
_CHUNK = 1 << 15  # 32KB 小块：测速采样更密，慢源能更快被判定


class TooSlowError(IOError):
    """速度持续过低，调用方应切换下载源。"""


def download(url: str, part: Path, total_expected: int = 0, on_progress=None, *,
             check_speed: bool = True, timeout: int = 30,
             ua: str = "CilantroTab") -> int:
    """下载 url 到 part（支持 Range 断点续传），返回总字节数。

    on_progress(received, total, speed_bps) 在每块数据后回调。
    """
    part = Path(part)
    received = part.stat().st_size if part.is_file() else 0
    if total_expected and received > total_expected:
        part.unlink()
        received = 0
    headers = {"User-Agent": ua}
    if received:
        headers["Range"] = f"bytes={received}-"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if received and getattr(resp, "status", 200) != 206:
            received = 0
        total = total_expected or (received + int(resp.headers.get("Content-Length") or 0))
        mode = "ab" if received else "wb"
        start = time.monotonic()
        samples: list[tuple[float, int]] = [(start, received)]
        if on_progress:
            on_progress(received, total, 0)
        with open(part, mode) as f:
            while True:
                chunk = resp.read(_CHUNK)
                if not chunk:
                    break
                f.write(chunk)
                received += len(chunk)
                now = time.monotonic()
                samples.append((now, received))
                cutoff = now - WINDOW
                while len(samples) > 2 and samples[1][0] < cutoff:
                    samples.pop(0)
                t0, b0 = samples[0]
                span = now - t0
                speed = int((received - b0) / span) if span > 0.2 else 0
                if on_progress:
                    on_progress(received, total, speed)
                if (check_speed and now - start > GRACE and span >= WINDOW * 0.9
                        and speed < MIN_SPEED):
                    raise TooSlowError(f"速度过慢（约 {speed // 1024} KB/s）")
    if total_expected and received != total_expected:
        raise IOError(f"下载不完整：{received}/{total_expected} 字节")
    return received
