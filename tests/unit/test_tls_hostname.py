"""The client verifies TLS against the host it connects to, including underscore hosts (MYTH-700)."""

from __future__ import annotations

import ssl
import shutil
import socket
import threading
import subprocess
from typing import Any
from pathlib import Path
from collections.abc import Iterator

import httpx
import pytest

from together import Together, AsyncTogether
from together._models import FinalRequestOptions

UNDERSCORE_HOST = "api_test.together.test"
DASH_HOST = UNDERSCORE_HOST.replace("_", "-")


def test_no_sni_override_for_underscore_host() -> None:
    for client in (
        Together(base_url=f"https://{UNDERSCORE_HOST}", api_key="k"),
        AsyncTogether(base_url=f"https://{UNDERSCORE_HOST}", api_key="k"),
    ):
        request = client._build_request(FinalRequestOptions(method="get", url="/models"))
        assert request.url.host == UNDERSCORE_HOST
        assert "sni_hostname" not in request.extensions


def _make_cert(tmp_path: Path, name: str) -> tuple[Path, Path]:
    cert, key = tmp_path / f"{name}.crt", tmp_path / f"{name}.key"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
            "-subj",
            f"/CN={name}",
            "-addext",
            f"subjectAltName=DNS:{name}",
        ],
        check=True,
        capture_output=True,
    )
    return cert, key


@pytest.fixture
def tls_server(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Any]:
    """Start a local TLS server presenting a cert for `name`; route every hostname to it."""
    if shutil.which("openssl") is None:
        pytest.skip("openssl CLI not available")
    started: list[socket.socket] = []

    def start(name: str) -> ssl.SSLContext:
        cert, key = _make_cert(tmp_path, name)
        server_ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        server_ctx.load_cert_chain(cert, key)
        listener = socket.create_server(("127.0.0.1", 0))
        started.append(listener)
        port = listener.getsockname()[1]

        def serve() -> None:
            while True:
                try:
                    conn, _ = listener.accept()
                except OSError:
                    return
                try:
                    with server_ctx.wrap_socket(conn, server_side=True) as tls:
                        tls.recv(65536)
                        tls.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}")
                except (ssl.SSLError, OSError):
                    pass

        threading.Thread(target=serve, daemon=True).start()
        real_create_connection = socket.create_connection

        def _redirect(_addr: Any, *a: Any, **kw: Any) -> socket.socket:
            return real_create_connection(("127.0.0.1", port), *a, **kw)

        monkeypatch.setattr(socket, "create_connection", _redirect)
        return ssl.create_default_context(cafile=str(cert))

    yield start
    for listener in started:
        listener.close()


def _get(client_ctx: ssl.SSLContext) -> httpx.Response:
    client = Together(
        base_url=f"https://{UNDERSCORE_HOST}",
        api_key="k",
        http_client=httpx.Client(verify=client_ctx),
        max_retries=0,
    )
    request = client._build_request(FinalRequestOptions(method="get", url="/models"))
    return client._client.send(request)


def test_rejects_cert_for_dash_variant(tls_server: Any) -> None:
    """A trusted cert for the dash-variant name must not authenticate the underscore host."""
    ctx = tls_server(DASH_HOST)
    with pytest.raises((httpx.ConnectError, ssl.SSLError)) as exc_info:
        _get(ctx)
    message = str(exc_info.value)
    assert any(
        needle in message
        for needle in (
            "CERTIFICATE_VERIFY_FAILED",
            "Hostname mismatch",
            "certificate verify failed",
            "doesn't match",
        )
    ), message


def test_accepts_cert_for_actual_host(tls_server: Any) -> None:
    """A cert for the host the client connects to is accepted."""
    ctx = tls_server(UNDERSCORE_HOST)
    assert _get(ctx).status_code == 200
