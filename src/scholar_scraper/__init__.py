from __future__ import annotations

from .backends import (
    DEFAULT_BACKEND_REGISTRY,
    AgentBrowserBackend,
    BrowseBackend,
    BrowserUseBackend,
    FetchBackend,
    FirecrawlBackend,
    FlareSolverrBackend,
    HttpBackend,
    ScraplingBackend,
    get_backend,
    probe_backends,
)
from .cli import main
from .config import ScraperConfig
from .enrich import (
    enrich_scrape_result,
    fetch_crossref_metadata,
    fetch_pubmed_metadata,
    fetch_unpaywall_metadata,
)
from .errors import (
    ConfigurationError,
    ExtractionError,
    FetchError,
    InvalidArgumentError,
    ScholarScraperError,
    UnsafeURLError,
)
from .extract import (
    extract_from_html,
    extract_from_pdf_bytes,
    extract_from_pdf_file,
    html_fragment_to_markdown,
)
from .models import BackendAttempt, BackendStatus, FetchResult, ScrapeResult
from .pipeline import scrape_article
from .url_safety import (
    PublicRedirectHandler,
    make_playwright_route_guard,
    public_urlopen,
    validate_public_url,
    validate_service_url,
)
from .urls import (
    canonicalize_article_url,
    extract_doi_from_url,
    extract_pmid_from_url,
    looks_like_pdf_source,
    normalize_doi,
)
from .validate import (
    FATAL_ISSUES,
    detect_extraction_issues,
    extraction_score,
    has_fatal_issue,
    retrieval_rank,
    title_match_score,
)

__all__ = [
    "AgentBrowserBackend",
    "BackendAttempt",
    "BackendStatus",
    "BrowseBackend",
    "BrowserUseBackend",
    "ConfigurationError",
    "DEFAULT_BACKEND_REGISTRY",
    "ExtractionError",
    "FATAL_ISSUES",
    "FetchBackend",
    "FetchError",
    "FetchResult",
    "FirecrawlBackend",
    "FlareSolverrBackend",
    "HttpBackend",
    "InvalidArgumentError",
    "PublicRedirectHandler",
    "ScholarScraperError",
    "ScrapeResult",
    "ScraperConfig",
    "ScraplingBackend",
    "UnsafeURLError",
    "canonicalize_article_url",
    "detect_extraction_issues",
    "enrich_scrape_result",
    "extract_doi_from_url",
    "extract_from_html",
    "extract_from_pdf_bytes",
    "extract_from_pdf_file",
    "extract_pmid_from_url",
    "extraction_score",
    "fetch_crossref_metadata",
    "fetch_pubmed_metadata",
    "fetch_unpaywall_metadata",
    "get_backend",
    "has_fatal_issue",
    "html_fragment_to_markdown",
    "looks_like_pdf_source",
    "main",
    "make_playwright_route_guard",
    "normalize_doi",
    "probe_backends",
    "public_urlopen",
    "retrieval_rank",
    "scrape_article",
    "title_match_score",
    "validate_public_url",
    "validate_service_url",
]
