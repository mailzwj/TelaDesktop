"""Windowed-startup safeguards."""

from __future__ import annotations

import ast
import http.server
import socket
import sys
import threading
from pathlib import Path

import pytest

from app import main as main_mod


def test_ensure_std_streams_replaces_missing_streams(monkeypatch) -> None:
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)

    main_mod._ensure_std_streams()

    assert sys.stdout is not None
    assert sys.stderr is not None


def test_runner_shutdown_call_sites_use_keyword_timeout() -> None:
    """``JobRunner.shutdown`` is keyword-only; a positional call raises TypeError.

    The exit path in ``app/main.py`` swallowed that TypeError, so the runner
    thread was never joined and a running job was never cancelled on quit.
    """

    root = Path(main_mod.__file__).resolve().parent
    offenders: list[str] = []
    for path in sorted(root.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not isinstance(func, ast.Attribute) or func.attr != "shutdown":
                continue
            if any(isinstance(arg, ast.Starred) for arg in node.args):
                offenders.append(f"{path.name}:{node.lineno} (starred args)")
            elif node.args:
                offenders.append(f"{path.name}:{node.lineno} (positional args)")

    assert not offenders, "shutdown() takes keyword-only arguments: " + ", ".join(offenders)


def test_start_server_disables_uvicorn_log_config(monkeypatch) -> None:
    import uvicorn

    captured: dict[str, object] = {}

    class FakeConfig:
        def __init__(self, app, **kwargs) -> None:  # noqa: ANN001
            captured.update(kwargs)

    class FakeServer:
        def __init__(self, config) -> None:  # noqa: ANN001
            self.should_exit = False

        def run(self) -> None:
            return None

    monkeypatch.setattr(uvicorn, "Config", FakeConfig)
    monkeypatch.setattr(uvicorn, "Server", FakeServer)

    _, thread = main_mod._start_server(object(), 1234)
    thread.join(timeout=2)

    assert captured["log_config"] is None


# --- LAN bind is refused in window mode (review issue 6) -------------------


def test_loopback_spellings_are_recognised() -> None:
    for host in ("127.0.0.1", "localhost", "LOCALHOST", " 127.0.0.1 "):
        assert main_mod.is_loopback(host), host


def test_non_loopback_hosts_are_not_loopback() -> None:
    for host in ("0.0.0.0", "192.168.1.6", "::", "", "example.com"):
        assert not main_mod.is_loopback(host), host


def test_ipv6_host_is_refused_with_a_message() -> None:
    """IPv6 走不到 pick_port：那里只有 AF_INET，会以 gaierror 崩掉。"""
    for host in ("::1", "::", "fe80::1"):
        for flag in ([], ["--no-window"], ["--browser"], ["--smoke-test"]):
            args = main_mod.parse_args(["--host", host, *flag])
            error = main_mod.lan_host_error(args)
            assert error, (host, flag)
            assert "IPv6" in error and "IPv4" in error, (host, flag)


def test_lan_host_is_refused_in_window_mode() -> None:
    """The WebView2 shell loads 127.0.0.1, so a LAN bind there would be silent."""
    args = main_mod.parse_args(["--host", "0.0.0.0"])

    error = main_mod.lan_host_error(args)

    assert error, "window mode must refuse a non-loopback --host"
    assert "0.0.0.0" in error
    assert "--no-window" in error and "--browser" in error


def test_lan_host_is_allowed_for_headless_entry_points() -> None:
    for flag in ("--no-window", "--browser"):
        args = main_mod.parse_args(["--host", "0.0.0.0", flag])
        assert main_mod.lan_host_error(args) == "", flag


def test_lan_host_is_allowed_for_smoke_test() -> None:
    args = main_mod.parse_args(["--host", "0.0.0.0", "--smoke-test"])
    assert main_mod.lan_host_error(args) == ""


def test_loopback_host_is_allowed_in_window_mode() -> None:
    for host in ("127.0.0.1", "localhost"):
        args = main_mod.parse_args(["--host", host])
        assert main_mod.lan_host_error(args) == "", host


def test_default_host_stays_loopback() -> None:
    """The 127.0.0.1-only invariant must survive without any flag."""
    args = main_mod.parse_args([])
    assert main_mod.is_loopback(args.host)


def test_tela_bind_env_var_is_checked_too(monkeypatch) -> None:
    """``TELA_BIND`` feeds the same default, so it cannot slip past the gate.

    Double-clicking the packaged exe passes no argv, so the env var is the
    only way to reach a LAN bind in window mode - and it must be refused.
    """
    monkeypatch.setenv("TELA_BIND", "0.0.0.0")

    args = main_mod.parse_args([])

    assert args.host == "0.0.0.0"
    assert main_mod.lan_host_error(args), "TELA_BIND must not bypass the gate"


def test_main_exits_before_binding_when_lan_bind_is_refused(monkeypatch) -> None:
    """Refusal must happen before a port is picked or a server is started."""
    started: list[str] = []
    shown: list[str] = []

    monkeypatch.setattr(main_mod, "_set_app_id", lambda: None)
    monkeypatch.setattr(main_mod.paths, "ensure_runtime_dirs", lambda: None)
    monkeypatch.setattr(main_mod.logging_setup, "configure", lambda *a, **k: None)
    monkeypatch.setattr(
        main_mod,
        "pick_port",
        lambda preferred=0, host="127.0.0.1": started.append("pick_port") or 1234,
    )
    monkeypatch.setattr(main_mod, "_start_server", lambda *a, **k: started.append("_start_server"))
    monkeypatch.setattr(main_mod, "_message_box", lambda text, title="": shown.append(text))

    code = main_mod.main(["--host", "0.0.0.0"])

    assert code == 2
    assert started == [], "nothing may be bound when the combination is refused"
    assert shown and "0.0.0.0" in shown[0]


# --- 启动链路不再假设回环（review issue 8） --------------------------------


def test_pick_port_binds_the_requested_address() -> None:
    """端口可用性必须在「将要绑定」的地址上判断。

    192.0.2.1 是 TEST-NET-1，永远不属于本机：绑定它会立刻失败，这正是
    我们想要的早期报错，而不是等 25s 的就绪探测超时。
    """
    with pytest.raises(SystemExit):
        main_mod.pick_port(8765, "192.0.2.1")
    assert main_mod.pick_port(0, "127.0.0.1") > 0


def test_wait_ready_probes_the_bound_address(monkeypatch) -> None:
    seen: list[str] = []

    class FakeResponse:
        status = 200

        def read(self) -> bytes:
            return b'{"ok": true}'

        def __enter__(self) -> "FakeResponse":
            return self

        def __exit__(self, *exc: object) -> bool:
            return False

    def fake_open(req, timeout=0):  # noqa: ANN001
        seen.append(req.full_url)
        return FakeResponse()

    monkeypatch.setattr(main_mod, "open_local", fake_open)

    assert main_mod._wait_ready(8800, "t", "192.168.1.6") == {"ok": True}
    assert seen == ["http://192.168.1.6:8800/api/health"]

    seen.clear()
    # 通配绑定经由回环访问
    main_mod._wait_ready(8800, "t", "0.0.0.0")
    assert seen == ["http://127.0.0.1:8800/api/health"]


def test_wait_ready_ignores_the_system_proxy(monkeypatch) -> None:
    """自探针不能走系统代理。

    换成探测绑定地址之后不再命中 ``proxy_bypass``：系统里有 TUN/LAN 代理时，
    请求会被代理转一圈并以 502 返回，启动就报「后端启动超时」，而服务其实是好的。
    这里真的起一个 HTTP 服务，并把代理指到一个必然失败的地址。
    """

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - http.server 的约定
            body = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            return None

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    # 代理指向一个关着的端口：任何走代理的请求都会失败
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    try:
        assert main_mod._wait_ready(port, "t", "127.0.0.1", timeout=5.0) == {"ok": True}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
