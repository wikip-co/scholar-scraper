from __future__ import annotations

from pathlib import Path

from scholar_scraper.extract import extract_from_html
from scholar_scraper.validate import detect_extraction_issues, has_fatal_issue

FIXTURES = Path(__file__).parent / "fixtures"


def test_extract_pmc_fixture_preserves_article_header_and_ignores_ref_doi() -> None:
    html = (FIXTURES / "pmc_article.html").read_text(encoding="utf-8")
    res = extract_from_html(
        html,
        requested_url="https://pmc.ncbi.nlm.nih.gov/articles/PMC9999999/",
        canonical_url="https://pmc.ncbi.nlm.nih.gov/articles/PMC9999999/",
        final_url="https://pmc.ncbi.nlm.nih.gov/articles/PMC9999999/",
        backend="http",
    )
    assert res.title == "Polyphenol Supplementation Improves Vascular Endothelial Function in Healthy Adults"
    assert res.authors == ["Jane Doe", "John Smith"]
    assert res.doi == "10.1371/journal.pone.0123456"
    assert res.pmid == "34567890"
    assert res.journal == "PLOS ONE"
    assert res.citation_pdf_url == "https://pmc.ncbi.nlm.nih.gov/articles/PMC9999999/pdf/pone.0123456.pdf"
    assert "flow-mediated dilation" in res.abstract.lower()
    assert "brachial artery" in res.body_markdown.lower()
    assert "PMC Home" not in res.body_markdown
    issues = detect_extraction_issues(res, raw_sample=html)
    assert issues == []


def test_extract_nature_fixture_strips_machine_generated_prefix_and_cookie_banner() -> None:
    html = (FIXTURES / "nature_article.html").read_text(encoding="utf-8")
    res = extract_from_html(
        html,
        requested_url="https://www.nature.com/articles/s41591-024-00099-x",
        canonical_url="https://www.nature.com/articles/s41591-024-00099-x",
        final_url="https://www.nature.com/articles/s41591-024-00099-x",
        backend="http",
    )
    assert not res.abstract.lower().startswith("text is machine generated")
    assert "HbA1c" in res.abstract
    assert "Accept all cookies" not in res.body_markdown
    assert len(res.body_markdown) >= 400


def test_challenge_fixture_flagged_fatal() -> None:
    html = (FIXTURES / "challenge_cloudflare.html").read_text(encoding="utf-8")
    res = extract_from_html(
        html,
        requested_url="https://publisher.example.org/article",
        canonical_url="https://publisher.example.org/article",
        final_url="https://publisher.example.org/article",
        backend="http",
    )
    issues = detect_extraction_issues(res, raw_sample=html)
    assert has_fatal_issue(issues) is True
    assert "challenge_page" in issues
    assert "invalid_title" in issues


def test_platform_name_never_blocks_registry_journal_enrichment():
    url = "https://example.org/paper"
    html = '<meta property="og:site_name" content="MDPI"><title>Trial</title>'
    def extract(text):
        return extract_from_html(text, requested_url=url, canonical_url=url, final_url=url, backend="http")
    assert not extract(html).journal
    assert extract(html + '<meta name="citation_journal_title" content="Foods">').journal == "Foods"
