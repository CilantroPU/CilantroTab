"""极简 CDP（Chrome DevTools Protocol）客户端：纯标准库实现 WebSocket。

只做导入导出需要的一件事：连上本机浏览器的调试口，调用 Storage.getCookies /
Storage.setCookies 抓取与注入 Cookie（跨机器迁移时档案里的 Cookie 可能解不开，
靠这一层把登录态以明文 JSON 形式带走/还原）。
"""
from __future__ import annotations

import base64
import http.client
import json
import os
import socket
import struct
import urllib.request


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = int(s.getsockname()[1])
    s.close()
    return port


def port_free(port: int) -> bool:
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def pick_port(want: int) -> int:
    """优先用 want（环境的固定端口）；为 0 或已被占用时随机分配一个空闲口。"""
    if want and 0 < want <= 65535 and port_free(want):
        return want
    return free_port()


class CdpError(RuntimeError):
    pass


class _Ws:
    """只够 CDP 用的 WebSocket 客户端（文本帧、自动拼分片、ping 回 pong）。"""

    def __init__(self, url: str, timeout: float = 10.0) -> None:
        # url 形如 ws://127.0.0.1:PORT/devtools/page/XXX
        rest = url[5:]
        hostport, _, path = rest.partition("/")
        host, _, port = hostport.partition(":")
        self.sock = socket.create_connection((host, int(port)), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise CdpError("WebSocket 握手失败")
            buf += chunk
        if b"101" not in buf.split(b"\r\n", 1)[0]:
            raise CdpError("WebSocket 握手被拒绝")
        self._buf = buf.split(b"\r\n\r\n", 1)[1]

    def _read_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise CdpError("连接已断开")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def send_text(self, text: str) -> None:
        data = text.encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        if len(data) < 126:
            header.append(0x80 | len(data))
        elif len(data) < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", len(data))
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", len(data))
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(bytes(header) + mask + masked)

    def recv_text(self) -> str:
        payload = b""
        while True:
            b1, b2 = self._read_exact(2)
            fin = b1 & 0x80
            opcode = b1 & 0x0F
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read_exact(8))[0]
            if b2 & 0x80:
                self._read_exact(4)  # 服务端帧不应带掩码，保险起见跳过
            data = self._read_exact(length) if length else b""
            if opcode == 9:  # ping → pong
                self._send_pong(data)
                continue
            if opcode in (0, 1, 2):
                payload += data
                if fin:
                    return payload.decode("utf-8", errors="replace")
            if opcode == 8:
                raise CdpError("对方关闭了连接")

    def _send_pong(self, data: bytes) -> None:
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(bytes([0x8A, 0x80 | len(data)]) + mask + masked)

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class Cdp:
    def __init__(self, port: int, timeout: float = 10.0) -> None:
        self.port = port
        self.timeout = timeout
        self._ws: _Ws | None = None
        self._seq = 0

    def _page_ws_url(self) -> str:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{self.port}/json/list", timeout=self.timeout) as r:
            targets = json.loads(r.read().decode("utf-8"))
        for t in targets:
            if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                return str(t["webSocketDebuggerUrl"])
        raise CdpError("找不到页面调试目标")

    def connect(self) -> None:
        self._ws = _Ws(self._page_ws_url(), timeout=self.timeout)

    def call(self, method: str, params: dict | None = None) -> dict:
        if self._ws is None:
            self.connect()
        assert self._ws is not None
        self._seq += 1
        mid = self._seq
        self._ws.send_text(json.dumps({"id": mid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self._ws.recv_text())
            if msg.get("id") != mid:
                continue  # 事件通知，跳过
            if "error" in msg:
                raise CdpError(f"{method} 失败：{msg['error']}")
            return dict(msg.get("result") or {})

    def close(self) -> None:
        if self._ws is not None:
            self._ws.close()
            self._ws = None


def wait_ready(port: int, tries: int = 40) -> bool:
    import time
    for _ in range(tries):
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
            conn.request("GET", "/json/list")
            resp = conn.getresponse()
            resp.read()
            conn.close()
            if resp.status == 200:
                return True
        except OSError:
            pass
        time.sleep(0.25)
    return False


def close_browser(port: int) -> bool:
    """请浏览器优雅退出（Browser.close 会把 Cookie 等存储刷盘）。

    成功发出请求返回 True；端点不可用时返回 False，调用方再走强杀。
    """
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/json/version", timeout=3) as r:
            ver = json.loads(r.read().decode("utf-8"))
        ws = _Ws(str(ver["webSocketDebuggerUrl"]), timeout=3)
        try:
            ws.send_text(json.dumps({"id": 1, "method": "Browser.close"}))
            try:
                ws.recv_text()
            except CdpError:
                pass
        finally:
            ws.close()
        return True
    except Exception:  # noqa: BLE001
        return False


def get_cookies(port: int) -> list[dict]:
    """抓取整个浏览器（全部域名）的 Cookie，返回 AdsPower 风格的字段集合。"""
    cdp = Cdp(port)
    try:
        result = cdp.call("Storage.getCookies")
    finally:
        cdp.close()
    out = []
    for c in result.get("cookies") or []:
        out.append({
            "name": c.get("name", ""), "value": c.get("value", ""),
            "domain": c.get("domain", ""), "path": c.get("path", "/"),
            "httpOnly": bool(c.get("httpOnly")), "secure": bool(c.get("secure")),
            "session": bool(c.get("session")),
            "expires": c.get("expires", -1),
            "sameSite": c.get("sameSite", "unspecified"),
        })
    return out


def set_cookies(port: int, cookies: list[dict]) -> int:
    """把 Cookie 注入浏览器，返回成功写入的条数。"""
    params_list = []
    for c in cookies:
        item = {
            "name": str(c.get("name", "")), "value": str(c.get("value", "")),
            "domain": str(c.get("domain", "")), "path": str(c.get("path") or "/"),
            "secure": bool(c.get("secure")), "httpOnly": bool(c.get("httpOnly")),
        }
        exp = c.get("expires")
        if isinstance(exp, (int, float)) and exp > 0:
            item["expires"] = float(exp)
        same = str(c.get("sameSite") or "")
        if same in ("Strict", "Lax", "None"):
            item["sameSite"] = same
        if item["name"]:
            params_list.append(item)
    if not params_list:
        return 0
    cdp = Cdp(port)
    try:
        cdp.call("Storage.setCookies", {"cookies": params_list})
    finally:
        cdp.close()
    return len(params_list)
