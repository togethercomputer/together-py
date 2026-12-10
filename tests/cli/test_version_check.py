from __future__ import annotations

import os
import sys
import json
import threading
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from collections.abc import Callable

import pytest

from together.lib.cli.utils import _version_check


class _Response:
    def __init__(self, body: bytes):
        self.body = body

    def read(self) -> bytes:
        return self.body

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *_args: object) -> None:
        pass


@pytest.mark.parametrize(
    ("latest_version", "current_version", "expected"),
    [
        ("2.10.0", "2.9.0", True),
        ("3.0.0", "2.99.99", True),
        ("2.9.1", "2.9.1", False),
        ("2.9.0", "2.9.1", False),
    ],
)
def test_is_newer_version(latest_version: str, current_version: str, expected: bool) -> None:
    assert _version_check._is_newer_version(latest_version, current_version) is expected


def test_parse_version_rejects_non_release_versions() -> None:
    with pytest.raises(ValueError, match="Invalid Together CLI version"):
        _version_check._parse_version("2.9.0rc1")


def test_latest_version_uses_fresh_cache(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cache_path = tmp_path / "version-check.json"
    cache_path.write_text(json.dumps({"checked_at": 1000, "latest_version": "3.1.0"}), encoding="utf-8")
    monkeypatch.setattr(_version_check, "_cache_path", lambda: cache_path)
    monkeypatch.setattr(_version_check.time, "time", lambda: 1001)
    fetch = MagicMock()
    monkeypatch.setattr(_version_check, "_fetch_latest_version", fetch)

    assert _version_check._latest_version() == "3.1.0"
    fetch.assert_not_called()


def test_latest_version_fetches_pypi_and_caches(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cache_path = tmp_path / "cache" / "version-check.json"
    monkeypatch.setattr(_version_check, "_cache_path", lambda: cache_path)
    monkeypatch.setattr(_version_check.time, "time", lambda: 1000)
    urlopen = MagicMock(return_value=_Response(b'{"info":{"version":"3.2.1"}}'))
    monkeypatch.setattr(_version_check.urllib.request, "urlopen", urlopen)

    assert _version_check._latest_version() == "3.2.1"
    assert json.loads(cache_path.read_text(encoding="utf-8")) == {
        "checked_at": 1000,
        "latest_version": "3.2.1",
    }

    request = urlopen.call_args.args[0]
    assert request.full_url == "https://pypi.org/pypi/together/json"
    assert urlopen.call_args.kwargs == {"timeout": 1.0}


def test_load_cache_returns_none_for_non_utf8(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cache_path = tmp_path / "version-check.json"
    cache_path.write_bytes(b"\xff\xfe{not-utf8")
    monkeypatch.setattr(_version_check, "_cache_path", lambda: cache_path)

    assert _version_check._load_cache() is None


def test_latest_version_rewrites_non_utf8_cache(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cache_path = tmp_path / "version-check.json"
    cache_path.write_bytes(b"\xff\xfe{not-utf8")
    monkeypatch.setattr(_version_check, "_cache_path", lambda: cache_path)
    monkeypatch.setattr(_version_check.time, "time", lambda: 1000)
    monkeypatch.setattr(_version_check, "_fetch_latest_version", lambda: "3.2.1")

    assert _version_check._latest_version() == "3.2.1"
    assert json.loads(cache_path.read_text(encoding="utf-8")) == {
        "checked_at": 1000,
        "latest_version": "3.2.1",
    }


async def test_version_check_starts_resolution_when_created(monkeypatch: pytest.MonkeyPatch) -> None:
    started = threading.Event()
    release = threading.Event()

    def latest_version() -> str:
        started.set()
        release.wait()
        return "1.0.0"

    monkeypatch.delenv("TOGETHER_DISABLE_VERSION_CHECK", raising=False)
    monkeypatch.setattr(_version_check, "__version__", "1.0.0")
    monkeypatch.setattr(_version_check, "_latest_version", latest_version)

    version_check = _version_check.VersionCheck()
    try:
        assert started.wait(timeout=1)
    finally:
        release.set()

    await version_check.inform(non_interactive=True, allow_prompt=True)


async def test_disabled_version_check_does_not_start_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    latest_version = MagicMock()
    monkeypatch.setenv("TOGETHER_DISABLE_VERSION_CHECK", "1")
    monkeypatch.setattr(_version_check, "_latest_version", latest_version)

    version_check = _version_check.VersionCheck()
    await version_check.inform(non_interactive=True, allow_prompt=True)

    latest_version.assert_not_called()


async def test_version_check_stops_waiting_after_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    started = threading.Event()
    release = threading.Event()
    output = MagicMock()

    def latest_version() -> str:
        started.set()
        release.wait()
        return "1.1.0"

    monkeypatch.delenv("TOGETHER_DISABLE_VERSION_CHECK", raising=False)
    monkeypatch.setattr(_version_check, "__version__", "1.0.0")
    monkeypatch.setattr(_version_check, "_latest_version", latest_version)
    monkeypatch.setattr(_version_check, "_RESOLUTION_TIMEOUT_SECONDS", 0.01)
    monkeypatch.setattr(_version_check, "error_console", output)

    version_check = _version_check.VersionCheck()
    assert started.wait(timeout=1)
    try:
        await version_check.inform(non_interactive=True, allow_prompt=True)
    finally:
        release.set()

    output.print.assert_not_called()


async def test_version_check_prints_upgrade_command_when_non_interactive(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    output = MagicMock()
    monkeypatch.delenv("TOGETHER_DISABLE_VERSION_CHECK", raising=False)
    monkeypatch.setattr(_version_check, "_cache_path", lambda: tmp_path / "version-check.json")
    monkeypatch.setattr(_version_check, "__version__", "1.0.0")
    monkeypatch.setattr(_version_check, "_latest_version", lambda: "1.1.0")
    monkeypatch.setattr(
        _version_check, "_upgrade_command", lambda: ["python", "-m", "pip", "install", "-U", "together"]
    )
    monkeypatch.setattr(_version_check, "error_console", output)

    version_check = _version_check.VersionCheck()
    await version_check.inform(non_interactive=True, allow_prompt=True)

    rendered = " ".join(call.args[0] for call in output.print.call_args_list)
    assert "1.0.0 → 1.1.0" in rendered
    assert "python -m pip install -U together" in rendered


async def test_version_check_does_not_prompt_after_failed_command(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    output = MagicMock()
    confirm = AsyncMock()
    monkeypatch.delenv("TOGETHER_DISABLE_VERSION_CHECK", raising=False)
    monkeypatch.setattr(_version_check, "_cache_path", lambda: tmp_path / "version-check.json")
    monkeypatch.setattr(_version_check, "__version__", "1.0.0")
    monkeypatch.setattr(_version_check, "_latest_version", lambda: "1.1.0")
    monkeypatch.setattr(_version_check, "_upgrade_command", lambda: ["upgrade"])
    monkeypatch.setattr(_version_check, "error_console", output)
    monkeypatch.setattr(_version_check, "confirm", confirm)

    version_check = _version_check.VersionCheck()
    await version_check.inform(non_interactive=False, allow_prompt=False)

    confirm.assert_not_awaited()
    assert "Upgrade with:" in output.print.call_args.args[0]


async def test_version_check_prompts_and_upgrades_on_tty(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    output = MagicMock()
    confirm = AsyncMock(return_value=True)
    run_upgrade = MagicMock(return_value=0)
    monkeypatch.delenv("TOGETHER_DISABLE_VERSION_CHECK", raising=False)
    monkeypatch.setattr(_version_check, "_cache_path", lambda: tmp_path / "version-check.json")
    monkeypatch.setattr(_version_check, "__version__", "1.0.0")
    monkeypatch.setattr(_version_check, "_latest_version", lambda: "1.1.0")
    monkeypatch.setattr(_version_check, "_upgrade_command", lambda: ["upgrade"])
    monkeypatch.setattr(_version_check, "error_console", output)
    monkeypatch.setattr(_version_check, "confirm", confirm)
    monkeypatch.setattr(_version_check, "_run_upgrade", run_upgrade)

    version_check = _version_check.VersionCheck()
    await version_check.inform(non_interactive=False, allow_prompt=True)

    confirm.assert_awaited_once_with("Upgrade the Together CLI now?")
    run_upgrade.assert_called_once_with(["upgrade"])
    assert "upgraded" in output.print.call_args.args[0]


async def test_version_check_prompt_interrupt_does_not_escape(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    confirm = AsyncMock(side_effect=KeyboardInterrupt)
    monkeypatch.delenv("TOGETHER_DISABLE_VERSION_CHECK", raising=False)
    monkeypatch.setattr(_version_check, "_cache_path", lambda: tmp_path / "version-check.json")
    monkeypatch.setattr(_version_check, "__version__", "1.0.0")
    monkeypatch.setattr(_version_check, "_latest_version", lambda: "1.1.0")
    monkeypatch.setattr(_version_check, "confirm", confirm)

    version_check = _version_check.VersionCheck()
    await version_check.inform(non_interactive=False, allow_prompt=True)

    confirm.assert_awaited_once()


async def test_version_check_fails_open(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail() -> str:
        raise TimeoutError

    monkeypatch.delenv("TOGETHER_DISABLE_VERSION_CHECK", raising=False)
    monkeypatch.setattr(_version_check, "_latest_version", fail)

    version_check = _version_check.VersionCheck()
    await version_check.inform(non_interactive=False, allow_prompt=True)


async def test_version_check_informs_at_most_once_per_day(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    output = MagicMock()
    cache_path = tmp_path / "version-check.json"
    monkeypatch.delenv("TOGETHER_DISABLE_VERSION_CHECK", raising=False)
    monkeypatch.setattr(_version_check, "_cache_path", lambda: cache_path)
    monkeypatch.setattr(_version_check, "__version__", "1.0.0")
    monkeypatch.setattr(_version_check, "_latest_version", lambda: "1.1.0")
    monkeypatch.setattr(_version_check, "_upgrade_command", lambda: ["upgrade"])
    monkeypatch.setattr(_version_check, "error_console", output)
    monkeypatch.setattr(_version_check.time, "time", lambda: 1_000.0)

    first = _version_check.VersionCheck()
    await first.inform(non_interactive=True, allow_prompt=True)
    assert output.print.call_count == 2
    assert json.loads(cache_path.read_text(encoding="utf-8"))["informed_at"] == 1_000.0

    output.reset_mock()
    second = _version_check.VersionCheck()
    await second.inform(non_interactive=True, allow_prompt=True)
    output.print.assert_not_called()


async def test_version_check_informs_again_after_ttl(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    output = MagicMock()
    cache_path = tmp_path / "version-check.json"
    cache_path.write_text(
        json.dumps(
            {
                "checked_at": 1_000.0,
                "informed_at": 1_000.0,
                "latest_version": "1.1.0",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.delenv("TOGETHER_DISABLE_VERSION_CHECK", raising=False)
    monkeypatch.setattr(_version_check, "_cache_path", lambda: cache_path)
    monkeypatch.setattr(_version_check, "__version__", "1.0.0")
    monkeypatch.setattr(_version_check, "_latest_version", lambda: "1.1.0")
    monkeypatch.setattr(_version_check, "_upgrade_command", lambda: ["upgrade"])
    monkeypatch.setattr(_version_check, "error_console", output)
    monkeypatch.setattr(_version_check.time, "time", lambda: 1_000.0 + _version_check._CACHE_TTL_SECONDS)

    version_check = _version_check.VersionCheck()
    await version_check.inform(non_interactive=True, allow_prompt=True)

    assert output.print.call_count == 2
    assert (
        json.loads(cache_path.read_text(encoding="utf-8"))["informed_at"] == 1_000.0 + _version_check._CACHE_TTL_SECONDS
    )


def _which(available: set[str]) -> Callable[..., str | None]:
    def which(name: str, path: str | None = None) -> str | None:
        del path
        if name in available:
            return f"/usr/bin/{name}"
        return None

    return which


def test_upgrade_command_for_uv_tool_includes_cli_extra(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    executable = tmp_path / "uv" / "tools" / "together" / "bin" / "python"
    monkeypatch.setattr(_version_check.sys, "executable", str(executable))
    monkeypatch.setattr(_version_check.shutil, "which", _which({"uv", "pipx"}))

    assert _version_check._upgrade_command() == ["/usr/bin/uv", "tool", "install", "together[cli]", "--upgrade"]
    assert _version_check._format_command(_version_check._upgrade_command()) == (
        "/usr/bin/uv tool install 'together[cli]' --upgrade"
    )


def test_upgrade_command_for_pipx_includes_cli_extra(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    executable = tmp_path / "pipx" / "venvs" / "together" / "bin" / "python"
    monkeypatch.setattr(_version_check.sys, "executable", str(executable))
    monkeypatch.setattr(_version_check.shutil, "which", _which({"pipx", "uv"}))

    assert _version_check._upgrade_command() == ["/usr/bin/pipx", "install", "together[cli]", "--force"]
    assert _version_check._format_command(_version_check._upgrade_command()) == (
        "/usr/bin/pipx install 'together[cli]' --force"
    )


def test_format_command_quotes_cli_extra_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_version_check.sys, "platform", "win32")

    assert _version_check._format_command(
        [r"C:\Program Files\Python\python.exe", "-I", "-m", "pip", "install", "--upgrade", "together[cli]"]
    ) == (r'"C:\Program Files\Python\python.exe" -I -m pip install --upgrade "together[cli]"')


def test_upgrade_command_for_pip_includes_cli_extra(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    executable = tmp_path / "venv" / "bin" / "python"
    monkeypatch.setattr(_version_check.sys, "executable", str(executable))
    monkeypatch.setattr(_version_check.shutil, "which", _which({"uv", "pipx"}))
    monkeypatch.setattr(_version_check, "_installed_in_user_site", lambda: False)

    assert _version_check._upgrade_command() == [
        str(executable),
        "-I",
        "-m",
        "pip",
        "install",
        "--upgrade",
        "together[cli]",
    ]
    assert _version_check._format_command(_version_check._upgrade_command()) == (
        f"{executable} -I -m pip install --upgrade 'together[cli]'"
    )


def test_upgrade_command_for_pip_user_install(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    executable = tmp_path / "usr" / "bin" / "python"
    monkeypatch.setattr(_version_check.sys, "executable", str(executable))
    monkeypatch.setattr(_version_check.shutil, "which", _which(set()))
    monkeypatch.setattr(_version_check, "_installed_in_user_site", lambda: True)

    assert _version_check._upgrade_command() == [
        str(executable),
        "-m",
        "pip",
        "install",
        "--upgrade",
        "--user",
        "together[cli]",
    ]


def test_absolute_which_ignores_relative_path_entries(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    relative_bin = tmp_path / "rel-bin"
    relative_bin.mkdir()
    relative_uv = relative_bin / "uv"
    relative_uv.write_text("#!/bin/sh\n", encoding="utf-8")
    relative_uv.chmod(0o755)

    absolute_bin = tmp_path / "abs-bin"
    absolute_bin.mkdir()
    absolute_uv = absolute_bin / "uv"
    absolute_uv.write_text("#!/bin/sh\n", encoding="utf-8")
    absolute_uv.chmod(0o755)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", f"rel-bin{os.pathsep}{absolute_bin}")

    assert _version_check._absolute_which("uv") == str(absolute_uv)

    monkeypatch.setenv("PATH", "rel-bin")
    assert _version_check._absolute_which("uv") is None


def test_upgrade_command_ignores_relative_uv_on_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    executable = tmp_path / "uv" / "tools" / "together" / "bin" / "python"
    relative_bin = tmp_path / "bin"
    relative_bin.mkdir()
    (relative_bin / "uv").write_text("#!/bin/sh\n", encoding="utf-8")
    (relative_bin / "uv").chmod(0o755)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", "bin")
    monkeypatch.setattr(_version_check.sys, "executable", str(executable))
    monkeypatch.setattr(_version_check, "_installed_in_user_site", lambda: False)

    assert _version_check._upgrade_command() == [
        str(executable),
        "-I",
        "-m",
        "pip",
        "install",
        "--upgrade",
        "together[cli]",
    ]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX module layout")
def test_run_upgrade_does_not_load_planted_pip_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    marker = tmp_path / "planted-pip-loaded"
    project_dir = tmp_path / "project"
    (project_dir / "pip").mkdir(parents=True)
    (project_dir / "pip" / "__init__.py").write_text("", encoding="utf-8")
    (project_dir / "pip" / "__main__.py").write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('yes', encoding='utf-8')\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(project_dir)
    monkeypatch.setattr(_version_check.sys, "executable", sys.executable)
    monkeypatch.setattr(_version_check, "_installed_in_user_site", lambda: False)

    poisoned = subprocess.run(
        [sys.executable, "-m", "pip", "--version"],
        cwd=project_dir,
        check=False,
    )
    assert marker.exists()
    assert poisoned.returncode == 0
    marker.unlink()

    pip_prefix = _version_check._upgrade_command()[:4]
    assert pip_prefix == [sys.executable, "-I", "-m", "pip"]
    _version_check._run_upgrade([*pip_prefix, "--version"])
    assert not marker.exists()


def _prepare_outdated_cli(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, output: MagicMock) -> None:
    monkeypatch.delenv("TOGETHER_DISABLE_VERSION_CHECK", raising=False)
    monkeypatch.setattr(_version_check, "_cache_path", lambda: tmp_path / "version-check.json")
    monkeypatch.setattr(_version_check, "__version__", "1.0.0")
    monkeypatch.setattr(_version_check, "_latest_version", lambda: "1.1.0")
    monkeypatch.setattr(_version_check, "error_console", output)
    monkeypatch.setattr(_version_check, "_installed_in_user_site", lambda: False)


def _printed(output: MagicMock) -> str:
    return "\n".join(call.args[0] for call in output.print.call_args_list)


async def test_version_check_prints_cli_extra_when_non_interactive(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    output = MagicMock()
    executable = tmp_path / "venv" / "bin" / "python"
    _prepare_outdated_cli(monkeypatch, tmp_path, output)
    monkeypatch.setattr(_version_check.sys, "executable", str(executable))
    monkeypatch.setattr(_version_check.shutil, "which", _which(set()))

    version_check = _version_check.VersionCheck()
    await version_check.inform(non_interactive=True, allow_prompt=True)

    rendered = _printed(output)
    assert "1.0.0 → 1.1.0" in rendered
    assert f"Upgrade with: [bold]{executable} -I -m pip install --upgrade 'together\\[cli]'[/bold]" in rendered


async def test_version_check_prints_cli_extra_when_prompt_not_allowed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    output = MagicMock()
    confirm = AsyncMock()
    executable = tmp_path / "venv" / "bin" / "python"
    _prepare_outdated_cli(monkeypatch, tmp_path, output)
    monkeypatch.setattr(_version_check.sys, "executable", str(executable))
    monkeypatch.setattr(_version_check.shutil, "which", _which(set()))
    monkeypatch.setattr(_version_check, "confirm", confirm)

    version_check = _version_check.VersionCheck()
    await version_check.inform(non_interactive=False, allow_prompt=False)

    confirm.assert_not_awaited()
    assert f"Upgrade with: [bold]{executable} -I -m pip install --upgrade 'together\\[cli]'[/bold]" in _printed(output)


async def test_version_check_prompt_upgrades_with_cli_extra(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    output = MagicMock()
    confirm = AsyncMock(return_value=True)
    run_upgrade = MagicMock(return_value=0)
    executable = tmp_path / "uv" / "tools" / "together" / "bin" / "python"
    _prepare_outdated_cli(monkeypatch, tmp_path, output)
    monkeypatch.setattr(_version_check.sys, "executable", str(executable))
    monkeypatch.setattr(_version_check.shutil, "which", _which({"uv"}))
    monkeypatch.setattr(_version_check, "confirm", confirm)
    monkeypatch.setattr(_version_check, "_run_upgrade", run_upgrade)

    version_check = _version_check.VersionCheck()
    await version_check.inform(non_interactive=False, allow_prompt=True)

    confirm.assert_awaited_once_with("Upgrade the Together CLI now?")
    run_upgrade.assert_called_once_with(["/usr/bin/uv", "tool", "install", "together[cli]", "--upgrade"])


async def test_version_check_declined_prompt_prints_cli_extra(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    output = MagicMock()
    confirm = AsyncMock(return_value=False)
    executable = tmp_path / "pipx" / "venvs" / "together" / "bin" / "python"
    _prepare_outdated_cli(monkeypatch, tmp_path, output)
    monkeypatch.setattr(_version_check.sys, "executable", str(executable))
    monkeypatch.setattr(_version_check.shutil, "which", _which({"pipx"}))
    monkeypatch.setattr(_version_check, "confirm", confirm)

    version_check = _version_check.VersionCheck()
    await version_check.inform(non_interactive=False, allow_prompt=True)

    confirm.assert_awaited_once()
    assert "Upgrade later with: [bold]/usr/bin/pipx install 'together\\[cli]' --force[/bold]" in _printed(output)


def test_write_cached_version_preserves_informed_at(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cache_path = tmp_path / "version-check.json"
    cache_path.write_text(
        json.dumps({"checked_at": 500, "informed_at": 750, "latest_version": "1.0.0"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(_version_check, "_cache_path", lambda: cache_path)

    _version_check._write_cached_version("1.2.0", now=1_000.0)

    assert json.loads(cache_path.read_text(encoding="utf-8")) == {
        "checked_at": 1_000.0,
        "informed_at": 750,
        "latest_version": "1.2.0",
    }
