"""Single-instance coordination and window focusing."""

from __future__ import annotations

import json
import logging
import os
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import paths
from .netutil import connect_host, open_local
from .util import atomic_write_json, now_iso, read_json

log = logging.getLogger(__name__)


def read() -> dict[str, Any] | None:
    data = read_json(paths.instance_path(), None)
    return data if isinstance(data, dict) else None


def write(port: int, token: str, **extra: Any) -> dict[str, Any]:
    payload = {
        "pid": os.getpid(),
        "port": port,
        "token": token,
        "startedAt": now_iso(),
        "version": __import__("app").__version__,
        **extra,
    }
    atomic_write_json(paths.instance_path(), payload)
    return payload


def clear(*, token: str | None = None) -> None:
    data = read()
    if not data:
        return
    if token and data.get("token") != token:
        return
    if int(data.get("pid") or 0) != os.getpid():
        return
    try:
        paths.instance_path().unlink(missing_ok=True)
    except OSError:
        pass


def pid_alive(pid: int) -> bool:
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def url(data: dict[str, Any]) -> str:
    """Address this instance is reachable at from this machine.

    ``host`` is recorded by ``write()``; older records predate it and fall back
    to loopback, which is what they were bound to.
    """
    port = int(data.get("port") or 0)
    return f"http://{connect_host(str(data.get('host') or ''))}:{port}/"


def port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.6) -> bool:
    if not port:
        return False
    try:
        with socket.create_connection((connect_host(host), port), timeout=timeout):
            return True
    except OSError:
        return False


def find_running() -> dict[str, Any] | None:
    data = read()
    if not data:
        return None
    if not pid_alive(int(data.get("pid") or 0)):
        return None
    if not port_open(int(data.get("port") or 0), str(data.get("host") or "")):
        return None
    return data


def request_focus(data: dict[str, Any]) -> bool:
    """Ask the already-running instance to raise its window."""
    port = int(data.get("port") or 0)
    token = str(data.get("token") or "")
    if not port or not token:
        return False
    req = urllib.request.Request(
        f"http://{connect_host(str(data.get('host') or ''))}:{port}/api/window/focus",
        method="POST",
        headers={"X-Tela-Token": token, "Content-Length": "0"},
    )
    try:
        with open_local(req, timeout=2.0) as resp:
            return 200 <= resp.status < 300
    except (urllib.error.URLError, OSError) as exc:
        log.debug("focus request failed: %s", exc)
        return False


def health(
    port: int, token: str | None = None, host: str = "127.0.0.1", timeout: float = 1.5
) -> dict[str, Any] | None:
    req = urllib.request.Request(
        f"http://{connect_host(host)}:{port}/api/health",
        headers={"X-Tela-Token": token or ""},
    )
    try:
        with open_local(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def wait_health(
    port: int, token: str | None = None, host: str = "127.0.0.1", timeout: float = 20.0
) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if health(port, token, host, timeout=1.0):
            return True
        time.sleep(0.15)
    return False


def new_token() -> str:
    import secrets

    return secrets.token_urlsafe(32)


def instance_dir() -> Path:
    return paths.config_dir()
