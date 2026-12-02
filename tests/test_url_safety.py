from __future__ import annotations

import socket
from unittest.mock import patch

import pytest

from scholar_scraper.errors import UnsafeURLError
from scholar_scraper.url_safety import validate_public_url, validate_service_url


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.1", "169.254.169.254", "::1", "fc00::1"])
def test_non_public_ips_rejected(ip: str) -> None:
    with (
        patch("socket.getaddrinfo", return_value=[(socket.AF_INET, 1, 6, "", (ip, 443))]),
        pytest.raises(UnsafeURLError),
    ):
        validate_public_url("https://example.org/article")


def test_validate_service_url_allows_loopback_blocks_bad_scheme() -> None:
    assert validate_service_url("http://127.0.0.1:3002/v1/scrape") == "http://127.0.0.1:3002/v1/scrape"
    with pytest.raises(UnsafeURLError):
        validate_service_url("file:///etc/passwd")
