"""口令页：与 SPA 共用设计令牌，且不把 Host 头原样吐回页面。"""

from __future__ import annotations

import re
from pathlib import Path

from app.server import _ACCESS_PAGE_TOKENS, _access_page

STYLES = Path(__file__).resolve().parents[1] / "web" / "src" / "styles.css"


def _after_block(text: str, opener: str) -> tuple[str, str]:
    """按花括号配平切开 ``opener { ... }``，返回（块内, 块后）。

    不能用 ``split("}", 1)``：``:root`` 里一旦出现嵌套块（媒体查询、未来的
    ``@supports``），切出来的就不是令牌段，而且会静默失效。
    """
    start = text.index(opener) + len(opener)
    depth = 1
    i = start
    while i < len(text) and depth:
        char = text[i]
        if char in "\"'":
            i = text.index(char, i + 1) + 1
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
        i += 1
    assert depth == 0, "未配平的花括号"
    return text[start : i - 1], text[i:]


def _css_tokens() -> dict[str, str]:
    css = STYLES.read_text(encoding="utf-8")
    block, _rest = _after_block(css, ":root {")
    tokens: dict[str, str] = {}
    for name, value in re.findall(r"--([\w-]+)\s*:\s*([^;]+);", block):
        tokens[name] = " ".join(value.split())
    return tokens


def test_page_tokens_match_the_spa() -> None:
    css = _css_tokens()
    drift = {
        name: (value, css.get(name))
        for name, value in _ACCESS_PAGE_TOKENS.items()
        if css.get(name) != " ".join(value.split())
    }
    assert not drift, f"口令页的设计令牌与 web/src/styles.css 不一致：{drift}"


def test_page_layout_has_no_hardcoded_colours() -> None:
    page = _access_page()
    style = page.split("<style>", 1)[1].split("</style>", 1)[0]
    _tokens, layout = _after_block(style, ":root {")  # 去掉 :root，只看布局
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", layout), "布局里应只用 var(--token)"
    assert not re.search(r"\brgba?\(", layout), "布局里应只用 var(--token)"


def test_page_shows_the_address_that_was_requested() -> None:
    assert "http://192.168.1.6:8800/?k=" in _access_page("192.168.1.6:8800")


def test_page_follows_the_proxy_scheme() -> None:
    """挂在 HTTPS 反向代理后面时，示例地址写 http:// 会把人引到连不上的地址。"""
    assert "https://nas.local:8443/?k=" in _access_page("nas.local:8443", "https")
    # 没给或给了奇怪的值，退回 http
    assert "http://nas.local:8443/?k=" in _access_page("nas.local:8443", "")
    assert "http://nas.local:8443/?k=" in _access_page("nas.local:8443", "javascript:")


def test_page_does_not_echo_a_hostile_host_header() -> None:
    page = _access_page('evil"><script>alert(1)</script>')
    assert "<script>" not in page
    assert "&lt;主机&gt;" in page
