from __future__ import annotations

import os
import json
import time
import asyncio
import threading
import subprocess
from types import SimpleNamespace
from typing import Any, cast
from pathlib import Path
from datetime import datetime, timezone, timedelta
from contextlib import contextmanager
from unittest.mock import patch

import httpx
import pytest
from respx import MockRouter
from respx.models import Call

import together.lib.cli.api.beta.jig.jig as _jig_mod
import together.lib.cli.api.beta.jig._uploader as _uploader_mod
from together import Together
from tests.cli.utils import CliRunner
from together._exceptions import ConflictError
from together.types.beta.deployment import ModelMount as DeploymentModelMount
from together.lib.cli.api.beta.jig._uploader import Uploader, SourceChangedError, content_hash, read_with_hash

base_url = os.environ.get("TEST_API_BASE_URL", "http://127.0.0.1:4010")

_DEPLOY_NAME = "jig-cli-test"


@contextmanager
def _chdir(path: Path):
    prev = os.getcwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(prev)


def _noop_track(_response: object) -> None:
    return None


def _fail_secret(*_args: object, **_kwargs: object) -> None:
    pytest.fail("stored a secret")


def _noop_config_post_init(_self: Any) -> None:
    """Stub replacing Config.__post_init__ when skipping validation in tests."""
    return None


@contextmanager
def _patched_jig_config(tmp_path: Path):
    """Avoid Config.find() + validate on py3.9 (DeployConfig uses PEP 604 hints)."""
    with patch.object(_jig_mod.Config, "__post_init__", _noop_config_post_init):
        cfg = _jig_mod.Config(
            name=_DEPLOY_NAME,
            image=_jig_mod.ImageConfig(),
            deploy=_jig_mod.DeployConfig(),
            _path=tmp_path / "pyproject.toml",
            _unique_name_hint="h",
        )

        def _find(*_args: Any):
            return cfg

        with patch.object(_jig_mod.Config, "find", classmethod(_find)):
            yield


_PYPROJECT = f"""[project]
name = "{_DEPLOY_NAME}"
version = "0.1.0"

[tool.jig.image]
python_version = "3.11"
cmd = "python app.py"

[tool.jig.deploy]
description = "test"
gpu_type = "h100-80gb"
gpu_count = 1
"""


def _write_jig_project(path: Path) -> None:
    path.joinpath("pyproject.toml").write_text(_PYPROJECT, encoding="utf-8")


def test_jig_failure_exit_preserves_diagnostic(capsys: pytest.CaptureFixture[str]) -> None:
    message = "Volume example not found"

    with pytest.raises(SystemExit) as exc_info:
        _jig_mod._jig_fail(message)

    assert exc_info.value.code == 1
    assert str(exc_info.value) == message
    assert f"Jig failed: {message}" in capsys.readouterr().out


def test_volume_upload_failure_exit_preserves_diagnostic(tmp_path: Path) -> None:
    deleted: list[str] = []

    class _Volumes:
        def create(self, **_kwargs: object) -> object:
            return SimpleNamespace(id="vol-id-1")

        def delete(self, name: str) -> None:
            deleted.append(name)

    class _FailingUploader:
        def __init__(self, _client: object) -> None:
            pass

        async def upload_files(self, _source: Path, _prefix: str) -> None:
            raise RuntimeError("local upload detail")

    jig = SimpleNamespace(api=SimpleNamespace(volumes=_Volumes()), together=object())
    with patch.object(_jig_mod, "Uploader", _FailingUploader):
        with pytest.raises(SystemExit) as exc_info:
            _jig_mod.volumes_create(cast(Any, jig), "example", tmp_path)

    assert deleted == ["example"]
    assert exc_info.value.code == 1
    assert str(exc_info.value) == "Volume upload failed after the volume was created"


@pytest.mark.respx(base_url=base_url, assert_all_called=False)  # the cancelled request does not count as a call
async def test_cancelled_multipart_upload_is_aborted(respx_mock: MockRouter, tmp_path: Path) -> None:
    (tmp_path / "weights.bin").write_bytes(b"weights")
    uploading = asyncio.Event()

    async def upload_part(_request: httpx.Request) -> httpx.Response:
        uploading.set()
        await asyncio.sleep(3600)
        return httpx.Response(200)

    part = {"part_number": 1, "url": f"{base_url}/part/1", "method": "PUT"}
    respx_mock.post("/v1/storage/multipart/init").mock(
        return_value=httpx.Response(200, json={"upload_id": "upload-1", "part_upload_urls": [part]})
    )
    respx_mock.put("/part/1").mock(side_effect=upload_part)
    abort = respx_mock.post("/v1/storage/multipart/abort").mock(return_value=httpx.Response(200, json={}))

    with patch.object(Uploader, "multipart_threshold", 1), Together(base_url=base_url, api_key="test-key") as client:
        upload = asyncio.create_task(Uploader(client).upload_files(tmp_path, "vol/1"))
        await asyncio.wait_for(uploading.wait(), timeout=5)
        upload.cancel()
        with pytest.raises(asyncio.CancelledError):
            await upload

    assert json.loads(abort.calls.last.request.content) == {"filename": "vol/1/weights.bin", "upload_id": "upload-1"}


@pytest.mark.respx(base_url=base_url)
async def test_uploads_carry_the_hash_of_their_content(respx_mock: MockRouter, tmp_path: Path) -> None:
    (tmp_path / "empty.txt").write_bytes(b"")
    (tmp_path / "weights.bin").write_bytes(b"weights")
    # XXH3-128 of nothing
    assert content_hash(tmp_path / "empty.txt") == "xxh3-128:99aa06d3014798d86001c324468d497f"

    upload_url = {"url": f"{base_url}/put", "method": "PUT", "headers": {"x-amz-meta-content-hash": "as signed"}}
    simple = respx_mock.post("/v1/storage/upload-request").mock(
        return_value=httpx.Response(200, json={"upload_url": upload_url})
    )
    put = respx_mock.put("/put").mock(return_value=httpx.Response(200))
    part = {"part_number": 1, "url": f"{base_url}/part/1", "method": "PUT"}
    init = respx_mock.post("/v1/storage/multipart/init").mock(
        return_value=httpx.Response(200, json={"upload_id": "upload-1", "part_upload_urls": [part]})
    )
    respx_mock.put("/part/1").mock(return_value=httpx.Response(200, headers={"ETag": '"etag-1"'}))
    respx_mock.post("/v1/storage/multipart/complete").mock(return_value=httpx.Response(200, json={}))

    with patch.object(Uploader, "multipart_threshold", 1), Together(base_url=base_url, api_key="test-key") as client:
        await Uploader(client).upload_files(tmp_path, "vol/1")

    assert json.loads(simple.calls.last.request.content) == {
        "filename": "vol/1/empty.txt",
        "content_hash": "xxh3-128:99aa06d3014798d86001c324468d497f",
    }
    # the hash is part of what the upload URL was signed for, as a header the upload has to send
    assert put.calls.last.request.headers["x-amz-meta-content-hash"] == "as signed"
    assert json.loads(init.calls.last.request.content) == {
        "filename": "vol/1/weights.bin",
        "parts_count": 1,
        "content_hash": content_hash(tmp_path / "weights.bin"),
    }


def test_a_failed_upload_stops_the_files_that_are_being_hashed(tmp_path: Path) -> None:
    (tmp_path / "weights.bin").write_bytes(b"weights")
    (tmp_path / "broken.bin").write_bytes(b"broken")
    hashing, stopped = threading.Event(), threading.Event()

    def hash_slowly(path: Path, stop: threading.Event) -> str:
        if path.name == "broken.bin":
            hashing.wait(timeout=5)
            raise OSError("broken.bin cannot be read")
        # stands in for the minutes that a large file is hashed for
        hashing.set()
        if stop.wait(timeout=30):
            stopped.set()
        return "xxh3-128:00"

    with patch.object(_uploader_mod, "content_hash", hash_slowly), patch.object(Uploader, "multipart_threshold", 1):
        with Together(base_url=base_url, api_key="test-key") as client:
            started = time.monotonic()
            with pytest.raises(OSError, match="broken.bin cannot be read"):
                # as the CLI runs an upload: an event loop does not close before its threads are done
                asyncio.run(Uploader(client).upload_files(tmp_path, "vol/1"))

    # the error is not held back until the other file is hashed
    assert time.monotonic() - started < 5
    assert stopped.is_set()

    # content_hash is what ends, once it is told to stop
    stop = threading.Event()
    assert content_hash(tmp_path / "weights.bin", stop) == content_hash(tmp_path / "weights.bin")
    stop.set()
    with pytest.raises(RuntimeError, match="Stopped hashing"):
        content_hash(tmp_path / "weights.bin", stop)


async def test_progress_says_when_a_file_is_hashed_and_when_it_is_copied(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "weights.bin").write_bytes(b"weights")
    progress: list[str] = []

    async def copy(_stored_at: str, _remote_path: str) -> None:
        progress.append(capsys.readouterr().out)

    stored = {content_hash(tmp_path / "weights.bin"): "vol/0/weights.bin"}
    with patch.object(Uploader, "multipart_threshold", 1), Together(base_url=base_url, api_key="test-key") as client:
        await Uploader(client, stored, copy).upload_files(tmp_path, "vol/1")

    # neither moves the count of bytes, and both take minutes for a large file
    assert "vol/1/weights.bin (hashing)" in progress[0]
    assert "vol/1/weights.bin (copying in storage)" in progress[0]
    assert "(1/1 files)" in capsys.readouterr().out


def _write_later(path: Path, content: bytes) -> None:
    """Write a file as if a while after it was last written: file systems differ in how finely they tell time."""
    modified = path.stat().st_mtime_ns if path.exists() else time.time_ns()
    path.write_bytes(content)
    os.utime(path, ns=(modified + 10**9, modified + 10**9))


