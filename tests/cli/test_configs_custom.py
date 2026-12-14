from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from together import BadRequestError
from together.lib.cli.api.models import _utils
from together.types.models.config import Config
from together.lib.cli.api.models.configs import custom

DIGEST = "sha256:" + "0123456789abcdef" * 4
IMAGE = f"registry.together.ai/proj/engine@{DIGEST}"

SPEC = f"""
description: my engine
custom_engine:
  mode: worker_direct
  worker:
    gpu_type: h100-80gb
    gpu_count: 2
    image: {IMAGE}
    command: [/serve]
    args: --port 8990 --flag "two words"
    env:
      LOG_LEVEL: debug
    memory: 64Gi
    max_running_requests: 32
"""

WORKER: Dict[str, Any] = {
    "gpuType": "h100-80gb",
    "gpuCount": 2,
    "image": {"registry": "registry.together.ai", "repository": "proj/engine", "digest": DIGEST},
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
        "customEngine": {"mode": "PUBLIC_CUSTOM_ENGINE_MODE_WORKER_DIRECT", "worker": dict(WORKER)},
    }


def test_parse_spec_builds_the_api_body() -> None:
    assert custom.parse_spec(SPEC) == {
        "description": "my engine",
        "customEngine": {"mode": "PUBLIC_CUSTOM_ENGINE_MODE_WORKER_DIRECT", "worker": WORKER},
    }


def _worker(lines: str) -> str:
    return "custom_engine:\n  mode: worker_direct\n  worker:\n" + "".join(
        "    " + line + "\n" for line in lines.splitlines()
    )


@pytest.mark.parametrize(
    "text, message",
    [
        (_worker("image: registry.together.ai/proj/engine:latest"), "custom_engine.worker.image: expected"),
        (_worker(f"image: {IMAGE}\nreplicas: 2"), "custom_engine.worker: unknown field(s): replicas"),
        (_worker(f"image: {IMAGE}\nenv: [A]"), "env: expected"),
        (_worker(f"image: {IMAGE}\nmax_running_requests: lots"), "max_running_requests"),
        (_worker(f"image: {IMAGE}\ngpu_count: two"), "gpu_count: expected a whole number"),
        (_worker(f"image: {IMAGE}\ninstance_type_id: it_1"), "unknown field(s): instance_type_id"),
        (f"custom_engine:\n  mode: sideways\n  worker:\n    image: {IMAGE}\n", "custom_engine.mode: expected"),
        (f"custom_engine:\n  worker:\n    image: {IMAGE}\n", "custom_engine.mode: expected"),
        ("components: []\n", "unknown field(s): components"),
        ("- a\n", "expected `field: value`"),
        ("image: [\n", "not valid YAML"),
    ],
)
def test_parse_spec_refuses(text: str, message: str) -> None:
    with pytest.raises(custom.SpecError, match=message.replace("(", r"\(").replace(")", r"\)")):
        custom.parse_spec(text)


def test_spec_round_trips_through_the_api_shape() -> None:
    spec = custom.spec_from_config(_api_config())
    text = custom.render_spec(["header"], spec)
    assert text.startswith("# header\n")
    assert custom.parse_spec(text) == custom.parse_spec(SPEC)


def test_template_parses_once_the_image_is_filled_in() -> None:
    text = custom.render_spec([], custom.template_spec("proj")).replace(
        "registry.together.ai/proj/<name>@sha256:<digest>", IMAGE
    )
    assert custom.parse_spec(text)["customEngine"]["mode"] == "PUBLIC_CUSTOM_ENGINE_MODE_WORKER_DIRECT"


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
async def test_create_from_file_posts_the_body_with_the_reference_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    monkeypatch.setattr(
        custom,
        "resolve_model_reference",
        AsyncMock(return_value=SimpleNamespace(reference_model=None, reference_model_id="ml_1")),
    )
    path = tmp_path / "c.yaml"
    path.write_text(SPEC)
    config = _config()
    config.client.post = AsyncMock(return_value={"id": "cr_new"})

    await custom.create("ml_1", file=str(path), config=config)

    url = config.client.post.call_args.args[0]
    body = config.client.post.call_args.kwargs["body"]
    assert url == "/v2/projects/proj/configs"
    assert body["referenceModel"] == "projects/proj/models/ml_1"
    assert "referenceModelId" not in body
    assert body["customEngine"]["worker"]["image"]["digest"] == DIGEST


@pytest.mark.asyncio
async def test_create_reopens_the_editor_on_a_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        custom,
        "resolve_model_reference",
        AsyncMock(return_value=SimpleNamespace(reference_model=None, reference_model_id="ml_1")),
    )
    shown: List[str] = []

    def editor(text: str) -> str:
        shown.append(text)
        return SPEC

    monkeypatch.setattr(custom, "run_editor", editor)
    config = _config()
    config.client.post = AsyncMock(side_effect=[_bad_request("instance type unknown"), {"id": "cr_new"}])

    await custom.create("ml_1", file=None, config=config)

    assert config.client.post.await_count == 2
    assert shown[1].startswith("# ERROR: instance type unknown\n")


@pytest.mark.asyncio
async def test_create_unchanged_template_creates_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        custom,
        "resolve_model_reference",
        AsyncMock(return_value=SimpleNamespace(reference_model=None, reference_model_id="ml_1")),
    )
    monkeypatch.setattr(custom, "run_editor", _unchanged)
    config = _config()
    config.client.post = AsyncMock()

    await custom.create("ml_1", file=None, config=config)

    config.client.post.assert_not_awaited()


@pytest.mark.asyncio
async def test_edit_patches_the_config_with_the_edited_spec(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(custom, "run_editor", _debug_to_info)
    config = _config()
    config.client.get = AsyncMock(return_value=_api_config())
    config.client.patch = AsyncMock(return_value={"id": "cr_2"})

    await custom.edit("cr_1", file=None, config=config)

    assert config.client.patch.call_args.args[0] == "/v2/projects/proj/configs/cr_1"
    body = config.client.patch.call_args.kwargs["body"]
    assert body["customEngine"]["worker"]["env"] == {"LOG_LEVEL": "info"}
    assert body["id"] == "cr_1"
    assert body["referenceModel"] == "projects/proj/models/ml_1"


@pytest.mark.asyncio
async def test_edit_refuses_a_config_that_isnt_custom() -> None:
    config = _config()
    config.client.get = AsyncMock(return_value={"id": "cr_1", "description": "sglang"})
    config.client.patch = AsyncMock()

    with pytest.raises(Exception, match="doesn't run a custom engine"):
        await custom.edit("cr_1", file=None, config=config)
    config.client.patch.assert_not_awaited()


def test_config_detail_shows_custom_engine_fields() -> None:
    lines = _utils._custom_engine_fields(Config.construct(**_api_config()))  # pyright: ignore[reportPrivateUsage]
    assert ("Engine", "Custom (worker_direct)") in lines
    assert ("Max requests", "32") in lines
    assert ("Image", IMAGE) in lines
    assert ("GPUs", "2x h100-80gb") in lines
    assert ("Command", "/serve --port 8990 --flag 'two words'") in lines
    assert ("Env", "LOG_LEVEL=debug") in lines
    assert ("Memory", "64Gi") in lines


def test_config_detail_unchanged_for_other_configs() -> None:
    cfg = Config.construct(id="cr_1", projectId="proj", referenceModelId="ml_1", selectors=[], certifications=[])
    assert _utils._custom_engine_fields(cfg) == []  # pyright: ignore[reportPrivateUsage]
