from bs4 import BeautifulSoup

from scholar_scraper.extract import publication_date
from scholar_scraper.urls import extract_doi_from_url


def test_visible_date_over_acceptance_and_issue():
    html = '<meta name="dc.date" content="2025-12-15"><meta name="citation_date" content="2026-02-01">'
    for visible, expected in [("Published 23 January 2026", "2026-01-23"),
                              ("Published: 20 August 2025", "2025-08-20")]:
        assert publication_date(BeautifulSoup(html+visible, "html.parser")) == expected
    assert publication_date(BeautifulSoup(html, "html.parser")) == "2026-02-01"


def test_oxford_page_number():
    assert extract_doi_from_url("https://academic.oup.com/ced/advance-article/doi/10.1093/ced/llaf388/8238406") == "10.1093/ced/llaf388"


def test_frontiers_history_after_references_beats_online_acceptance():
    html = ('<meta name="citation_online_date" content="2025/12/15">' + 'content ' * 2000
            + "Accepted 15 December 2025 Published 23 January 2026")
    assert publication_date(BeautifulSoup(html, "html.parser")) == "2026-01-23"
