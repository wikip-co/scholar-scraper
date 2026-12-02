from __future__ import annotations

import pytest

from scholar_scraper.urls import (
    canonicalize_article_url,
    dois_match,
    extract_doi_from_url,
    extract_pmid_from_url,
    looks_like_pdf_source,
    normalize_doi,
)


@pytest.mark.parametrize(
    ("raw_url", "expected_url", "expected_rule"),
    [
        (
            "https://journals.sagepub.com/doi/pdfdirect/10.1177/12345678",
            "https://journals.sagepub.com/doi/full/10.1177/12345678",
            "sage_pdf_to_full",
        ),
        (
            "https://onlinelibrary.wiley.com/doi/pdfdirect/10.1002/ptr.7777",
            "https://onlinelibrary.wiley.com/doi/abs/10.1002/ptr.7777",
            "wiley_pdf_to_abs",
        ),
        (
            "https://www.tandfonline.com/doi/pdf/10.1080/10408398.2024.12345",
            "https://www.tandfonline.com/doi/full/10.1080/10408398.2024.12345",
            "tandf_pdf_to_full",
        ),
        (
            "https://pubs.acs.org/doi/pdf/10.1021/acs.jafc.4c00001",
            "https://pubs.acs.org/doi/abs/10.1021/acs.jafc.4c00001",
            "acs_pdf_to_abs",
        ),
        (
            "https://link.springer.com/content/pdf/10.1007/s00394-024-0001-x.pdf",
            "https://link.springer.com/article/10.1007/s00394-024-0001-x",
            "springer_pdf_to_article",
        ),
        (
            "https://www.nature.com/articles/s41598-024-00001-1.pdf",
            "https://www.nature.com/articles/s41598-024-00001-1",
            "nature_strip_pdf",
        ),
        (
            "https://www.sciencedirect.com/science/article/pii/S000291652400001X/pdfft",
            "https://www.sciencedirect.com/science/article/pii/S000291652400001X",
            "sciencedirect_strip_pdfft",
        ),
        (
            "https://academic.oup.com/ajcn/advance-article-pdf/doi/10.1093/ajcn/nqae001/12345.pdf",
            "https://doi.org/10.1093/ajcn/nqae001",
            "oup_advance_pdf_to_doi",
        ),
        (
            "https://www.mdpi.com/2072-6643/15/1/100/pdf",
            "https://www.mdpi.com/2072-6643/15/1/100",
            "mdpi_strip_pdf",
        ),
        (
            "https://www.frontiersin.org/articles/10.3389/fnut.2024.12345/pdf",
            "https://www.frontiersin.org/articles/10.3389/fnut.2024.12345/full",
            "frontiers_pdf_to_full",
        ),
        (
            "https://www.cell.com/heliyon/pdf/S2405844024000011.pdf",
            "https://www.cell.com/heliyon/fulltext/S2405844024000011",
            "cell_heliyon_pdf_to_fulltext",
        ),
        (
            "https://nutritionj.biomedcentral.com/counter/pdf/10.1186/s12937-024-00001-1.pdf",
            "https://nutritionj.biomedcentral.com/articles/10.1186/s12937-024-00001-1",
            "bmc_counter_pdf_to_articles",
        ),
    ],
)
def test_canonicalize_article_url_rewrites_publishers(
    raw_url: str, expected_url: str, expected_rule: str
) -> None:
    canonical, rules = canonicalize_article_url(raw_url)
    assert canonical == expected_url
    assert rules == [expected_rule]


def test_passthrough_and_identifier_helpers() -> None:
    url = "https://pmc.ncbi.nlm.nih.gov/articles/PMC3011127/"
    assert canonicalize_article_url(url) == (url, [])
    assert normalize_doi("https://doi.org/10.1000/test.123.") == "10.1000/test.123"
    assert extract_doi_from_url("https://onlinelibrary.wiley.com/doi/abs/10.1002/ptr.7777") == "10.1002/ptr.7777"
    assert extract_pmid_from_url("https://pubmed.ncbi.nlm.nih.gov/34567890/") == "34567890"
    assert looks_like_pdf_source("https://arxiv.org/pdf/1706.03762.pdf") is True
    assert looks_like_pdf_source("/tmp/paper.pdf") is True
    assert looks_like_pdf_source("https://pmc.ncbi.nlm.nih.gov/articles/PMC3011127/") is False


@pytest.mark.parametrize(
    ("url", "expected_doi"),
    [
        (
            "https://www.frontiersin.org/articles/10.3389/fnut.2020.00050/full",
            "10.3389/fnut.2020.00050",
        ),
        (
            "https://www.frontiersin.org/articles/10.3389/fnut.2020.00050/abstract?utm_source=test",
            "10.3389/fnut.2020.00050",
        ),
        (
            "https://onlinelibrary.wiley.com/doi/pdfdirect/10.1002/ptr.7777",
            "10.1002/ptr.7777",
        ),
        (
            "https://link.springer.com/content/pdf/10.1186/s12937-020-00547-9.pdf",
            "10.1186/s12937-020-00547-9",
        ),
        (
            "https://www.biorxiv.org/content/10.1101/2020.05.01.071522v2.full",
            "10.1101/2020.05.01.071522v2",
        ),
    ],
)
def test_extract_doi_from_url_strips_publisher_suffixes(url: str, expected_doi: str) -> None:
    assert extract_doi_from_url(url) == expected_doi


def test_dois_match_handles_versions_and_rejects_different_papers() -> None:
    assert dois_match("10.1101/2020.05.01.071522v2", "10.1101/2020.05.01.071522") is True
    assert dois_match("10.3389/FNUT.2020.00050", "10.3389/fnut.2020.00050") is True
    assert dois_match("10.1000/paperA", "10.1000/paperB") is False
