"""Tela Desktop entry point: local API server + WebView2 shell."""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

from . import __version__, instance, logging_setup, paths
from .config import SettingsStore, ensure_user_dirs
from .engine import EngineError, EngineManager
from .events import EventBus
from .netutil import (
    bind_origins,
    connect_host,
    is_ipv6,
    is_loopback,
    is_wildcard,
    lan_addresses,
    open_local,
)
from .services import EngineService
from .server import AppContext, create_app

log = logging.getLogger(__name__)

APP_USER_MODEL_ID = "TelaDesktop.Desktop.1"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="TelaDesktop", description="Tela Desktop workbench")
    parser.add_argument("--version", action="version", version=f"Tela Desktop {__version__}")
    parser.add_argument("--port", type=int, default=0, help="local API port (0 = pick free port)")
    parser.add_argument(
        "--host",
        default=os.environ.get("TELA_BIND", "127.0.0.1"),
        help="bind address; 0.0.0.0 exposes the UI to the LAN (default: 127.0.0.1)",
    )
    parser.add_argument("--no-window", action="store_true", help="run the API only, no WebView2 window")
    parser.add_argument("--browser", action="store_true", help="open the UI in the default browser instead of WebView2")
    parser.add_argument("--dev", action="store_true", help="enable devtools, API docs and verbose logs")
    parser.add_argument("--smoke-test", action="store_true", help="start, hit /api/health, then exit")
    parser.add_argument("--smoke-out", default="", help="write the --smoke-test JSON result to this file")
    parser.add_argument("--engine-dir", default=os.environ.get("TELA_ENGINE_DIR", ""), help="use an external tela directory")
    parser.add_argument("--minimized", action="store_true", help="start minimized (window mode)")
    return parser.parse_args(argv)


def pick_port(preferred: int = 0, host: str = "127.0.0.1") -> int:
    """Pick a free port on ``host``.

    The availability probe binds the address the server will actually bind: a
    port that is free on 127.0.0.1 can still be taken on 192.168.1.6, and a
    non-local address fails here instead of 25s later in the readiness probe.
    """
    bind_host = host or "127.0.0.1"
    if preferred:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind((bind_host, preferred))
                return preferred
            except OSError as exc:
                raise SystemExit(f"无法在 {bind_host}:{preferred} 上监听：{exc}") from exc
    for _ in range(50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind((bind_host, 0))
            port = probe.getsockname()[1]
        if port:
            return int(port)
    raise SystemExit(f"无法在 {bind_host} 上分配端口")


def _message_box(text: str, title: str = "Tela Desktop") -> None:
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)
    except Exception:
        print(text, file=sys.stderr)


def lan_host_error(args: argparse.Namespace) -> str:
    """Explain why a non-loopback ``--host`` is refused, or "" when it is fine.

    A LAN bind is only honoured for the headless entry points. The WebView2
    shell always loads ``http://127.0.0.1:<port>/``, so accepting ``--host``
    there would expose the port to the network while the operator sees an
    ordinary local window - the one combination that must never be silent.
    """
    if is_ipv6(args.host):
        return (
            f"--host {args.host} 是 IPv6 地址，本应用只支持 IPv4 绑定。\n\n"
            "请改用 IPv4 地址（如 127.0.0.1、0.0.0.0 或 192.168.1.6）。"
        )
    if is_loopback(args.host):
        return ""
    if args.no_window or args.browser or args.smoke_test:
        return ""
    return (
        f"--host {args.host} 会让界面暴露到局域网，但窗口模式始终加载本机地址，"
        "界面上看不到这个变化。\n\n"
        "请改用 --no-window（只跑 API）或 --browser（用浏览器打开）再绑定内网地址，"
        "或去掉 --host 只在本机使用。"
    )


