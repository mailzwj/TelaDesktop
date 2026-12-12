"""局域网绑定的地址换算：连哪个地址、放行哪些来源、单实例记录里的 URL。"""

from __future__ import annotations

from app import instance, netutil


def test_loopback_and_wildcard_are_distinguished() -> None:
    for host in ("127.0.0.1", " localhost "):
        assert netutil.is_loopback(host), host
        assert not netutil.is_wildcard(host), host
        assert not netutil.is_ipv6(host), host
    assert netutil.is_wildcard("0.0.0.0")
    assert not netutil.is_loopback("0.0.0.0")
    # 空值既不是回环也不是「所有网卡」，只是没给
    assert not netutil.is_loopback("")
    assert not netutil.is_wildcard("")


def test_ipv6_literals_are_recognised() -> None:
    """IPv6 一律拒绝（见 lan_host_error），所以不能混进回环/通配集合。"""
    for host in ("::1", "::", "[::1]", "fe80::1"):
        assert netutil.is_ipv6(host), host
        assert not netutil.is_loopback(host), host
        assert not netutil.is_wildcard(host), host


def test_connect_host_is_an_address_that_actually_answers() -> None:
    assert netutil.connect_host("") == "127.0.0.1"
    assert netutil.connect_host("0.0.0.0") == "127.0.0.1"
    assert netutil.connect_host("localhost") == "127.0.0.1"
    # 绑定到具体地址时只有那个地址在监听，回环上没有服务
    assert netutil.connect_host("192.168.1.6") == "192.168.1.6"


def test_loopback_bind_adds_no_origin() -> None:
    assert netutil.bind_origins("127.0.0.1", 8800) == []
    assert netutil.bind_origins("localhost", 8800) == []
    assert netutil.bind_origins("", 8800) == []
    assert netutil.bind_origins("192.168.1.6", 0) == []


def test_specific_bind_allows_its_own_origin() -> None:
    assert netutil.bind_origins("192.168.1.6", 8800) == ["http://192.168.1.6:8800"]


def test_wildcard_bind_allows_every_owned_address(monkeypatch) -> None:
    """通配绑定要放行所有本机地址，而不是「默认出口网卡」那一个。

    TUN 代理（Clash 的 fake-ip 是 198.18.0.0/16）在时，出口地址可能是
    198.18.0.1，只放行它就会让真正的网卡地址全部 403。
    """
    monkeypatch.setattr(
        netutil,
        "local_ipv4_addresses",
        lambda: ["198.18.0.1", "192.168.1.2", "192.168.1.118"],
    )
    assert netutil.bind_origins("0.0.0.0", 8800) == [
        "http://198.18.0.1:8800",
        "http://192.168.1.2:8800",
        "http://192.168.1.118:8800",
    ]


def test_wildcard_without_any_address_adds_nothing(monkeypatch) -> None:
    monkeypatch.setattr(netutil, "local_ipv4_addresses", lambda: [])
    assert netutil.bind_origins("0.0.0.0", 8800) == []


def test_lan_addresses_skip_unreachable_ranges(monkeypatch) -> None:
    """打印用的地址要跳过 fake-ip 与 169.254，并且私有地址排在前面。"""
    monkeypatch.setattr(
        netutil,
        "local_ipv4_addresses",
        lambda: ["198.18.0.1", "169.254.10.9", "203.0.113.7", "192.168.1.118", "10.1.2.3"],
    )
    assert netutil.lan_addresses() == ["10.1.2.3", "192.168.1.118", "203.0.113.7"]


def test_local_addresses_drop_loopback(monkeypatch) -> None:
    monkeypatch.setattr(netutil.socket, "getaddrinfo", lambda *a, **k: [])
    monkeypatch.setattr(netutil, "_default_route_ip", lambda: "127.0.0.1")
    assert netutil.local_ipv4_addresses() == []


def test_instance_url_follows_the_recorded_host() -> None:
    assert instance.url({"port": 8800, "host": "192.168.1.6"}) == "http://192.168.1.6:8800/"
    assert instance.url({"port": 8800, "host": "0.0.0.0"}) == "http://127.0.0.1:8800/"
    # 旧记录里没有 host：它们都是回环绑定
    assert instance.url({"port": 8800}) == "http://127.0.0.1:8800/"
