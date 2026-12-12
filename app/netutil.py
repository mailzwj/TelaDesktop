"""LAN bind helpers: which address to talk to, which origins to trust.

A LAN bind is opt-in (``--host``), but several places used to assume the server
always lives on ``127.0.0.1``: the readiness probe, the single-instance record
and the CSRF origin allowlist. This module is the one place that answers
"where is this instance actually reachable", so those three cannot drift.
"""

from __future__ import annotations

import socket
import urllib.request

# Loopback spellings that keep the API unreachable from other hosts.
# IPv6 is deliberately absent: ``--host`` is IPv4-only (see ``is_ipv6``), because
# ``pick_port`` and the URL builders were written for AF_INET and a half
# supported address family fails in confusing ways.
LOOPBACK_HOSTS = {"127.0.0.1", "localhost"}

# "Listen on every interface" spellings.
WILDCARD_HOSTS = {"0.0.0.0"}

# Addresses the machine owns but no other device can reach: 169.254/16 is the
# DHCP-failure self-assignment, 198.18.0.0/15 is the RFC 2544 benchmark block
# that TUN proxies (Clash and friends) use for their fake-ip pool. They are
# legitimate origins for this host, but printing one as "the LAN address" sends
# the operator to an address their other machine cannot open.
UNREACHABLE_PREFIXES = ("169.254.", "198.18.", "198.19.")

# A self-probe must never take the system proxy: with a specific bind address
# urllib no longer hits ``proxy_bypass``, so a TUN/LAN proxy would answer 502
# and startup would report "后端启动超时" for a server that is running fine.
_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def is_loopback(host: str) -> bool:
    """True when ``host`` binds only the local machine."""
    return (host or "").strip().lower() in LOOPBACK_HOSTS


def is_wildcard(host: str) -> bool:
    """True when ``host`` means "every interface"."""
    return (host or "").strip().lower() in WILDCARD_HOSTS


def is_ipv6(host: str) -> bool:
    """True for anything that looks like an IPv6 literal, brackets included."""
    return ":" in (host or "")


def connect_host(host: str) -> str:
    """Address this process should use to reach its own server.

    A wildcard bind is reachable through the loopback address, and a loopback
    bind only through it; a specific address is only reachable at that address,
    which is the case the old hard-coded ``127.0.0.1`` broke.
    """
    raw = (host or "").strip()
    if not raw or is_wildcard(raw) or is_loopback(raw):
        return "127.0.0.1"
    return raw


def open_local(request: urllib.request.Request, timeout: float = 1.0):
    """Open a request to our own server, bypassing any system proxy."""
    return _NO_PROXY_OPENER.open(request, timeout=timeout)


def _default_route_ip() -> str:
    """Source address of the default route; no packet is sent."""
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    except OSError:  # pragma: no cover - no socket support at all
        return ""
    try:
        probe.connect(("8.8.8.8", 80))
        return probe.getsockname()[0]
    except OSError:
        return ""
    finally:
        probe.close()


def local_ipv4_addresses() -> list[str]:
    """Every IPv4 address this machine owns, loopback excluded.

    ``getaddrinfo(hostname)`` returns all bound interfaces at once, which is
    what a wildcard bind needs; the default-route probe is only a fallback for
    machines whose hostname does not resolve. Trusting the probe alone is what
    broke wildcard binds: with a TUN proxy up it reports the fake-ip
    (198.18.0.1) as *the* LAN address, so every real NIC address was refused as
    a foreign origin while the printed address was unreachable from elsewhere.
    """
    found: list[str] = []

    def add(ip: str) -> None:
        if ip and ip not in found and not ip.startswith("127."):
            found.append(ip)

    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        infos = []
    for info in infos:
        add(str(info[4][0]))
    add(_default_route_ip())
    return found


def _rank(ip: str) -> tuple[int, str]:
    """Sort key: RFC 1918 first, then other routable addresses, junk last."""
    if ip.startswith(("10.", "192.168.")):
        return (0, ip)
    if ip.startswith("172."):
        try:
            if 16 <= int(ip.split(".")[1]) <= 31:
                return (0, ip)
        except (IndexError, ValueError):
            pass
    if ip.startswith(UNREACHABLE_PREFIXES):
        return (2, ip)
    return (1, ip)


def lan_addresses() -> list[str]:
    """Addresses worth printing as "the LAN address": owned and reachable."""
    usable = [ip for ip in local_ipv4_addresses() if not ip.startswith(UNREACHABLE_PREFIXES)]
    return sorted(usable, key=_rank)


def bind_origins(host: str, port: int) -> list[str]:
    """Origins implied by the bind address itself.

    Loopback needs none (they are always allowed). A specific address
    contributes itself; a wildcard contributes *every* address the machine owns,
    because any of them is the address an operator might type. Anything else -
    hostnames, a proxy in front - still has to go through ``TELA_ALLOW_ORIGINS``:
    the allowlist stays a fixed list of addresses, so a DNS-rebinding origin
    cannot pass by matching the request's own Host.
    """
    raw = (host or "").strip()
    if not raw or not port or is_loopback(raw):
        return []
    if is_wildcard(raw):
        return [f"http://{ip}:{port}" for ip in local_ipv4_addresses()]
    return [f"http://{raw}:{port}"]