@pytest.mark.respx(base_url=base_url, assert_all_called=False)
async def test_a_file_that_changes_before_it_is_read_fails_the_upload(respx_mock: MockRouter, tmp_path: Path) -> None:
    (tmp_path / "config.json").write_bytes(b"{}")
    simple = respx_mock.post("/v1/storage/upload-request").mock(return_value=httpx.Response(500))

    def read_changed(path: Path) -> tuple[bytes, str]:
        _write_later(path, b"[]")  # the same size
        return read_with_hash(path)

    with patch.object(_uploader_mod, "read_with_hash", read_changed):
        with Together(base_url=base_url, api_key="test-key") as client:
            with pytest.raises(SourceChangedError, match="config.json changed while it was being uploaded"):
                await Uploader(client).upload_files(tmp_path, "vol/1")

    # not uploaded, and not tried again
    assert not simple.called


@pytest.mark.respx(base_url=base_url, assert_all_called=False)
async def test_what_is_printed_after_the_progress_line_starts_on_a_line_of_its_own(
    respx_mock: MockRouter, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "config.json").write_bytes(b"{}")
    respx_mock.post("/v1/storage/upload-request").mock(
        return_value=httpx.Response(200, json={"upload_url": {"url": f"{base_url}/put", "method": "PUT"}})
    )
    respx_mock.put("/put").mock(return_value=httpx.Response(200))

    with Together(base_url=base_url, api_key="test-key") as client:
        await Uploader(client).upload_files(tmp_path, "vol/1")
        # the line is rewritten in place, with a carriage return before each state of it and no line break
        progress, outcome, rest = capsys.readouterr().out.split("\n")
        assert progress.endswith("(1/1 files)\033[K")
        assert outcome.startswith("\N{CHECK MARK} Upload completed in")
        assert rest == ""

        def read_changed(path: Path) -> tuple[bytes, str]:
            _write_later(path, b"[]")
            return read_with_hash(path)

        with patch.object(_uploader_mod, "read_with_hash", read_changed):
            with pytest.raises(SourceChangedError):
                await Uploader(client).upload_files(tmp_path, "vol/2")
        # the error that ended the upload is printed by whoever catches it: not at the end of the progress line
        progress, rest = capsys.readouterr().out.split("\n")
        assert progress.endswith("(0/1 files)\033[K")
        assert rest == ""


@pytest.mark.respx(base_url=base_url, assert_all_called=False)
async def test_a_file_that_changes_while_its_parts_upload_is_not_completed(
    respx_mock: MockRouter, tmp_path: Path
) -> None:
    (tmp_path / "weights.bin").write_bytes(b"weights")

    def upload_part(_request: httpx.Request) -> httpx.Response:
        _write_later(tmp_path / "weights.bin", b"WEIGHTS")
        return httpx.Response(200, headers={"ETag": '"etag-1"'})

    part = {"part_number": 1, "url": f"{base_url}/part/1", "method": "PUT"}
    init = respx_mock.post("/v1/storage/multipart/init").mock(
        return_value=httpx.Response(200, json={"upload_id": "upload-1", "part_upload_urls": [part]})
    )
    respx_mock.put("/part/1").mock(side_effect=upload_part)
    complete = respx_mock.post("/v1/storage/multipart/complete").mock(return_value=httpx.Response(200, json={}))
    abort = respx_mock.post("/v1/storage/multipart/abort").mock(return_value=httpx.Response(200, json={}))

    with patch.object(Uploader, "multipart_threshold", 1), Together(base_url=base_url, api_key="test-key") as client:
        with pytest.raises(SourceChangedError, match="weights.bin changed while it was being uploaded"):
            await Uploader(client).upload_files(tmp_path, "vol/1")

    # storage would have held the new content under the hash of the old: the parts are dropped instead
    assert init.call_count == 1
    assert not complete.called
    assert json.loads(abort.calls.last.request.content) == {"filename": "vol/1/weights.bin", "upload_id": "upload-1"}


@pytest.mark.respx(base_url=base_url)
@pytest.mark.parametrize("change", ["added", "removed", "changed"])
async def test_a_directory_that_changes_after_its_files_are_read_fails_the_upload(
    respx_mock: MockRouter, tmp_path: Path, change: str
) -> None:
    for name in ("a.bin", "b.bin"):
        (tmp_path / name).write_bytes(name.encode())
    (tmp_path / "sub").mkdir()
    changed = tmp_path / "sub" / "new.bin" if change == "added" else tmp_path / "a.bin"
    uploaded = 0

    def upload(_request: httpx.Request) -> httpx.Response:
        nonlocal uploaded
        uploaded += 1
        if uploaded == 2:  # both files have been read
            changed.unlink() if change == "removed" else _write_later(changed, b"other")
        return httpx.Response(200)

    upload_url = {"url": f"{base_url}/put", "method": "PUT"}
    respx_mock.post("/v1/storage/upload-request").mock(
        return_value=httpx.Response(200, json={"upload_url": upload_url})
    )
    respx_mock.put("/put").mock(side_effect=upload)

    with Together(base_url=base_url, api_key="test-key") as client:
        with pytest.raises(SourceChangedError) as error:
            await Uploader(client).upload_files(tmp_path, "vol/1")

    name = changed.relative_to(tmp_path).as_posix()
    assert str(error.value) == f"{tmp_path} changed while it was being uploaded ({name})"


@pytest.mark.respx(base_url=base_url, assert_all_called=False)
@pytest.mark.parametrize("stored", [False, True])
async def test_a_file_below_the_multipart_threshold_is_read_once(
    respx_mock: MockRouter, tmp_path: Path, stored: bool
) -> None:
    (tmp_path / "config.json").write_bytes(b"{}")
    file_hash = content_hash(tmp_path / "config.json")
    upload_url = {"url": f"{base_url}/put", "method": "PUT"}
    simple = respx_mock.post("/v1/storage/upload-request").mock(
        return_value=httpx.Response(200, json={"upload_url": upload_url})
    )
    put = respx_mock.put("/put").mock(return_value=httpx.Response(200))
    copies: list[tuple[str, str]] = []

    async def copy(stored_at: str, remote_path: str) -> None:
        copies.append((stored_at, remote_path))

    # content_hash reads a file a first time to hash it, which is how files that are uploaded in parts are hashed
    hashed_first = patch.object(_uploader_mod, "content_hash", side_effect=AssertionError("read to be hashed"))
    with hashed_first, patch.object(Path, "read_bytes", autospec=True, side_effect=Path.read_bytes) as read:
        with Together(base_url=base_url, api_key="test-key") as client:
            uploader = Uploader(client, {file_hash: "vol/0/old.json"} if stored else {}, copy)
            await uploader.upload_files(tmp_path, "vol/1")

    assert [call.args[0] for call in read.call_args_list] == [tmp_path / "config.json"]
    if stored:
        # storage copies the content it has, and nothing is uploaded
        assert copies == [("vol/0/old.json", "vol/1/config.json")]
        assert not simple.called and not put.called
    else:
        assert not copies
        assert json.loads(simple.calls.last.request.content) == {
            "filename": "vol/1/config.json",
            "content_hash": file_hash,
        }
        assert put.calls.last.request.content == b"{}"


def _secret_api_body(name: str, **extra: object) -> dict[str, object]:
    return {
        "id": "sec-1",
        "name": name,
        "object": "secret",
        "description": "",
        **extra,
    }


def _volume_api_body(name: str, **extra: object) -> dict[str, object]:
    body: dict[str, object] = {
        "id": "vol-id-1",
        "name": name,
        "object": "volume",
        "type": "readOnly",
        "current_version": 0,
    }
    body.update(extra)
    return body


class TestBetaJigSecretsSet:
    @pytest.mark.respx(base_url=base_url)
    def test_set_creates_when_update_returns_not_found(
        self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner
    ) -> None:
        scoped = f"{_DEPLOY_NAME}-apikey"
        respx_mock.get(f"/v1/deployments/{_DEPLOY_NAME}").mock(return_value=httpx.Response(404, json={}))
        respx_mock.patch(f"/v1/deployments/secrets/{scoped}").mock(return_value=httpx.Response(404, json={}))
        post = respx_mock.post("/v1/deployments/secrets").mock(
            return_value=httpx.Response(
                200, json=_secret_api_body(scoped, expires_at="2026-11-14T12:00:00Z", ttl_seconds=604800)
            )
        )

        with _patched_jig_config(tmp_path), _chdir(tmp_path):
            result = cli_runner.invoke(
                [
                    "beta",
                    "jig",
                    "secrets",
                    "set",
                    "--name",
                    "apikey",
                    "--value",
                    "secret-val",
                    "--description",
                    "d1",
                    "--ttl",
                    "7d",
                ],
            )
        assert "Created secret apikey" in result.output
        assert "will expire and be permanently deleted at" in result.output
        request = cast(Call, post.calls[0]).request
        assert request.headers["X-Together-Client"] == "cli"
        body = json.loads(request.content)
        assert body["name"] == scoped
        assert body["value"] == "secret-val"
        assert body["description"] == "d1"
        assert body["ttl_seconds"] == 7 * 86400
        state = json.loads((tmp_path / ".jig.json").read_text())
        assert state[_DEPLOY_NAME]["secrets"]["apikey"] == scoped
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_set_updates_when_secret_exists(
        self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner
    ) -> None:
        scoped = f"{_DEPLOY_NAME}-apikey"
        respx_mock.get(f"/v1/deployments/{_DEPLOY_NAME}").mock(return_value=httpx.Response(404, json={}))
        patch_route = respx_mock.patch(f"/v1/deployments/secrets/{scoped}").mock(
            return_value=httpx.Response(200, json=_secret_api_body(scoped))
        )

        with _patched_jig_config(tmp_path), _chdir(tmp_path):
            result = cli_runner.invoke(
                ["beta", "jig", "secrets", "set", "--name", "apikey", "--value", "v2"],
            )
        assert "Updated secret apikey" in result.output
        assert "will expire" not in result.output
        assert patch_route.called
        body = json.loads(cast(Call, patch_route.calls[0]).request.content.decode())
        assert body["value"] == "v2"
        assert "ttl_seconds" not in body
        assert result.exit_code == 0

    @pytest.mark.parametrize(("ttl", "days"), [("1d", 1), (" 14D ", 14)])
    def test_parse_ttl(self, ttl: str, days: int) -> None:
        assert _jig_mod._parse_ttl(ttl) == days * 86400

    @pytest.mark.parametrize("ttl", ["0d", "15d", "2w", "1h"])
    def test_parse_ttl_rejects(self, ttl: str) -> None:
        with pytest.raises(_jig_mod.JigError, match="between 1d and 14d"):
            _jig_mod._parse_ttl(ttl)


