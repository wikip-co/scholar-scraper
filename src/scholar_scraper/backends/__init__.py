"""Pluggable fetch backend protocol and registry."""

from __future__ import annotations

from typing import Protocol

from ..config import ScraperConfig
from ..errors import InvalidArgumentError
from ..models import BackendStatus, FetchResult
from .agent_browser import AgentBrowserBackend
from .browse import BrowseBackend
from .browser_use import BrowserUseBackend
from .firecrawl import FirecrawlBackend
from .flaresolverr import FlareSolverrBackend
from .http import HttpBackend
from .scrapling import ScraplingBackend


class FetchBackend(Protocol):
    name: str

    def status(self, config: ScraperConfig) -> BackendStatus: ...

    def fetch(self, url: str, config: ScraperConfig) -> FetchResult: ...


DEFAULT_BACKEND_REGISTRY: dict[str, FetchBackend] = {
    "http": HttpBackend(),
    "browse": BrowseBackend(),
    "firecrawl": FirecrawlBackend(),
    "scrapling": ScraplingBackend(),
    "agent-browser": AgentBrowserBackend(),
    "flaresolverr": FlareSolverrBackend(),
    "browser-use": BrowserUseBackend(),
}


def get_backend(
    name: str,
    registry: dict[str, FetchBackend] | None = None,
) -> FetchBackend:
    reg = registry if registry is not None else DEFAULT_BACKEND_REGISTRY
    normalized = name.strip().lower()
    if normalized not in reg:
        allowed = ", ".join(sorted(reg))
        raise InvalidArgumentError(f"Unknown backend {name!r}; expected one of: {allowed}")
    return reg[normalized]


def probe_backends(
    config: ScraperConfig,
    *,
    registry: dict[str, FetchBackend] | None = None,
) -> list[BackendStatus]:
    reg = registry if registry is not None else DEFAULT_BACKEND_REGISTRY
    return [backend.status(config) for backend in reg.values()]


__all__ = [
    "AgentBrowserBackend",
    "BrowseBackend",
    "BrowserUseBackend",
    "DEFAULT_BACKEND_REGISTRY",
    "FetchBackend",
    "FirecrawlBackend",
    "FlareSolverrBackend",
    "HttpBackend",
    "ScraplingBackend",
    "get_backend",
    "probe_backends",
]
