"""Regression tests for AUD-003 and AUD-017 audit findings in scholar-scraper."""

from __future__ import annotations

import io
import socket
import sys
import types
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from bs4 import BeautifulSoup
from pypdf import PdfWriter

from scholar_scraper import enrich
from scholar_scraper.backends.browse import _build_browse_script
from scholar_scraper.backends.browser_use import BrowserUseBackend
from scholar_scraper.backends.http import MAX_REDIRECTS, MAX_RESPONSE_BYTES, HttpBackend
from scholar_scraper.config import ScraperConfig
from scholar_scraper.errors import ExtractionError, FetchError, UnsafeURLError
from scholar_scraper.extract import (
    extract_from_html,
    extract_from_pdf_bytes,
    publication_date,
)
from scholar_scraper.models import FetchResult, ScrapeResult
from scholar_scraper.pipeline import scrape_article
from scholar_scraper.url_safety import make_async_playwright_route_guard
from scholar_scraper.urls import canonicalize_article_url, looks_like_pdf_source
from scholar_scraper.validate import detect_extraction_issues, has_fatal_issue

FIXTURES = Path(__file__).parent / "fixtures"


def _install_fake_cffi(monkeypatch: pytest.MonkeyPatch, get_fn) -> None:
    fake_requests = types.SimpleNamespace(get=get_fn)
    fake_pkg = types.ModuleType("curl_cffi")
    fake_pkg.requests = fake_requests  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "curl_cffi", fake_pkg)


def _public_addrinfo(host, port, *args, **kwargs):
    if host in {"127.0.0.1", "localhost"}:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]


# --- AUD-003: SSRF redirect guards, 25 MB cap, host matching ---


def test_http_cffi_blocks_redirect_to_loopback_before_request(monkeypatch: pytest.MonkeyPatch) -> None:
    requested_urls: list[str] = []

    class _RedirectResp:
        status_code = 302
        headers = {"location": "http://127.0.0.1:8765/probe"}
        url = "https://public.example.org/start"

        def close(self) -> None:
            pass

    def fake_get(url: str, **kwargs):
        assert kwargs.get("allow_redirects") is False
        requested_urls.append(url)
        return _RedirectResp()

    _install_fake_cffi(monkeypatch, fake_get)
    monkeypatch.setattr(socket, "getaddrinfo", _public_addrinfo)

    backend = HttpBackend()
    with pytest.raises(UnsafeURLError):
        backend.fetch("https://public.example.org/start", ScraperConfig())

    assert requested_urls == ["https://public.example.org/start"]


def test_http_cffi_follows_valid_public_redirect_and_caps_hops(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Resp:
        def __init__(self, status: int, url: str, location: str = "", body: bytes = b"") -> None:
            self.status_code = status
            self.url = url
            self.headers = {"content-type": "text/html"}
            if location:
                self.headers["location"] = location
            self._body = body
            self.encoding = "utf-8"

        def iter_content(self, chunk_size: int = 65536):
            yield self._body

        def close(self) -> None:
            pass

    hops = [
        _Resp(302, "https://public.example.org/a", location="/b"),
        _Resp(200, "https://public.example.org/b", body=b"<html><body>OK</body></html>"),
    ]
    seen: list[str] = []

    def fake_get(url: str, **kwargs):
        seen.append(url)
        return hops.pop(0)

    _install_fake_cffi(monkeypatch, fake_get)
    monkeypatch.setattr(socket, "getaddrinfo", _public_addrinfo)

    res = HttpBackend().fetch("https://public.example.org/a", ScraperConfig())
    assert seen == ["https://public.example.org/a", "https://public.example.org/b"]
    assert res.final_url == "https://public.example.org/b"
    assert "OK" in res.html

    # Excessive redirect loop rejected
    def infinite_redirect(url: str, **kwargs):
        return _Resp(302, url, location=f"{url}/next")

    _install_fake_cffi(monkeypatch, infinite_redirect)
    with pytest.raises(FetchError, match="Too many redirects"):
        HttpBackend().fetch("https://public.example.org/loop", ScraperConfig())
    assert MAX_REDIRECTS >= 5


def test_http_cffi_enforces_25mb_response_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    closed = {"flag": False}

    class _HugeResp:
        status_code = 200
        url = "https://public.example.org/huge"
        headers = {"content-type": "text/html"}
        encoding = "utf-8"

        def iter_content(self, chunk_size: int = 65536):
            chunk = b"a" * (1024 * 1024)
            for _ in range(30):
                yield chunk

        def close(self) -> None:
            closed["flag"] = True

    _install_fake_cffi(monkeypatch, lambda url, **kwargs: _HugeResp())
    monkeypatch.setattr(socket, "getaddrinfo", _public_addrinfo)

    with pytest.raises(FetchError, match=f"{MAX_RESPONSE_BYTES} byte limit"):
        HttpBackend().fetch("https://public.example.org/huge", ScraperConfig())
    assert closed["flag"] is True


def test_http_stdlib_enforces_25mb_response_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "curl_cffi", None)
    monkeypatch.setattr(socket, "getaddrinfo", _public_addrinfo)

    class _FakeHeaders:
        def get_content_type(self) -> str:
            return "text/html"

    class _FakeResp:
        status = 200
        headers = _FakeHeaders()

        def read(self, n: int = -1) -> bytes:
            return b"x" * (MAX_RESPONSE_BYTES + 1)

        def geturl(self) -> str:
            return "https://public.example.org/huge"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    with (
        patch("scholar_scraper.backends.http.public_urlopen", return_value=_FakeResp()),
        pytest.raises(FetchError, match=f"{MAX_RESPONSE_BYTES} byte limit"),
    ):
        HttpBackend().fetch("https://public.example.org/huge", ScraperConfig())


