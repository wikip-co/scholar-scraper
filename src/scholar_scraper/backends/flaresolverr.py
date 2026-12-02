"""Optional local FlareSolverr sidecar HTTP API adapter."""

from __future__ import annotations

import json
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from ..config import ScraperConfig
from ..errors import FetchError
from ..models import BackendStatus, FetchResult
from ..url_safety import validate_public_url, validate_service_url


class FlareSolverrBackend:
    name = "flaresolverr"

    def status(self, config: ScraperConfig) -> BackendStatus:
        try:
            validate_service_url(config.flaresolverr_url)
        except Exception as exc:
            return BackendStatus(self.name, False, str(exc))
        parsed = urlsplit(config.flaresolverr_url)
        health_url = f"{parsed.scheme}://{parsed.netloc}/health"
        try:
            with urlopen(Request(health_url, method="GET"), timeout=2.0):
                return BackendStatus(self.name, True, f"healthy at {config.flaresolverr_url}")
        except Exception:
            return BackendStatus(
                self.name,
                False,
                f"configured at {config.flaresolverr_url} (not currently reachable)",
            )

    def fetch(self, url: str, config: ScraperConfig) -> FetchResult:
        validate_public_url(url)
        validate_service_url(config.flaresolverr_url)

        body = json.dumps(
            {
                "cmd": "request.get",
                "url": url,
                "maxTimeout": int(config.timeout_seconds * 1000),
            }
        ).encode("utf-8")
        started = time.perf_counter()
        try:
            req = Request(
                config.flaresolverr_url,
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(req, timeout=config.timeout_seconds + 15) as response:
                payload = json.loads(response.read(30 * 1024 * 1024).decode("utf-8", errors="replace"))
        except Exception as exc:
            raise FetchError(f"flaresolverr request failed: {exc}") from exc

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        if not isinstance(payload, dict) or payload.get("status") != "ok":
            raise FetchError(f"flaresolverr failed: {str(payload)[:300]}")

        solution = payload.get("solution") or {}
        final_url = str(solution.get("url") or url)
        validate_public_url(final_url)
        html = str(solution.get("response") or "")
        status_code = int(solution.get("status") or 200)
        return FetchResult(
            backend=self.name,
            requested_url=url,
            final_url=final_url,
            html=html,
            status_code=status_code,
            content_type="text/html",
            duration_ms=elapsed_ms,
        )