class TestBetaJigSecretsList:
    @pytest.mark.respx(base_url=base_url)
    def test_list_merges_local_and_remote(self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner) -> None:
        (tmp_path / ".jig.json").write_text(
            json.dumps({_DEPLOY_NAME: {"secrets": {"localonly": f"{_DEPLOY_NAME}-localonly"}}}),
            encoding="utf-8",
        )
        respx_mock.get("/v1/deployments/secrets").mock(
            return_value=httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        {"name": f"{_DEPLOY_NAME}-localonly", "object": "secret"},
                        {"name": f"{_DEPLOY_NAME}-remoteonly", "object": "secret"},
                        {"name": "other-project-x", "object": "secret"},
                    ],
                },
            )
        )

        with _patched_jig_config(tmp_path), _chdir(tmp_path):
            result = cli_runner.invoke(["beta", "jig", "secrets", "list"])
        assert "localonly" in result.output
        assert "remoteonly" in result.output
        assert "synced" in result.output or "local only" in result.output
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_list_empty_message(self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner) -> None:
        respx_mock.get("/v1/deployments/secrets").mock(
            return_value=httpx.Response(200, json={"object": "list", "data": []})
        )

        with _patched_jig_config(tmp_path), _chdir(tmp_path):
            result = cli_runner.invoke(["beta", "jig", "secrets", "list"])
        assert "No secrets configured" in result.output
        assert result.exit_code == 0


class TestBetaJigSecretsUnset:
    def test_unset_removes_known_secret(self, tmp_path: Path, cli_runner: CliRunner) -> None:
        (tmp_path / ".jig.json").write_text(
            json.dumps({_DEPLOY_NAME: {"secrets": {"tok": f"{_DEPLOY_NAME}-tok"}}}),
            encoding="utf-8",
        )

        with _patched_jig_config(tmp_path), _chdir(tmp_path):
            result = cli_runner.invoke(["beta", "jig", "secrets", "unset", "--name", "tok"])
        assert result.exit_code == 0
        assert "Removed secret tok" in result.output
        state = json.loads((tmp_path / ".jig.json").read_text())
        assert "tok" not in state[_DEPLOY_NAME].get("secrets", {})
        assert result.exit_code == 0

    def test_unset_missing_secret_message(self, tmp_path: Path, cli_runner: CliRunner) -> None:
        (tmp_path / ".jig.json").write_text(
            json.dumps({_DEPLOY_NAME: {"secrets": {}}}),
            encoding="utf-8",
        )

        with _patched_jig_config(tmp_path), _chdir(tmp_path):
            result = cli_runner.invoke(["beta", "jig", "secrets", "unset", "--name", "nope"])
        assert "Secret nope is not set" in result.output
        assert result.exit_code == 0


class TestBetaJigBuild:
    def test_build_blocked_when_deploy_image_set(self, tmp_path: Path, cli_runner: CliRunner) -> None:
        with patch.object(_jig_mod.Config, "__post_init__", _noop_config_post_init):
            cfg = _jig_mod.Config(
                name=_DEPLOY_NAME,
                image=_jig_mod.ImageConfig(),
                deploy=_jig_mod.DeployConfig(image="ghcr.io/org/prebuilt:latest"),
                _path=tmp_path / "pyproject.toml",
                _unique_name_hint="h",
            )

            def _find(*_args: Any):
                return cfg

            with patch.object(_jig_mod.Config, "find", classmethod(_find)):
                with _chdir(tmp_path):
                    result = cli_runner.invoke(["beta", "jig", "build"])
        assert result.exit_code == 1
        assert "deploy.image is set" in result.output


def _image_jig_config(tmp_path: Path) -> Any:
    with patch.object(_jig_mod.Config, "__post_init__", _noop_config_post_init):
        return _jig_mod.Config(
            name=_DEPLOY_NAME,
            image=_jig_mod.ImageConfig(),
            deploy=_jig_mod.DeployConfig(),
            _path=tmp_path / "pyproject.toml",
            _unique_name_hint="h",
        )


