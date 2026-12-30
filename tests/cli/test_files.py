from __future__ import annotations

import os
import json
import importlib
from types import SimpleNamespace
from typing import Any
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from respx import MockRouter
from rich.console import Console

from tests.cli.utils import CliRunner
from together.lib.cli._track_cli import CliTrackingEvents
from together.lib.resources.files import FileAlreadyExistsError
from together.types.file_response import FileResponse

base_url = os.environ.get("TEST_API_BASE_URL", "http://127.0.0.1:4010")

API_KEY = "0000000000000000000000000000000000000000"

# Load upload submodule explicitly (importing `together.lib.cli.api.files` may not load it).
_files_upload_cli = importlib.import_module("together.lib.cli.api.files.upload")
_files_retrieve_content_cli = importlib.import_module("together.lib.cli.api.files.retrieve_content")

FILE_ROW_NEWER = {
    "id": "file-newer",
    "bytes": 2048,
    "created_at": 1700000000,
    "filename": "newer.jsonl",
    "FileType": "jsonl",
    "object": "file",
    "Processed": True,
    "purpose": "fine-tune",
}

FILE_ROW_OLDER = {
    "id": "file-older",
    "bytes": 512,
    "created_at": 1600000000,
    "filename": "older.jsonl",
    "FileType": "jsonl",
    "object": "file",
    "Processed": False,
    "purpose": "eval",
}


def _file_response(**kwargs: Any) -> FileResponse:
    defaults: dict[str, Any] = {
        "id": "file-up",
        "bytes": 10,
        "created_at": 1,
        "filename": "x.jsonl",
        "FileType": "jsonl",
        "object": "file",
        "Processed": True,
        "purpose": "fine-tune",
    }
    defaults.update(kwargs)
    if hasattr(FileResponse, "model_validate"):
        return FileResponse.model_validate(defaults)
    return FileResponse.parse_obj(defaults)  # pyright: ignore[reportDeprecated]


class TestFilesCheck:
    def test_check(self, tmp_path: Path, cli_runner: CliRunner) -> None:
        sample = tmp_path / "ok.jsonl"
        sample.write_text('{"text": "hello"}\n', encoding="utf-8")
        result = cli_runner.invoke(["files", "check", str(sample)])
        assert result.exit_code == 0
        assert result.output.startswith("OK ")
        result.output.encode("cp1252")

    def test_check_missing_file(self, tmp_path: Path, cli_runner: CliRunner) -> None:
        missing = tmp_path / "nope.jsonl"
        result = cli_runner.invoke(["files", "check", str(missing)])
        assert result.exit_code == 1
        assert "Checks passed" not in result.output
        assert "not found" in result.output.lower() or "not a regular file" in result.output.lower()

    def test_check_non_jsonl_extension(self, tmp_path: Path, cli_runner: CliRunner) -> None:
        bad = tmp_path / "bad.txt"
        bad.write_text("notjson", encoding="utf-8")
        with patch("together.lib.cli.track_cli") as track_cli:
            result = cli_runner.invoke(["files", "check", str(bad)])
        assert result.exit_code == 1
        assert "Checks passed" not in result.output
        assert "Unknown extension" in result.output
        assert result.output.startswith("X ")
        result.output.encode("cp1252")
        failed = [call.args[1] for call in track_cli.call_args_list if call.args[0] is CliTrackingEvents.CommandFailed]
        assert failed[0]["error"] == "File validation failed"

    def test_check_failure_json_exits_nonzero(self, tmp_path: Path, cli_runner: CliRunner) -> None:
        bad = tmp_path / "bad.txt"
        bad.write_text("notjson", encoding="utf-8")
        result = cli_runner.invoke(["files", "check", str(bad), "--json"])
        assert result.exit_code == 1
        assert json.loads(result.output)["is_check_passed"] is False


