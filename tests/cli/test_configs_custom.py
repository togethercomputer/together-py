from __future__ import annotations

from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from together import BadRequestError
from together.lib.cli.api.models import _utils
from together.types.models.config import Config
from together.lib.cli.api.models.configs import custom

DIGEST = "sha256:" + "0123456789abcdef" * 4
IMAGE = f"proj/engine@{DIGEST}"

REQUEST = f"""
model: projects/proj/models/ml_1
description: my engine
custom_engine:
  mode: CUSTOM_ENGINE_MODE_WORKER_DIRECT
  worker:
    gpu_type: h100-80gb
    gpu_count: 2
    image:
      repository: proj/engine
      digest: {DIGEST}
    args: [--port, "8990"]
"""

WORKER: Dict[str, Any] = {
    "gpuType": "h100-80gb",
    "gpuCount": 2,
    "image": {"repository": "proj/engine", "digest": DIGEST},
    "command": ["/serve"],
    "args": ["--port", "8990", "--flag", "two words"],
    "env": {"LOG_LEVEL": "debug"},
    "memory": "64Gi",
    "maxRunningRequests": 32,
}


def _api_config() -> Dict[str, Any]:
    return {
        "id": "cr_1",
        "projectId": "proj",
        "referenceModelId": "ml_1",
        "referenceModel": "projects/proj/models/ml_1",
        "description": "my engine",
        "customEngine": {"mode": "CUSTOM_ENGINE_MODE_WORKER_DIRECT", "worker": dict(WORKER)},
    }


def test_load_body_is_the_yaml_field_for_field() -> None:
    assert custom.load_body(REQUEST) == {
        "model": "projects/proj/models/ml_1",
        "description": "my engine",
        "custom_engine": {
            "mode": "CUSTOM_ENGINE_MODE_WORKER_DIRECT",
            "worker": {
                "gpu_type": "h100-80gb",
                "gpu_count": 2,
                "image": {"repository": "proj/engine", "digest": DIGEST},
                "args": ["--port", "8990"],
            },
        },
    }


@pytest.mark.parametrize("text", ["- a list", "just text", "a: [unclosed"])
def test_load_body_refuses_what_isnt_a_yaml_mapping(text: str) -> None:
    with pytest.raises(custom.SpecError):
        custom.load_body(text)


def test_template_request_has_what_the_server_requires() -> None:
    worker = custom.template_request("proj_CfALx")["custom_engine"]["worker"]
    assert worker["image"]["repository"] == "proj_cfalx/<name>"
    assert worker["memory"]


def test_template_request_shows_the_lifecycle_defaults() -> None:
    lifecycle = custom.template_request("proj")["custom_engine"]["worker"]["lifecycle"]
    assert lifecycle == {
        "startup_timeout_seconds": 20000,
        "readiness": {"http_path": "/health", "failure_threshold_seconds": 60},
        "liveness": {"http_path": "/health", "failure_threshold_seconds": 200},
        "termination_grace_period_seconds": 300,
    }


def test_template_request_round_trips_through_the_editor() -> None:
    template = custom.template_request("proj")
    assert custom.load_body(custom.render_body(["help"], template)) == template


def test_a_downloaded_config_round_trips_through_the_editor() -> None:
    assert custom.load_body(custom.render_body(["help"], _api_config())) == _api_config()


def test_with_error_replaces_an_earlier_error() -> None:
    once = custom.with_error("a: 1\n", "first")
    twice = custom.with_error(once, "second\nline")
    assert twice == "# ERROR: second\n# ERROR: line\n#\na: 1\n"


def _unchanged(text: str) -> str:
    return text


def _debug_to_info(text: str) -> str:
    return text.replace("debug", "info")


def _config(json: bool = False) -> MagicMock:
    config = MagicMock()
    config.json = json
    config.non_interactive = False
    config.project_id = "proj"
    return config


def _bad_request(message: str) -> BadRequestError:
    request = httpx.Request("POST", "https://api.example/v2/projects/proj/configs")
    response = httpx.Response(400, request=request)
    return BadRequestError(message, response=response, body={"message": message})


@pytest.mark.asyncio
async def test_create_from_file_posts_the_file_as_the_request(tmp_path: Any) -> None:
    path = tmp_path / "c.yaml"
    path.write_text(REQUEST)
    config = _config()
    config.client.post = AsyncMock(return_value={"id": "cr_new", "customEngine": {}})

    await custom.create(file=str(path), config=config)

    assert config.client.post.call_args.args[0] == "/v2/projects/proj/configs"
    assert config.client.post.call_args.kwargs["body"] == custom.load_body(REQUEST)