class TestBetaJigImageVersion:
    def test_dockerfile_reads_version_from_build_arg_not_git(self, tmp_path: Path) -> None:
        cfg = _image_jig_config(tmp_path)
        with _chdir(tmp_path):
            without_git = _jig_mod._generate_dockerfile(cfg)
            (tmp_path / ".git").mkdir()
            with_git = _jig_mod._generate_dockerfile(cfg)

        assert with_git == without_git
        assert ".git" not in with_git
        assert "ARG JIG_VERSION=0.0.0-dev\nRUN printf '%s\\n' \"$JIG_VERSION\" > VERSION\n" in with_git

    @pytest.mark.parametrize("managed", [True, False])
    def test_version_build_arg_only_for_managed_dockerfile(
        self, managed: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cmds: list[list[str]] = []

        def run(cmd: list[str], *_args: Any, **_kwargs: Any) -> subprocess.CompletedProcess[str]:
            cmds.append(cmd)
            return subprocess.CompletedProcess(cmd, 0)

        monkeypatch.setattr(_jig_mod.subprocess, "run", run)
        monkeypatch.setattr(_jig_mod, "_ensure_zstd_builder", lambda: "jig-zstd")
        monkeypatch.setattr(_jig_mod, "_git_version", lambda: "v1.2.3")
        monkeypatch.delenv("JIG_DISABLE_BUILDX", raising=False)

        cfg = _image_jig_config(tmp_path)

        class _Jig:
            config = cfg

            def image(self, tag: str) -> str:
                return f"registry.example/{_DEPLOY_NAME}:{tag}"

            def registry(self) -> str:
                return "registry.example/"

            def _docker_login(self, _host: str) -> None: ...

            def _metadata_path(self, _tag: str) -> Path:
                return tmp_path / "metadata.json"

            def prewarm(self, **_kwargs: Any) -> None: ...

            def image_with_digest(self, tag: str) -> str:
                return self.image(tag)

        with _chdir(tmp_path):
            Path("Dockerfile").write_text(_jig_mod._generate_dockerfile(cfg) if managed else "FROM scratch\n")
            _jig_mod.Jig.build_and_push(cast(Any, _Jig()))

        (build_cmd,) = cmds
        assert ("JIG_VERSION=v1.2.3" in build_cmd) is managed


class TestBetaJigLogs:
    @pytest.mark.respx(base_url=base_url)
    def test_logs_forwards_sdk_filters(self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner) -> None:
        _write_jig_project(tmp_path)
        route = respx_mock.get(f"/v1/deployments/{_DEPLOY_NAME}/logs").mock(
            return_value=httpx.Response(200, json={"lines": ["line 1", "line 2"]})
        )

        with _chdir(tmp_path):
            result = cli_runner.invoke(
                [
                    "beta",
                    "jig",
                    "logs",
                    "--replica-id",
                    "replica-1",
                    "--revision",
                    "revision-1",
                    "--image-version",
                    "v2",
                ]
            )

        assert "line 1" in result.output
        assert "line 2" in result.output
        request = cast(Call, route.calls[0]).request
        assert request.url.params["replica_id"] == "replica-1"
        assert request.url.params["revision"] == "revision-1"
        assert request.url.params["version"] == "v2"
        assert result.exit_code == 0


class TestBetaJigVolumes:
    @pytest.mark.respx(base_url=base_url)
    def test_delete(self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner) -> None:
        _write_jig_project(tmp_path)
        respx_mock.delete("/v1/deployments/storage/volumes/data-vol").mock(return_value=httpx.Response(200, json={}))

        with _chdir(tmp_path):
            result = cli_runner.invoke(["beta", "jig", "volumes", "delete", "--name", "data-vol"])
        assert "Deleted volume data-vol" in result.output
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_delete_not_found(self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner) -> None:
        _write_jig_project(tmp_path)
        respx_mock.delete("/v1/deployments/storage/volumes/missing").mock(
            return_value=httpx.Response(404, json={"error": {"message": "not found"}})
        )

        with _chdir(tmp_path):
            result = cli_runner.invoke(["beta", "jig", "volumes", "delete", "--name", "missing"])
        assert "not found" in result.output.lower()
        assert result.exit_code == 1

    @pytest.mark.respx(base_url=base_url)
    def test_describe_json(self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner) -> None:
        _write_jig_project(tmp_path)
        payload = _volume_api_body("v1", current_version=2)
        respx_mock.get("/v1/deployments/storage/volumes/v1").mock(return_value=httpx.Response(200, json=payload))

        with _chdir(tmp_path):
            result = cli_runner.invoke(["beta", "jig", "volumes", "describe", "--name", "v1", "--json"])
        assert json.loads(result.output) == payload
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_describe_forwards_version(self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner) -> None:
        _write_jig_project(tmp_path)
        route = respx_mock.get("/v1/deployments/storage/volumes/v1").mock(
            return_value=httpx.Response(200, json=_volume_api_body("v1", current_version=1))
        )

        with _chdir(tmp_path):
            result = cli_runner.invoke(["beta", "jig", "volumes", "describe", "--name", "v1", "--volume-version", "1"])

        assert "version" in result.output
        request = cast(Call, route.calls[0]).request
        assert request.url.params["version"] == "1"
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_list_json(self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner) -> None:
        _write_jig_project(tmp_path)
        payload = {"object": "list", "data": [_volume_api_body("a"), _volume_api_body("b")]}
        respx_mock.get("/v1/deployments/storage/volumes").mock(return_value=httpx.Response(200, json=payload))

        with _chdir(tmp_path):
            result = cli_runner.invoke(["beta", "jig", "volumes", "list", "--json"])
        assert json.loads(result.output) == payload
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_create_invokes_upload(self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner) -> None:
        _write_jig_project(tmp_path)
        src = tmp_path / "srcdir"
        src.mkdir()
        (src / "f.txt").write_text("x", encoding="utf-8")

        respx_mock.post("/v1/deployments/storage/volumes").mock(
            return_value=httpx.Response(200, json=_volume_api_body("myvol"))
        )

        uploaded: list[tuple[Path, str]] = []

        class _FakeUploader:
            def __init__(self, _client: object) -> None:
                pass

            async def upload_files(self, source: Path, prefix: str) -> None:
                uploaded.append((source, prefix))

        with patch.object(_jig_mod, "Uploader", _FakeUploader):
            with _chdir(tmp_path):
                result = cli_runner.invoke(
                    ["beta", "jig", "volumes", "create", "--name", "myvol", "--source", str(src)]
                )

        assert uploaded == [(src, "myvol/0")]
        assert "Volume created" in result.output
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_create_rolls_back_on_upload_failure(
        self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner
    ) -> None:
        _write_jig_project(tmp_path)
        src = tmp_path / "srcdir"
        src.mkdir()

        respx_mock.post("/v1/deployments/storage/volumes").mock(
            return_value=httpx.Response(200, json=_volume_api_body("badvol"))
        )
        del_vol = respx_mock.delete("/v1/deployments/storage/volumes/badvol").mock(
            return_value=httpx.Response(200, json={})
        )

        class _FakeUploader:
            def __init__(self, _client: object) -> None:
                pass

            async def upload_files(self, _source: Path, _prefix: str) -> None:
                raise RuntimeError("upload boom")

        with patch.object(_jig_mod, "Uploader", _FakeUploader):
            with _chdir(tmp_path):
                result = cli_runner.invoke(
                    ["beta", "jig", "volumes", "create", "--name", "badvol", "--source", str(src)],
                )

        assert del_vol.called
        assert result.exit_code == 1

    @pytest.mark.respx(base_url=base_url)
    def test_update_bumps_version_and_uploads(
        self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner
    ) -> None:
        _write_jig_project(tmp_path)
        src = tmp_path / "newsrc"
        src.mkdir()
        (src / "a.bin").write_bytes(b"\0")

        respx_mock.get("/v1/deployments/storage/volumes/shared").mock(
            return_value=httpx.Response(200, json=_volume_api_body("shared", current_version=3))
        )
        patch_r = respx_mock.patch("/v1/deployments/storage/volumes/shared").mock(
            return_value=httpx.Response(200, json=_volume_api_body("shared", current_version=4))
        )

        uploaded: list[tuple[Path, str]] = []

        class _FakeUploader:
            def __init__(self, _client: object, _stored: object, _copy: object) -> None:
                pass

            async def upload_files(self, source: Path, prefix: str) -> None:
                uploaded.append((source, prefix))

        with patch.object(_jig_mod, "Uploader", _FakeUploader):
            with _chdir(tmp_path):
                result = cli_runner.invoke(
                    ["beta", "jig", "volumes", "update", "--name", "shared", "--source", str(src)],
                )

        assert uploaded == [(src, "shared/4")]
        assert patch_r.called
        patch_body = json.loads(cast(Call, patch_r.calls[0]).request.content.decode())
        assert patch_body["content"] == {"type": "files", "source_prefix": "shared/4"}
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url, assert_all_called=False)
    def test_update_leaves_out_the_files_that_are_not_in_the_source(
        self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner
    ) -> None:
        _write_jig_project(tmp_path)
        src = tmp_path / "newsrc"
        (src / "sub").mkdir(parents=True)
        (src / "sub" / "b.bin").write_bytes(b"\0")

        # the new version holds what the source directory does: nothing is carried over from this one
        content = {
            "type": "files",
            "source_prefix": "shared/3",
            "files": [{"name": "a.bin"}, {"name": "sub/b.bin"}, {"name": "sub/c.bin"}],
        }
        respx_mock.get("/v1/deployments/storage/volumes/shared").mock(
            return_value=httpx.Response(200, json=_volume_api_body("shared", current_version=3, content=content))
        )
        copy_r = respx_mock.post("/v1/storage/copy").mock(return_value=httpx.Response(200, json={}))
        upload_r = respx_mock.post("/v1/storage/upload-request").mock(
            return_value=httpx.Response(200, json={"upload_url": {"url": f"{base_url}/put", "method": "PUT"}})
        )
        respx_mock.put("/put").mock(return_value=httpx.Response(200))
        patch_r = respx_mock.patch("/v1/deployments/storage/volumes/shared").mock(
            return_value=httpx.Response(200, json=_volume_api_body("shared", current_version=4))
        )

        with _chdir(tmp_path):
            result = cli_runner.invoke(
                ["beta", "jig", "volumes", "update", "--name", "shared", "--source", str(src)],
            )

        assert result.exit_code == 0
        assert not copy_r.called
        uploads = [json.loads(call.request.content.decode())["filename"] for call in cast("list[Call]", upload_r.calls)]
        assert uploads == ["shared/4/sub/b.bin"]
        patch_body = json.loads(cast(Call, patch_r.calls[0]).request.content.decode())
        assert patch_body["content"] == {"type": "files", "source_prefix": "shared/4"}

    @pytest.mark.respx(base_url=base_url)
    def test_update_copies_the_source_files_the_volume_already_has(
        self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner
    ) -> None:
        _write_jig_project(tmp_path)
        src = tmp_path / "newsrc"
        src.mkdir()
        for name in ("same", "renamed", "changed", "unhashed", "new"):
            (src / f"{name}.bin").write_bytes(name.encode())
        (tmp_path / "before.bin").write_bytes(b"before")
        hashes = {path.stem: content_hash(path) for path in [*src.iterdir(), tmp_path / "before.bin"]}

        content = {
            "type": "files",
            "source_prefix": "shared/3",
            "files": [
                {"name": "same.bin", "content_hash": hashes["same"]},
                {"name": "old-name.bin", "content_hash": hashes["renamed"]},
                {"name": "changed.bin", "content_hash": hashes["before"]},
                # uploaded before uploads stored a hash, or synced from a bucket
                {"name": "unhashed.bin"},
            ],
        }
        get_r = respx_mock.get("/v1/deployments/storage/volumes/shared").mock(
            return_value=httpx.Response(200, json=_volume_api_body("shared", current_version=3, content=content))
        )
        copy_r = respx_mock.post("/v1/storage/copy").mock(return_value=httpx.Response(200, json={}))
        signed = {"x-amz-meta-content-hash": "as signed"}
        upload_r = respx_mock.post("/v1/storage/upload-request").mock(
            return_value=httpx.Response(
                200, json={"upload_url": {"url": f"{base_url}/put", "method": "PUT", "headers": signed}}
            )
        )
        put_r = respx_mock.put("/put").mock(return_value=httpx.Response(200))
        respx_mock.patch("/v1/deployments/storage/volumes/shared").mock(
            return_value=httpx.Response(200, json=_volume_api_body("shared", current_version=4))
        )

        with _chdir(tmp_path):
            result = cli_runner.invoke(
                ["beta", "jig", "volumes", "update", "--name", "shared", "--source", str(src)],
            )

        assert result.exit_code == 0
        assert get_r.calls.last.request.url.params["content_hashes"] == "true"
        # storage copies the content it has, whatever its name there. Nothing else is carried over:
        # old-name.bin is not in the new version
        copies = [json.loads(call.request.content.decode()) for call in cast("list[Call]", copy_r.calls)]
        assert sorted(copies, key=lambda copy: copy["destination"]) == [
            {"source": "shared/3/old-name.bin", "destination": "shared/4/renamed.bin"},
            {"source": "shared/3/same.bin", "destination": "shared/4/same.bin"},
        ]
        # the rest is uploaded, with its hash: content the volume lacks, or has no hash of
        uploads = [json.loads(call.request.content.decode()) for call in cast("list[Call]", upload_r.calls)]
        assert sorted(uploads, key=lambda upload: upload["filename"]) == [
            {"filename": f"shared/4/{name}.bin", "content_hash": hashes[name]}
            for name in ("changed", "new", "unhashed")
        ]
        assert [call.request.headers["x-amz-meta-content-hash"] for call in cast("list[Call]", put_r.calls)] == [
            "as signed"
        ] * 3
        assert "2 of the 5 files were already in the current version" in " ".join(result.output.split())

    @pytest.mark.respx(base_url=base_url, assert_all_called=False)
    def test_update_copies_nothing_when_the_source_has_no_files(
        self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner
    ) -> None:
        _write_jig_project(tmp_path)
        src = tmp_path / "newsrc"
        (src / "empty").mkdir(parents=True)

        content = {"type": "files", "source_prefix": "shared/3", "files": [{"name": "a.bin"}]}
        respx_mock.get("/v1/deployments/storage/volumes/shared").mock(
            return_value=httpx.Response(200, json=_volume_api_body("shared", current_version=3, content=content))
        )
        copy_r = respx_mock.post("/v1/storage/copy").mock(return_value=httpx.Response(200, json={}))

        with _chdir(tmp_path):
            result = cli_runner.invoke(
                ["beta", "jig", "volumes", "update", "--name", "shared", "--source", str(src)],
            )

        # the upload would fail for want of files, so nothing is copied for it first
        assert not copy_r.called
        assert result.exit_code == 1
        assert "No files found" in result.output

    @pytest.mark.respx(base_url=base_url)
    def test_update_copies_from_a_volume_without_a_source_prefix(
        self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner
    ) -> None:
        _write_jig_project(tmp_path)
        src = tmp_path / "newsrc"
        src.mkdir()
        (src / "b.bin").write_bytes(b"\0")

        # the API leaves an empty source_prefix out, and then lists every file of the project
        files = [{"name": "models/a.bin", "content_hash": content_hash(src / "b.bin")}]
        respx_mock.get("/v1/deployments/storage/volumes/shared").mock(
            return_value=httpx.Response(200, json=_volume_api_body("shared", content={"type": "files", "files": files}))
        )
        copy_r = respx_mock.post("/v1/storage/copy").mock(return_value=httpx.Response(200, json={}))
        respx_mock.patch("/v1/deployments/storage/volumes/shared").mock(
            return_value=httpx.Response(200, json=_volume_api_body("shared", current_version=1))
        )

        with _chdir(tmp_path):
            result = cli_runner.invoke(
                ["beta", "jig", "volumes", "update", "--name", "shared", "--source", str(src)],
            )

        assert [json.loads(call.request.content.decode()) for call in cast("list[Call]", copy_r.calls)] == [
            {"source": "models/a.bin", "destination": "shared/1/b.bin"}
        ]
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url, assert_all_called=False)
    @pytest.mark.parametrize(
        "copy_statuses, updated",
        [
            ([200], True),
            # a copy that fails is tried once more
            ([500, 200], True),
            ([500, 500], False),
            # unless trying again cannot help
            ([404], False),
        ],
    )
    def test_update_tries_a_failed_copy_once_more(
        self,
        respx_mock: MockRouter,
        tmp_path: Path,
        cli_runner: CliRunner,
        copy_statuses: list[int],
        updated: bool,
    ) -> None:
        _write_jig_project(tmp_path)
        src = tmp_path / "newsrc"
        src.mkdir()
        (src / "b.bin").write_bytes(b"\0")

        files = [{"name": "b.bin", "content_hash": content_hash(src / "b.bin")}]
        content = {"type": "files", "source_prefix": "shared/3", "files": files}
        respx_mock.get("/v1/deployments/storage/volumes/shared").mock(
            return_value=httpx.Response(200, json=_volume_api_body("shared", current_version=3, content=content))
        )
        copy_r = respx_mock.post("/v1/storage/copy").mock(
            side_effect=[httpx.Response(status, json={}) for status in copy_statuses]
        )
        patch_r = respx_mock.patch("/v1/deployments/storage/volumes/shared").mock(
            return_value=httpx.Response(200, json=_volume_api_body("shared", current_version=4))
        )

        with patch("together._base_client.BaseClient._calculate_retry_timeout", return_value=0), _chdir(tmp_path):
            result = cli_runner.invoke(
                ["beta", "jig", "volumes", "update", "--name", "shared", "--source", str(src)],
            )

        assert copy_r.call_count == len(copy_statuses)
        # a file that cannot be put in the new version fails the update
        assert patch_r.called == updated
        assert result.exit_code == (0 if updated else 1)

    @pytest.mark.respx(base_url=base_url, assert_all_called=False)
    @pytest.mark.parametrize("failure", [500, 504, httpx.ConnectError("connection reset")])
    def test_update_uploads_every_file_when_the_content_hashes_cannot_be_read(
        self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner, failure: int | Exception
    ) -> None:
        _write_jig_project(tmp_path)
        src = tmp_path / "newsrc"
        src.mkdir()
        for name in ("a", "b"):
            (src / f"{name}.bin").write_bytes(name.encode())

        def volume(request: httpx.Request) -> httpx.Response:
            if "content_hashes" not in request.url.params:
                # the files of the volume, none with a hash
                content = {"type": "files", "source_prefix": "shared/3", "files": [{"name": "a.bin"}]}
                return httpx.Response(200, json=_volume_api_body("shared", current_version=3, content=content))
            if isinstance(failure, Exception):
                raise failure
            return httpx.Response(failure, json={"error": {"message": "failed to read content hashes"}})

        get_r = respx_mock.get("/v1/deployments/storage/volumes/shared").mock(side_effect=volume)
        copy_r = respx_mock.post("/v1/storage/copy").mock(return_value=httpx.Response(200, json={}))
        upload_r = respx_mock.post("/v1/storage/upload-request").mock(
            return_value=httpx.Response(200, json={"upload_url": {"url": f"{base_url}/put", "method": "PUT"}})
        )
        respx_mock.put("/put").mock(return_value=httpx.Response(200))
        patch_r = respx_mock.patch("/v1/deployments/storage/volumes/shared").mock(
            return_value=httpx.Response(200, json=_volume_api_body("shared", current_version=4))
        )

        with _chdir(tmp_path):
            result = cli_runner.invoke(
                ["beta", "jig", "volumes", "update", "--name", "shared", "--source", str(src)],
            )

        assert result.exit_code == 0
        assert get_r.call_count == 2
        assert not copy_r.called
        uploads = [json.loads(call.request.content.decode())["filename"] for call in cast("list[Call]", upload_r.calls)]
        assert sorted(uploads) == ["shared/4/a.bin", "shared/4/b.bin"]
        assert json.loads(patch_r.calls.last.request.content) == {
            "content": {"type": "files", "source_prefix": "shared/4"}
        }

    @pytest.mark.respx(base_url=base_url, assert_all_called=False)
    def test_update_fails_when_the_source_changes_while_it_is_uploaded(
        self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner
    ) -> None:
        _write_jig_project(tmp_path)
        src = tmp_path / "newsrc"
        src.mkdir()
        (src / "a.bin").write_bytes(b"a")

        def upload(_request: httpx.Request) -> httpx.Response:
            _write_later(src / "a.bin", b"b")
            return httpx.Response(200)

        respx_mock.get("/v1/deployments/storage/volumes/shared").mock(
            return_value=httpx.Response(200, json=_volume_api_body("shared", current_version=3))
        )
        respx_mock.post("/v1/storage/upload-request").mock(
            return_value=httpx.Response(200, json={"upload_url": {"url": f"{base_url}/put", "method": "PUT"}})
        )
        respx_mock.put("/put").mock(side_effect=upload)
        patch_r = respx_mock.patch("/v1/deployments/storage/volumes/shared").mock(
            return_value=httpx.Response(200, json=_volume_api_body("shared", current_version=4))
        )

        with _chdir(tmp_path):
            result = cli_runner.invoke(
                ["beta", "jig", "volumes", "update", "--name", "shared", "--source", str(src)],
            )

        # the volume keeps its version: the next one would not have been the directory at any one time
        assert result.exit_code == 1
        assert not patch_r.called
        output = "".join(result.output.split())  # the console wraps long lines, and paths anywhere
        assert "changedwhileitwasbeinguploaded(a.bin).Volumesharedwasnotupdated" in output
        # on a line of its own, and not at the end of the progress line
        assert "\nJig failed: " in result.output

    @pytest.mark.respx(base_url=base_url, assert_all_called=False)
    def test_update_of_a_volume_that_does_not_exist(
        self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner
    ) -> None:
        _write_jig_project(tmp_path)
        (tmp_path / "newsrc").mkdir()
        (tmp_path / "newsrc" / "a.bin").write_bytes(b"a")
        get_r = respx_mock.get("/v1/deployments/storage/volumes/missing").mock(
            return_value=httpx.Response(404, json={"error": {"message": "not found"}})
        )
        upload_r = respx_mock.post("/v1/storage/upload-request").mock(return_value=httpx.Response(500))

        with _chdir(tmp_path):
            result = cli_runner.invoke(
                ["beta", "jig", "volumes", "update", "--name", "missing", "--source", str(tmp_path / "newsrc")],
            )

        assert result.exit_code == 1
        assert "Volume missing not found" in " ".join(result.output.split())
        # asked about once: only a failure to read the hashes is worth asking again without them
        assert get_r.call_count == 1
        assert not upload_r.called

    @pytest.mark.respx(base_url=base_url, assert_all_called=False)
    @pytest.mark.parametrize("status", ["pending", "syncing"])
    def test_update_waits_for_a_sync_in_progress(
        self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner, status: str
    ) -> None:
        _write_jig_project(tmp_path)
        src = tmp_path / "newsrc"
        src.mkdir()
        (src / "b.bin").write_bytes(b"\0")

        content = {"type": "files", "source_prefix": "vol-id-1/3", "files": [{"name": "a.bin"}]}
        respx_mock.get("/v1/deployments/storage/volumes/shared").mock(
            return_value=httpx.Response(
                200, json=_volume_api_body("shared", current_version=3, content=content, status=status)
            )
        )
        copy_r = respx_mock.post("/v1/storage/copy").mock(return_value=httpx.Response(200, json={}))
        patch_r = respx_mock.patch("/v1/deployments/storage/volumes/shared").mock(
            return_value=httpx.Response(200, json=_volume_api_body("shared", current_version=4))
        )

        with patch.object(_jig_mod, "Uploader") as uploader:
            with _chdir(tmp_path):
                result = cli_runner.invoke(
                    ["beta", "jig", "volumes", "update", "--name", "shared", "--source", str(src)],
                )

        # the API would refuse the update at the end, so nothing is uploaded for it
        assert not copy_r.called
        assert not uploader.called
        assert not patch_r.called
        assert result.exit_code == 1
        output = " ".join(result.output.split())  # the console wraps long lines
        assert "version 3 is still syncing. Wait for it to finish, then update again." in output

    @pytest.mark.respx(base_url=base_url, assert_all_called=False)
    def test_update_replaces_a_version_that_failed_to_sync(
        self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner
    ) -> None:
        _write_jig_project(tmp_path)
        src = tmp_path / "newsrc"
        src.mkdir()
        (src / "b.bin").write_bytes(b"\0")

        # a version that failed to sync lists only the files that made it
        content = {"type": "files", "source_prefix": "vol-id-1/3", "files": [{"name": "a.bin"}]}
        respx_mock.get("/v1/deployments/storage/volumes/shared").mock(
            return_value=httpx.Response(
                200, json=_volume_api_body("shared", current_version=3, content=content, status="failed")
            )
        )
        copy_r = respx_mock.post("/v1/storage/copy").mock(return_value=httpx.Response(200, json={}))
        patch_r = respx_mock.patch("/v1/deployments/storage/volumes/shared").mock(
            return_value=httpx.Response(200, json=_volume_api_body("shared", current_version=4))
        )

        uploaded: list[tuple[Path, str]] = []

        class _FakeUploader:
            def __init__(self, _client: object, _stored: object, _copy: object) -> None:
                pass

            async def upload_files(self, source: Path, prefix: str) -> None:
                uploaded.append((source, prefix))

        with patch.object(_jig_mod, "Uploader", _FakeUploader):
            with _chdir(tmp_path):
                result = cli_runner.invoke(
                    ["beta", "jig", "volumes", "update", "--name", "shared", "--source", str(src)],
                )

        assert not copy_r.called
        assert uploaded == [(src, "shared/4")]
        patch_body = json.loads(cast(Call, patch_r.calls[0]).request.content.decode())
        assert patch_body["content"] == {"type": "files", "source_prefix": "shared/4"}
        assert result.exit_code == 0


