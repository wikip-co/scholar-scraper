"""Self-hosted (or cloud) Firecrawl HTTP API adapter (`POST /v1/scrape`)."""

from __future__ import annotations

import json
import time
from urllib.request import Request, urlopen

from ..config import ScraperConfig
from ..errors import FetchError
from ..models import BackendStatus, FetchResult
from ..url_safety import validate_public_url, validate_service_url


class FirecrawlBackend:
    name = "firecrawl"

    def status(self, config: ScraperConfig) -> BackendStatus:
        endpoint = f"{config.firecrawl_base_url.rstrip('/')}/v1/scrape"
        try:
            validate_service_url(endpoint)
        except Exception as exc:
            return BackendStatus(self.name, False, str(exc))
        # Quick non-invasive reachability probe against base URL
        try:
            req = Request(config.firecrawl_base_url.rstrip("/"), method="GET")
            with urlopen(req, timeout=2.0):
                return BackendStatus(self.name, True, f"reachable at {config.firecrawl_base_url}")
        except Exception:
            return BackendStatus(
                self.name,
                False,
                f"configured at {config.firecrawl_base_url} (not currently reachable)",
            )

    def fetch(self, url: str, config: ScraperConfig) -> FetchResult:
        validate_public_url(url)
        endpoint = f"{config.firecrawl_base_url.rstrip('/')}/v1/scrape"
        validate_service_url(endpoint)

        body = json.dumps(
            {
                "url": url,
                "formats": ["html", "markdown"],
                "waitFor": config.settle_ms,
                "timeout": int(config.timeout_seconds * 1000),
            }
        ).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if config.firecrawl_api_key:
            headers["Authorization"] = f"Bearer {config.firecrawl_api_key}"

        started = time.perf_counter()
        try:
            request = Request(endpoint, data=body, headers=headers, method="POST")
            with urlopen(request, timeout=config.timeout_seconds + 10) as response:
                raw = response.read(30 * 1024 * 1024)
            payload = json.loads(raw.decode("utf-8", errors="replace"))
        except Exception as exc:
            raise FetchError(f"firecrawl request failed: {exc}") from exc

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        if not isinstance(payload, dict) or not payload.get("success", False):
            raise FetchError(f"firecrawl scrape unsuccessful: {str(payload)[:300]}")

        data = payload.get("data") or {}
        if not isinstance(data, dict):
            raise FetchError("firecrawl response missing data object")

        meta = data.get("metadata") or {}
        final_url = str(
            (meta.get("sourceURL") if isinstance(meta, dict) else "")
            or data.get("url")
            or url
        )
        validate_public_url(final_url)
        status_code = int((meta.get("statusCode") if isinstance(meta, dict) else 0) or 200)
        return FetchResult(
            backend=self.name,
            requested_url=url,
            final_url=final_url,
            html=str(data.get("html") or data.get("rawHtml") or ""),
            markdown=str(data.get("markdown") or ""),
            status_code=status_code,
            content_type="text/html",
            duration_ms=elapsed_ms,
            metadata=meta if isinstance(meta, dict) else {},
        )