def test_urls_host_matching_rejects_lookalike_domains() -> None:
    # Lookalike hosts must NOT trigger publisher rewrite rules
    for fake_url in (
        "https://evilcell.com/heliyon/pdf/S12345.pdf",
        "https://cell.com.evil.org/heliyon/pdf/S12345.pdf",
        "https://fakenature.com/articles/s41598-024-00001-1.pdf",
        "https://notmdpi.com/2072-6643/15/1/100/pdf",
    ):
        canonical, rules = canonicalize_article_url(fake_url)
        assert canonical == fake_url
        assert rules == []

    assert looks_like_pdf_source("https://notarxiv.org/pdf/1706.03762") is False
    assert looks_like_pdf_source("https://arxiv.org/pdf/1706.03762") is True


def test_async_playwright_route_guard_and_browse_script_guard() -> None:
    import asyncio

    events: list[tuple[str, str]] = []

    class _Route:
        def __init__(self, url: str) -> None:
            self.request = SimpleNamespace(url=url)

        async def continue_(self) -> None:
            events.append(("continue", self.request.url))

        async def abort(self, reason: str) -> None:
            events.append(("abort", f"{reason}:{self.request.url}"))

    def fake_validator(url: str) -> str:
        if "127.0.0.1" in url:
            raise UnsafeURLError("loopback")
        return url

    guard = make_async_playwright_route_guard(validator=fake_validator)

    async def _exercise() -> None:
        await guard(_Route("data:text/plain,ok"))
        await guard(_Route("https://public.example.org/a"))
        await guard(_Route("http://127.0.0.1:8080/secret"))

    asyncio.run(_exercise())
    assert events == [
        ("continue", "data:text/plain,ok"),
        ("continue", "https://public.example.org/a"),
        ("abort", "blockedbyclient:http://127.0.0.1:8080/secret"),
    ]

    script = _build_browse_script("https://public.example.org/paper", filename="out.html", settle_ms=0, timeout_ms=5000)
    assert "page.route(" in script
    assert "blockedbyclient" in script


def test_browser_use_backend_attaches_route_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    routed: list[str] = []

    class _FakePage:
        url = "https://public.example.org/paper"

        async def route(self, pattern: str, handler) -> None:
            routed.append(pattern)

        async def goto(self, url: str, **kwargs) -> None:
            pass

        async def wait_for_timeout(self, ms: int) -> None:
            pass

        async def content(self) -> str:
            return "<html><body>OK</body></html>"

    class _FakeSession:
        def __init__(self, headless: bool = True) -> None:
            self.headless = headless

        async def start(self) -> None:
            pass

        async def get_current_page(self):
            return _FakePage()

        async def stop(self) -> None:
            pass

    bu_pkg = types.ModuleType("browser_use")
    bu_browser = types.ModuleType("browser_use.browser")
    bu_session = types.ModuleType("browser_use.browser.session")
    bu_session.BrowserSession = _FakeSession  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "browser_use", bu_pkg)
    monkeypatch.setitem(sys.modules, "browser_use.browser", bu_browser)
    monkeypatch.setitem(sys.modules, "browser_use.browser.session", bu_session)
    monkeypatch.setattr(socket, "getaddrinfo", _public_addrinfo)

    res = BrowserUseBackend().fetch("https://public.example.org/paper", ScraperConfig(settle_ms=0))
    assert routed == ["**/*"]
    assert "OK" in res.html