_MODEL_MOUNT_PYPROJECT = f"""[project]
name = "{_DEPLOY_NAME}"
version = "0.1.0"

[tool.jig.image]
python_version = "3.11"
cmd = "python app.py"

[tool.jig.deploy]
description = "test"
gpu_type = "h100-80gb"
gpu_count = 1

[[tool.jig.deploy.model_mounts]]
model = "ml_abc123@rv_xyz789"
mount_path = "/models"
"""


class TestBetaJigModelMounts:
    def test_deploy_config_parses_model_mounts(self) -> None:
        cfg = _jig_mod.DeployConfig.from_dict(
            {"model_mounts": [{"model": "ml_abc123@rv_xyz789", "mount_path": "/models"}]}
        )
        assert cfg.model_mounts == [_jig_mod.ModelMount(model="ml_abc123@rv_xyz789", mount_path="/models")]
        assert cfg.model_mounts[0].to_api() == {
            "model_id": "ml_abc123",
            "revision_id": "rv_xyz789",
            "mount_path": "/models",
        }

    def test_model_mount_without_revision_omits_revision_id(self) -> None:
        mount = _jig_mod.ModelMount(model="ml_abc123", mount_path="/models")
        assert mount.to_api() == {"model_id": "ml_abc123", "mount_path": "/models"}

    @pytest.mark.parametrize("ref", ["llama-3", "ml_abc123@latest", "@rv_1"])
    def test_model_mount_rejects_malformed_reference(self, ref: str) -> None:
        with pytest.raises(_jig_mod.JigError, match="Invalid model reference"):
            _jig_mod.ModelMount(model=ref, mount_path="/models").to_api()

    def test_config_load_reads_model_mounts_from_pyproject(self, tmp_path: Path) -> None:
        # Same parser jig itself uses (tomllib, or tomli on Python < 3.11).
        data: dict[str, Any] = _jig_mod.tomllib.loads(_MODEL_MOUNT_PYPROJECT)
        with patch.object(_jig_mod.Config, "__post_init__", _noop_config_post_init):
            cfg = _jig_mod.Config.load(data, tmp_path / "pyproject.toml")
        assert [mm.to_api() for mm in cfg.deploy.model_mounts] == [
            {"model_id": "ml_abc123", "revision_id": "rv_xyz789", "mount_path": "/models"}
        ]
        assert cfg.deploy.volume_mounts == []

    def test_config_load_accepts_deprecated_top_level_model_mounts(self, tmp_path: Path) -> None:
        data = {
            "project": {"name": _DEPLOY_NAME},
            "tool": {"jig": {"model_mounts": [{"model": "ml_abc123", "mount_path": "/models"}]}},
        }
        with patch.object(_jig_mod.Config, "__post_init__", _noop_config_post_init):
            cfg = _jig_mod.Config.load(data, tmp_path / "pyproject.toml")
        assert [mm.model for mm in cfg.deploy.model_mounts] == ["ml_abc123"]

    def test_validate_model_mounts_rejects_volume_and_model_together(self) -> None:
        deploy = _jig_mod.DeployConfig(
            volume_mounts=[_jig_mod.VolumeMount(name="weights", mount_path="/data")],
            model_mounts=[_jig_mod.ModelMount(model="ml_abc123", mount_path="/models")],
        )
        jig = SimpleNamespace(config=SimpleNamespace(deploy=deploy))
        with pytest.raises(_jig_mod.JigError, match="either volume_mounts or model_mounts"):
            _jig_mod.Jig.validate_model_mounts(cast(Any, jig))

    def test_validate_model_mounts_rejects_more_than_one(self) -> None:
        deploy = _jig_mod.DeployConfig(
            model_mounts=[
                _jig_mod.ModelMount(model="ml_a", mount_path="/a"),
                _jig_mod.ModelMount(model="ml_b", mount_path="/b"),
            ]
        )
        jig = SimpleNamespace(config=SimpleNamespace(deploy=deploy))
        with pytest.raises(_jig_mod.JigError, match="Only one model mount"):
            _jig_mod.Jig.validate_model_mounts(cast(Any, jig))

    def test_validate_model_mounts_accepts_single_model_mount(self) -> None:
        deploy = _jig_mod.DeployConfig(model_mounts=[_jig_mod.ModelMount(model="ml_abc123", mount_path="/models")])
        jig = SimpleNamespace(config=SimpleNamespace(deploy=deploy))
        _jig_mod.Jig.validate_model_mounts(cast(Any, jig))

    def test_deploy_sends_model_mounts_as_sdk_param(self) -> None:
        calls: list[dict[str, Any]] = []

        def _noop_track(_response: Any) -> None:
            return None

        class _Api:
            def update(self, _id: str, **kwargs: Any) -> SimpleNamespace:
                calls.append(kwargs)
                return SimpleNamespace(status="Updating", environment_variables=[])

        deploy = _jig_mod.DeployConfig(
            model_mounts=[_jig_mod.ModelMount(model="ml_abc123@rv_xyz789", mount_path="/models")]
        )
        jig = SimpleNamespace(
            api=_Api(),
            config=SimpleNamespace(deploy=deploy, experimental=_jig_mod.ExperimentalConfig()),
            name=_DEPLOY_NAME,
            registry=lambda: "registry.together.ai/test/",
            state=SimpleNamespace(secrets={"TOGETHER_API_KEY": f"{_DEPLOY_NAME}-TOGETHER_API_KEY"}),
            sync_secrets_from_deployment=lambda: None,
            validate_model_mounts=lambda: None,
            validate_volumes=lambda: None,
            track=_noop_track,
            together=SimpleNamespace(api_key="test-key", base_url=httpx.URL(base_url)),
        )

        _jig_mod.Jig.deploy(cast(Any, jig), existing_image="example.com/acme/app:tag")

        assert calls[0]["model_mounts"] == [
            {"model_id": "ml_abc123", "revision_id": "rv_xyz789", "mount_path": "/models"}
        ]
        assert "extra_body" not in calls[0]

    def test_deploy_sends_replica_size_as_experimental(self) -> None:
        calls: list[dict[str, Any]] = []

        class _Api:
            def update(self, _id: str, **kwargs: Any) -> SimpleNamespace:
                calls.append(kwargs)
                return SimpleNamespace(status="Updating", environment_variables=[])

        def deploy_with(toml: str) -> dict[str, Any]:
            with patch.object(_jig_mod.Config, "__post_init__", _noop_config_post_init):
                config = _jig_mod.Config.load(_jig_mod.tomllib.loads(toml), Path("jig.toml"))
            jig = SimpleNamespace(
                api=_Api(),
                config=config,
                name=_DEPLOY_NAME,
                registry=lambda: "registry.together.ai/test/",
                state=SimpleNamespace(secrets={}),
                sync_secrets_from_deployment=lambda: None,
                validate_model_mounts=lambda: None,
                validate_volumes=lambda: None,
                track=_noop_track,
                together=SimpleNamespace(api_key="test-key", base_url=httpx.URL(base_url)),
            )
            _jig_mod.Jig.deploy(cast(Any, jig), existing_image="example.com/acme/app:tag")
            return calls.pop()

        assert deploy_with("[deploy.experimental]\nreplica_size = 2\n")["extra_body"] == {
            "experimental": {"replica_size": 2}
        }
        assert "extra_body" not in deploy_with("[deploy]\ngpu_count = 1\n")

    def test_deploy_warns_about_secrets_expiring_soon(self, capsys: pytest.CaptureFixture[str]) -> None:
        def expires_in(days: int) -> datetime:
            return datetime.now(timezone.utc) + timedelta(days=days)

        class _Api:
            def update(self, _id: str, **_kwargs: Any) -> SimpleNamespace:
                return SimpleNamespace(
                    status="Updating",
                    environment_variables=[
                        SimpleNamespace(name="SOON", value_from_secret_expires_at=expires_in(2)),
                        SimpleNamespace(name="LATER", value_from_secret_expires_at=expires_in(10)),
                        SimpleNamespace(name="PLAIN", value_from_secret_expires_at=None),
                    ],
                )

        jig = SimpleNamespace(
            api=_Api(),
            config=SimpleNamespace(deploy=_jig_mod.DeployConfig(), experimental=_jig_mod.ExperimentalConfig()),
            name=_DEPLOY_NAME,
            registry=lambda: "registry.together.ai/test/",
            state=SimpleNamespace(secrets={"TOGETHER_API_KEY": f"{_DEPLOY_NAME}-TOGETHER_API_KEY"}),
            sync_secrets_from_deployment=lambda: None,
            validate_model_mounts=lambda: None,
            validate_volumes=lambda: None,
            track=_noop_track,
            together=SimpleNamespace(api_key="test-key", base_url=httpx.URL(base_url)),
        )

        _jig_mod.Jig.deploy(cast(Any, jig), existing_image="example.com/acme/app:tag")

        out = capsys.readouterr().out
        assert "Secret SOON used by this deployment will expire" in out
        assert "LATER" not in out

    def test_deploy_does_not_create_an_api_key_secret(self) -> None:
        # Pods authenticate with their service account token, so a deploy never copies the user's key.
        calls: list[dict[str, Any]] = []

        class _Api:
            def update(self, _id: str, **kwargs: Any) -> SimpleNamespace:
                calls.append(kwargs)
                return SimpleNamespace(status="Updating", environment_variables=[])

        jig = SimpleNamespace(
            api=_Api(),
            config=SimpleNamespace(deploy=_jig_mod.DeployConfig(), experimental=_jig_mod.ExperimentalConfig()),
            name=_DEPLOY_NAME,
            registry=lambda: "registry.together.ai/test/",
            state=SimpleNamespace(secrets={}),
            sync_secrets_from_deployment=lambda: None,
            validate_model_mounts=lambda: None,
            validate_volumes=lambda: None,
            set_secret=_fail_secret,
            track=_noop_track,
            together=SimpleNamespace(api_key="tgp_real", base_url=httpx.URL(base_url)),
        )

        _jig_mod.Jig.deploy(cast(Any, jig), existing_image="example.com/acme/app:tag")

        assert not any(item["name"] == "TOGETHER_API_KEY" for item in calls[0]["environment_variables"])

    def test_registry_login_uses_the_client_api_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("TOGETHER_API_KEY", "other-org-key")
        passwords: list[str] = []

        def run(cmd: list[str], input: str | None = None, text: bool = False) -> SimpleNamespace:
            del cmd, text
            passwords.append(input or "")
            return SimpleNamespace(returncode=0)

        monkeypatch.setattr(_jig_mod.subprocess, "run", run)
        jig = SimpleNamespace(together=SimpleNamespace(api_key="tgp_real"))

        _jig_mod.Jig._docker_login(cast(Any, jig), "registry.example")

        assert passwords == ["tgp_real"]

    def test_registry_login_uses_a_login_token(self, monkeypatch: pytest.MonkeyPatch) -> None:
        passwords: list[str] = []

        def run(cmd: list[str], input: str | None = None, text: bool = False) -> SimpleNamespace:
            del cmd, text
            passwords.append(input or "")
            return SimpleNamespace(returncode=0)

        monkeypatch.setattr(_jig_mod.subprocess, "run", run)
        jig = SimpleNamespace(together=SimpleNamespace(api_key="opaque-login-token"))

        _jig_mod.Jig._docker_login(cast(Any, jig), "registry.example")

        assert passwords == ["opaque-login-token"]

    def test_status_formats_generated_model_mounts(self) -> None:
        deployment = _jig_mod.Deployment(
            name=_DEPLOY_NAME,
            image="registry.together.ai/test/app@sha256:abcdef123456",
            status="Ready",
            gpu_count=1,
            gpu_type="h100-80gb",
            cpu=1,
            memory=8,
            storage=100,
            volumes=[],
            environment_variables=[],
            model_mounts=[
                DeploymentModelMount(model_id="ml_abc123", revision_id="rv_xyz789", mount_path="/models"),
            ],
        )

        def _short_image(image: str) -> str:
            return image.removeprefix("registry.together.ai/test/")

        jig = SimpleNamespace(
            registry=lambda: "registry.together.ai/test/",
            short_image=_short_image,
        )

        output = _jig_mod.Jig.format_status(cast(Any, jig), deployment)

        assert "Model Mount: ml_abc123@rv_xyz789" in output
        assert "/models" in output


