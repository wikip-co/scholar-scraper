from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

import pytest

from scholar_scraper.config import ScraperConfig
from scholar_scraper.errors import ExtractionError
from scholar_scraper.models import BackendStatus, FetchResult
from scholar_scraper.pipeline import scrape_article

FIXTURES = Path(__file__).parent / "fixtures"


@dataclass
class _StubBackend:
    name: str
    html: str = ""
    markdown: str = ""
    fail_with: Exception | None = None

    def status(self, config: ScraperConfig) -> BackendStatus:
        return BackendStatus(self.name, True, "stub")

    def fetch(self, url: str, config: ScraperConfig) -> FetchResult:
        if self.fail_with is not None:
            raise self.fail_with
        return FetchResult(
            backend=self.name,
            requested_url=url,
            final_url=url,
            html=self.html,
            markdown=self.markdown,
            status_code=200,
            duration_ms=5.0,
        )


def test_ladder_recovers_from_challenge_using_fallback_backend() -> None:
    challenge_html = (FIXTURES / "challenge_cloudflare.html").read_text(encoding="utf-8")
    pmc_html = (FIXTURES / "pmc_article.html").read_text(encoding="utf-8")

    registry = {
        "http": _StubBackend("http", html=challenge_html),
        "browse": _StubBackend("browse", html=pmc_html),
    }
    cfg = ScraperConfig(backends=("http", "browse"), enrich=False)

    with patch("scholar_scraper.pipeline.validate_public_url", side_effect=lambda u: u):
        res = scrape_article(
            "https://pmc.ncbi.nlm.nih.gov/articles/PMC9999999/",
            config=cfg,
            registry=registry,
        )

    assert res.retrieval_backend == "browse"
    assert res.retrieval_issues == []
    assert [a.backend for a in res.attempts] == ["http", "browse"]
    assert res.attempts[0].ok is False
    assert res.attempts[1].ok is True


def test_ladder_short_circuits_on_clean_first_backend() -> None:
    pmc_html = (FIXTURES / "pmc_article.html").read_text(encoding="utf-8")
    registry = {
        "http": _StubBackend("http", html=pmc_html),
        "browse": _StubBackend("browse", fail_with=AssertionError("should not run")),
    }
    cfg = ScraperConfig(backends=("http", "browse"), enrich=False)

    with patch("scholar_scraper.pipeline.validate_public_url", side_effect=lambda u: u):
        res = scrape_article(
            "https://pmc.ncbi.nlm.nih.gov/articles/PMC9999999/",
            config=cfg,
            registry=registry,
        )

    assert res.retrieval_backend == "http"
    assert len(res.attempts) == 1


def test_html_file_snapshot_skips_network_and_rejects_challenge() -> None:
    pmc_path = FIXTURES / "pmc_article.html"
    cfg = ScraperConfig(enrich=False)
    res = scrape_article(
        "https://pmc.ncbi.nlm.nih.gov/articles/PMC9999999/",
        config=cfg,
        html_file=pmc_path,
    )
    assert res.retrieval_backend == "html_file"
    assert res.doi == "10.1371/journal.pone.0123456"

    with pytest.raises(ExtractionError):
        scrape_article(
            "https://example.org/blocked",
            config=cfg,
            html_file=FIXTURES / "challenge_cloudflare.html",
        )


@pytest.mark.parametrize("matching_doi", [True, False])
def test_oa_pdf_fallback_recovers_full_text_on_paywalled_html(matching_doi) -> None:
    paywall_html = (FIXTURES / "paywall_abstract_only.html").read_text(encoding="utf-8")
    registry = {"http": _StubBackend("http", html=paywall_html)}
    cfg = ScraperConfig(backends=("http",), enrich=True, oa_pdf_fallback=True, unpaywall_email="ops@example.org")

    fake_pdf_res = scrape_article(
        "https://pmc.ncbi.nlm.nih.gov/articles/PMC9999999/",
        config=ScraperConfig(enrich=False),
        html_file=FIXTURES / "pmc_article.html",
    )
    if matching_doi:
        fake_pdf_res.doi = "10.1002/paywall.2024.001"

    with (
        patch("scholar_scraper.pipeline.validate_public_url", side_effect=lambda u: u),
        patch("scholar_scraper.enrich.fetch_crossref_metadata", return_value=None),
        patch("scholar_scraper.enrich.fetch_pubmed_metadata", return_value=None),
        patch(
            "scholar_scraper.enrich.fetch_unpaywall_metadata",
            return_value={"is_open_access": True, "url_for_pdf": "https://oa.example.org/paper.pdf", "oa_pdf_urls": ["https://oa.example.org/paper.pdf"]},
        ),
        patch("scholar_scraper.pipeline._download_pdf_bytes", return_value=(b"%PDF-1.7", "https://oa.example.org/paper.pdf")),
        patch("scholar_scraper.pipeline.extract_from_pdf_bytes", return_value=fake_pdf_res),
    ):
        res = scrape_article(
            "https://onlinelibrary.wiley.com/doi/abs/10.1002/paywall.2024.001",
            config=cfg,
            registry=registry,
        )

    assert res.oa_pdf_recovered is matching_doi
    if not matching_doi:
        assert res.retrieval_issues
        return
    assert len(res.body_markdown) >= 800
    assert res.retrieval_issues == []


def test_preview_gets_one_browser_attempt() -> None:
    html = (FIXTURES / "pmc_article.html").read_text()
    preview = html.replace("</p>", " Preview of subscription content</p>")
    with patch("scholar_scraper.pipeline.validate_public_url"):
        result = scrape_article(
            "https://example.org/paper",
            config=ScraperConfig(backends=("http", "browse"), enrich=False),
            registry={"http": _StubBackend("http", html=preview), "browse": _StubBackend("browse", html=html)},
        )
    assert "publisher_preview" in result.attempts[0].issues
    assert result.retrieval_backend == "browse"


def test_ojs_pdf_never_navigates_browser():
    from scholar_scraper.errors import FetchError
    with patch("scholar_scraper.pipeline._download_pdf_bytes", side_effect=OSError), \
            patch("scholar_scraper.pipeline.get_backend") as backend, pytest.raises(FetchError):
        scrape_article("https://example.org/journal/article/download/4582/4974")
    backend.assert_not_called()


def test_pdf_attachment_on_html_url_never_falls_back_to_browser():
    from scholar_scraper.errors import FetchError
    with patch("scholar_scraper.pipeline.validate_public_url"), \
            patch("scholar_scraper.pipeline._download_pdf_bytes", side_effect=OSError), \
            patch("scholar_scraper.pipeline.get_backend", return_value=_StubBackend("http", html="%PDF-")) as backend, \
            pytest.raises(FetchError):
        scrape_article("https://example.org/document", backends=("http","browse"))
    assert backend.call_count == 1
