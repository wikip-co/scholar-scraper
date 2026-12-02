"""Fast HTTP backend (curl_cffi TLS impersonation if installed, else stdlib public_urlopen)."""

from __future__ import annotations

import time
from urllib.request import Request

from ..config import ScraperConfig
from ..errors import FetchError
from ..models import BackendStatus, FetchResult
from ..url_safety import public_urlopen, validate_public_url


class HttpBackend:
    name = "http"

    def status(self, config: ScraperConfig) -> BackendStatus:
        try:
            import curl_cffi  # noqa: F401

            return BackendStatus(self.name, True, "available (curl_cffi TLS impersonation)")
        except ImportError:
            return BackendStatus(self.name, True, "available (stdlib urllib)")

    def fetch(self, url: str, config: ScraperConfig) -> FetchResult:
        validate_public_url(url)
        started = time.perf_counter()

        try:
            from curl_cffi import requests as cffi_requests
        except ImportError:
            cffi_requests = None

        if cffi_requests is not None:
            try:
                resp = cffi_requests.get(
                    url,
                    impersonate="chrome",
                    timeout=config.timeout_seconds,
                    allow_redirects=True,
                )
                final_url = str(resp.url or url)
                validate_public_url(final_url)
                elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
                return FetchResult(
                    backend=self.name,
                    requested_url=url,
                    final_url=final_url,
                    html=resp.text or "",
                    status_code=int(resp.status_code),
                    content_type=str(resp.headers.get("content-type", "")),
                    duration_ms=elapsed_ms,
                    metadata={"transport": "curl_cffi"},
                )
            except Exception as exc:
                raise FetchError(f"http (curl_cffi) fetch failed: {exc}") from exc

        try:
            request = Request(
                url,
                headers={
                    "User-Agent": config.user_agent,
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "en-US,en;q=0.9",
                },
            )
            with public_urlopen(request, timeout=config.timeout_seconds) as response:
                payload = response.read(25 * 1024 * 1024)
                final_url = str(response.geturl() or url)
                status = int(getattr(response, "status", 200) or 200)
                ctype = str(response.headers.get_content_type() or "")
            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
            return FetchResult(
                backend=self.name,
                requested_url=url,
                final_url=final_url,
                html=payload.decode("utf-8", errors="replace"),
                status_code=status,
                content_type=ctype,
                duration_ms=elapsed_ms,
                metadata={"transport": "stdlib"},
            )
        except Exception as exc:
            raise FetchError(f"http fetch failed: {exc}") from exc
