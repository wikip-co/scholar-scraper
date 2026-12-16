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


def test_registry_abstract_requires_exact_work(monkeypatch, capsys):
    from scholar_scraper import enrich
    work = dict(title="Ginger in adults with type 2 diabetes", doi="10.1234/abc", abstract="Results...",
                type="journal-article", updates=[{"type": "correction"}])
    monkeypatch.setattr(enrich, "fetch_crossref_metadata", lambda **kw: work)
    monkeypatch.setattr(enrich, "fetch_pubmed_metadata", lambda **kw: {"doi": "10.1234/other"})
    cmd = ["registry-abstract", "--url", "https://doi.org/10.1234/abc", "--doi", work["doi"], "--title"]
    assert main(cmd + [work["title"] + "."]) == 0
    row = json.loads(capsys.readouterr().out)["result"]
    assert row["retrieval_issues"] == ["abstract_only"]
    assert row["external_metadata"]["crossref"]["updates"] == work["updates"]
    assert not row["external_metadata"]["pubmed"]
    assert main(cmd + [work["title"].replace("2", "1")]) == 1
    assert json.loads(capsys.readouterr().err)["code"] == "identity_mismatch"
    work["doi"] = "10.1234/else"
    assert main(cmd + [work["title"]]) == 1
    assert json.loads(capsys.readouterr().err)["code"] == "identity_mismatch"
