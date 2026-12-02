from __future__ import annotations

import json
from pathlib import Path

from scholar_scraper.cli import main

FIXTURES = Path(__file__).parent / "fixtures"


def test_cli_canonicalize_json(capsys) -> None:
    code = main(["canonicalize", "https://journals.sagepub.com/doi/pdfdirect/10.1177/123456", "--compact"])
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["ok"] is True
    assert payload["result"]["canonical_url"] == "https://journals.sagepub.com/doi/full/10.1177/123456"


def test_cli_scrape_html_file_and_markdown_out(tmp_path: Path, capsys) -> None:
    md_out = tmp_path / "article.md"
    code = main(
        [
            "scrape",
            "https://pmc.ncbi.nlm.nih.gov/articles/PMC9999999/",
            "--html-file",
            str(FIXTURES / "pmc_article.html"),
            "--no-enrich",
            "--markdown-out",
            str(md_out),
            "--compact",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["ok"] is True
    assert payload["result"]["doi"] == "10.1371/journal.pone.0123456"
    assert md_out.is_file()
    assert "## Abstract" in md_out.read_text(encoding="utf-8")


def test_cli_backends_status_json(capsys) -> None:
    code = main(["backends", "--compact"])
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["ok"] is True
    names = {item["name"] for item in payload["result"]["backends"]}
    assert {"http", "browse", "firecrawl", "scrapling", "agent-browser", "flaresolverr", "browser-use"} <= names
