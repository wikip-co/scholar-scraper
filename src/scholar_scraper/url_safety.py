"""Self-contained SSRF URL validation for public web acquisition and local sidecars."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .errors import UnsafeURLError

SAFE_INLINE_SCHEMES = frozenset({"data", "blob", "about"})


def validate_public_url(url: str) -> str:
    """Ensure URL is HTTP(S) without credentials and resolves only to global non-multicast IPs."""
    parsed = urlsplit(url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise UnsafeURLError("Acquisition requires an HTTP(S) URL without embedded credentials")

    try:
        addresses = socket.getaddrinfo(
            parsed.hostname,
            parsed.port or (443 if parsed.scheme == "https" else 80),
            type=socket.SOCK_STREAM,
        )
    except OSError as exc:
        raise UnsafeURLError(f"Hostname could not be resolved: {parsed.hostname}") from exc

    ips = [ipaddress.ip_address(address[4][0]) for address in addresses]
    if not ips or any(not ip.is_global or ip.is_multicast for ip in ips):
        raise UnsafeURLError(f"URL resolves to a non-public address: {parsed.hostname}")
    return url


def validate_service_url(url: str, *, allow_loopback: bool = True) -> str:
    """Validate a configured local/remote sidecar endpoint (e.g. Firecrawl, FlareSolverr)."""
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise UnsafeURLError(f"Invalid service URL: {url!r}")
    if allow_loopback and parsed.hostname.lower() in {"localhost", "127.0.0.1", "::1"}:
        return url
    return validate_public_url(url)


class PublicRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_public_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def public_urlopen(request: Request, *, timeout: float = 30.0):
    validate_public_url(request.full_url)
    return build_opener(PublicRedirectHandler()).open(request, timeout=timeout)


def make_playwright_route_guard(
    validator: Callable[[str], str] = validate_public_url,
) -> Callable[[Any], None]:
    def _guard(route: Any) -> None:
        url = str(getattr(route.request, "url", "") or "")
        if urlsplit(url).scheme.lower() in SAFE_INLINE_SCHEMES:
            route.continue_()
            return
        try:
            validator(url)
        except UnsafeURLError:
            route.abort("blockedbyclient")
            return
        route.continue_()

    return _guard


def make_async_playwright_route_guard(
    validator: Callable[[str], str] = validate_public_url,
) -> Callable[[Any], Any]:
    async def _guard(route: Any) -> None:
        url = str(getattr(route.request, "url", "") or "")
        if urlsplit(url).scheme.lower() in SAFE_INLINE_SCHEMES:
            await route.continue_()
            return
        try:
            validator(url)
        except UnsafeURLError:
            await route.abort("blockedbyclient")
            return
        await route.continue_()

    return _guard
