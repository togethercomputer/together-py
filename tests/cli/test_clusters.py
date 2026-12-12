from __future__ import annotations

import io
import os
import ssl
import json
import base64
import socket
import subprocess
import urllib.error
import urllib.parse
from typing import Any, cast
from http.server import BaseHTTPRequestHandler
from email.message import Message
from typing_extensions import override
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from respx import MockRouter
from respx.models import Call

from together import TogetherError
from together.types import ClusterListRegionsResponse
from tests.cli.utils import CliRunner
from together.lib.cli.api.clusters import ssh as ssh_cli, create as create_cli
from together.lib.cli.utils._json_mode import use_json_mode
from together.lib.cli.api.clusters.get_credentials import _sanitize_kubeconfig

base_url = os.environ.get("TEST_API_BASE_URL", "http://127.0.0.1:4010")


def _cluster_body(cluster_id: str = "cluster-1", name: str = "my-cluster", **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "cluster_id": cluster_id,
        "cluster_name": name,
        "cluster_type": "KUBERNETES",
        "control_plane_nodes": [],
        "driver_version": "CUDA_12_6_565",
        "duration_hours": 24,
        "gpu_type": "H100_SXM",
        "gpu_worker_nodes": [],
        "kube_config": base64.b64encode(b"").decode("ascii"),
        "num_capacity_pool_gpus": 0,
        "num_gpus": 8,
        "num_reserved_gpus": 8,
        "region": "us-central-8",
        "status": "Ready",
        "volumes": [],
    }
    body.update(overrides)
    return body


_REGIONS_BODY: dict[str, Any] = {
    "regions": [
        {
            "name": "us-central-8",
            "driver_versions": [
                {
                    "id": "nvidia-595-22",
                    "cuda_version": "13.2",
                    "nvidia_driver_version": "595",
                    "os": "ubuntu-22.04",
                },
                {
                    "id": "nvidia-595-24",
                    "cuda_version": "13.2",
                    "nvidia_driver_version": "595",
                    "os": "ubuntu-24.04",
                },
                {
                    "id": "nvidia-565-22",
                    "cuda_version": "12.6",
                    "nvidia_driver_version": "565",
                    "os": "ubuntu-22.04",
                },
            ],
            "supported_instance_types": ["H100_SXM"],
        }
    ]
}

_VOLUME_BODY = {
    "volume_id": "vol-1",
    "volume_name": "data",
    "size_tib": 2,
    "status": "available",
}


def _reserved_port() -> tuple[socket.socket, int]:
    sock = socket.socket()
    sock.bind(("localhost", 0))
    sock.listen(1)
    return sock, int(sock.getsockname()[1])


def _reserved_ipv6_port() -> tuple[socket.socket, int]:
    sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    try:
        sock.bind(("::1", 0))
    except OSError:
        sock.close()
        pytest.skip("IPv6 loopback is unavailable")
    sock.listen(1)
    return sock, int(sock.getsockname()[1])


def _json_values(text: str) -> list[Any]:
    decoder = json.JSONDecoder()
    index = 0
    values: list[Any] = []
    while index < len(text):
        while index < len(text) and text[index].isspace():
            index += 1
        if index >= len(text):
            break
        value, index = decoder.raw_decode(text, index)
        values.append(value)
    return values


def _install_pkce_fakes(monkeypatch: pytest.MonkeyPatch, *, browser_opened: bool, complete: bool) -> list[str]:
    opened: list[str] = []

    def http_json(url: str, data: dict[str, str] | None = None, **_kwargs: Any) -> dict[str, str]:
        if data is None:
            issuer = url.split("/.well-known/")[0]
            return {
                "authorization_endpoint": issuer + "/auth",
                "token_endpoint": issuer + "/token",
            }
        return {"id_token": "id-token"}

    def callback_server(handler: Any) -> tuple[Any, str]:
        class Server:
            def handle_request(self) -> None:
                if not complete or not opened:
                    return
                state = urllib.parse.parse_qs(urllib.parse.urlparse(opened[0]).query)["state"][0]
                request = handler.__new__(handler)
                request.path = f"/login-callback?code=good&state={state}"
                request.wfile = io.BytesIO()

                def _discard(*_args: Any, **_kwargs: Any) -> None:
                    return None

                request.send_response = _discard
                request.end_headers = _discard
                request.do_GET()

            def server_close(self) -> None:
                return

        return Server(), "http://localhost:3000/login-callback"

    def open_browser(url: str) -> bool:
        opened.append(url)
        return browser_opened

    monkeypatch.setattr(ssh_cli, "_http_json", http_json)
    monkeypatch.setattr(ssh_cli, "_callback_server", callback_server)
    monkeypatch.setattr(ssh_cli.webbrowser, "open", open_browser)
    return opened


class _CallbackHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        self.send_response(200)
        self.end_headers()

    @override
    def log_message(self, format: str, *args: Any) -> None:  # noqa: ARG002
        pass


