"""18780 门口转发：响应一旦开始写出，不得再重放第二个入口。

旧行为：宿主钩子短超时在响应写到一半时断开，_pipe 把这个异常当成
「这一跳不可用」并试下一个入口，把第二份响应追加到半截字节流，
客户端收到 IncompleteRead / UnicodeDecodeError。
"""
from __future__ import annotations

from installer.rogmem_installer import _Proxy


class _Upstream:
    """连上、先给响应头、再给一段正文、然后 EOF；silent 表示连上却不出声。"""

    def __init__(self, silent: bool = False):
        self.n = 0
        self.silent = silent

    def settimeout(self, timeout):
        pass

    def sendall(self, data):
        pass

    def recv(self, size):
        if self.silent:
            return b""
        self.n += 1
        if self.n == 1:
            return b"HTTP/1.1 200 OK\r\nContent-Length: 200\r\n\r\n" + b"x" * 40
        if self.n == 2:
            return b"y" * 50
        return b""

    def close(self):
        pass


class _DroppingWfile:
    """客户端在第二次写入时断开。"""

    def __init__(self):
        self.n = 0

    def write(self, data):
        self.n += 1
        if self.n >= 2:
            raise ConnectionAbortedError("client dropped mid-stream")

    def flush(self):
        pass


class _RecordingWfile:
    def __init__(self):
        self.chunks: list[bytes] = []

    def write(self, data):
        self.chunks.append(data)

    def flush(self):
        pass


def _run(command: str, upstreams: list[_Upstream], wfile):
    proxy = _Proxy.__new__(_Proxy)  # 不初始化真实 socket
    proxy.command = command
    proxy.wfile = wfile
    proxy.close_connection = False
    dials: list[str] = []
    fails: list = []
    it = iter(upstreams)

    def fake_dial(origin, target):
        dials.append(origin)
        return next(it), "127.0.0.1:10000"

    proxy._places = lambda: iter([
        ("http://127.0.0.1:10000", 0, False),
        ("http://127.0.0.1:10007", 0, False),
    ])
    proxy._dial = fake_dial
    proxy._request_bytes = lambda body, headers, host: b"POST /mcp HTTP/1.1\r\n\r\n"
    proxy._forget_cache = lambda origin: None
    proxy._another_binding = lambda: ""
    proxy._fail = lambda status, exc: fails.append(status)
    proxy._pipe(None, {})
    return len(dials), fails, proxy.close_connection


def test_committed_response_is_never_replayed_to_another_hop():
    """不可重放的 tools/call 写一半断连：只准用第一跳，且不写错误页。"""
    hops, fails, closed = _run("POST", [_Upstream(), _Upstream()], _DroppingWfile())
    assert hops == 1, "响应字节已写出后不应再尝试下一个入口"
    assert fails == [], "不得往已提交的响应流写错误页"
    assert closed is True, "应关闭连接，由宿主重试"


def test_replayable_get_still_falls_through_to_the_next_entrance():
    """可重放的 GET 遇到静默 hop 仍能换入口——修复不能误伤入口切换。"""
    wfile = _RecordingWfile()
    hops, fails, _ = _run("GET", [_Upstream(silent=True), _Upstream()], wfile)
    assert hops == 2, "GET 应仍能回退到下一个入口"
    assert fails == []
    assert b"".join(wfile.chunks).startswith(b"HTTP/1.1 200 OK")