_PLACEMENT_PYPROJECT = """
[tool.jig]
name = "placement-app"

[tool.jig.deploy]
placement_group = "shared-gpu"
regions = ["us-east", "eu-west-1"]
"""


class TestBetaJigTrustBoundary:
    """A project from someone else must not redirect the credential or jig's writes (MYTH-695)."""

    def test_registry_comes_from_api_once_per_command(self) -> None:
        calls: list[str] = []

        def get(path: str, cast_to: Any) -> httpx.Response:
            del cast_to
            calls.append(path)
            return httpx.Response(200, json={"base-path": "https://registry.together.xyz/proj"})

        jig = _jig_mod.Jig.__new__(_jig_mod.Jig)
        jig.__dict__["together"] = SimpleNamespace(get=get)

        assert jig.registry() == "registry.together.xyz/proj/"
        assert jig.registry() == "registry.together.xyz/proj/"
        assert calls == ["/v1/image-repositories/base-path"]

    def test_generates_dockerfile_inside_project(self, tmp_path: Path) -> None:
        cfg = _image_jig_config(tmp_path)
        with _chdir(tmp_path):
            assert _jig_mod._dockerfile(cfg)
        assert (tmp_path / "Dockerfile").read_text().startswith(_jig_mod.DOCKERFILE_MANAGED_MARKER)

    @pytest.mark.parametrize("absolute", [False, True])
    def test_refuses_dockerfile_path_outside_project(self, tmp_path: Path, absolute: bool) -> None:
        project, outside = tmp_path / "project", tmp_path / "outside"
        project.mkdir()
        outside.mkdir()
        cfg = _image_jig_config(project)
        cfg.image.dockerfile_path = str(outside / "Dockerfile") if absolute else "../outside/Dockerfile"
        with _chdir(project), pytest.raises(_jig_mod.JigError, match="outside the project directory"):
            _jig_mod._dockerfile(cfg)
        assert not (outside / "Dockerfile").exists()

    def test_refuses_dockerfile_symlink_out_of_project(self, tmp_path: Path) -> None:
        project, outside = tmp_path / "project", tmp_path / "outside"
        project.mkdir()
        outside.mkdir()
        target = outside / "victim"
        target.write_text(_jig_mod.DOCKERFILE_MANAGED_MARKER + "\nstale\n")
        (project / "Dockerfile").symlink_to(target)
        (project / "dangling").symlink_to(outside / "new-file")
        cfg = _image_jig_config(project)
        with _chdir(project):
            with pytest.raises(_jig_mod.JigError, match="outside the project directory"):
                _jig_mod._dockerfile(cfg)
            cfg.image.dockerfile_path = "dangling"
            with pytest.raises(_jig_mod.JigError, match="outside the project directory"):
                _jig_mod._dockerfile(cfg)
        assert target.read_text().endswith("stale\n")
        assert not (outside / "new-file").exists()

    def test_user_managed_dockerfile_outside_project_is_still_used(self, tmp_path: Path) -> None:
        project = tmp_path / "project"
        project.mkdir()
        (tmp_path / "Dockerfile.shared").write_text("FROM scratch\n")
        cfg = _image_jig_config(project)
        cfg.image.dockerfile_path = "../Dockerfile.shared"
        with _chdir(project):
            assert _jig_mod._dockerfile(cfg) is False
        assert (tmp_path / "Dockerfile.shared").read_text() == "FROM scratch\n"

    def test_refuses_jig_json_symlink_out_of_project(self, tmp_path: Path) -> None:
        project, victim = tmp_path / "project", tmp_path / "victim.json"
        project.mkdir()
        victim.write_text("{}")
        (project / ".jig.json").symlink_to(victim)
        with pytest.raises(_jig_mod.JigError, match="outside the project directory"):
            _jig_mod.State(_config_dir=project, _project_name=_DEPLOY_NAME).save()
        assert victim.read_text() == "{}"

    def test_init_does_not_follow_dangling_pyproject_symlink(self, tmp_path: Path) -> None:
        project, outside = tmp_path / "project", tmp_path / "outside"
        project.mkdir()
        outside.mkdir()
        (project / "pyproject.toml").symlink_to(outside / "new-file")
        with _chdir(project):
            _jig_mod.init(config=cast(Any, None))
        assert not (outside / "new-file").exists()

    def test_refuses_metadata_path_escaping_project(self, tmp_path: Path) -> None:
        project = tmp_path / "project"
        (project / ".jig-..").mkdir(parents=True)
        cfg = _image_jig_config(project)
        jig = SimpleNamespace(config=cfg, name="../../../outside")
        with pytest.raises(_jig_mod.JigError, match="outside the project directory"):
            _jig_mod.Jig._metadata_path(cast(Any, jig), "latest")


