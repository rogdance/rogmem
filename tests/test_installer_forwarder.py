"""18780 门口转发：响应一旦开始写出，不得再重放第二个入口。

旧行为：宿主钩子短超时在响应写到一半时断开，_pipe 把这个异常当成
「这一跳不可用」并试下一个入口，把第二份响应追加到半截字节流，
客户端收到 IncompleteRead / UnicodeDecodeError。
"""
from __future__ import annotations

from installer import rogmem_installer as inst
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


# --- high-level fix: the door owns the slow answer, the hook owns the deadline ---

_CORE_BODY = b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"core","arguments":{}}}'
_WRITE_BODY = b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"submit_turn","arguments":{}}}'


class _FullUpstream:
    """A complete answer delivered in two chunks, the way a large hub packet arrives."""

    def __init__(self, payload: bytes = b"z" * 200):
        self.raw = b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(payload) + payload
        self.n = 0

    def settimeout(self, timeout):
        pass

    def sendall(self, data):
        pass

    def recv(self, size):
        self.n += 1
        if self.n == 1:
            return self.raw[:100]
        if self.n == 2:
            return self.raw[100:]
        return b""

    def close(self):
        pass


class _DeadClient:
    """The hook's two-second deadline already fired."""

    def write(self, data):
        raise ConnectionAbortedError("client gone")

    def flush(self):
        pass


def _core_proxy(wfile, upstreams, places=2):
    proxy = _Proxy.__new__(_Proxy)
    proxy.command = "POST"
    proxy.wfile = wfile
    proxy.close_connection = False
    dials: list[str] = []
    it = iter(upstreams)

    def fake_dial(origin, target):
        dials.append(origin)
        return next(it), "127.0.0.1:10000"

    proxy._dial = fake_dial
    proxy._places = lambda: iter(
        [("http://127.0.0.1:10000", 0, False), ("http://127.0.0.1:10007", 0, False)][:places]
    )
    proxy._request_bytes = lambda body, headers, host: b"POST /mcp HTTP/1.1\r\n\r\n"
    proxy._forget_cache = lambda origin: None
    proxy._another_binding = lambda: ""
    fails: list[int] = []
    proxy._fail = lambda status, exc: fails.append(status)
    return proxy, dials, fails


def _headers(device: str = "dev-1") -> dict[str, str]:
    return {"X-Rogmem-Device": device}


def test_response_complete_requires_the_declared_length():
    assert inst._response_complete(b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello") is True
    assert inst._response_complete(b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhel") is False


def test_incomplete_answer_is_never_committed_to_the_client():
    """第一跳只给 90/200 字节就 EOF：幂等读可换入口，客户端只准收到完整包。"""
    inst._core_cache.clear()
    wfile = _RecordingWfile()
    proxy, dials, fails = _core_proxy(wfile, [_Upstream(), _FullUpstream()])
    proxy._pipe(_CORE_BODY, _headers())
    assert fails == [], "幂等读应能回退到下一个入口，不该报错页"
    assert len(dials) == 2, "半截的第一跳应触发第二跳"
    assert b"".join(wfile.chunks) == _FullUpstream().raw, "客户端收到的是完整响应，不是半截"


def test_core_cache_serves_the_next_opening_without_touching_the_hub():
    """第二次开场直接命中门口缓存，2 秒预算内必达。"""
    inst._core_cache.clear()
    first = _RecordingWfile()
    proxy, dials, _ = _core_proxy(first, [_FullUpstream()])
    proxy._pipe(_CORE_BODY, _headers())
    assert len(dials) == 1
    second = _RecordingWfile()
    proxy2, dials2, fails2 = _core_proxy(second, [])
    proxy2._pipe(_CORE_BODY, _headers())
    assert dials2 == [], "缓存命中不得再拨通中枢"
    assert fails2 == []
    assert b"".join(second.chunks) == b"".join(first.chunks)


def test_client_drop_still_leaves_a_full_answer_for_the_retry():
    """客户端断了也要把完整包留住，hook 的那一次快速重试才能命中。"""
    inst._core_cache.clear()
    proxy, _, _ = _core_proxy(_DeadClient(), [_FullUpstream()])
    proxy._pipe(_CORE_BODY, _headers("dev-drop"))
    assert proxy.close_connection is True
    retry = _RecordingWfile()
    proxy2, dials2, _ = _core_proxy(retry, [])
    proxy2._pipe(_CORE_BODY, _headers("dev-drop"))
    assert dials2 == [], "重试应命中门口留下的完整包"
    assert b"".join(retry.chunks) == _FullUpstream().raw


def test_cache_is_keyed_by_device_and_request():
    inst._core_cache.clear()
    proxy, _, _ = _core_proxy(_RecordingWfile(), [_FullUpstream()])
    proxy._pipe(_CORE_BODY, _headers("dev-a"))
    proxy2, dials2, _ = _core_proxy(_RecordingWfile(), [_FullUpstream()])
    proxy2._pipe(_CORE_BODY, _headers("dev-b"))
    assert len(dials2) == 1, "不同设备的开场包不能互相串用"


def test_write_tool_is_still_never_replayed():
    """非幂等的写请求仍走原来的保护：已提交的响应不许换 hop。"""
    inst._core_cache.clear()
    proxy, dials, fails = _core_proxy(_DroppingWfile(), [_Upstream(), _Upstream()])
    proxy._pipe(_WRITE_BODY, _headers())
    assert len(dials) == 1, "submit_turn 不得重放到第二个入口"
    assert fails == [], "不得往已提交的流写错误页"


class _ResetAfterFullUpstream(_FullUpstream):
    """完整字节给完，最后一次 recv 抛 RST——隧道常见的尾巴。"""

    def recv(self, size):
        self.n += 1
        if self.n == 1:
            return self.raw[:100]
        if self.n == 2:
            return self.raw[100:]
        raise ConnectionResetError("RST after the last byte")


class _EofUpstream:
    """没有 Content-Length 时，EOF 才是边界。"""

    def __init__(self):
        self.raw = b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n" + b"q" * 50
        self.n = 0

    def settimeout(self, timeout):
        pass

    def sendall(self, data):
        pass

    def recv(self, size):
        self.n += 1
        if self.n == 1:
            return self.raw[:30]
        if self.n == 2:
            return self.raw[30:]
        return b""

    def close(self):
        pass


def test_rst_after_the_last_byte_is_not_a_failure():
    """hub 按 Content-Length 界定响应：收够就停，不等会抛异常的 EOF。"""
    inst._core_cache.clear()
    wfile = _RecordingWfile()
    proxy, dials, fails = _core_proxy(wfile, [_ResetAfterFullUpstream()])
    proxy._pipe(_CORE_BODY, _headers())
    assert fails == [], "收齐后的 RST 不该变成 502"
    assert len(dials) == 1, "完整响应不该触发第二个入口"
    assert b"".join(wfile.chunks) == _FullUpstream().raw


def test_eof_delimited_answer_still_reads_to_the_end():
    """无 Content-Length 的响应仍以 EOF 为界，修复不能误伤。"""
    inst._core_cache.clear()
    upstream = _EofUpstream()
    wfile = _RecordingWfile()
    proxy, dials, fails = _core_proxy(wfile, [upstream])
    proxy._pipe(_CORE_BODY, _headers())
    assert fails == []
    assert len(dials) == 1
    assert b"".join(wfile.chunks) == upstream.raw
