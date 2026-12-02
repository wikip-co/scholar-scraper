from __future__ import annotations

from typing import Any


class ScholarScraperError(Exception):
    code: str = "scholar_scraper_error"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code
        self.details = details or {}


class ConfigurationError(ScholarScraperError):
    code = "configuration_error"


class InvalidArgumentError(ScholarScraperError):
    code = "invalid_argument"


class UnsafeURLError(ScholarScraperError):
    code = "unsafe_url"


class FetchError(ScholarScraperError):
    code = "fetch_error"


class ExtractionError(ScholarScraperError):
    code = "extraction_error"
