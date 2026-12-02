"""anomalyco/browse Rust CLI adapter (`browse execute --timeoutMs <ms> --code <code>`)."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from typing import Any

from ..config import ScraperConfig
from ..errors import FetchError
from ..models import BackendStatus, FetchResult
from ..url_safety import validate_public_url


def _build_browse_script(url: str, *, settle_ms: int, timeout_ms: int) -> str:
    url_json = json.dumps(url)
    return (
        "try {\n"
        f"  await page.goto({url_json}, {{ waitUntil: 'domcontentloaded', timeout: {timeout_ms} }});\n"
        f"  await page.waitForTimeout({max(0, settle_ms)});\n"
        "  const finalUrl = page.url();\n"
        "  const html = await page.content();\n"
        "  return JSON.stringify({ finalUrl, html });\n"
        "} finally {\n"
        "  try { await page.close(); } catch {}\n"
        "}"
    )


def _extract_first_json_object(text: str) -> dict[str, Any]:
    """Extract the first JSON object from browse stdout (ignoring tab/aftermath footer lines)."""
    decoder = json.JSONDecoder()
    for idx, ch in enumerate(text):
        if ch == "{":
            try:
                obj, _ = decoder.raw_decode(text[idx:])
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                continue
    raise FetchError(f"browse execute returned non-JSON output: {text[:300]}")


class BrowseBackend:
    name = "browse"

    def _resolve_binary(self, config: ScraperConfig) -> str | None:
        return shutil.which(config.browse_bin)

    def status(self, config: ScraperConfig) -> BackendStatus:
        binary = self._resolve_binary(config)
        if not binary:
            return BackendStatus(self.name, False, f"{config.browse_bin!r} not found on PATH")
        return BackendStatus(self.name, True, f"cli available at {binary}")

    def fetch(self, url: str, config: ScraperConfig) -> FetchResult:
        validate_public_url(url)
        binary = self._resolve_binary(config)
        if not binary:
            raise FetchError(f"browse CLI not found ({config.browse_bin!r})")

        timeout_ms = max(5000, int(config.timeout_seconds * 1000))
        script = _build_browse_script(url, settle_ms=config.settle_ms, timeout_ms=timeout_ms)
        cmd = [
            binary,
            "execute",
            "--timeoutMs",
            str(timeout_ms),
            "--code",
            script,
        ]
        started = time.perf_counter()
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=config.timeout_seconds + 15,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise FetchError(f"browse execute timed out after {config.timeout_seconds}s") from exc

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        stdout = (proc.stdout or "").strip()
        if proc.returncode != 0:
            detail = (proc.stderr or stdout).strip()[:400]
            raise FetchError(f"browse execute failed (exit {proc.returncode}): {detail}")
        if not stdout:
            raise FetchError(f"browse execute returned no output: {(proc.stderr or '').strip()[:300]}")

        payload = _extract_first_json_object(stdout)
        # Support both direct {finalUrl, html} (Rust browse) and wrapped {ok, value: {finalUrl, html}}
        value = payload.get("value") if isinstance(payload.get("value"), dict) else payload
        if "html" not in value and "finalUrl" not in value:
            raise FetchError(f"browse execute did not return {{finalUrl, html}}: {stdout[:300]}")

        final_url = str(value.get("finalUrl") or url)
        validate_public_url(final_url)
        html = str(value.get("html") or "")
        return FetchResult(
            backend=self.name,
            requested_url=url,
            final_url=final_url,
            html=html,
            status_code=200 if html else 0,
            content_type="text/html",
            duration_ms=elapsed_ms,
        )