# --- AUD-017: validate, extract, enrich, pipeline ---


def test_valid_article_with_head_recaptcha_script_passes() -> None:
    pmc_html = (FIXTURES / "pmc_article.html").read_text(encoding="utf-8")
    with_recaptcha_head = pmc_html.replace(
        "</head>",
        '  <script src="https://www.google.com/recaptcha/api.js" async defer></script>\n</head>',
    )
    res = extract_from_html(
        with_recaptcha_head,
        requested_url="https://pmc.ncbi.nlm.nih.gov/articles/PMC9999999/",
        canonical_url="https://pmc.ncbi.nlm.nih.gov/articles/PMC9999999/",
        final_url="https://pmc.ncbi.nlm.nih.gov/articles/PMC9999999/",
        backend="http",
    )
    issues = detect_extraction_issues(res, raw_sample=with_recaptcha_head)
    assert "captcha_page" not in issues
    assert has_fatal_issue(issues) is False
    assert issues == []


def test_real_captcha_interstitial_still_rejected_as_fatal() -> None:
    captcha_html = (
        "<html><head><title>Security Check</title></head>"
        "<body><div class='g-recaptcha' data-sitekey='abc'></div>"
        "<p>Please complete the captcha verification to continue.</p></body></html>"
    )
    res = extract_from_html(
        captcha_html,
        requested_url="https://example.org/article",
        canonical_url="https://example.org/article",
        final_url="https://example.org/article",
        backend="http",
    )
    issues = detect_extraction_issues(res, raw_sample=captcha_html)
    assert "captcha_page" in issues
    assert has_fatal_issue(issues) is True


def test_multi_article_picks_highest_scoring_container() -> None:
    short_sidebar_article = "Related editorial summary. " * 40  # ~1000 chars >= 800
    full_main_article = "Detailed randomized clinical trial methods and primary outcomes. " * 80  # ~5000 chars
    html = (
        "<html><head><title>Main Study</title></head><body>"
        f"<article class='related-summary'><p>{short_sidebar_article}</p></article>"
        f"<article class='primary-article'><h1>Main Study</h1><p>{full_main_article}</p></article>"
        "</body></html>"
    )
    res = extract_from_html(
        html,
        requested_url="https://example.org/paper",
        canonical_url="https://example.org/paper",
        final_url="https://example.org/paper",
        backend="http",
    )
    assert "Detailed randomized clinical trial methods" in res.body_markdown
    assert len(res.body_markdown) > len(short_sidebar_article) * 2


def test_publication_date_ignores_script_content() -> None:
    html = (
        "<html><head><script>var old = 'Published 01 January 1999';</script></head>"
        "<body><p>Published 15 March 2025</p></body></html>"
    )
    assert publication_date(BeautifulSoup(html, "html.parser")) == "2025-03-15"


def test_corrupt_pdf_raises_extraction_error() -> None:
    with pytest.raises(ExtractionError, match="PDF extraction failed"):
        extract_from_pdf_bytes(
            b"%PDF-1.7\nnot a valid pdf stream at all",
            requested_url="https://example.org/broken.pdf",
            canonical_url="https://example.org/broken.pdf",
            final_url="https://example.org/broken.pdf",
        )


