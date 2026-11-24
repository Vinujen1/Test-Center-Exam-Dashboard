from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.security.headers import BASE_HEADERS


def test_base_security_headers_present(client: TestClient) -> None:
    response = client.get("/api/health")

    for name, value in BASE_HEADERS.items():
        assert response.headers[name] == value


def test_content_security_policy_blocks_framing_and_foreign_origins(client: TestClient) -> None:
    csp = client.get("/api/health").headers["content-security-policy"]

    assert "default-src 'self'" in csp
    assert "connect-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "object-src 'none'" in csp


@pytest.mark.parametrize("host", ["evil.example", "192.168.1.50", "kiosk.attacker.test"])
def test_untrusted_host_header_is_rejected(client: TestClient, host: str) -> None:
    """DNS-rebinding defence: only 127.0.0.1 / localhost Host headers are served."""
    response = client.get("/api/health", headers={"host": host})

    assert response.status_code == 400
    # Rejections still carry security headers (middleware is outermost).
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "127.0.0.1:8000", "localhost:3000"])
def test_loopback_host_headers_are_accepted(client: TestClient, host: str) -> None:
    assert client.get("/api/health", headers={"host": host}).status_code == 200
