"""anomalyco/browse Rust CLI adapter (`browse execute --timeoutMs <ms> --code <code>`).

Uses `files.write()` inside `browse execute` so large HTML pages (100KB-1MB+) are never
truncated by stdout limits, then reads and removes the temporary HTML file cleanly.
"""

from __future__ import annotations

import json
import secrets
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from ..config import ScraperConfig
from ..errors import FetchError
from ..models import BackendStatus, FetchResult
from ..url_safety import validate_public_url


def _build_browse_script(
    url: str,
    *,
    filename: str,
    settle_ms: int,
    timeout_ms: int,
) -> str:
    url_json = json.dumps(url)
    file_json = json.dumps(filename)
    return (
        "try {\n"
        "  await page.route('**/*', async (route) => {\n"
        "    const reqUrl = route.request().url() || '';\n"
        "    try {\n"
        "      const parsed = new URL(reqUrl);\n"
        "      const proto = parsed.protocol.toLowerCase();\n"
        "      if (proto === 'data:' || proto === 'blob:' || proto === 'about:') { return route.continue(); }\n"
        "      if ((proto !== 'http:' && proto !== 'https:') || parsed.username || parsed.password) { return route.abort('blockedbyclient'); }\n"
        "      const host = parsed.hostname.toLowerCase().replace(/^\\[|\\]$/g, '');\n"
        "      if (!host || host === 'localhost' || host.endsWith('.localhost') || host.endsWith('.local') ||\n"
        "          host === '::1' || host === '::' || host.startsWith('fc') || host.startsWith('fd') || host.startsWith('fe80:') ||\n"
        "          /^127\\./.test(host) || /^10\\./.test(host) || /^169\\.254\\./.test(host) || /^192\\.168\\./.test(host) ||\n"
        "          /^0\\./.test(host) || /^172\\.(1[6-9]|2\\d|3[01])\\./.test(host)) {\n"
        "        return route.abort('blockedbyclient');\n"
        "      }\n"
        "      return route.continue();\n"
        "    } catch {\n"
        "      return route.abort('blockedbyclient');\n"
        "    }\n"
        "  });\n"
        f"  await page.goto({url_json}, {{ waitUntil: 'domcontentloaded', timeout: {timeout_ms} }});\n"
        f"  await page.waitForTimeout({max(0, settle_ms)});\n"
        "  const finalUrl = page.url();\n"
        "  const total = await page.evaluate(() => {\n"
        "    const dt = document.doctype ? new XMLSerializer().serializeToString(document.doctype) : '';\n"
        "    const full = dt + document.documentElement.outerHTML;\n"
        "    globalThis.__ssHtml = full;\n"
        "    return Math.min(full.length, 10000000);\n"
        "  });\n"
        "  const chunk = 48000;\n"
        "  let html = '';\n"
        "  for (let off = 0; off < total; off += chunk) {\n"
        "    html += await page.evaluate((p) => (globalThis.__ssHtml || '').slice(p.o, p.o + p.n), { o: off, n: chunk });\n"
        "  }\n"
        f"  await files.write({file_json}, html);\n"
        f"  return JSON.stringify({{ finalUrl, htmlPath: files.path({file_json}), htmlLen: html.length }});\n"
        "} finally {\n"
        "  try { await page.evaluate(() => { delete globalThis.__ssHtml; }); } catch {}\n"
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
        filename = f"scholar-scraper-{secrets.token_hex(8)}.html"
        script = _build_browse_script(
            url,
            filename=filename,
            settle_ms=config.settle_ms,
            timeout_ms=timeout_ms,
        )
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
        value = payload.get("value") if isinstance(payload.get("value"), dict) else payload

        html = ""
        html_path_raw = value.get("htmlPath")
        if isinstance(html_path_raw, str) and html_path_raw.strip():
            html_file = Path(html_path_raw)
            try:
                if not html_file.is_file():
                    raise FetchError(f"browse execute did not write HTML file: {html_file}")
                html = html_file.read_text(encoding="utf-8", errors="replace")
            finally:
                html_file.unlink(missing_ok=True)
        elif "html" in value:
            html = str(value.get("html") or "")
        else:
            raise FetchError(f"browse execute did not return htmlPath or html: {stdout[:300]}")

        final_url = str(value.get("finalUrl") or url)
        validate_public_url(final_url)
        return FetchResult(
            backend=self.name,
            requested_url=url,
            final_url=final_url,
            html=html,
            status_code=200 if html else 0,
            content_type="text/html",
            duration_ms=elapsed_ms,
        )
