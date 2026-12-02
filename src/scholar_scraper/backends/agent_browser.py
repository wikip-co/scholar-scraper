"""Optional vercel-labs/agent-browser CLI adapter with isolated sessions and env sanitization."""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from ..config import ScraperConfig
from ..errors import FetchError
from ..models import BackendStatus, FetchResult
from ..url_safety import validate_public_url

_STRIPPED_ENV_VARS: tuple[str, ...] = (
    "AGENT_BROWSER_PROFILE",
    "AGENT_BROWSER_STATE",
    "AGENT_BROWSER_CDP",
    "AGENT_BROWSER_HEADERS",
    "AGENT_BROWSER_COOKIES",
    "AGENT_BROWSER_USER_DATA_DIR",
    "AGENT_BROWSER_STORAGE_STATE",
    "AGENT_BROWSER_SESSION",
    "AGENT_BROWSER_HEADED",
    "AGENT_BROWSER_CONFIG",
)


def _run_json(
    binary: str,
    session: str,
    args: list[str],
    *,
    env: dict[str, str],
    timeout: float,
) -> dict[str, Any]:
    proc = subprocess.run(
        [binary, "--json", "--session", session, *args],
        text=True,
        capture_output=True,
        env=env,
        timeout=timeout,
        check=False,
    )
    text = (proc.stdout or "").strip() or (proc.stderr or "").strip()
    if not text:
        raise FetchError("agent-browser produced no output")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise FetchError(f"agent-browser returned non-JSON: {text[:250]}") from exc
    if proc.returncode != 0 or not payload.get("success", False):
        raise FetchError(str(payload.get("error") or "agent-browser command failed"))
    return payload.get("data") or {}


class AgentBrowserBackend:
    name = "agent-browser"

    def status(self, config: ScraperConfig) -> BackendStatus:
        binary = shutil.which(config.agent_browser_bin)
        if not binary:
            return BackendStatus(self.name, False, f"{config.agent_browser_bin!r} not found on PATH")
        return BackendStatus(self.name, True, f"cli available at {binary}")

    def fetch(self, url: str, config: ScraperConfig) -> FetchResult:
        validate_public_url(url)
        binary = shutil.which(config.agent_browser_bin)
        if not binary:
            raise FetchError(f"agent-browser CLI not found ({config.agent_browser_bin!r})")

        env = os.environ.copy()
        for key in _STRIPPED_ENV_VARS:
            env.pop(key, None)
        if config.agent_browser_executable_path:
            env["AGENT_BROWSER_EXECUTABLE_PATH"] = config.agent_browser_executable_path
        env.setdefault("AGENT_BROWSER_IDLE_TIMEOUT_MS", "10000")

        session = f"scholar-scraper-{secrets.token_hex(6)}"
        started = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="scholar-ab-") as tmp:
            cfg_file = Path(tmp) / "agent-browser.json"
            cfg_file.write_text('{"headed": false}\n', encoding="utf-8")
            env["AGENT_BROWSER_CONFIG"] = str(cfg_file)
            try:
                _run_json(binary, session, ["open", url], env=env, timeout=config.timeout_seconds)
                if config.settle_ms > 0:
                    with contextlib.suppress(FetchError, subprocess.TimeoutExpired):
                        _run_json(binary, session, ["wait", str(config.settle_ms)], env=env, timeout=15)
                html_data = _run_json(
                    binary,
                    session,
                    ["eval", "document.documentElement.outerHTML"],
                    env=env,
                    timeout=15,
                )
                url_data = _run_json(binary, session, ["eval", "location.href"], env=env, timeout=10)
            finally:
                with contextlib.suppress(Exception):
                    _run_json(binary, session, ["close"], env=env, timeout=10)

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        final_url = str(url_data.get("result") or url)
        validate_public_url(final_url)
        html = str(html_data.get("result") or "")
        return FetchResult(
            backend=self.name,
            requested_url=url,
            final_url=final_url,
            html=html,
            status_code=200 if html else 0,
            content_type="text/html",
            duration_ms=elapsed_ms,
        )