@pytest.mark.asyncio
async def test_create_reports_the_new_config_id(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "c.yaml"
    path.write_text(REQUEST)
    printed: List[str] = []

    def record(*args: object, **_: object) -> None:
        printed.append(" ".join(str(a) for a in args))

    monkeypatch.setattr(custom.console, "print", record)
    config = _config()
    config.client.post = AsyncMock(return_value={"id": "cr_new", "customEngine": {}})

    await custom.create(file=str(path), config=config)

    assert "cr_new" in printed[0]


@pytest.mark.asyncio
async def test_create_reopens_the_editor_on_a_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    shown: List[str] = []

    def editor(text: str) -> str:
        shown.append(text)
        return REQUEST

    monkeypatch.setattr(custom, "run_editor", editor)
    config = _config()
    config.client.post = AsyncMock(
        side_effect=[_bad_request("instance type unknown"), {"id": "cr_new", "customEngine": {}}]
    )

    await custom.create(file=None, config=config)

    assert config.client.post.await_count == 2
    assert shown[1].startswith("# ERROR: instance type unknown\n")


@pytest.mark.asyncio
async def test_create_unchanged_template_creates_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(custom, "run_editor", _unchanged)
    config = _config()
    config.client.post = AsyncMock()

    await custom.create(file=None, config=config)

    config.client.post.assert_not_awaited()


@pytest.mark.asyncio
async def test_edit_patches_the_downloaded_config_as_edited(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(custom, "run_editor", _debug_to_info)
    config = _config()
    config.client.get = AsyncMock(return_value=_api_config())
    config.client.patch = AsyncMock(return_value={"id": "cr_2"})

    await custom.edit("cr_1", file=None, config=config)

    want = _api_config()
    want["customEngine"]["worker"]["env"] = {"LOG_LEVEL": "info"}
    assert config.client.patch.call_args.args[0] == "/v2/projects/proj/configs/cr_1"
    assert config.client.patch.call_args.kwargs["body"] == want


@pytest.mark.asyncio
async def test_edit_from_file_patches_the_file_as_the_config(tmp_path: Any) -> None:
    path = tmp_path / "c.yaml"
    path.write_text(custom.render_body([], _api_config()))
    config = _config()
    config.client.get = AsyncMock()
    config.client.patch = AsyncMock(return_value={"id": "cr_2"})

    await custom.edit("cr_1", file=str(path), config=config)

    assert config.client.patch.call_args.kwargs["body"] == _api_config()
    config.client.get.assert_not_awaited()


@pytest.mark.asyncio
async def test_edit_refuses_a_config_that_isnt_custom() -> None:
    config = _config()
    config.client.get = AsyncMock(return_value={"id": "cr_1", "description": "sglang"})
    config.client.patch = AsyncMock()

    with pytest.raises(Exception, match="doesn't run a custom engine"):
        await custom.edit("cr_1", file=None, config=config)
    config.client.patch.assert_not_awaited()


def _plain(lines: List[str]) -> List[str]:
    return [line.replace("[dim]", "").replace("[/dim]", "") for line in lines]


def test_config_detail_nests_the_custom_engine() -> None:
    lines = _plain(_utils.custom_engine_lines(Config.construct(**_api_config())))
    assert lines == [
        "  mode: CUSTOM_ENGINE_MODE_WORKER_DIRECT",
        "  worker:",
        "    gpuType: h100-80gb",
        "    gpuCount: 2",
        "    image:",
        "      repository: proj/engine",
        f"      digest: {DIGEST}",
        "    command:",
        "      - /serve",
        "    args:",
        "      - --port",
        "      - 8990",
        "      - --flag",
        "      - two words",
        "    env:",
        "      LOG_LEVEL: debug",
        "    memory: 64Gi",
        "    maxRunningRequests: 32",
    ]


def test_config_summary_names_description_and_engine() -> None:
    cfg = Config.construct(**_api_config())
    assert _utils.config_description(cfg) == "my engine"
    assert _utils.config_engine(cfg) == "Custom"


def test_config_detail_unchanged_for_other_configs() -> None:
    cfg = Config.construct(id="cr_1", projectId="proj", referenceModelId="ml_1", selectors=[], certifications=[])
    assert _utils.custom_engine_lines(cfg) == []
    assert _utils.config_engine(cfg) == "Managed"
    assert _utils.config_description(cfg) == ""


def test_configs_table_shows_description_and_engine(capsys: pytest.CaptureFixture[str]) -> None:
    managed = Config.construct(id="cr_2", description="sglang h100", selectors=[], certifications=[])
    _utils.print_configs_table([Config.construct(**_api_config()), managed], empty_message="none")
    out = capsys.readouterr().out
    for text in ["Description", "Engine", "my engine", "Custom", "sglang h100", "Managed"]:
        assert text in out