class TestFilesDelete:
    @pytest.mark.respx(base_url=base_url)
    def test_delete(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        respx_mock.delete("/v1/files/file-to-delete").mock(
            return_value=httpx.Response(200, json={"id": "file-to-delete", "deleted": True})
        )
        result = cli_runner.invoke(["files", "delete", "file-to-delete"])
        assert result.exit_code == 0
        assert "deleted" in result.output.lower()


class TestFilesList:
    @pytest.mark.respx(base_url=base_url)
    def test_list(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        respx_mock.get("/v1/files").mock(
            return_value=httpx.Response(200, json={"data": [FILE_ROW_OLDER, FILE_ROW_NEWER]})
        )
        result = cli_runner.invoke(["files", "list"])
        assert result.exit_code == 0
        assert "file-newer" in result.output
        assert "file-older" in result.output
        newer_pos = result.output.index("file-newer")
        older_pos = result.output.index("file-older")
        assert newer_pos < older_pos

    @pytest.mark.respx(base_url=base_url)
    def test_list_json(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        respx_mock.get("/v1/files").mock(
            return_value=httpx.Response(200, json={"data": [FILE_ROW_OLDER, FILE_ROW_NEWER]})
        )
        result = cli_runner.invoke(["files", "list", "--json"])
        assert result.exit_code == 0
        parsed = json.loads(result.output)
        assert [row["id"] for row in parsed] == ["file-newer", "file-older"]


class TestFilesRetrieve:
    @pytest.mark.respx(base_url=base_url)
    def test_retrieve(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        respx_mock.get("/v1/files/file-meta").mock(return_value=httpx.Response(200, json=FILE_ROW_NEWER))
        result = cli_runner.invoke(["files", "retrieve", "file-meta"])
        assert result.exit_code == 0
        assert "newer.jsonl" in result.output
        assert "fine-tune" in result.output

    @pytest.mark.respx(base_url=base_url)
    def test_get_alias(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        respx_mock.get("/v1/files/file-meta").mock(return_value=httpx.Response(200, json=FILE_ROW_NEWER))
        result = cli_runner.invoke(["files", "get", "file-meta"])
        assert result.exit_code == 0
        assert "newer.jsonl" in result.output


class TestFilesRetrieveContent:
    def test_retrieve_content_no_options(self, cli_runner: CliRunner) -> None:
        result = cli_runner.invoke(["files", "retrieve-content", "file-1"])
        assert result.exit_code == 1
        assert "Either --output" in result.output or "must be specified" in result.output

    @pytest.mark.respx(base_url=base_url)
    def test_specifying_output(self, respx_mock: MockRouter, tmp_path: Path, cli_runner: CliRunner) -> None:
        respx_mock.get("/v1/files/file-1/content").mock(return_value=httpx.Response(200, content=b"line1\nline2\n"))
        out = tmp_path / "saved.jsonl"
        result = cli_runner.invoke(["files", "retrieve-content", "file-1", "--output", str(out)])
        assert result.exit_code == 0
        assert out.read_bytes() == b"line1\nline2\n"
        # Rich may soft-wrap long paths across lines
        assert str(out) in result.output.replace("\n", "")

    @pytest.mark.parametrize(
        ("directory_name", "create_directory"), [("existing.with-dot", True), ("new-directory", False)]
    )
    @pytest.mark.respx(base_url=base_url)
    def test_specifying_output_directory(
        self,
        directory_name: str,
        create_directory: bool,
        respx_mock: MockRouter,
        tmp_path: Path,
        cli_runner: CliRunner,
    ) -> None:
        content_route = respx_mock.get("/v1/files/file-1/content").mock(
            return_value=httpx.Response(200, content=b"line1\nline2\n")
        )
        respx_mock.get("/v1/files/file-1").mock(return_value=httpx.Response(200, json=FILE_ROW_NEWER))
        out = tmp_path / directory_name
        if create_directory:
            out.mkdir()

        result = cli_runner.invoke(["files", "download", "file-1", "--output", str(out)])

        assert result.exit_code == 0
        assert (out / "newer.jsonl").read_bytes() == b"line1\nline2\n"
        assert content_route.call_count == 1

    @pytest.mark.parametrize(
        "malicious_filename",
        [
            "../../etc/cron.d/malicious",
            "..\\..\\windows\\system32\\malicious",
            "/etc/passwd",
            "../outside.jsonl",
        ],
    )
    @pytest.mark.respx(base_url=base_url)
    def test_output_directory_rejects_path_traversal_filename(
        self,
        malicious_filename: str,
        respx_mock: MockRouter,
        tmp_path: Path,
        cli_runner: CliRunner,
    ) -> None:
        respx_mock.get("/v1/files/file-1/content").mock(return_value=httpx.Response(200, content=b"safe-bytes"))
        row = {**FILE_ROW_NEWER, "filename": malicious_filename}
        respx_mock.get("/v1/files/file-1").mock(return_value=httpx.Response(200, json=row))
        out = tmp_path / "downloads"
        out.mkdir()

        result = cli_runner.invoke(["files", "download", "file-1", "--output", str(out)])

        assert result.exit_code == 0
        saved = list(out.iterdir())
        assert len(saved) == 1
        assert saved[0].is_file()
        assert saved[0].read_bytes() == b"safe-bytes"
        assert saved[0].resolve().is_relative_to(out.resolve())
        assert not (tmp_path / "outside.jsonl").exists()
        assert not (tmp_path / "etc").exists()

    @pytest.mark.respx(base_url=base_url)
    def test_specifying_stdout(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        respx_mock.get("/v1/files/file-1/content").mock(return_value=httpx.Response(200, content=b"stdout-bytes"))
        result = cli_runner.invoke(["files", "retrieve-content", "file-1", "--stdout"])
        assert result.exit_code == 0
        # Rich loading status may leave a leading newline before body output
        assert result.output.lstrip("\n") == "stdout-bytes"

    @pytest.mark.respx(base_url=base_url)
    def test_stdout_is_not_rendered_as_markup(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        content = ('{"text": "[x] done :smile: ' + "word " * 30 + '[/end]"}\n').encode()
        respx_mock.get("/v1/files/file-1/content").mock(return_value=httpx.Response(200, content=content))
        result = cli_runner.invoke(["files", "retrieve-content", "file-1", "--stdout"])
        assert result.exit_code == 0
        assert result.output.lstrip("\n") == content.decode()

    @pytest.mark.respx(base_url=base_url)
    def test_stdout_closed_early_ends_without_an_error(
        self, respx_mock: MockRouter, cli_runner: CliRunner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def closed_pipe(_data: bytes) -> int:
            raise BrokenPipeError

        def exit_like_rich(_console: Console) -> None:
            raise SystemExit(1)

        respx_mock.get("/v1/files/file-1/content").mock(return_value=httpx.Response(200, content=b"stdout-bytes"))
        stdout = SimpleNamespace(buffer=SimpleNamespace(write=closed_pipe))
        monkeypatch.setattr(_files_retrieve_content_cli, "sys", SimpleNamespace(stdout=stdout))
        monkeypatch.setattr(Console, "on_broken_pipe", exit_like_rich)
        result = cli_runner.invoke(["files", "retrieve-content", "file-1", "--stdout"])
        assert result.exit_code == 1
        assert result.output.strip() == ""

    def test_specifying_both_output_and_stdout(self, tmp_path: Path, cli_runner: CliRunner) -> None:
        out = tmp_path / "should-not-exist.bin"
        result = cli_runner.invoke(["files", "retrieve-content", "file-1", "--stdout", "--output", str(out)])
        assert result.exit_code == 1
        assert "cannot be used together" in result.output
        assert not out.exists()


class TestFilesUpload:
    def test_upload_with_invalid_purpose(self, tmp_path: Path, cli_runner: CliRunner) -> None:
        f = tmp_path / "empty.jsonl"
        f.write_text("{}\n")
        invalid_purpose = "not-a-real-purpose"
        with patch("together.resources.files.AsyncFilesResource.upload", new_callable=AsyncMock) as upload_mock:
            result = cli_runner.invoke(["files", "upload", str(f), "--purpose", invalid_purpose])
            assert result.exit_code == 1
            assert invalid_purpose in result.output
            assert "--purpose" in result.output
        upload_mock.assert_not_called()

    def test_upload_does_check_by_default(self, tmp_path: Path, cli_runner: CliRunner) -> None:
        f = tmp_path / "data.jsonl"
        f.write_text("{}\n")
        with patch.object(_files_upload_cli, "check_file") as check_mock, patch(
            "together.resources.files.AsyncFilesResource.upload", new_callable=AsyncMock
        ) as upload_mock, patch("together.lib.cli.track_cli") as track_cli:
            check_mock.return_value = {"is_check_passed": False, "message": "failed validation"}
            result = cli_runner.invoke(["files", "upload", str(f)])
        assert result.exit_code == 1
        assert "X failed validation" in result.output
        result.output.encode("cp1252")
        check_mock.assert_called_once()
        upload_mock.assert_not_called()
        failed = [call.args[1] for call in track_cli.call_args_list if call.args[0] is CliTrackingEvents.CommandFailed]
        assert failed[0]["error"] == "File validation failed"

    def test_upload_jsonl_trailing_blank_passes_check(self, tmp_path: Path, cli_runner: CliRunner) -> None:
        f = tmp_path / "data.jsonl"
        f.write_text('{"text": "hello"}\n{"text": "world"}\n\n')
        uploaded = _file_response(id="uploaded-id", purpose="fine-tune")
        with patch("together.resources.files.AsyncFilesResource.upload", new_callable=AsyncMock) as upload_mock:
            upload_mock.return_value = uploaded
            result = cli_runner.invoke(["files", "upload", str(f), "--purpose", "fine-tune"])
        assert result.exit_code == 0
        upload_mock.assert_called_once()
        assert "uploaded-id" in result.output

    def test_upload_does_not_check_if_disabled(self, tmp_path: Path, cli_runner: CliRunner) -> None:
        f = tmp_path / "data.jsonl"
        f.write_text("{}\n")
        uploaded = _file_response(id="uploaded-id", purpose="fine-tune")
        with patch.object(_files_upload_cli, "check_file") as check_mock, patch(
            "together.resources.files.AsyncFilesResource.upload", new_callable=AsyncMock
        ) as upload_mock:
            upload_mock.return_value = uploaded
            result = cli_runner.invoke(["files", "upload", str(f), "--no-check"])
        assert result.exit_code == 0
        check_mock.assert_not_called()
        upload_mock.assert_called_once()
        call_kw = upload_mock.call_args.kwargs
        assert call_kw["check"] is False
        assert call_kw["progress_callback"] is not None
        assert "uploaded-id" in result.output

    def test_upload_json_mode_disables_progress_callback(self, tmp_path: Path, cli_runner: CliRunner) -> None:
        f = tmp_path / "data.jsonl"
        f.write_text("{}\n")
        uploaded = _file_response(id="uploaded-id", purpose="fine-tune")
        with patch.object(_files_upload_cli, "check_file") as check_mock, patch(
            "together.resources.files.AsyncFilesResource.upload", new_callable=AsyncMock
        ) as upload_mock:
            check_mock.return_value = {"is_check_passed": True}
            upload_mock.return_value = uploaded
            result = cli_runner.invoke(["files", "upload", str(f), "--json"])
        assert result.exit_code == 0
        call_kw = upload_mock.call_args.kwargs
        assert call_kw["progress_callback"] is None
        assert call_kw["raise_if_already_exists"] is True

    def test_upload_json_already_exists_emits_error(self, tmp_path: Path, cli_runner: CliRunner) -> None:
        f = tmp_path / "data.jsonl"
        f.write_text("{}\n")
        with patch.object(_files_upload_cli, "check_file") as check_mock, patch(
            "together.resources.files.AsyncFilesResource.upload", new_callable=AsyncMock
        ) as upload_mock:
            check_mock.return_value = {"is_check_passed": True}
            upload_mock.side_effect = FileAlreadyExistsError("file-existing")
            result = cli_runner.invoke(["files", "upload", str(f), "--json"])
        assert result.exit_code == 1
        assert json.loads(result.output) == {
            "error": "File already exists. Delete the existing file before re-uploading.",
            "file_id": "file-existing",
        }
        assert upload_mock.call_args.kwargs["raise_if_already_exists"] is True
