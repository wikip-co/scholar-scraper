from __future__ import annotations

import io
import json
import subprocess
from unittest.mock import patch

import pytest

from scholar_scraper.backends import (
    AgentBrowserBackend,
    BrowseBackend,
    FirecrawlBackend,
    FlareSolverrBackend,
    get_backend,
)
from scholar_scraper.config import ScraperConfig
from scholar_scraper.errors import FetchError, InvalidArgumentError


def test_get_backend_rejects_unknown() -> None:
    with pytest.raises(InvalidArgumentError, match="Unknown backend"):
        get_backend("not-a-backend")


def test_browse_backend_invokes_rust_execute_and_reads_file(tmp_path) -> None:
    cfg = ScraperConfig(browse_bin="browse", settle_ms=500, timeout_seconds=30)
    backend = BrowseBackend()
    written_html = tmp_path / "scholar-out.html"
    written_html.write_text(
        "<html><title>Paper</title><body><article>Body text</article></body></html>",
        encoding="utf-8",
    )

    raw_stdout = (
        json.dumps(
            {
                "finalUrl": "https://example.org/final",
                "htmlPath": str(written_html),
                "htmlLen": 75,
            }
        )
        + "\n\nPage: 1 navigation\n"
    )
    fake_proc = subprocess.CompletedProcess(["browse"], 0, raw_stdout, "")
    with (
        patch("scholar_scraper.backends.browse.validate_public_url", side_effect=lambda u: u),
        patch("shutil.which", return_value="/usr/local/bin/browse"),
        patch("subprocess.run", return_value=fake_proc) as mock_run,
    ):
        res = backend.fetch("https://example.org/start", cfg)

    assert res.backend == "browse"
    assert res.final_url == "https://example.org/final"
    assert "<article>Body text</article>" in res.html
    assert not written_html.exists()
    cmd = mock_run.call_args.args[0]
    assert cmd[:5] == ["/usr/local/bin/browse", "execute", "--timeoutMs", "30000", "--code"]
    assert "files.write(" in cmd[5]
    assert "page.close()" in cmd[5]


def test_firecrawl_backend_parses_html_and_markdown() -> None:
    cfg = ScraperConfig(firecrawl_base_url="http://127.0.0.1:3002", firecrawl_api_key="fc-test")
    backend = FirecrawlBackend()

    payload = json.dumps(
        {
            "success": True,
            "data": {
                "html": "<html><head><meta name='citation_doi' content='10.1000/fc'></head><body>Hello</body></html>",
                "markdown": "# Firecrawl Markdown\n\nFull article content.",
                "metadata": {"sourceURL": "https://example.org/paper", "statusCode": 200},
            },
        }
    ).encode("utf-8")

    class _FakeResp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    with (
        patch("scholar_scraper.backends.firecrawl.validate_public_url", side_effect=lambda u: u),
        patch("scholar_scraper.backends.firecrawl.urlopen", return_value=_FakeResp(payload)),
    ):
        res = backend.fetch("https://example.org/paper", cfg)

    assert res.backend == "firecrawl"
    assert res.markdown.startswith("# Firecrawl Markdown")
    assert res.status_code == 200


def test_flaresolverr_backend_handles_ok_and_error() -> None:
    cfg = ScraperConfig(flaresolverr_url="http://127.0.0.1:8191/v1")
    backend = FlareSolverrBackend()

    ok_payload = json.dumps(
        {
            "status": "ok",
            "solution": {
                "url": "https://example.org/solved",
                "status": 200,
                "response": "<html><body>Solved</body></html>",
            },
        }
    ).encode("utf-8")

    class _FakeResp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    with (
        patch("scholar_scraper.backends.flaresolverr.validate_public_url", side_effect=lambda u: u),
        patch("scholar_scraper.backends.flaresolverr.urlopen", return_value=_FakeResp(ok_payload)),
    ):
        res = backend.fetch("https://example.org/challenge", cfg)
    assert res.final_url == "https://example.org/solved"
    assert "Solved" in res.html

    err_payload = json.dumps({"status": "error", "message": "timeout"}).encode("utf-8")
    with (
        patch("scholar_scraper.backends.flaresolverr.validate_public_url", side_effect=lambda u: u),
        patch("scholar_scraper.backends.flaresolverr.urlopen", return_value=_FakeResp(err_payload)),
        pytest.raises(FetchError, match="flaresolverr failed"),
    ):
        backend.fetch("https://example.org/challenge", cfg)


def test_agent_browser_strips_ambient_env_and_closes_session() -> None:
    cfg = ScraperConfig(agent_browser_bin="agent-browser", settle_ms=0)
    backend = AgentBrowserBackend()
    calls: list[tuple[list[str], dict[str, str]]] = []

    def fake_run(cmd, *, text, capture_output, env, timeout, check):
        calls.append((cmd, env))
        action = cmd[4]
        if action == "eval" and "outerHTML" in cmd[5]:
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"success": True, "data": {"result": "<html>OK</html>"}}), "")
        if action == "eval" and "location.href" in cmd[5]:
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"success": True, "data": {"result": "https://example.org/done"}}), "")
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"success": True, "data": {}}), "")

    with (
        patch.dict("os.environ", {"AGENT_BROWSER_PROFILE": "/secret/profile", "AGENT_BROWSER_CDP": "ws://evil"}),
        patch("scholar_scraper.backends.agent_browser.validate_public_url", side_effect=lambda u: u),
        patch("shutil.which", return_value="/usr/bin/agent-browser"),
        patch("subprocess.run", side_effect=fake_run),
    ):
        res = backend.fetch("https://example.org/start", cfg)

    assert res.final_url == "https://example.org/done"
    assert calls[-1][0][4] == "close"
    for _, call_env in calls:
        assert "AGENT_BROWSER_PROFILE" not in call_env
        assert "AGENT_BROWSER_CDP" not in call_env
