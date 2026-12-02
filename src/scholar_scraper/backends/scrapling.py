"""Optional Scrapling StealthyFetcher adapter with Playwright SSRF route guard."""

from __future__ import annotations

import time
from typing import Any

from ..config import ScraperConfig
from ..errors import FetchError
from ..models import BackendStatus, FetchResult
from ..url_safety import make_playwright_route_guard, validate_public_url


class ScraplingBackend:
    name = "scrapling"

    def status(self, config: ScraperConfig) -> BackendStatus:
        try:
            from scrapling.fetchers import StealthyFetcher  # noqa: F401

            return BackendStatus(self.name, True, "installed (scrapling StealthyFetcher)")
        except ImportError:
            return BackendStatus(
                self.name, False, "not installed (install optional extra [scrapling])"
            )

    def fetch(self, url: str, config: ScraperConfig) -> FetchResult:
        validate_public_url(url)
        try:
            from scrapling.fetchers import StealthyFetcher
        except ImportError as exc:
            raise FetchError("scrapling is not installed (pip install scholar-scraper[scrapling])") from exc

        def _page_setup(page: Any) -> None:
            page.route("**/*", make_playwright_route_guard())

        started = time.perf_counter()
        try:
            response = StealthyFetcher.fetch(
                url,
                headless=True,
                network_idle=True,
                disable_resources=False,
                timeout=int(config.timeout_seconds * 1000),
                solve_cloudflare=config.scrapling_solve_cloudflare,
                google_search=False,
                page_setup=_page_setup,
                additional_args={"service_workers": "block"},
            )
        except Exception as exc:
            raise FetchError(f"scrapling fetch failed: {exc}") from exc

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        final_url = str(getattr(response, "url", "") or url)
        validate_public_url(final_url)
        html = str(getattr(response, "html_content", "") or getattr(response, "body", "") or "")
        status_code = int(getattr(response, "status", 200) or 200)
        return FetchResult(
            backend=self.name,
            requested_url=url,
            final_url=final_url,
            html=html,
            status_code=status_code,
            content_type="text/html",
            duration_ms=elapsed_ms,
        )