def _ensure_std_streams() -> None:
    """Windowed builds have no console; keep stray print()/logging calls safe."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _set_app_id() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:
        pass


def _start_server(app, port: int, host: str = "127.0.0.1") -> tuple[Any, threading.Thread]:
    import uvicorn

    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        log_level="warning",
        log_config=None,   # 窗口版没有 stderr，交给应用自己的文件日志
        access_log=False,
        server_header=False,
        date_header=False,
        timeout_keep_alive=15,
    )
    server = uvicorn.Server(config)

    def run() -> None:
        try:
            server.run()
        except Exception:
            log.exception("HTTP server crashed")

    thread = threading.Thread(target=run, name="http", daemon=True)
    thread.start()
    return server, thread


def _wait_ready(
    port: int, token: str, host: str = "127.0.0.1", timeout: float = 25.0
) -> dict[str, Any]:
    # 轮询必须走「这台机器能连上的地址」：绑定 192.168.1.6 时 127.0.0.1 上
    # 根本没有监听，旧实现会白等 25s 再报「后端启动超时」。
    probe_host = connect_host(host)
    deadline = time.time() + timeout
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            req = urllib.request.Request(
                f"http://{probe_host}:{port}/api/health",
                headers={"X-Tela-Token": token},
            )
            with open_local(req, timeout=1.0) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001 - startup polling
            last_error = exc
            time.sleep(0.15)
    raise SystemExit(f"后端启动超时：{last_error}")


def _open_browser(url: str) -> bool:
    try:
        return bool(webbrowser.open(url))
    except Exception:
        return False


def main(argv: list[str] | None = None) -> int:
    _ensure_std_streams()
    args = parse_args(argv)
    _set_app_id()
    paths.ensure_runtime_dirs()
    log_path = logging_setup.configure(paths.logs_dir(), level="DEBUG" if args.dev else "INFO", console=args.dev)
    log.info("Tela Desktop %s starting (pid %s, frozen=%s)", __version__, os.getpid(), paths.is_frozen())
    log.info("data root: %s", paths.data_root())

    # Refuse before picking a port or starting the server: the combination is
    # rejected outright, so nothing has been bound yet. Logging is configured
    # first so the refusal lands in the log file, not only on stderr.
    lan_error = lan_host_error(args)
    if lan_error:
        log.error("refusing LAN bind in window mode: --host %s", args.host)
        print(f"Tela Desktop: {lan_error}", file=sys.stderr)
        if not args.dev:
            _message_box(lan_error, "Tela Desktop · 绑定地址不可用")
        return 2

    if not args.smoke_test:
        running = instance.find_running()
        if running:
            instance.request_focus(running)
            print(
                f"Tela Desktop 已在运行：{instance.url(running)}（pid {running.get('pid')}）",
                file=sys.stderr if not args.dev else sys.stdout,
            )
            return 0

    settings = SettingsStore()
    ensure_user_dirs(settings)
    token = instance.new_token()
    port = pick_port(args.port, args.host)

    bus = EventBus()
    external_dir = Path(args.engine_dir).expanduser().resolve() if args.engine_dir else None
    try:
        engine = EngineManager(
            external_dir=external_dir,
            env_provider=settings.env_for_engine,
            emit=bus.publish,
            keep_zip_provider=settings.keep_engine_zip,
        )
    except EngineError as exc:
        log.error("engine init failed: %s (%s)", exc.message, exc.detail)
        _message_box(f"{exc.message}\n\n{exc.detail}", "Tela Desktop · 引擎不可用")
        return 2

    service = EngineService(engine, bus)
    ctx = AppContext(
        settings=settings,
        engine=engine,
        bus=bus,
        service=service,
        token=token,
        port=port,
        dev=args.dev,
        external_engine=bool(external_dir),
        bind_host=args.host,
    )
    app = create_app(ctx)
    server, thread = _start_server(app, port, args.host)
    try:
        health = _wait_ready(port, token, args.host)
    except SystemExit:
        server.should_exit = True
        raise
    log.info("local API ready on %s:%s (%s)", args.host, port, health.get("version"))

    if args.smoke_test:
        try:
            hardware = ctx.hardware.get()
        except Exception as exc:  # pragma: no cover - hardware probe is best effort
            log.warning("hardware probe failed during smoke test: %s", exc)
            hardware = None
        payload = {
            "ok": True,
            "health": health,
            "hardware": hardware,
            "engine": engine.public_state(),
            "log": str(log_path),
        }
        text = json.dumps(payload, ensure_ascii=False)
        if args.smoke_out:
            try:
                out_path = Path(args.smoke_out).expanduser()
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(text, encoding="utf-8")
            except OSError as exc:
                log.warning("could not write smoke result: %s", exc)
        try:
            print(text)
        except Exception:  # windowed builds may have no stdout
            pass
        server.should_exit = True
        thread.join(timeout=5)
        return 0

    # host 记进单实例记录：下次启动时「已在运行」提示与焦点请求都要用它，
    # 否则绑定 192.168.1.6 的实例会被告知去 127.0.0.1 找自己。
    instance.write(
        port,
        token,
        host=args.host,
        appVersion=__version__,
        engineDir=str(external_dir) if external_dir else "",
    )
    url = f"http://{connect_host(args.host)}:{port}/"
    log.info("UI url: %s", url)
    # 通配绑定要列出全部可用网卡地址：只有一个时（常见情况）就是一行，
    # 多网卡时把每个都写出来，省得人猜哪张网卡是通的。具体地址绑定则与
    # 上面那行相同，不重复打印。
    lan_urls: list[str] = []
    if is_wildcard(args.host):
        lan_urls = [f"http://{ip}:{port}/" for ip in lan_addresses()]
    elif bind_origins(args.host, port):
        lan_urls = [url]
    if lan_urls:
        log.info("LAN urls: %s", ", ".join(lan_urls))

    exit_code = 0
    try:
        if args.no_window:
            print(f"Tela Desktop API: {url}")
            if lan_urls and lan_urls != [url]:
                print(f"局域网访问: {'  '.join(lan_urls)}")
            print("按 Ctrl+C 退出。")
            try:
                while not ctx.shutting_down:
                    time.sleep(0.5)
            except KeyboardInterrupt:
                pass
        elif args.browser:
            if not _open_browser(url):
                print(url)
            print("浏览器模式：关闭此窗口（Ctrl+C）即可退出。")
            try:
                while not ctx.shutting_down:
                    time.sleep(0.5)
            except KeyboardInterrupt:
                pass
        else:
            exit_code = _run_window(url, args)
    finally:
        if service.busy:
            service.cancel()
        try:
            ctx.runner.shutdown(timeout=10.0)
        except Exception:  # pragma: no cover - shutdown is best effort
            log.exception("job runner shutdown failed")
        server.should_exit = True
        thread.join(timeout=8)
        instance.clear(token=token)
        log.info("Tela Desktop stopped")

    return exit_code


def _run_window(url: str, args: argparse.Namespace) -> int:
    import webview

    from .window_util import apply_theme

    window = webview.create_window(
        paths.APP_TITLE,
        url,
        width=1440,
        height=900,
        min_size=(1120, 720),
        background_color="#0B0E14",
        text_select=True,
        confirm_close=False,
        minimized=bool(args.minimized),
    )

    def after_start() -> None:
        threading.Thread(target=apply_theme, args=(paths.APP_TITLE,), daemon=True).start()

    try:
        webview.start(
            after_start,
            gui="edgechromium",
            debug=bool(args.dev),
            storage_path=str(paths.webview_data_dir()),
        )
        return 0
    except Exception as exc:  # noqa: BLE001 - fallback path
        log.exception("WebView2 window failed")
        if _open_browser(url):
            _message_box(
                f"WebView2 窗口创建失败，已改用默认浏览器打开。\n\n{exc}",
                "Tela Desktop · 降级模式",
            )
            try:
                while True:
                    time.sleep(0.5)
            except KeyboardInterrupt:
                return 0
        _message_box(
            "无法创建 WebView2 窗口，也未能打开浏览器。\n\n"
            f"{exc}\n\n可安装 Microsoft Edge WebView2 Runtime 后重试。",
            "Tela Desktop · 启动失败",
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
