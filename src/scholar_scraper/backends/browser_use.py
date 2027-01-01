"""Optional browser-use Playwright/browser-session adapter."""

from __future__ import annotations

import asyncio
import time

from ..config import ScraperConfig
from ..errors import FetchError, UnsafeURLError
from ..models import BackendStatus, FetchResult
from ..url_safety import make_async_playwright_route_guard, validate_public_url


class BrowserUseBackend:
    name = "browser-use"

    def status(self, config: ScraperConfig) -> BackendStatus:
        try:
            import browser_use  # noqa: F401

            return BackendStatus(self.name, True, "installed (browser-use)")
        except ImportError:
            return BackendStatus(
                self.name, False, "not installed (install optional extra [browser-use])"
            )

    def fetch(self, url: str, config: ScraperConfig) -> FetchResult:
        validate_public_url(url)
        try:
            from browser_use.browser.session import BrowserSession
        except ImportError as exc:
            raise FetchError(
                "browser-use is not installed (pip install scholar-scraper[browser-use])"
            ) from exc

        async def _run() -> tuple[str, str]:
            session = BrowserSession(headless=True)
            await session.start()
            try:
                page = await session.get_current_page()
                if hasattr(page, "route"):
                    await page.route("**/*", make_async_playwright_route_guard())
                await page.goto(url, wait_until="domcontentloaded", timeout=int(config.timeout_seconds * 1000))
                if config.settle_ms > 0:
                    await page.wait_for_timeout(config.settle_ms)
                final_url = str(page.url or url)
                html = await page.content()
                return final_url, str(html or "")
            finally:
                await session.stop()

        started = time.perf_counter()
        try:
            final_url, html = asyncio.run(_run())
        except UnsafeURLError:
            raise
        except Exception as exc:
            raise FetchError(f"browser-use fetch failed: {exc}") from exc

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        validate_public_url(final_url)
        return FetchResult(
            backend=self.name,
            requested_url=url,
            final_url=final_url,
            html=html,
            status_code=200 if html else 0,
            content_type="text/html",
            duration_ms=elapsed_ms,
        )