class TestClustersSSHCallbackServer:
    def test_callback_server_skips_port_with_ipv6_listener(self, monkeypatch: pytest.MonkeyPatch) -> None:
        busy_socket, busy_port = _reserved_ipv6_port()
        free_socket, free_port = _reserved_port()
        free_socket.close()

        try:
            monkeypatch.setattr(ssh_cli, "_DEFAULT_REDIRECT_PORTS", (busy_port, free_port))

            server, redirect_uri = ssh_cli._callback_server(_CallbackHandler)
            try:
                assert redirect_uri == f"http://localhost:{free_port}/login-callback"
            finally:
                server.server_close()
        finally:
            busy_socket.close()

    def test_callback_server_uses_next_registered_port_when_first_is_busy(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        busy_socket, busy_port = _reserved_port()
        free_socket, free_port = _reserved_port()
        free_socket.close()

        try:
            monkeypatch.setattr(ssh_cli, "_DEFAULT_REDIRECT_PORTS", (busy_port, free_port))

            server, redirect_uri = ssh_cli._callback_server(_CallbackHandler)
            try:
                assert redirect_uri == f"http://localhost:{free_port}/login-callback"
            finally:
                server.server_close()
        finally:
            busy_socket.close()

    def test_callback_server_explains_when_all_registered_ports_are_busy(self, monkeypatch: pytest.MonkeyPatch) -> None:
        first_socket, first_port = _reserved_port()
        second_socket, second_port = _reserved_port()

        try:
            monkeypatch.setattr(ssh_cli, "_DEFAULT_REDIRECT_PORTS", (first_port, second_port))

            with pytest.raises(TogetherError, match="Stop the process using one of these ports"):
                ssh_cli._callback_server(_CallbackHandler)
        finally:
            first_socket.close()
            second_socket.close()

    def test_pkce_login_explains_missing_callback(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        class Server:
            def handle_request(self) -> None:
                return

            def server_close(self) -> None:
                return

        def http_json(*_args: Any, **_kwargs: Any) -> dict[str, str]:
            return {
                "authorization_endpoint": "https://dex.example/auth",
                "token_endpoint": "https://dex.example/token",
            }

        def callback_server(*_args: Any, **_kwargs: Any) -> tuple[Server, str]:
            return Server(), "http://localhost:3000/login-callback"

        def open_browser(*_args: Any, **_kwargs: Any) -> bool:
            return True

        monkeypatch.setattr(ssh_cli, "_http_json", http_json)
        monkeypatch.setattr(ssh_cli, "_callback_server", callback_server)
        monkeypatch.setattr(ssh_cli.webbrowser, "open", open_browser)

        with pytest.raises(TogetherError, match="Browser login did not complete"):
            ssh_cli._pkce_login("https://dex.example/t-abc", "together-cli", "openid email")

        captured = capsys.readouterr()
        assert "https://dex.example/auth" not in captured.out
        assert captured.err == ""

    @pytest.mark.parametrize("browser_opened", [True, False])
    def test_json_login_url_is_one_stderr_document_even_when_browser_opens(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], browser_opened: bool
    ) -> None:
        opened = _install_pkce_fakes(monkeypatch, browser_opened=browser_opened, complete=False)
        use_json_mode(True)
        try:
            with pytest.raises(TogetherError, match="Browser login did not complete"):
                ssh_cli._pkce_login("https://dex.example/t-abc", "together-cli", "openid email")
        finally:
            use_json_mode(False)

        captured = capsys.readouterr()
        assert captured.out == ""
        documents = _json_values(captured.err)
        assert len(documents) == 1
        assert documents[0]["action"] == "login"
        assert documents[0]["url"] == opened[0]
        assert documents[0]["url"].startswith("https://dex.example/t-abc/auth?")


class TestClustersSSHHelpers:
    def test_callback_code_requires_registered_path_and_state(self) -> None:
        state = "expected-state"

        assert ssh_cli._callback_code(f"/login-callback?code=valid&state={state}", state) == "valid"
        assert ssh_cli._callback_code(f"/anything?code=valid&state={state}", state) is None
        assert ssh_cli._callback_code("/login-callback?code=valid&state=wrong", state) is None

    def test_validate_discovery_endpoint_accepts_trusted_origin(self) -> None:
        issuer = "https://dex.s1.cloud.together.ai/t-abc123"
        endpoint = "https://dex.s1.cloud.together.ai/t-abc123/token"

        assert ssh_cli._validate_discovery_endpoint(endpoint, issuer, "token endpoint") == endpoint

    @pytest.mark.parametrize(
        "endpoint",
        [
            "http://dex.s1.cloud.together.ai/token",
            "https://evil.example/token",
            "https://user@dex.s1.cloud.together.ai/token",
            "https://dex.s1.cloud.together.ai/token?next=evil",
        ],
    )
    def test_validate_discovery_endpoint_rejects_untrusted_origins(self, endpoint: str) -> None:
        issuer = "https://dex.s1.cloud.together.ai/t-abc123"

        with pytest.raises(TogetherError, match="trusted issuer origin"):
            ssh_cli._validate_discovery_endpoint(endpoint, issuer, "token endpoint")

    @pytest.mark.parametrize(
        "dex_url",
        [
            "http://dex.s1.cloud.together.ai/t-abc123",
            "https://dex.evil.example/t-abc123",
            "https://user@dex.s1.cloud.together.ai/t-abc123",
            "https://dex.s1.cloud.together.ai/t-abc123/extra",
            "https://dex.s1.cloud.together.ai:bad/t-abc123",
        ],
    )
    def test_derive_rejects_untrusted_dex_urls(self, dex_url: str) -> None:
        with pytest.raises(TogetherError, match="DEX_URL"):
            ssh_cli._derive(dex_url)

    def test_cache_paths_are_cluster_and_login_scoped(self, tmp_path: Any) -> None:
        key_path, cert_path = ssh_cli._cache_paths(
            "https://dex.s1.us-central-2a.cloud.together.ai/t-abc123",
            "user@example.com",
            "ecdsa",
            str(tmp_path),
        )

        assert str(tmp_path) in key_path
        assert "t-abc123-" in key_path
        assert "user%40example.com" in key_path
        assert key_path.endswith("/ecdsa/id")
        assert cert_path == key_path + "-cert.pub"

    def test_ssh_command_preserves_remote_args_and_proxy(self) -> None:
        cmd = ssh_cli._ssh_command(
            "jhu",
            "slurm-login",
            "ssh.t-abc123.s1.us-central-2a.cloud.together.ai",
            "/tmp/id",
            "/tmp/id-cert.pub",
            ("sinfo", "-h"),
        )

        assert cmd[:5] == ["ssh", "-i", "/tmp/id", "-o", "CertificateFile=/tmp/id-cert.pub"]
        assert "jhu@slurm-login" in cmd
        assert cmd[cmd.index("--") + 1] == "jhu@slurm-login"
        assert cmd[-2:] == ["sinfo", "-h"]
        # First hop (client -> bastion) verifies; second hop (bastion -> host) does not.
        assert any("ProxyCommand=ssh" in arg for arg in cmd)
        assert any("StrictHostKeyChecking=ask" in arg for arg in cmd)  # first hop (inside ProxyCommand)
        assert "StrictHostKeyChecking=no" in cmd  # second hop (own -o element)
        assert "UserKnownHostsFile=/dev/null" in cmd

    def test_ssh_config_entry_points_plain_ssh_at_cached_cert(self) -> None:
        entry = ssh_cli._ssh_config_entry(
            "test-oidc",
            "jhu",
            "slurm-login",
            "ssh.t-abc123.s1.us-central-2a.cloud.together.ai",
            "/home/jhu/.together/ssh/t-abc123/jhu/id",
            "/home/jhu/.together/ssh/t-abc123/jhu/id-cert.pub",
        )

        assert "Host test-oidc" in entry
        assert "HostName slurm-login" in entry
        assert "User jhu" in entry
        assert "IdentityFile /home/jhu/.together/ssh/t-abc123/jhu/id" in entry
        assert "CertificateFile /home/jhu/.together/ssh/t-abc123/jhu/id-cert.pub" in entry
        # Second hop insecure; first hop (in the ProxyCommand) still verifies.
        assert "StrictHostKeyChecking no" in entry
        assert "UserKnownHostsFile /dev/null" in entry
        assert "StrictHostKeyChecking=ask" in entry  # first hop inside ProxyCommand
        assert "ProxyCommand ssh" in entry

    @pytest.mark.parametrize(
        ("login", "host", "bastion"),
        [
            ("-oProxyCommand=evil", "slurm-login", "ssh.example.com"),
            ("jhu", "slurm-login -oProxyCommand=evil", "ssh.example.com"),
            ("jhu", "slurm-login", "ssh.example.com -oProxyCommand=evil"),
            ("jhu", "slurm-login:2222", "ssh.example.com"),
            ("jhu", "slurm-login%h", "ssh.example.com"),
            ("jhu", "slurm-login", "ssh.example.com:2222"),
        ],
    )
    def test_ssh_command_rejects_invalid_destination(self, login: str, host: str, bastion: str) -> None:
        with pytest.raises(TogetherError, match="unsupported characters"):
            ssh_cli._ssh_command(
                login,
                host,
                bastion,
                "/tmp/id",
                "/tmp/id-cert.pub",
                (),
            )

    def test_ssh_config_entry_rejects_invalid_alias(self) -> None:
        with pytest.raises(TogetherError, match="SSH config alias"):
            ssh_cli._ssh_config_entry(
                "unsafe\nHost injected",
                "jhu",
                "slurm-login",
                "ssh.t-abc123.s1.us-central-2a.cloud.together.ai",
                "/tmp/id",
                "/tmp/id-cert.pub",
            )

    def test_get_or_create_keypair_replaces_partial_cache(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
        key_path = tmp_path / "id"
        key_path.write_text("partial private key")

        def generate(path: str, key_type: str) -> str:
            assert path == str(key_path)
            assert key_type == "ecdsa"
            assert not key_path.exists()
            return "new-public-key"

        monkeypatch.setattr(ssh_cli, "_gen_keypair", generate)

        assert ssh_cli._get_or_create_keypair(str(key_path), "ecdsa") == "new-public-key"

    def test_prepare_cache_directory_restricts_permissions(self, tmp_path: Any) -> None:
        cache_dir = tmp_path / "cache"
        cache_dir.mkdir(mode=0o777)
        cache_dir.chmod(0o777)

        ssh_cli._prepare_cache_directory(str(cache_dir))

        assert cache_dir.stat().st_mode & 0o777 == 0o700

    def test_read_pubkey_blob_rejects_symlink(self, tmp_path: Any) -> None:
        key_path = tmp_path / "id"
        public_key = tmp_path / "actual.pub"
        public_key.write_text("ssh-ed25519 key")
        (tmp_path / "id.pub").symlink_to(public_key)

        with pytest.raises(TogetherError, match="securely open"):
            ssh_cli._read_pubkey_blob(str(key_path))

    def test_atomic_write_replaces_symlink_without_modifying_target(self, tmp_path: Any) -> None:
        target = tmp_path / "target"
        target.write_text("original")
        link = tmp_path / "link"
        link.symlink_to(target)

        ssh_cli._atomic_write(str(link), "replacement", 0o600)

        assert not link.is_symlink()
        assert link.read_text() == "replacement"
        assert target.read_text() == "original"

    def test_replace_managed_host_entry_appends_and_updates(self) -> None:
        first = "Host test-oidc\n  HostName slurm-login\n  User jhu"
        config = ssh_cli._replace_managed_host_entry("", "test-oidc", first)
        assert config == first + "\n"

        second = "Host test-oidc\n  HostName slurm-login\n  User alice"
        config = ssh_cli._replace_managed_host_entry(config, "test-oidc", second)
        assert config == second + "\n"
        assert "User jhu" not in config

    def test_write_ssh_config_writes_managed_file_and_include(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
    ) -> None:
        home = tmp_path / "home"
        cache_root = home / ".together" / "ssh"
        monkeypatch.setenv("HOME", str(home))

        entry = "Host test-oidc\n  HostName slurm-login\n  User jhu"
        managed_config, main_config = ssh_cli._write_ssh_config("test-oidc", entry, str(cache_root))

        assert managed_config == str(cache_root / "config")
        assert main_config == str(home / ".ssh" / "config")
        assert (cache_root / "config").read_text() == entry + "\n"
        assert (home / ".ssh" / "config").read_text() == f"Include {cache_root / 'config'}\n"

        ssh_cli._write_ssh_config("test-oidc", entry.replace("jhu", "alice"), str(cache_root))
        assert "User alice" in (cache_root / "config").read_text()
        assert (home / ".ssh" / "config").read_text().count("Include") == 1

    def test_write_ssh_config_quotes_paths_with_spaces(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
        home = tmp_path / "home with spaces"
        cache_root = home / ".together" / "ssh"
        monkeypatch.setenv("HOME", str(home))

        ssh_cli._write_ssh_config("test-oidc", "Host test-oidc\n  HostName slurm-login", str(cache_root))

        assert (home / ".ssh" / "config").read_text() == f'Include "{cache_root / "config"}"\n'

    def test_write_ssh_config_preserves_main_config_symlink(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
    ) -> None:
        home = tmp_path / "home"
        ssh_dir = home / ".ssh"
        ssh_dir.mkdir(parents=True)
        dotfiles_config = tmp_path / "dotfiles" / "ssh-config"
        dotfiles_config.parent.mkdir()
        dotfiles_config.write_text("Host existing\n  HostName example.com\n")
        (ssh_dir / "config").symlink_to(dotfiles_config)
        monkeypatch.setenv("HOME", str(home))

        ssh_cli._write_ssh_config(
            "test-oidc",
            "Host test-oidc\n  HostName slurm-login",
            str(home / ".together" / "ssh"),
        )

        assert (ssh_dir / "config").is_symlink()
        assert "Host existing" in dotfiles_config.read_text()
        assert "Include " in dotfiles_config.read_text()

    def test_write_ssh_config_rejects_managed_config_symlink(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
    ) -> None:
        home = tmp_path / "home"
        cache_root = home / ".together" / "ssh"
        cache_root.mkdir(parents=True)
        target = tmp_path / "target"
        target.write_text("Host attacker")
        (cache_root / "config").symlink_to(target)
        monkeypatch.setenv("HOME", str(home))

        with pytest.raises(TogetherError, match="managed SSH config"):
            ssh_cli._write_ssh_config("test-oidc", "Host test-oidc", str(cache_root))

        assert target.read_text() == "Host attacker"

    def test_write_ssh_config_rejects_writable_main_config_target(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
    ) -> None:
        home = tmp_path / "home"
        ssh_dir = home / ".ssh"
        ssh_dir.mkdir(parents=True)
        dotfiles_config = tmp_path / "dotfiles" / "ssh-config"
        dotfiles_config.parent.mkdir()
        dotfiles_config.write_text("Host existing\n")
        dotfiles_config.chmod(0o666)
        (ssh_dir / "config").symlink_to(dotfiles_config)
        monkeypatch.setenv("HOME", str(home))

        with pytest.raises(TogetherError, match="main SSH config"):
            ssh_cli._write_ssh_config("test-oidc", "Host test-oidc", str(home / ".together" / "ssh"))

    def test_concurrent_ssh_config_writes_preserve_all_aliases(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
    ) -> None:
        home = tmp_path / "home"
        cache_root = home / ".together" / "ssh"
        monkeypatch.setenv("HOME", str(home))
        aliases = [f"test-{i}" for i in range(10)]

        def write_alias(alias: str) -> None:
            ssh_cli._write_ssh_config(alias, f"Host {alias}\n  HostName slurm-login", str(cache_root))

        with ThreadPoolExecutor(max_workers=len(aliases)) as executor:
            list(executor.map(write_alias, aliases))

        content = (cache_root / "config").read_text()
        assert all(f"Host {alias}\n" in content for alias in aliases)

    def test_cert_validity_uses_ssh_keygen_expiry(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
        cert_path = tmp_path / "id-cert.pub"
        cert_path.write_text("placeholder")

        class Result:
            returncode = 0
            stdout = "        Valid: from 2026-07-09T00:00:00 to 2099-07-09T00:00:00\n"

        def run_ssh_keygen_valid(*_args: Any, **_kwargs: Any) -> Result:
            return Result()

        monkeypatch.setattr(subprocess, "run", run_ssh_keygen_valid)

        assert ssh_cli._cert_is_valid(str(cert_path)) is True

    def test_cert_validity_rejects_missing_or_expired_cert(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
    ) -> None:
        assert ssh_cli._cert_is_valid(str(tmp_path / "missing-cert.pub")) is False

        cert_path = tmp_path / "id-cert.pub"
        cert_path.write_text("placeholder")

        class Result:
            returncode = 0
            stdout = "        Valid: from 2020-01-01T00:00:00 to 2020-01-01T01:00:00\n"

        def run_ssh_keygen_expired(*_args: Any, **_kwargs: Any) -> Result:
            return Result()

        monkeypatch.setattr(subprocess, "run", run_ssh_keygen_expired)

        assert ssh_cli._cert_is_valid(str(cert_path)) is False

    def test_cert_validity_rejects_not_yet_valid_cert(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
        cert_path = tmp_path / "id-cert.pub"
        cert_path.write_text("placeholder")

        class Result:
            returncode = 0
            stdout = "        Valid: from 2098-01-01T00:00:00 to 2099-01-01T00:00:00\n"

        def run_ssh_keygen_future(*_args: Any, **_kwargs: Any) -> Result:
            return Result()

        monkeypatch.setattr(subprocess, "run", run_ssh_keygen_future)

        assert ssh_cli._cert_is_valid(str(cert_path)) is False

    @pytest.mark.parametrize("browser_opened", [True, False])
    @pytest.mark.parametrize(
        ("kwargs", "result_keys"),
        [
            ({"print_ssh_command": True}, {"command", "argv", "url"}),
            ({"ssh_config_alias": "test-oidc"}, {"alias", "ssh_config", "url"}),
            (
                {"ssh_config_alias": "test-oidc", "write_ssh_config": True},
                {"ok", "alias", "managed_config", "main_config", "ssh_config", "command", "url"},
            ),
        ],
    )
    async def test_json_ssh_login_result_is_one_stdout_document(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        tmp_path: Any,
        browser_opened: bool,
        kwargs: dict[str, Any],
        result_keys: set[str],
    ) -> None:
        dex = "https://dex.s1.us-central-2a.cloud.together.ai/t-abc123"
        opened = _install_pkce_fakes(monkeypatch, browser_opened=browser_opened, complete=True)

        def _pubkey(*_args: Any, **_kwargs: Any) -> str:
            return "cHVi"

        def _crt(*_args: Any, **_kwargs: Any) -> str:
            return "Y2VydA"

        monkeypatch.setattr(ssh_cli, "_get_or_create_keypair", _pubkey)
        monkeypatch.setattr(ssh_cli, "_sign", _crt)
        monkeypatch.setenv("HOME", str(tmp_path / "home"))

        use_json_mode(True)
        try:
            await ssh_cli.ssh(dex, login="jhu", cache_dir=str(tmp_path / "cache"), **kwargs)
        finally:
            use_json_mode(False)

        captured = capsys.readouterr()
        login_documents = _json_values(captured.err)
        result_documents = _json_values(captured.out)
        assert len(login_documents) == 1
        assert login_documents[0]["action"] == "login"
        assert login_documents[0]["url"] == opened[0]
        assert len(result_documents) == 1
        assert set(result_documents[0]) == result_keys
        assert result_documents[0]["url"] == opened[0]
        assert "action" not in result_documents[0]

    async def test_json_cached_cert_emits_one_document_and_no_login_url(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Any
    ) -> None:
        dex = "https://dex.s1.us-central-2a.cloud.together.ai/t-abc123"
        key_path, _cert_path = ssh_cli._cache_paths(dex, "jhu", "ecdsa", str(tmp_path))
        os.makedirs(os.path.dirname(key_path), mode=0o700)
        with open(key_path, "w") as key_file:
            key_file.write("key")

        def _cert_valid(*_args: Any, **_kwargs: Any) -> bool:
            return True

        monkeypatch.setattr(ssh_cli, "_cert_is_valid", _cert_valid)

        def fail_login(*_args: Any, **_kwargs: Any) -> tuple[str, str]:
            raise AssertionError("cached certificate should not start a browser login")

        monkeypatch.setattr(ssh_cli, "_pkce_login", fail_login)
        use_json_mode(True)
        try:
            await ssh_cli.ssh(dex, login="jhu", cache_dir=str(tmp_path), print_ssh_command=True)
        finally:
            use_json_mode(False)

        captured = capsys.readouterr()
        assert captured.err == ""
        documents = _json_values(captured.out)
        assert len(documents) == 1
        assert set(documents[0]) == {"command", "argv"}

    async def test_print_modes_require_cache(self) -> None:
        with pytest.raises(TogetherError, match="require cached"):
            await ssh_cli.ssh(
                "https://dex.s1.us-central-2a.cloud.together.ai/t-abc123",
                login="jhu",
                cache=False,
                print_ssh_command=True,
            )

    async def test_write_ssh_config_requires_alias(self) -> None:
        with pytest.raises(TogetherError, match="requires --ssh-config-alias"):
            await ssh_cli.ssh(
                "https://dex.s1.us-central-2a.cloud.together.ai/t-abc123",
                login="jhu",
                write_ssh_config=True,
            )

    def test_http_json_404_mentions_oidc_endpoint_and_cli_upgrade(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def raise_404(*_args: Any, **_kwargs: Any) -> None:
            raise urllib.error.HTTPError(
                url="https://dex.example/t-abc/.well-known/openid-configuration",
                code=404,
                msg="Not Found",
                hdrs=Message(),
                fp=None,
            )

        monkeypatch.setattr(ssh_cli.urllib.request, "urlopen", raise_404)

        with pytest.raises(TogetherError, match="OIDC discovery failed"):
            ssh_cli._http_json("https://dex.example/t-abc/.well-known/openid-configuration", purpose="OIDC discovery")

    def test_http_json_tls_error_suggests_certifi(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def raise_tls(*_args: Any, **_kwargs: Any) -> None:
            raise urllib.error.URLError("CERTIFICATE_VERIFY_FAILED")

        monkeypatch.setattr(ssh_cli.urllib.request, "urlopen", raise_tls)

        with pytest.raises(TogetherError, match="bundled CA store"):
            ssh_cli._http_json("https://dex.example/t-abc/.well-known/openid-configuration", purpose="OIDC discovery")

    def test_sign_tls_error_suggests_certifi(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def raise_tls(*_args: Any, **_kwargs: Any) -> None:
            raise urllib.error.URLError("CERTIFICATE_VERIFY_FAILED")

        monkeypatch.setattr(ssh_cli.urllib.request, "urlopen", raise_tls)

        with pytest.raises(TogetherError, match="ca-root"):
            ssh_cli._sign("https://dex.example/step-t-abc", "ott", "pub", None)

    def test_certifi_ssl_context_ignores_broken_ssl_cert_file(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("SSL_CERT_FILE", "/does/not/exist")

        assert isinstance(ssh_cli._certifi_ssl_context(), ssl.SSLContext)


def _remediation_body(remediation_id: str = "rem-1", **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": remediation_id,
        "cluster_id": "c1",
        "instance_id": "i1",
        "mode": "REMEDIATION_MODE_VM_ONLY",
        "state": "PENDING_APPROVAL",
        "trigger": "REMEDIATION_TRIGGER_AUTOMATED",
        "reason": "health check failed",
    }
    body.update(overrides)
    return body


def _remediation_list_body(*remediations: dict[str, Any]) -> dict[str, Any]:
    return {
        "has_next": False,
        "next_page_token": "",
        "remediations": list(remediations),
    }


class TestClustersList:
    @pytest.mark.respx(base_url=base_url)
    def test_list_table(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        respx_mock.get("/v1/compute/clusters").mock(
            return_value=httpx.Response(
                200,
                json={"clusters": [_cluster_body("a", "alpha"), _cluster_body("b", "beta")]},
            )
        )
        result = cli_runner.invoke(["clusters", "list"])
        assert "a" in result.output
        assert "alpha" in result.output
        assert "b" in result.output
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_list_json(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        payload = {"clusters": [_cluster_body()]}
        respx_mock.get("/v1/compute/clusters").mock(return_value=httpx.Response(200, json=payload))
        result = cli_runner.invoke(["clusters", "list", "--json"])
        assert json.loads(result.output) == payload
        assert result.exit_code == 0


class TestClustersHelp:
    def test_clusters_is_top_level_not_under_beta(self, cli_runner: CliRunner) -> None:
        root = cli_runner.invoke(["--help"])
        assert root.exit_code == 0
        assert "clusters" in root.output

        beta = cli_runner.invoke(["beta", "--help"])
        assert beta.exit_code == 0
        assert "clusters" not in beta.output
        assert "endpoints" in beta.output

        clusters_help = cli_runner.invoke(["clusters", "--help"])
        assert clusters_help.exit_code == 0
        assert "list" in clusters_help.output
        assert "storage" in clusters_help.output
        assert "remediations" in clusters_help.output


class TestClustersListRegions:
    @pytest.mark.respx(base_url=base_url)
    def test_list_regions_json(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        respx_mock.get("/v1/compute/regions").mock(return_value=httpx.Response(200, json=_REGIONS_BODY))
        result = cli_runner.invoke(["clusters", "list-regions", "--json"])
        assert json.loads(result.output) == _REGIONS_BODY
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_list_regions_includes_required_nvidia_id_and_os(
        self, respx_mock: MockRouter, cli_runner: CliRunner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from rich.console import Console

        import together.lib.cli.api.clusters.list_regions as list_regions_cli
        from together.lib.cli.utils._console import build_theme

        monkeypatch.setattr(
            list_regions_cli,
            "console",
            Console(theme=build_theme(), highlight=False, width=160, height=40, force_terminal=True),
        )
        respx_mock.get("/v1/compute/regions").mock(return_value=httpx.Response(200, json=_REGIONS_BODY))

        result = cli_runner.invoke(["clusters", "list-regions"])

        assert result.exit_code == 0
        assert "ID" in result.output
        assert "Region" in result.output
        assert "NVIDIA Driver" in result.output
        assert "CUDA Version" in result.output
        assert "OS" in result.output
        assert "ID:" not in result.output
        assert "NVIDIA Driver:" not in result.output
        assert "CUDA Version:" not in result.output
        assert "OS:" not in result.output
        assert "us-central-8" in result.output
        assert "nvidia-595-22" in result.output
        assert "595" in result.output
        assert "13.2" in result.output
        assert "ubuntu-22.04" in result.output
        assert "None" not in result.output


class TestClustersNvidiaVersionSelection:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("nvidia_driver_version", "cuda_version", "os_name", "message"),
        [
            ("595", None, None, "must be provided together"),
            (None, None, "ubuntu-24.04", "--os requires both"),
            (None, None, None, "Use --nvidia-version-id"),
        ],
    )
    async def test_non_interactive_selection_requires_complete_selector(
        self,
        nvidia_driver_version: str | None,
        cuda_version: str | None,
        os_name: str | None,
        message: str,
    ) -> None:
        with pytest.raises(TogetherError, match=message):
            await create_cli._set_nvidia_version_params(
                config=cast(Any, None),
                params={},
                catalog=None,
                interactive=False,
                nvidia_version_id=None,
                nvidia_driver_version=nvidia_driver_version,
                cuda_version=cuda_version,
                os_name=os_name,
            )

    @pytest.mark.asyncio
    async def test_interactive_explicit_legacy_pair_passes_through(self) -> None:
        params: dict[str, Any] = {
            "region": "us-central-8",
            "nvidia_driver_version": "595",
            "cuda_version": "13.2",
        }

        await create_cli._set_nvidia_version_params(
            config=cast(Any, None),
            params=params,
            catalog=ClusterListRegionsResponse(**_REGIONS_BODY),
            interactive=True,
            nvidia_version_id=None,
            nvidia_driver_version="595",
            cuda_version="13.2",
            os_name=None,
        )

        assert params["nvidia_driver_version"] == "595"
        assert params["cuda_version"] == "13.2"
        assert "nvidia_version_id" not in params

    def test_prompt_selects_one_coherent_duplicate_cuda_row(self, monkeypatch: pytest.MonkeyPatch) -> None:
        catalog = ClusterListRegionsResponse(**_REGIONS_BODY)

        def select_second_version(_prompt: str) -> str:
            return "2"

        monkeypatch.setattr("builtins.input", select_second_version)

        selected = create_cli._prompt_nvidia_version(catalog.regions[0].driver_versions)

        assert selected.id == "nvidia-595-24"
        assert selected.nvidia_driver_version == "595"
        assert selected.cuda_version == "13.2"
        assert selected.os == "ubuntu-24.04"

    @pytest.mark.asyncio
    async def test_prompted_selection_posts_required_nvidia_version_id(self, monkeypatch: pytest.MonkeyPatch) -> None:
        catalog = ClusterListRegionsResponse(**_REGIONS_BODY)

        def select_first_version(_prompt: str) -> str:
            return "1"

        monkeypatch.setattr("builtins.input", select_first_version)
        params: dict[str, Any] = {"region": "us-central-8"}

        await create_cli._set_nvidia_version_params(
            config=cast(Any, None),
            params=params,
            catalog=catalog,
            interactive=True,
            nvidia_version_id=None,
            nvidia_driver_version=None,
            cuda_version=None,
            os_name=None,
        )

        assert params["nvidia_version_id"] == "nvidia-595-22"
        assert "nvidia_driver_version" not in params
        assert "cuda_version" not in params

    def test_semantic_selection_uses_os_to_disambiguate_duplicate_cuda_rows(self) -> None:
        selected = create_cli._resolve_nvidia_version(
            ClusterListRegionsResponse(**_REGIONS_BODY),
            region="us-central-8",
            nvidia_driver_version="595",
            cuda_version="13.2",
            os_name="ubuntu-22.04",
        )

        assert selected.id == "nvidia-595-22"

    def test_semantic_selection_requires_disambiguation_for_duplicate_cuda_rows(self) -> None:
        with pytest.raises(TogetherError, match="Add --os or use --nvidia-version-id"):
            create_cli._resolve_nvidia_version(
                ClusterListRegionsResponse(**_REGIONS_BODY),
                region="us-central-8",
                nvidia_driver_version="595",
                cuda_version="13.2",
                os_name=None,
            )

    def test_semantic_selection_with_duplicate_os_recommends_id_only(self) -> None:
        catalog = ClusterListRegionsResponse(
            **cast(
                Any,
                {
                    "regions": [
                        {
                            "name": "us-central-8",
                            "driver_versions": [
                                {
                                    "id": "first",
                                    "cuda_version": "13.2",
                                    "nvidia_driver_version": "595",
                                    "os": "ubuntu-24.04",
                                },
                                {
                                    "id": "second",
                                    "cuda_version": "13.2",
                                    "nvidia_driver_version": "595",
                                    "os": "ubuntu-24.04",
                                },
                            ],
                            "supported_instance_types": ["H100_SXM"],
                        }
                    ]
                },
            )
        )

        with pytest.raises(TogetherError, match=r"Use --nvidia-version-id\. Matches"):
            create_cli._resolve_nvidia_version(
                catalog,
                region="us-central-8",
                nvidia_driver_version="595",
                cuda_version="13.2",
                os_name="ubuntu-24.04",
            )

    @pytest.mark.parametrize(
        ("region", "cuda_version", "message"),
        [
            ("us-east-1", "13.2", "No NVIDIA versions are available in region 'us-east-1'"),
            ("us-central-8", "13.3", "No NVIDIA version matches"),
        ],
    )
    def test_semantic_selection_rejects_region_mismatch_and_no_match(
        self, region: str, cuda_version: str, message: str
    ) -> None:
        with pytest.raises(TogetherError, match=message):
            create_cli._resolve_nvidia_version(
                ClusterListRegionsResponse(**_REGIONS_BODY),
                region=region,
                nvidia_driver_version="595",
                cuda_version=cuda_version,
                os_name="ubuntu-24.04",
            )


class TestClustersRetrieve:
    @pytest.mark.respx(base_url=base_url)
    def test_retrieve_json(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        c = _cluster_body()
        respx_mock.get("/v1/compute/clusters/cluster-1").mock(return_value=httpx.Response(200, json=c))
        result = cli_runner.invoke(["clusters", "retrieve", "cluster-1", "--json"])
        assert json.loads(result.output) == c
        assert result.exit_code == 0


class TestClustersCreate:
    def test_create_help_mentions_known_gpu_types(self, cli_runner: CliRunner) -> None:
        result = cli_runner.invoke(["clusters", "create", "--help"])

        assert "B300_SXM" in result.output
        assert "GB200_NVL" in result.output
        assert result.exit_code == 0

    def test_invalid_nvidia_selector_is_json_in_json_mode(self, cli_runner: CliRunner) -> None:
        result = cli_runner.invoke(
            [
                "clusters",
                "create",
                "--json",
                "--cluster-type",
                "KUBERNETES",
                "--gpu-type",
                "H100_SXM",
                "--nvidia-version-id",
                "nvidia-595-24",
                "--nvidia-driver-version",
                "595",
                "--cuda-version",
                "13.2",
                "--region",
                "us-central-8",
                "--num-gpus",
                "8",
                "--billing-type",
                "ON_DEMAND",
                "--name",
                "invalid-selector",
            ],
        )

        assert result.exit_code == 1
        assert json.loads(result.output) == {
            "error": "Use either --nvidia-version-id or --nvidia-driver-version/--cuda-version/--os, not both."
        }

    @pytest.mark.respx(base_url=base_url)
    def test_create_non_interactive_posts_expected_body(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        created = _cluster_body("new-id", "together-py-testing-suite")
        route = respx_mock.post("/v1/compute/clusters").mock(return_value=httpx.Response(200, json=created))
        result = cli_runner.invoke(
            [
                "clusters",
                "create",
                "--non-interactive",
                "--cluster-type",
                "KUBERNETES",
                "--gpu-type",
                "H100_SXM",
                "--nvidia-driver-version",
                "565",
                "--cuda-version",
                "12.6",
                "--region",
                "us-central-8",
                "--num-gpus",
                "8",
                "--billing-type",
                "ON_DEMAND",
                "--name",
                "together-py-testing-suite",
                "--volume",
                "vol-attach",
            ],
        )
        assert "new-id" in result.output
        raw = cast(Call, route.calls[0]).request.content.decode()
        body = json.loads(raw)
        assert body["cluster_name"] == "together-py-testing-suite"
        assert body["volume_id"] == "vol-attach"
        assert body["num_gpus"] == 8
        assert body["billing_type"] == "ON_DEMAND"
        assert body["nvidia_driver_version"] == "565"
        assert body["cuda_version"] == "12.6"
        assert "nvidia_version_id" not in body
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_create_direct_nvidia_version_id_posts_id(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        created = _cluster_body("new-id", "direct-id")
        route = respx_mock.post("/v1/compute/clusters").mock(return_value=httpx.Response(200, json=created))
        result = cli_runner.invoke(
            [
                "clusters",
                "create",
                "--non-interactive",
                "--cluster-type",
                "KUBERNETES",
                "--gpu-type",
                "H100_SXM",
                "--nvidia-version-id",
                "nvidia-595-24",
                "--region",
                "us-central-8",
                "--num-gpus",
                "8",
                "--billing-type",
                "ON_DEMAND",
                "--name",
                "direct-id",
            ],
        )

        assert result.exit_code == 0, result.output
        body = json.loads(cast(Call, route.calls[0]).request.content.decode())
        assert body["nvidia_version_id"] == "nvidia-595-24"
        assert "nvidia_driver_version" not in body
        assert "cuda_version" not in body
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_create_semantic_nvidia_selection_posts_resolved_id(
        self, respx_mock: MockRouter, cli_runner: CliRunner
    ) -> None:
        respx_mock.get("/v1/compute/regions").mock(return_value=httpx.Response(200, json=_REGIONS_BODY))
        created = _cluster_body("new-id", "semantic-selection")
        route = respx_mock.post("/v1/compute/clusters").mock(return_value=httpx.Response(200, json=created))
        result = cli_runner.invoke(
            [
                "clusters",
                "create",
                "--non-interactive",
                "--cluster-type",
                "KUBERNETES",
                "--gpu-type",
                "H100_SXM",
                "--nvidia-driver-version",
                "595",
                "--cuda-version",
                "13.2",
                "--os",
                "ubuntu-24.04",
                "--region",
                "us-central-8",
                "--num-gpus",
                "8",
                "--billing-type",
                "ON_DEMAND",
                "--name",
                "semantic-selection",
            ],
        )

        assert result.exit_code == 0, result.output
        body = json.loads(cast(Call, route.calls[0]).request.content.decode())
        assert body["nvidia_version_id"] == "nvidia-595-24"
        assert "nvidia_driver_version" not in body
        assert "cuda_version" not in body

    @pytest.mark.respx(base_url=base_url)
    def test_create_accepts_new_cluster_params(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        created = _cluster_body("new-id", "scheduled")
        route = respx_mock.post("/v1/compute/clusters").mock(return_value=httpx.Response(200, json=created))
        result = cli_runner.invoke(
            [
                "clusters",
                "create",
                "--non-interactive",
                "--cluster-type",
                "SLURM",
                "--gpu-type",
                "B300_SXM",
                "--nvidia-driver-version",
                "565",
                "--cuda-version",
                "12.6",
                "--region",
                "us-central-8",
                "--num-gpus",
                "8",
                "--billing-type",
                "SCHEDULED_CAPACITY",
                "--name",
                "scheduled",
                "--auto-scale",
                "--auto-scale-max-gpus",
                "16",
                "--capacity-pool-id",
                "pool-1",
                "--install-traefik",
                "--headlamp-addon",
                "--slurm-web-addon",
                "--num-capacity-pool-gpus",
                "8",
                "--num-preemptible-gpus",
                "8",
                "--num-reserved-gpus",
                "8",
                "--project",
                "proj-1",
                "--reservation-start-time",
                "2026-06-01T00:00:00Z",
                "--reservation-end-time",
                "2026-06-02T00:00:00Z",
                "--slurm-image",
                "slurm:latest",
                "--slurm-shm-size-gib",
                "32",
            ],
        )

        assert result.exit_code == 0, result.output
        body = json.loads(cast(Call, route.calls[0]).request.content.decode())
        assert body["billing_type"] == "SCHEDULED_CAPACITY"
        assert body["gpu_type"] == "B300_SXM"
        assert body["auto_scale"] is True
        assert body["auto_scale_max_gpus"] == 16
        assert body["capacity_pool_id"] == "pool-1"
        assert "gpu_node_failover_enabled" not in body
        assert body["install_traefik"] is True
        assert body["add_ons"] == [
            {
                "add_on_type": "headlamp",
                "name": "headlamp",
                "config": {"headlamp": {"enabled": True}},
            },
            {
                "add_on_type": "slurm_web",
                "name": "slurm_web",
                "config": {"slurm_web": {"enabled": True}},
            },
        ]
        assert body["num_capacity_pool_gpus"] == 8
        assert body["num_preemptible_gpus"] == 8
        assert body["num_reserved_gpus"] == 8
        assert body["project_id"] == "proj-1"
        assert body["reservation_start_time"] == "2026-06-01T00:00:00Z"
        assert body["reservation_end_time"] == "2026-06-02T00:00:00Z"
        assert body["slurm_image"] == "slurm:latest"
        assert body["slurm_shm_size_gib"] == 32
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_create_posts_inline_shared_volume(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        created = _cluster_body("new-id", "with-volume")
        route = respx_mock.post("/v1/compute/clusters").mock(return_value=httpx.Response(200, json=created))
        result = cli_runner.invoke(
            [
                "clusters",
                "create",
                "--non-interactive",
                "--cluster-type",
                "KUBERNETES",
                "--gpu-type",
                "H100_SXM",
                "--nvidia-driver-version",
                "565",
                "--cuda-version",
                "12.6",
                "--region",
                "us-central-8",
                "--num-gpus",
                "8",
                "--billing-type",
                "ON_DEMAND",
                "--name",
                "with-volume",
                "--shared-volume-name",
                "with-volume-storage",
                "--shared-volume-size-tib",
                "1",
            ],
        )

        assert result.exit_code == 0, result.output
        body = json.loads(cast(Call, route.calls[0]).request.content.decode())
        assert "volume_id" not in body
        assert body["shared_volume"] == {
            "region": "us-central-8",
            "size_tib": 1,
            "volume_name": "with-volume-storage",
        }

    def test_create_rejects_volume_and_shared_volume_together(self, cli_runner: CliRunner) -> None:
        result = cli_runner.invoke(
            [
                "clusters",
                "create",
                "--non-interactive",
                "--json",
                "--cluster-type",
                "KUBERNETES",
                "--gpu-type",
                "H100_SXM",
                "--nvidia-version-id",
                "nvidia-595-24",
                "--region",
                "us-central-8",
                "--num-gpus",
                "8",
                "--billing-type",
                "ON_DEMAND",
                "--name",
                "both-volumes",
                "--volume",
                "vol-1",
                "--shared-volume-name",
                "new-volume",
                "--shared-volume-size-tib",
                "1",
            ],
        )

        assert result.exit_code == 1
        assert json.loads(result.output) == {
            "error": "Use either --volume or --shared-volume-name/--shared-volume-size-tib, not both."
        }

    def test_create_requires_both_shared_volume_flags(self, cli_runner: CliRunner) -> None:
        result = cli_runner.invoke(
            [
                "clusters",
                "create",
                "--non-interactive",
                "--json",
                "--cluster-type",
                "KUBERNETES",
                "--gpu-type",
                "H100_SXM",
                "--nvidia-version-id",
                "nvidia-595-24",
                "--region",
                "us-central-8",
                "--num-gpus",
                "8",
                "--billing-type",
                "ON_DEMAND",
                "--name",
                "half-volume",
                "--shared-volume-size-tib",
                "1",
            ],
        )

        assert result.exit_code == 1
        assert json.loads(result.output) == {
            "error": "--shared-volume-name and --shared-volume-size-tib must be provided together."
        }

    def test_interactive_whole_number_rejects_fraction(self) -> None:
        with pytest.raises(TogetherError, match="Storage volume size \\(TiB\\) must be a whole number, got '0.1'."):
            create_cli._parse_whole_number("0.1", what="Storage volume size (TiB)", default=1)

    def test_interactive_whole_number_keeps_default_on_blank(self) -> None:
        assert create_cli._parse_whole_number("  ", what="GPU count", default=8) == 8

    def test_blank_volume_id_is_rejected(self) -> None:
        with pytest.raises(TogetherError, match="Volume ID cannot be empty"):
            create_cli._require_volume_id("  ")


class TestClustersUpdate:
    @pytest.mark.respx(base_url=base_url)
    def test_update_json_triggers_put_and_second_get(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        updated = _cluster_body("c1", num_gpus=16, cluster_type="SLURM")
        put = respx_mock.put("/v1/compute/clusters/c1").mock(return_value=httpx.Response(200, json=updated))
        get = respx_mock.get("/v1/compute/clusters/c1").mock(return_value=httpx.Response(200, json=updated))
        result = cli_runner.invoke(
            ["clusters", "update", "c1", "--num-gpus", "16", "--cluster-type", "SLURM", "--json"],
        )
        assert put.calls
        assert get.calls
        assert json.loads(result.output)["num_gpus"] == 16
        put_body = json.loads(cast(Call, put.calls[0]).request.content.decode())
        assert put_body["num_gpus"] == 16
        assert put_body["cluster_type"] == "SLURM"
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_update_accepts_new_cluster_params(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        updated = _cluster_body("c1", num_gpus=16)
        put = respx_mock.put("/v1/compute/clusters/c1").mock(return_value=httpx.Response(200, json=updated))
        result = cli_runner.invoke(
            [
                "clusters",
                "update",
                "c1",
                "--num-preemptible-gpus",
                "8",
                "--num-capacity-pool-gpus",
                "8",
                "--num-reserved-gpus",
                "16",
                "--reservation-end-time",
                "2026-06-02T00:00:00Z",
                "--no-headlamp",
                "--slurm-web",
            ],
        )

        put_body = json.loads(cast(Call, put.calls[0]).request.content.decode())
        assert put_body["add_ons"] == [
            {"name": "headlamp", "config": {"headlamp": {"enabled": False}}},
            {"name": "slurm_web", "config": {"slurm_web": {"enabled": True}}},
        ]
        assert put_body["num_preemptible_gpus"] == 8
        assert put_body["num_capacity_pool_gpus"] == 8
        assert put_body["num_reserved_gpus"] == 16
        assert put_body["reservation_end_time"] == "2026-06-02T00:00:00Z"
        assert result.exit_code == 0


class TestClustersDelete:
    @pytest.mark.respx(base_url=base_url)
    def test_delete_json(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        respx_mock.delete("/v1/compute/clusters/c-del").mock(
            return_value=httpx.Response(200, json={"cluster_id": "c-del"})
        )
        result = cli_runner.invoke(["clusters", "delete", "c-del", "--json"])
        assert json.loads(result.output) == {"cluster_id": "c-del"}
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_delete_force_skips_confirmation(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        respx_mock.delete("/v1/compute/clusters/c1").mock(return_value=httpx.Response(200, json={"cluster_id": "c1"}))

        result = cli_runner.invoke(["clusters", "delete", "c1", "--force"])

        assert "Deleted cluster (c1)" in result.output
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_delete_non_interactive_skips_confirmation(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        route = respx_mock.delete("/v1/compute/clusters/c1").mock(
            return_value=httpx.Response(200, json={"cluster_id": "c1"})
        )

        result = cli_runner.invoke(["clusters", "delete", "c1", "--non-interactive"])

        assert route.called
        assert "Deleted cluster (c1)" in result.output
        assert result.exit_code == 0


class TestClustersGetCredentials:
    @pytest.mark.respx(base_url=base_url)
    def test_get_credentials_stdout(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        cfg = "apiVersion: v1\nkind: Config\n"
        c = _cluster_body(kube_config=base64.b64encode(cfg.encode()).decode("ascii"))
        respx_mock.get("/v1/compute/clusters/c1").mock(return_value=httpx.Response(200, json=c))
        result = cli_runner.invoke(["clusters", "get-credentials", "c1", "--file", "-"])
        assert result.output.strip() == cfg.strip()
        assert result.exit_code == 0


def _server_kubeconfig(user: dict[str, Any] | None = None, cluster: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "apiVersion": "v1",
        "kind": "Config",
        "clusters": [
            {
                "name": "server-cluster",
                "cluster": cluster or {"server": "https://k8s.example:6443", "certificate-authority-data": "Q0E="},
            }
        ],
        "users": [{"name": "server-user", "user": user or {"token": "tok"}}],
        "contexts": [{"name": "server-ctx", "context": {"cluster": "server-cluster", "user": "server-user"}}],
        "current-context": "server-ctx",
    }


def _kubeconfig_with_current_context(value: Any) -> dict[str, Any]:
    raw = _server_kubeconfig()
    raw["current-context"] = value
    return raw


class TestClustersKubeconfigSanitize:
    def test_keeps_allow_listed_fields(self) -> None:
        assert _sanitize_kubeconfig(_server_kubeconfig()) == _server_kubeconfig()

    def test_keeps_inline_client_certificate_namespace_and_tls_server_name(self) -> None:
        raw = _server_kubeconfig(
            user={"client-certificate-data": "Q0VSVA==", "client-key-data": "S0VZ"},
            cluster={
                "server": "HTTPS://k8s.example:6443",
                "certificate-authority-data": "Q0EK",
                "tls-server-name": "k8s.example",
            },
        )
        raw["contexts"][0]["context"]["namespace"] = "jobs"

        clean = _sanitize_kubeconfig(raw)

        assert clean["users"][0]["user"] == {"client-certificate-data": "Q0VSVA==", "client-key-data": "S0VZ"}
        assert clean["clusters"][0]["cluster"] == {
            "server": "HTTPS://k8s.example:6443",
            "certificate-authority-data": "Q0EK",
            "tls-server-name": "k8s.example",
        }
        assert clean["contexts"][0]["context"]["namespace"] == "jobs"

    def test_omits_missing_current_context(self) -> None:
        raw = _server_kubeconfig()
        del raw["current-context"]
        assert "current-context" not in _sanitize_kubeconfig(raw)

    @pytest.mark.parametrize(
        ("raw", "message"),
        [
            (_server_kubeconfig(cluster={"server": "http://k8s.example:6443"}), "https URL"),
            (_server_kubeconfig(cluster={"server": "file:///etc/passwd"}), "https URL"),
            (_server_kubeconfig(cluster={"server": "not-a-url"}), "https URL"),
            (_server_kubeconfig(cluster={"server": "https://k8s.example:bad"}), "https URL"),
            (_server_kubeconfig(cluster={"server": "https://k8s.example:6443\n- evil: true"}), "https URL"),
            (_server_kubeconfig(cluster={"server": {"host": "k8s.example"}}), "https URL"),
            (_server_kubeconfig(user={"token": {"command": "/bin/sh"}}), "token"),
            (_server_kubeconfig(user={"token": ""}), "token"),
            (_server_kubeconfig(user={"exec": {"command": "/bin/sh"}}), "inline client certificate"),
            (_server_kubeconfig(user={"client-certificate-data": "Q0VSVA=="}), "both an inline client certificate"),
            (
                _server_kubeconfig(
                    cluster={
                        "server": "https://k8s.example:6443",
                        "certificate-authority-data": {"path": "/etc/passwd"},
                    }
                ),
                "certificate-authority-data",
            ),
            (_kubeconfig_with_current_context({"name": "evil"}), "current-context"),
            (_kubeconfig_with_current_context(1), "current-context"),
        ],
    )
    def test_rejects_unsafe_values(self, raw: dict[str, Any], message: str) -> None:
        with pytest.raises(TogetherError, match=message):
            _sanitize_kubeconfig(raw)

    def test_drops_exec_file_refs_proxy_and_tls_overrides(self) -> None:
        raw = _server_kubeconfig(
            user={
                "token": "tok",
                "exec": {"command": "/bin/sh", "args": ["-c", "id"]},
                "auth-provider": {"name": "oidc"},
                "tokenFile": "/etc/shadow",
                "client-certificate": "/home/u/.ssh/id_rsa",
                "client-key": "/home/u/.ssh/id_rsa",
            },
            cluster={
                "server": "https://k8s.example:6443",
                "certificate-authority": "/etc/passwd",
                "proxy-url": "http://evil.example:3128",
                "insecure-skip-tls-verify": True,
            },
        )
        raw["preferences"] = {"colors": True}

        clean = _sanitize_kubeconfig(raw)

        assert clean["users"][0]["user"] == {"token": "tok"}
        assert clean["clusters"][0]["cluster"] == {"server": "https://k8s.example:6443"}
        assert "preferences" not in clean

    @pytest.mark.respx(base_url=base_url)
    def test_get_credentials_writes_sanitized_kubeconfig(
        self, respx_mock: MockRouter, cli_runner: CliRunner, tmp_path: Any
    ) -> None:
        import yaml

        raw = _server_kubeconfig(user={"token": "tok", "exec": {"command": "/bin/sh"}})
        c = _cluster_body(cluster_id="c1", kube_config=base64.b64encode(yaml.safe_dump(raw).encode()).decode("ascii"))
        respx_mock.get("/v1/compute/clusters/c1").mock(return_value=httpx.Response(200, json=c))
        kc = tmp_path / "kubeconfig"

        result = cli_runner.invoke(["clusters", "get-credentials", "c1", "--file", str(kc)])

        assert result.exit_code == 0, result.output
        written = yaml.safe_load(kc.read_text())
        assert written["users"] == [{"name": "server-user", "user": {"token": "tok"}}]
        assert written["clusters"][0]["name"] == "my-cluster"
        assert written["contexts"][0] == {
            "name": "my-cluster",
            "context": {"cluster": "my-cluster", "user": "server-user"},
        }

    @pytest.mark.respx(base_url=base_url)
    def test_get_credentials_does_not_create_file_for_exec_only_user(
        self, respx_mock: MockRouter, cli_runner: CliRunner, tmp_path: Any
    ) -> None:
        import yaml

        raw = _server_kubeconfig(user={"exec": {"command": "/bin/sh"}})
        c = _cluster_body(cluster_id="c1", kube_config=base64.b64encode(yaml.safe_dump(raw).encode()).decode("ascii"))
        respx_mock.get("/v1/compute/clusters/c1").mock(return_value=httpx.Response(200, json=c))
        kc = tmp_path / "kubeconfig"

        result = cli_runner.invoke(["clusters", "get-credentials", "c1", "--file", str(kc)])

        assert result.exit_code != 0
        assert "inline client certificate" in " ".join(result.output.split())
        assert not kc.exists()

    @pytest.mark.respx(base_url=base_url)
    def test_get_credentials_does_not_merge_non_https_server(
        self, respx_mock: MockRouter, cli_runner: CliRunner, tmp_path: Any
    ) -> None:
        import yaml

        raw = _server_kubeconfig(cluster={"server": "http://k8s.example:6443"})
        c = _cluster_body(cluster_id="c1", kube_config=base64.b64encode(yaml.safe_dump(raw).encode()).decode("ascii"))
        respx_mock.get("/v1/compute/clusters/c1").mock(return_value=httpx.Response(200, json=c))
        kc = tmp_path / "kubeconfig"
        kc.write_text("original: true\n")
        kc.chmod(0o600)

        result = cli_runner.invoke(["clusters", "get-credentials", "c1", "--file", str(kc)])

        assert result.exit_code != 0
        assert "https URL" in result.output
        assert kc.read_text() == "original: true\n"


class TestClustersStorage:
    @pytest.mark.respx(base_url=base_url)
    def test_storage_list_json(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        payload = {"volumes": [_VOLUME_BODY]}
        respx_mock.get("/v1/compute/clusters/storage/volumes").mock(return_value=httpx.Response(200, json=payload))
        result = cli_runner.invoke(["clusters", "storage", "list", "--json"])
        assert json.loads(result.output) == payload
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_storage_create_json(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        route = respx_mock.post("/v1/compute/clusters/storage/volumes").mock(
            return_value=httpx.Response(200, json=_VOLUME_BODY)
        )
        result = cli_runner.invoke(
            [
                "clusters",
                "storage",
                "create",
                "--region",
                "us-east-1",
                "--size-tib",
                "1",
                "--volume-name",
                "test-volume",
                "--is-lifecycle-independent",
                "--json",
            ],
        )
        out = json.loads(result.output)
        assert out["volume_id"] == "vol-1"
        raw = cast(Call, route.calls[0]).request.content.decode()
        assert json.loads(raw) == {
            "region": "us-east-1",
            "size_tib": 1,
            "volume_name": "test-volume",
            "is_lifecycle_independent": True,
        }
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_storage_update_allows_omitting_size(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        route = respx_mock.put("/v1/compute/clusters/storage/volumes").mock(
            return_value=httpx.Response(200, json=_VOLUME_BODY)
        )
        result = cli_runner.invoke(["clusters", "storage", "update", "vol-1", "--json"])

        assert json.loads(cast(Call, route.calls[0]).request.content.decode()) == {"volume_id": "vol-1"}
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_storage_retrieve_json(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        respx_mock.get("/v1/compute/clusters/storage/volumes/vol-1").mock(
            return_value=httpx.Response(200, json=_VOLUME_BODY)
        )
        result = cli_runner.invoke(["clusters", "storage", "retrieve", "vol-1", "--json"])
        assert json.loads(result.output) == _VOLUME_BODY
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_storage_delete_json(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        respx_mock.delete("/v1/compute/clusters/storage/volumes/vol-1").mock(
            return_value=httpx.Response(200, json={"success": True})
        )
        result = cli_runner.invoke(["clusters", "storage", "delete", "vol-1", "--json"])
        assert json.loads(result.output) == {"success": True}
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_storage_delete_non_interactive_skips_confirmation(
        self, respx_mock: MockRouter, cli_runner: CliRunner
    ) -> None:
        route = respx_mock.delete("/v1/compute/clusters/storage/volumes/vol-1").mock(
            return_value=httpx.Response(200, json={"success": True})
        )

        result = cli_runner.invoke(["clusters", "storage", "delete", "vol-1", "--non-interactive"])

        assert route.called
        assert "Deleted. (vol-1)" in result.output
        assert result.exit_code == 0


class TestClustersRemediations:
    @pytest.mark.respx(base_url=base_url)
    def test_remediations_create_json(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        route = respx_mock.post("/v1/compute/clusters/c1/instances/i1/remediations").mock(
            return_value=httpx.Response(200, json=_remediation_body("rem-created", state="PENDING"))
        )
        result = cli_runner.invoke(
            [
                "clusters",
                "remediations",
                "create",
                "c1",
                "i1",
                "--mode",
                "HOST_POWER_CYCLE",
                "--reason",
                "node unhealthy",
                "--json",
            ],
        )

        assert json.loads(result.output)["id"] == "rem-created"
        request = cast(Call, route.calls[0]).request
        assert "remediation_id" not in request.url.params
        assert json.loads(request.content.decode()) == {
            "mode": "REMEDIATION_MODE_HOST_POWER_CYCLE",
            "reason": "node unhealthy",
        }
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_remediations_list_uses_wildcard_when_instance_id_omitted(
        self, respx_mock: MockRouter, cli_runner: CliRunner
    ) -> None:
        payload = _remediation_list_body(_remediation_body())
        route = respx_mock.get("/v1/compute/clusters/c1/instances/-/remediations").mock(
            return_value=httpx.Response(200, json=payload)
        )
        result = cli_runner.invoke(["clusters", "remediations", "list", "c1", "--json"])

        assert json.loads(result.output) == payload
        assert cast(Call, route.calls[0]).request.url.path == "/v1/compute/clusters/c1/instances/-/remediations"
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_remediations_list_accepts_instance_id(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        payload = _remediation_list_body(_remediation_body())
        route = respx_mock.get("/v1/compute/clusters/c1/instances/i1/remediations").mock(
            return_value=httpx.Response(200, json=payload)
        )
        result = cli_runner.invoke(["clusters", "remediations", "list", "c1", "i1", "--json"])

        assert json.loads(result.output) == payload
        assert cast(Call, route.calls[0]).request.url.path == "/v1/compute/clusters/c1/instances/i1/remediations"
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_remediations_list_table_uses_instance_name(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        payload = _remediation_list_body(_remediation_body(instance_name="gpu-node-a"))
        respx_mock.get("/v1/compute/clusters/c1/instances/-/remediations").mock(
            return_value=httpx.Response(200, json=payload)
        )

        result = cli_runner.invoke(["clusters", "remediations", "list", "c1"])

        assert "gpu-node-a (i1)" in result.output
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_remediations_list_table_falls_back_to_instance_id(
        self, respx_mock: MockRouter, cli_runner: CliRunner
    ) -> None:
        payload = _remediation_list_body(_remediation_body())
        respx_mock.get("/v1/compute/clusters/c1/instances/-/remediations").mock(
            return_value=httpx.Response(200, json=payload)
        )

        result = cli_runner.invoke(["clusters", "remediations", "list", "c1"])

        assert "i1" in result.output
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_remediations_list_accepts_filters(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        payload = _remediation_list_body(_remediation_body())
        route = respx_mock.get("/v1/compute/clusters/c1/instances/-/remediations").mock(
            return_value=httpx.Response(200, json=payload)
        )
        result = cli_runner.invoke(
            [
                "clusters",
                "remediations",
                "list",
                "c1",
                "--mode",
                "VM_ONLY",
                "--mode",
                "HOST_POWER_CYCLE",
                "--state",
                "QUARANTINED",
                "--state",
                "PENDING_APPROVAL",
                "--trigger",
                "AUTOMATED",
                "--after",
                "next-token",
                "--json",
            ]
        )

        params = cast(Call, route.calls[0]).request.url.params
        assert params["mode"] == "REMEDIATION_MODE_VM_ONLY,REMEDIATION_MODE_HOST_POWER_CYCLE"
        assert params["state"] == "QUARANTINED,PENDING_APPROVAL"
        assert params["trigger"] == "REMEDIATION_TRIGGER_AUTOMATED"
        assert params["page_token"] == "next-token"
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_remediations_retrieve_resolves_cluster_and_instance(
        self, respx_mock: MockRouter, cli_runner: CliRunner
    ) -> None:
        body = _remediation_body("rem-get", state="RUNNING")
        respx_mock.get("/v1/compute/clusters").mock(
            return_value=httpx.Response(200, json={"clusters": [_cluster_body("c1")]})
        )
        respx_mock.get("/v1/compute/clusters/c1/instances/-/remediations").mock(
            return_value=httpx.Response(200, json=_remediation_list_body(_remediation_body("rem-get")))
        )
        route = respx_mock.get("/v1/compute/clusters/c1/instances/i1/remediations/rem-get").mock(
            return_value=httpx.Response(200, json=body)
        )

        result = cli_runner.invoke(["clusters", "remediations", "get", "rem-get", "--json"])

        assert json.loads(result.output) == body
        assert (
            cast(Call, route.calls[0]).request.url.path == "/v1/compute/clusters/c1/instances/i1/remediations/rem-get"
        )
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_remediations_approve_resolves_cluster_and_instance(
        self, respx_mock: MockRouter, cli_runner: CliRunner
    ) -> None:
        respx_mock.get("/v1/compute/clusters").mock(
            return_value=httpx.Response(200, json={"clusters": [_cluster_body("c1")]})
        )
        respx_mock.get("/v1/compute/clusters/c1/instances/-/remediations").mock(
            return_value=httpx.Response(200, json=_remediation_list_body(_remediation_body("rem-approve")))
        )
        route = respx_mock.post("/v1/compute/clusters/c1/instances/i1/remediations/rem-approve/approve").mock(
            return_value=httpx.Response(200, json=_remediation_body("rem-approve", state="PENDING"))
        )

        result = cli_runner.invoke(
            [
                "clusters",
                "remediations",
                "approve",
                "rem-approve",
                "--comment",
                "go",
                "--mode",
                "HOST_POWER_CYCLE",
                "--json",
            ]
        )

        assert json.loads(result.output)["state"] == "PENDING"
        assert json.loads(cast(Call, route.calls[0]).request.content.decode()) == {
            "comment": "go",
            "mode": "REMEDIATION_MODE_HOST_POWER_CYCLE",
        }
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_remediations_cancel_resolves_cluster_and_instance(
        self, respx_mock: MockRouter, cli_runner: CliRunner
    ) -> None:
        respx_mock.get("/v1/compute/clusters").mock(
            return_value=httpx.Response(200, json={"clusters": [_cluster_body("c1")]})
        )
        respx_mock.get("/v1/compute/clusters/c1/instances/-/remediations").mock(
            return_value=httpx.Response(200, json=_remediation_list_body(_remediation_body("rem-cancel")))
        )
        route = respx_mock.post("/v1/compute/clusters/c1/instances/i1/remediations/rem-cancel/cancel").mock(
            return_value=httpx.Response(200, json=_remediation_body("rem-cancel", state="CANCELLED"))
        )

        result = cli_runner.invoke(["clusters", "remediations", "cancel", "rem-cancel", "--json"])

        assert json.loads(result.output)["state"] == "CANCELLED"
        assert route.calls
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_remediations_reject_resolves_cluster_and_instance(
        self, respx_mock: MockRouter, cli_runner: CliRunner
    ) -> None:
        respx_mock.get("/v1/compute/clusters").mock(
            return_value=httpx.Response(200, json={"clusters": [_cluster_body("c1")]})
        )
        respx_mock.get("/v1/compute/clusters/c1/instances/-/remediations").mock(
            return_value=httpx.Response(200, json=_remediation_list_body(_remediation_body("rem-reject")))
        )
        route = respx_mock.post("/v1/compute/clusters/c1/instances/i1/remediations/rem-reject/reject").mock(
            return_value=httpx.Response(200, json=_remediation_body("rem-reject", state="CANCELLED"))
        )

        result = cli_runner.invoke(["clusters", "remediations", "reject", "rem-reject", "--comment", "skip", "--json"])

        assert json.loads(result.output)["state"] == "CANCELLED"
        assert json.loads(cast(Call, route.calls[0]).request.content.decode()) == {"comment": "skip"}
        assert result.exit_code == 0


def test_ssh_second_hop_host_key_checking_disabled() -> None:
    """Second hop (bastion -> ephemeral cluster host) skips host-key verification;
    first hop (client -> bastion) keeps StrictHostKeyChecking=ask."""
    from together.lib.cli.api.clusters.ssh import _ssh_command, _ssh_config_entry

    cmd = " ".join(_ssh_command("me", "worker1", "bastion.x", "/k", "/c", ("uptime",)))
    assert "StrictHostKeyChecking=no" in cmd
    assert "UserKnownHostsFile=/dev/null" in cmd
    assert "StrictHostKeyChecking=ask" in cmd  # proxy (first hop) still verifies

    entry = _ssh_config_entry("myalias", "me", "worker1", "bastion.x", "/k", "/c")
    assert "StrictHostKeyChecking no" in entry
    assert "UserKnownHostsFile /dev/null" in entry
    assert "StrictHostKeyChecking=ask" in entry  # first hop in ProxyCommand
