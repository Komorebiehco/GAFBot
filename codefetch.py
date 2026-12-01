"""Provider-aware verification-code retrieval helpers.

The panel keeps its existing requests-based JSON/text reader for compatibility
with older code APIs.  This module adds the upstream provider behavior for
HTML pages (including TGHao's dynamic monitor) without exposing the source
page or the retrieved code in probe responses.
"""

from __future__ import annotations

import asyncio
import html
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) gafbot/tao-codefetch"
_TAG = re.compile(r"<[^>]+>")
_KEYED = re.compile(
    r"(?:login\s*code|verification\s*code|code|验证码|登录码|コード)\D{0,20}?(\d{5,6})",
    re.IGNORECASE,
)
_LOOSE = re.compile(r"(?<!\d)(\d{5,6})(?!\d)")


class _CodeInputParser:
    """Small HTML input scanner that avoids depending on BeautifulSoup."""

    def __init__(self) -> None:
        self.code: str | None = None

    def feed(self, raw: str) -> None:
        for match in re.finditer(r"<input\b([^>]*)>", raw, re.IGNORECASE):
            attrs: dict[str, str] = {}
            for attr in re.finditer(
                r"""([:\w-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))""",
                match.group(1),
            ):
                attrs[attr.group(1).lower()] = (
                    attr.group(2) or attr.group(3) or attr.group(4) or ""
                )
            names = {"code", "otp", "login_code", "verification_code"}
            if any(
                (attrs.get(key) or "").lower().replace("-", "_") in names
                for key in ("id", "name")
            ):
                candidate = (attrs.get("value") or "").strip()
                if re.fullmatch(r"[0-9]{5,6}", candidate):
                    self.code = candidate
                    return


def strip_html(raw: str) -> str:
    text = _TAG.sub(" ", raw)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _extract_json_code(value: Any) -> str | None:
    if isinstance(value, dict):
        lowered = {str(key).lower(): item for key, item in value.items()}
        for key in ("code", "otp", "login_code", "verification_code"):
            item = lowered.get(key)
            if isinstance(item, (str, int)):
                match = _LOOSE.search(str(item))
                if match:
                    return match.group(1)
        for key in ("sms", "message", "text", "content"):
            item = lowered.get(key)
            if isinstance(item, str):
                match = _KEYED.search(item) or _LOOSE.search(item)
                if match:
                    return match.group(1)
        for key in ("data", "result", "payload"):
            if key in lowered:
                code = _extract_json_code(lowered[key])
                if code:
                    return code
        return None
    if isinstance(value, (list, tuple)):
        for item in value:
            code = _extract_json_code(item)
            if code:
                return code
    return None


def extract_code(raw: str) -> str | None:
    """Extract a five or six digit Telegram code from JSON, HTML or text."""
    if raw.lstrip().startswith(("{", "[")):
        try:
            code = _extract_json_code(json.loads(raw))
        except json.JSONDecodeError:
            code = None
        if code:
            return code
    parser = _CodeInputParser()
    parser.feed(raw)
    if parser.code:
        return parser.code
    text = strip_html(raw)
    match = _KEYED.search(text) or _LOOSE.search(text)
    return match.group(1) if match else None


def fetch_text(
    url: str,
    timeout: float = 15.0,
    proxy: str | None = None,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
) -> str:
    handlers = [urllib.request.ProxyHandler({"http": proxy, "https": proxy} if proxy else {})]
    opener = urllib.request.build_opener(*handlers)
    request_headers = {
        "User-Agent": UA,
        "Accept": "*/*",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        **(headers or {}),
    }
    request = urllib.request.Request(url, headers=request_headers, method=method)
    with opener.open(request, timeout=timeout) as response:
        data = response.read()
    for encoding in ("utf-8", "gbk", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "ignore")


def _monitor_urls(url: str, page: str) -> tuple[str, str] | None:
    if "/client-login/latest-code" not in page or "/client-login/restart-monitor" not in page:
        return None
    parsed = urllib.parse.urlsplit(url)
    token = urllib.parse.parse_qs(parsed.query).get("linkToken", [""])[0]
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or not token:
        return None
    origin = f"{parsed.scheme}://{parsed.netloc}"
    query = urllib.parse.urlencode({"linkToken": token})
    return (
        f"{origin}/client-login/latest-code?{query}",
        f"{origin}/client-login/restart-monitor?{query}",
    )


@dataclass(frozen=True)
class CodeProvider:
    name: str
    label: str
    requires_prepare: bool = False

    def matches(self, url: str, page: str) -> bool:
        return True

    def read(self, url: str, page: str) -> str | None:
        return extract_code(page)

    async def prepare(
        self, url: str, page: str, timeout: float, proxy: str | None
    ) -> dict[str, object]:
        return {"prepared": False, "kind": self.name}