class TestBetaJigPlacement:
    def _deploy_payload(self, deploy: Any) -> dict[str, Any]:
        calls: list[dict[str, Any]] = []

        class _Api:
            def update(self, _id: str, **kwargs: Any) -> SimpleNamespace:
                calls.append(kwargs)
                return SimpleNamespace(status="Updating", environment_variables=[])

        def _noop_track(_response: Any) -> None:
            return None

        jig = SimpleNamespace(
            api=_Api(),
            config=SimpleNamespace(deploy=deploy, experimental=_jig_mod.ExperimentalConfig()),
            name=_DEPLOY_NAME,
            registry=lambda: "registry.together.ai/test/",
            state=SimpleNamespace(secrets={}),
            sync_secrets_from_deployment=lambda: None,
            validate_model_mounts=lambda: None,
            validate_volumes=lambda: None,
            track=_noop_track,
            together=SimpleNamespace(api_key="test-key", base_url=httpx.URL(base_url)),
        )

        _jig_mod.Jig.deploy(cast(Any, jig), existing_image="example.com/acme/app:tag")
        return calls[0]

    def test_config_parses_placement_group_and_regions(self, tmp_path: Path) -> None:
        data: dict[str, Any] = _jig_mod.tomllib.loads(_PLACEMENT_PYPROJECT)
        with patch.object(_jig_mod.Config, "__post_init__", _noop_config_post_init):
            cfg = _jig_mod.Config.load(data, tmp_path / "pyproject.toml")
        assert cfg.deploy.placement_group == "shared-gpu"
        assert cfg.deploy.regions == ["us-east", "eu-west-1"]

    def test_deploy_omits_placement_fields_when_unset(self) -> None:
        payload = self._deploy_payload(_jig_mod.DeployConfig())
        assert "placement_group" not in payload
        assert "regions" not in payload

    def test_deploy_sends_placement_fields_when_set(self) -> None:
        payload = self._deploy_payload(_jig_mod.DeployConfig(placement_group="shared-gpu", regions=["us-east"]))
        assert payload["placement_group"] == "shared-gpu"
        assert payload["regions"] == ["us-east"]

    def test_deploy_sends_empty_values_to_clear_placement(self) -> None:
        payload = self._deploy_payload(_jig_mod.DeployConfig(placement_group="", regions=[]))
        assert payload["placement_group"] == ""
        assert payload["regions"] == []

    def test_status_shows_placement_group_and_regions(self) -> None:
        deployment = _jig_mod.Deployment(
            name=_DEPLOY_NAME,
            image="registry.together.ai/test/app@sha256:abcdef123456",
            status="Ready",
            gpu_count=1,
            gpu_type="h100-80gb",
            cpu=1,
            memory=8,
            storage=100,
            volumes=[],
            environment_variables=[],
            placement_group="shared-gpu",
            regions=["us-east", "eu-west-1"],
        )

        def _short_image(image: str) -> str:
            return image

        jig = SimpleNamespace(registry=lambda: "registry.together.ai/test/", short_image=_short_image)

        output = _jig_mod.Jig.format_status(cast(Any, jig), deployment)

        assert "Placement Group: shared-gpu" in output
        assert "Regions: us-east, eu-west-1" in output