def test_crossref_title_fallback_rejects_mismatched_doi(monkeypatch: pytest.MonkeyPatch) -> None:
    title = "Effects of Berberine Supplementation on Lipid Profiles in Adults"

    def fake_fetch_json(url: str, *, user_agent: str, timeout: float = 20.0):
        if "/works/10.1000%2Foriginal" in url:
            return None  # Force title fallback
        if "query.title=" in url:
            return {
                "message": {
                    "items": [
                        {
                            "DOI": "10.9999/different-work",
                            "title": [title],
                            "author": [{"given": "Wrong", "family": "Author"}],
                        }
                    ]
                }
            }
        return None

    monkeypatch.setattr(enrich, "_fetch_json", fake_fetch_json)
    cfg = ScraperConfig(enrich=True)
    assert enrich.fetch_crossref_metadata(doi="10.1000/original", title=title, config=cfg) is None

    # Also verify enrich_scrape_result refuses to merge a mismatched DOI returned directly
    res = ScrapeResult(
        requested_url="https://example.org/a",
        canonical_url="https://example.org/a",
        url="https://example.org/a",
        retrieval_backend="http",
        title=title,
        doi="10.1000/original",
        body_markdown="x" * 1200,
    )
    with (
        patch(
            "scholar_scraper.enrich.fetch_crossref_metadata",
            return_value={"doi": "10.9999/different-work", "title": title, "authors": ["Wrong Author"]},
        ),
        patch("scholar_scraper.enrich.fetch_pubmed_metadata", return_value=None),
        patch("scholar_scraper.enrich.fetch_unpaywall_metadata", return_value=None),
    ):
        enrich.enrich_scrape_result(res, config=cfg)
    assert res.doi == "10.1000/original"
    assert res.authors == []
    assert "crossref" not in res.external_metadata


def test_jats_plain_title_strips_sub_sup_em() -> None:
    raw = "Effects of CO<sub>2</sub> and Ca<sup>2+</sup> in <em>vivo</em> <strong>models</strong>"
    assert enrich.plain_title(raw) == "Effects of CO2 and Ca2+ in vivo models"
    # Existing safety guarantee: scripts and attributed tags untouched
    assert enrich.plain_title("a <script>x</script>") == "a <script>x</script>"


def test_europe_pmc_registry_abstract_includes_pmcid(monkeypatch: pytest.MonkeyPatch) -> None:
    title = "Example clinical study of magnesium supplementation in adults"
    doi = "10.1234/epmc-test"
    work = {"doi": doi, "title": title, "type": "journal-article", "abstract": ""}
    med = {
        "source": "MED",
        "id": "87654321",
        "pmcid": "PMC9876543",
        "title": title + ".",
        "doi": doi,
        "pubTypeList": {"pubType": ["Journal Article"]},
        "abstractText": "<p>" + "Detailed clinical findings in adults. " * 20 + "</p>",
    }
    monkeypatch.setattr(enrich, "fetch_crossref_metadata", lambda **kw: work)
    monkeypatch.setattr(
        enrich,
        "_fetch_json",
        lambda *a, **kw: {"hitCount": 1, "resultList": {"result": [med]}},
    )

    out = enrich.registry_abstract(doi, title, f"https://doi.org/{doi}", ScraperConfig())
    assert out["pmcid"] == "PMC9876543"
    assert out["external_metadata"]["pubmed"]["pmcid"] == "PMC9876543"


def test_pipeline_retains_pdf_bytes_from_http_backend_without_redownload() -> None:
    buf = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.add_metadata({"/Title": "Prefetched PDF Study on Dietary Polyphenols"})
    writer.write(buf)
    pdf_bytes = buf.getvalue()

    class _PdfHttpBackend:
        name = "http"

        def status(self, config):
            raise NotImplementedError

        def fetch(self, url: str, config: ScraperConfig) -> FetchResult:
            return FetchResult(
                backend="http",
                requested_url=url,
                final_url=url,
                html=pdf_bytes.decode("utf-8", errors="replace"),
                status_code=200,
                content_type="application/pdf",
                raw_bytes=pdf_bytes,
            )

    with (
        patch("scholar_scraper.pipeline.validate_public_url", side_effect=lambda u: u),
        patch(
            "scholar_scraper.pipeline._download_pdf_bytes",
            side_effect=AssertionError("should not re-download PDF bytes"),
        ),
    ):
        res = scrape_article(
            "https://example.org/non-pdf-endpoint",
            config=ScraperConfig(backends=("http",), enrich=False, min_body_chars=0, min_abstract_chars=0),
            registry={"http": _PdfHttpBackend()},
        )
    assert res.title == "Prefetched PDF Study on Dietary Polyphenols"
    assert res.retrieval_backend == "remote_pdf"