class TghaoProvider(CodeProvider):
    def __init__(self) -> None:
        super().__init__("tghao", "TGHao 动态监控", True)

    def matches(self, url: str, page: str) -> bool:
        return _monitor_urls(url, page) is not None

    async def prepare(
        self, url: str, page: str, timeout: float, proxy: str | None
    ) -> dict[str, object]:
        endpoints = _monitor_urls(url, page)
        if endpoints is None:
            raise RuntimeError("取码服务页面结构已变化，无法定位监控接口")
        _latest_url, restart_url = endpoints
        try:
            raw = await asyncio.to_thread(
                fetch_text,
                restart_url,
                timeout,
                proxy,
                method="POST",
                headers={"X-Requested-With": "manual-start", "Cache-Control": "no-cache"},
            )
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                payload = {}
            remaining = payload.get("remaining")
            message = payload.get("message") or f"HTTP {exc.code}"
            if remaining:
                message = f"{message}（约 {remaining} 秒后可重试）"
            raise RuntimeError(f"取码平台启动监控失败：{message}") from exc
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError("取码平台启动监控失败：响应不是 JSON") from exc
        if not payload.get("success"):
            raise RuntimeError(f"取码平台启动监控失败：{payload.get('message') or '平台未返回成功状态'}")
        return {
            "prepared": True,
            "kind": self.name,
            "poll_seconds": payload.get("poll_seconds") or payload.get("seconds"),
        }


class GenericProvider(CodeProvider):
    def __init__(self) -> None:
        super().__init__("generic", "通用直链", False)


PROVIDERS: tuple[CodeProvider, ...] = (TghaoProvider(), GenericProvider())


def detect_provider(url: str, page: str) -> CodeProvider:
    return next(provider for provider in PROVIDERS if provider.matches(url, page))


def list_providers() -> list[dict[str, object]]:
    return [
        {
            "name": provider.name,
            "label": provider.label,
            "requires_prepare": provider.requires_prepare,
        }
        for provider in PROVIDERS
    ]


def response_type(raw: str) -> str:
    stripped = raw.lstrip()
    if stripped.startswith(("{", "[")):
        try:
            json.loads(raw)
            return "json"
        except json.JSONDecodeError:
            pass
    if re.search(r"<!doctype\s+html|<html\b|<body\b", raw, re.IGNORECASE):
        return "html"
    return "text"


async def probe_code_source(
    url: str, timeout: float = 15.0, proxy: str | None = None
) -> dict[str, object]:
    """Read-only probe: never starts monitoring and never returns code text."""
    parsed = urllib.parse.urlsplit(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("取码链接必须是有效的 HTTP/HTTPS URL")
    raw = await asyncio.to_thread(fetch_text, url, timeout, proxy)
    provider = detect_provider(url, raw)
    return {
        "ok": True,
        "provider": provider.name,
        "provider_label": provider.label,
        "response_type": response_type(raw),
        "code_present": bool(provider.read(url, raw)),
        "requires_prepare": provider.requires_prepare,
    }


async def prepare_code_source(
    url: str, timeout: float = 15.0, proxy: str | None = None
) -> dict[str, object]:
    """Prepare a provider immediately before Telegram sends a login code."""
    parsed = urllib.parse.urlsplit(url)
    if parsed.path.rstrip("/").lower().endswith("/gethtml"):
        return {"prepared": False, "kind": "generic", "baseline": None, "pre_read_skipped": True}
    page = await asyncio.to_thread(fetch_text, url, timeout, proxy)
    provider = detect_provider(url, page)
    result = await provider.prepare(url, page, timeout, proxy)
    result["baseline"] = provider.read(url, page)
    return result


async def read_code(url: str, timeout: float = 15.0, proxy: str | None = None) -> str | None:
    raw = await asyncio.to_thread(fetch_text, url, timeout, proxy)
    return detect_provider(url, raw).read(url, raw)


async def wait_for_code(
    url: str,
    exclude: str | None = None,
    timeout: float = 120.0,
    interval: float = 1.5,
    proxy: str | None = None,
    progress: Callable[[str], None] | None = None,
) -> str:
    deadline = time.time() + timeout
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            if progress:
                progress("正在查询验证码")
            code = await read_code(url, proxy=proxy)
            if code and code != exclude:
                return code
        except Exception as exc:
            last_error = exc
        remaining = min(interval, max(0, deadline - time.time()))
        while remaining > 0:
            if progress:
                progress(f"等待下次查询：{remaining:.0f} 秒")
            step = min(1, remaining)
            await asyncio.sleep(step)
            remaining -= step
    detail = f"（最后错误：{last_error!r}）" if last_error else ""
    raise TimeoutError(f"{timeout:.0f}s 内未从取码链接获得新验证码{detail}")