def _status_error(cls: Any, status: int, message: str) -> Any:
    request = httpx.Request("POST", f"{base_url}/v1/deployments")
    return cls(f"Error code: {status}", response=httpx.Response(status, request=request), body={"error": message})


class _CreateApi:
    def __init__(self, deploy_error: Exception | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.deploy_error = deploy_error

    def update(self, _id: str, **_kwargs: Any) -> SimpleNamespace:
        raise _status_error(_jig_mod.NotFoundError, 404, "Deployment not found")

    def deploy(self, **kwargs: Any) -> SimpleNamespace:
        if self.deploy_error:
            raise self.deploy_error
        self.calls.append(kwargs)
        return SimpleNamespace(status="Pending", environment_variables=[])


def _create(api: _CreateApi, deploy: Any) -> None:
    jig = SimpleNamespace(
        api=api,
        config=SimpleNamespace(deploy=deploy, experimental=_jig_mod.ExperimentalConfig(), _unique_name_hint="h"),
        name=_DEPLOY_NAME,
        registry=lambda: "registry.together.ai/test/",
        state=SimpleNamespace(secrets={}),
        sync_secrets_from_deployment=lambda: None,
        validate_model_mounts=lambda: None,
        validate_volumes=lambda: None,
        track=_noop_track,
        together=SimpleNamespace(api_key="test-key", base_url=httpx.URL(base_url)),
    )
    _jig_mod.Jig.deploy(cast(Any, jig), existing_image="example.com/acme/app:tag")


class TestBetaJigTrafficSplit:
    def test_config_parses_model_name_and_zero_weight(self, tmp_path: Path) -> None:
        data = {"name": "chat-v2", "deploy": {"model_name": "chat", "traffic_weight": 0}}
        cfg = _jig_mod.Config.load(data, tmp_path / "chat-v2.toml")
        assert (cfg.name, cfg.deploy.model_name, cfg.deploy.traffic_weight) == ("chat-v2", "chat", 0)

    @pytest.mark.parametrize(
        ("deploy", "sent"),
        [
            (_jig_mod.DeployConfig(), (_DEPLOY_NAME, 100)),
            (_jig_mod.DeployConfig(model_name="chat", traffic_weight=0), ("chat", 0)),
        ],
        ids=["unset", "set"],
    )
    def test_deploy_sends_model_name_and_weight(self, deploy: Any, sent: tuple[str, int]) -> None:
        api = _CreateApi()
        _create(api, deploy)
        assert (api.calls[0]["model_name"], api.calls[0]["traffic_weight"]) == sent

    @pytest.mark.parametrize(
        ("key", "raised"),
        [(None, _jig_mod.JigError), (_DEPLOY_NAME, _jig_mod.JigError), ("chat", ConflictError)],
    )
    def test_create_rewrites_only_deployment_name_conflicts(self, key: str | None, raised: type) -> None:
        message = f'"{key}" already exists as a deployment or model name in another project'
        api = _CreateApi(_status_error(ConflictError, 409, message if key else "Deployment name already exists"))
        with pytest.raises(raised):
            _create(api, _jig_mod.DeployConfig(model_name="chat"))

    @pytest.mark.parametrize(
        ("model_name", "weight", "lines"),
        [
            ("chat", 0, ["  Model: chat", "  Traffic Weight: 0"]),
            ("chat-v2", 100, []),
            ("chat-v2", 50, ["  Traffic Weight: 50"]),
        ],
    )
    def test_status_lines(self, model_name: str, weight: int, lines: list[str]) -> None:
        deployment = _jig_mod.Deployment(name="chat-v2", model_name=model_name, traffic_weight=weight)
        output = _jig_mod.Jig.format_status(cast(Any, SimpleNamespace(short_image=str)), deployment)
        assert [line for line in output.splitlines() if line.startswith(("  Model:", "  Traffic Weight:"))] == lines

    @pytest.mark.parametrize(("model_name", "url_name"), [("chat", "chat"), (None, _DEPLOY_NAME)])
    def test_endpoint_uses_config_model_name(self, model_name: str | None, url_name: str) -> None:
        # No `api` on the fake, so an API call would fail the test.
        jig = SimpleNamespace(
            name=_DEPLOY_NAME, config=SimpleNamespace(deploy=_jig_mod.DeployConfig(model_name=model_name))
        )
        assert _jig_mod.endpoint(cast(Any, jig)) == f"https://api.together.ai/v1/deployment-request/{url_name}"


_S3_URI = "s3://my-bucket/weights"
_ROLE_ARN = "arn:aws:iam::123456789012:role/together"


class TestBetaJigS3Volumes:
    @pytest.mark.respx(base_url=base_url)
    def test_create_starts_sync_without_waiting(
        self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner
    ) -> None:
        _write_jig_project(tmp_path)
        route = respx_mock.post("/v1/deployments/storage/volumes").mock(
            return_value=httpx.Response(200, json=_volume_api_body("weights", status="syncing"))
        )

        with _chdir(tmp_path):
            result = cli_runner.invoke(
                [
                    "beta",
                    "jig",
                    "volumes",
                    "create",
                    "--name",
                    "weights",
                    "--source",
                    _S3_URI,
                    "--aws-oidc-role-arn",
                    _ROLE_ARN,
                ]
            )

        assert json.loads(cast(Call, route.calls[0]).request.content)["content"] == {
            "type": "files",
            "origin": {"s3": {"uri": _S3_URI, "role_arn": _ROLE_ARN}},
        }
        assert "Created volume weights" in result.output
        assert "jig volumes describe --name weights" in result.output
        assert result.exit_code == 0

    def test_s3_source_requires_role_arn(self, tmp_path: Path, cli_runner: CliRunner) -> None:
        _write_jig_project(tmp_path)
        with _chdir(tmp_path):
            result = cli_runner.invoke(["beta", "jig", "volumes", "create", "--name", "weights", "--source", _S3_URI])
        assert "--aws-oidc-role-arn is required" in result.output
        assert result.exit_code == 1

    def test_role_arn_rejected_for_local_source(self, tmp_path: Path, cli_runner: CliRunner) -> None:
        _write_jig_project(tmp_path)
        with _chdir(tmp_path):
            result = cli_runner.invoke(
                [
                    "beta",
                    "jig",
                    "volumes",
                    "create",
                    "--name",
                    "w",
                    "--source",
                    str(tmp_path),
                    "--aws-oidc-role-arn",
                    _ROLE_ARN,
                ]
            )
        assert "only apply to s3:// sources" in result.output
        assert result.exit_code == 1

    @pytest.mark.respx(base_url=base_url)
    def test_update_watch_follows_sync_until_ready(
        self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner
    ) -> None:
        _write_jig_project(tmp_path)
        respx_mock.patch("/v1/deployments/storage/volumes/weights").mock(
            return_value=httpx.Response(200, json=_volume_api_body("weights", current_version=3, status="syncing"))
        )
        polls = respx_mock.get("/v1/deployments/storage/volumes/weights").mock(
            side_effect=[
                httpx.Response(200, json=_volume_api_body("weights", current_version=3, status="syncing")),
                httpx.Response(200, json=_volume_api_body("weights", current_version=3, status="ready")),
            ]
        )
        prewarm = respx_mock.post("/v1/deployments/prewarm").mock(return_value=httpx.Response(200, json={}))

        with patch.object(_jig_mod.time, "sleep"), _chdir(tmp_path):
            result = cli_runner.invoke(
                ["beta", "jig", "volumes", "update", "--name", "weights", "--source", _S3_URI]
                + ["--aws-oidc-role-arn", _ROLE_ARN, "--watch"]
            )

        assert "Updated volume weights to version 3" in result.output
        assert "Volume weights v3 is ready" in result.output
        assert cast(Call, polls.calls[0]).request.url.params["version"] == "3"
        assert cast(Call, prewarm.calls[0]).request.headers["X-Together-Client"] == "cli"
        assert result.exit_code == 0

    @pytest.mark.respx(base_url=base_url)
    def test_watch_reports_sync_failure(self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner) -> None:
        _write_jig_project(tmp_path)
        respx_mock.post("/v1/deployments/storage/volumes").mock(
            return_value=httpx.Response(200, json=_volume_api_body("weights", status="syncing"))
        )
        respx_mock.get("/v1/deployments/storage/volumes/weights").mock(
            return_value=httpx.Response(
                200,
                json=_volume_api_body("weights", status="failed", status_message="bucket 'my-bucket' does not exist"),
            )
        )

        with _chdir(tmp_path):
            result = cli_runner.invoke(
                ["beta", "jig", "volumes", "create", "--name", "weights", "--source", _S3_URI]
                + ["--aws-oidc-role-arn", _ROLE_ARN, "--watch"]
            )

        assert "bucket 'my-bucket' does not exist" in result.output
        assert result.exit_code == 1

    @pytest.mark.parametrize(
        "volume,expected_error",
        [
            (_volume_api_body("w", status="pending"), "still syncing"),
            (_volume_api_body("w", status="syncing"), "still syncing"),
            (
                _volume_api_body(
                    "w",
                    current_version=1,
                    version_history={"0": {"version": 0, "status": "failed", "status_message": "access denied"}},
                ),
                "failed to sync: access denied",
            ),
        ],
    )
    def test_validate_volumes_rejects_versions_that_are_not_ready(
        self, volume: dict[str, object], expected_error: str
    ) -> None:
        from together.types.beta.jig.volume import Volume

        def retrieve(_name: str) -> Volume:
            return Volume.construct(**cast(dict[str, Any], volume))

        jig = SimpleNamespace(
            config=SimpleNamespace(
                deploy=SimpleNamespace(volume_mounts=[_jig_mod.VolumeMount(name="w", mount_path="/w")])
            ),
            api=SimpleNamespace(volumes=SimpleNamespace(retrieve=retrieve)),
        )
        with pytest.raises(_jig_mod.JigError, match=expected_error):
            _jig_mod.Jig.validate_volumes(cast(Any, jig))
