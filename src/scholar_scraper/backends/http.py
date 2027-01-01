"""Fast HTTP backend (curl_cffi TLS impersonation if installed, else stdlib public_urlopen)."""

from __future__ import annotations

import contextlib
import time
from typing import Any
from urllib.parse import urljoin
from urllib.request import Request

from ..config import ScraperConfig
from ..errors import FetchError, UnsafeURLError
from ..models import BackendStatus, FetchResult
from ..url_safety import public_urlopen, validate_public_url

MAX_REDIRECTS = 10
MAX_RESPONSE_BYTES = 25 * 1024 * 1024
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


def _read_cffi_response_bounded(resp: Any, *, max_bytes: int = MAX_RESPONSE_BYTES) -> bytes:
    """Read a curl_cffi response body with a strict byte ceiling."""
    headers = getattr(resp, "headers", None) or {}
    raw_len = headers.get("content-length") if hasattr(headers, "get") else None
    if raw_len is not None:
        try:
            if int(raw_len) > max_bytes:
                raise FetchError(f"Response exceeded {max_bytes} byte limit")
        except ValueError:
            pass

    if hasattr(resp, "iter_content"):
        chunks: list[bytes] = []
        total = 0
        for chunk in resp.iter_content(chunk_size=65536):
            if not chunk:
                continue
            total += len(chunk)
            if total > max_bytes:
                raise FetchError(f"Response exceeded {max_bytes} byte limit")
            chunks.append(chunk)
        return b"".join(chunks)

    raw = getattr(resp, "content", None)
    if isinstance(raw, (bytes, bytearray)):
        if len(raw) > max_bytes:
            raise FetchError(f"Response exceeded {max_bytes} byte limit")
        return bytes(raw)

    text = str(getattr(resp, "text", "") or "")
    encoded = text.encode("utf-8", errors="replace")
    if len(encoded) > max_bytes:
        raise FetchError(f"Response exceeded {max_bytes} byte limit")
    return encoded


def _is_pdf_payload(content_type: str, payload: bytes) -> bool:
    return content_type.lower().startswith("application/pdf") or payload.startswith(b"%PDF-")


def _decode_payload(payload: bytes, encoding: str | None = None) -> str:
    if encoding:
        try:
            return payload.decode(encoding, errors="replace")
        except LookupError:
            pass
    return payload.decode("utf-8", errors="replace")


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
                current_url = url
                resp: Any = None
                for _ in range(MAX_REDIRECTS + 1):
                    resp = cffi_requests.get(
                        current_url,
                        impersonate="chrome",
                        timeout=config.timeout_seconds,
                        allow_redirects=False,
                        stream=True,
                    )
                    status_code = int(getattr(resp, "status_code", 0) or 0)
                    headers = getattr(resp, "headers", None) or {}
                    location = headers.get("location") if hasattr(headers, "get") else None
                    if status_code in _REDIRECT_STATUSES and location:
                        next_url = urljoin(current_url, str(location).strip())
                        with contextlib.suppress(Exception):
                            resp.close()
                        validate_public_url(next_url)
                        current_url = next_url
                        continue
                    break
                else:
                    raise FetchError(f"Too many redirects (>{MAX_REDIRECTS}) for {url}")

                try:
                    final_url = str(getattr(resp, "url", "") or current_url)
                    validate_public_url(final_url)
                    payload = _read_cffi_response_bounded(resp, max_bytes=MAX_RESPONSE_BYTES)
                    status_code = int(getattr(resp, "status_code", 0) or 0)
                    headers = getattr(resp, "headers", None) or {}
                    ctype = str(headers.get("content-type", "") if hasattr(headers, "get") else "")
                    encoding = getattr(resp, "encoding", None)
                finally:
                    with contextlib.suppress(Exception):
                        resp.close()

                is_pdf = _is_pdf_payload(ctype, payload)
                elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
                return FetchResult(
                    backend=self.name,
                    requested_url=url,
                    final_url=final_url,
                    html=_decode_payload(payload, None if is_pdf else encoding),
                    status_code=status_code,
                    content_type=ctype,
                    duration_ms=elapsed_ms,
                    metadata={"transport": "curl_cffi"},
                    raw_bytes=payload if is_pdf else b"",
                )
            except (UnsafeURLError, FetchError):
                raise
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
                payload = response.read(MAX_RESPONSE_BYTES + 1)
                if len(payload) > MAX_RESPONSE_BYTES:
                    raise FetchError(f"Response exceeded {MAX_RESPONSE_BYTES} byte limit")
                final_url = str(response.geturl() or url)
                validate_public_url(final_url)
                status = int(getattr(response, "status", 200) or 200)
                ctype = str(response.headers.get_content_type() or "")
            is_pdf = _is_pdf_payload(ctype, payload)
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
                raw_bytes=payload if is_pdf else b"",
            )
        except (UnsafeURLError, FetchError):
            raise
        except Exception as exc:
            raise FetchError(f"http fetch failed: {exc}") from exc
