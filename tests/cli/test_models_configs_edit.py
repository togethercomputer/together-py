from __future__ import annotations

import os
import json
import stat
from typing import Any, List, cast
from pathlib import Path

import httpx
import pytest
from respx import MockRouter
from respx.models import Call

from tests.cli.utils import CliRunner
from together.lib.cli.api.models.configs.edit import (
    README_URL,
    ParamsError,
    parse_set,
    with_error,
    parse_params,
    command_lines,
    render_params,
)

base_url = os.environ.get("TEST_API_BASE_URL", "http://127.0.0.1:4010")

SGLANG = "PARAMETER_ENGINE_TYPE_SGLANG"
SMG = "PARAMETER_ENGINE_TYPE_SMG"


def _config(config_id: str = "cr_1", project: str = "proj_platform", **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": config_id,
        "projectId": project,
        "referenceModel": "projects/proj_platform/models/ml_1",
        "referenceModelId": "ml_1",
        "selectors": [],
        "certifications": [],
    }
    body.update(overrides)
    return body


@pytest.fixture(autouse=False)
def interactive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("together.lib.cli._session_is_interactive", lambda: True)


def _fake_editor(tmp_path: Path, *outputs: str) -> Path:
    """An $EDITOR that writes each of outputs in turn over the file it's given, and logs what it was shown."""
    for i, out in enumerate(outputs):
        (tmp_path / f"out{i}").write_text(out)
    script = tmp_path / "editor.sh"
    script.write_text(
        "#!/bin/sh\n"
        f'n=$(ls "{tmp_path}" | grep -c "^shown")\n'
        f'cp "$1" "{tmp_path}/shown$n"\n'
        f'cp "{tmp_path}/out$n" "$1"\n'
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


def _sent(route: Any) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(cast(Call, route.calls[0]).request.content))


class TestParse:
    def test_round_trip(self) -> None:
        params = {
            ("sglang", "mem_fraction_static"): "0.9",
            ("sglang", "enable_mixed_chunk"): "",
            ("smg", "policy"): "round_robin",
        }
        text = render_params("cr_1", "cr_root", params)
        assert README_URL in text
        assert "enable_mixed_chunk: true" in text
        assert parse_params(text) == params
        assert "\nvllm:" not in text, "an engine with no parameters gets no section"

    def test_no_parameters_starts_blank(self) -> None:
        text = render_params("cr_1", None, {})
        assert all(line.startswith("#") or not line for line in text.splitlines())
        assert parse_params(text) == {}

    def test_empty_file_is_no_parameters(self) -> None:
        assert parse_params("# nothing\nsglang:\nvllm: {}\n") == {}

    @pytest.mark.parametrize(
        "text, message",
        [
            ("tensorrt:\n  x: 1\n", "unknown engine"),
            ("mem_fraction_static: 0.9\n", "unknown engine 'mem_fraction_static'"),
            ("sglang:\n  enable_mixed_chunk: false\n", "turning a boolean off"),
            ("sglang:\n  context_length:\n", "no value"),
            ("sglang:\n  a: 1\n  a: 2\n", "line 3: a is set more than once"),
            ("sglang:\n  a: 1\nsglang:\n  b: 2\n", "sglang is set more than once"),
            ("sglang: 1\n", "expected `name: value` lines"),
            ("- sglang\n", "expected an engine section"),
            ("sglang:\n  a:\n    - 1\n", "expected a single value"),
            ("vllm:\n  pooler_config:\n    pooling_type: MEAN\n", "write a JSON object on one line"),
            ("sglang:\n  a: 1\n b: 2\n", "not valid YAML"),
        ],
    )
    def test_refuses(self, text: str, message: str) -> None:
        with pytest.raises(ParamsError, match=message):
            parse_params(text)

    def test_quoted_value_and_trailing_comment(self) -> None:
        assert parse_params("smg:\n  policy: 'cache_aware'  # default\n") == {("smg", "policy"): "cache_aware"}

    def test_values_keep_the_text_written(self) -> None:
        assert parse_params("sglang:\n  mem_fraction_static: 0.90\n  chunked_prefill_size: -1\n") == {
            ("sglang", "mem_fraction_static"): "0.90",
            ("sglang", "chunked_prefill_size"): "-1",
        }

    def test_json_object_reads_as_written(self) -> None:
        assert parse_params('vllm:\n  pooler_config: {"pooling_type": "MEAN",\n    "normalize": true}\n') == {
            ("vllm", "pooler_config"): '{"pooling_type": "MEAN", "normalize": true}',
        }

    @pytest.mark.parametrize(
        "value",
        ['{"pooling_type": "MEAN", "normalize": true}', "a: b", "x # y", "it's", "'quoted'", "[1]"],
    )
    def test_string_values_round_trip(self, value: str) -> None:
        params = {("vllm", "pooler_config"): value}
        assert parse_params(render_params("cr_1", None, params)) == params

    def test_json_object_is_written_unquoted(self) -> None:
        text = render_params("cr_1", None, {("vllm", "pooler_config"): '{"pooling_type": "MEAN"}'})
        assert '  pooler_config: {"pooling_type": "MEAN"}\n' in text

    def test_command_lines_indent_a_script(self) -> None:
        commands = [
            {
                "component": "engine",
                "command": ["bash", "-c", "set -e\nexec vllm serve /m\n", "bash"],
                "args": ["--served-model-name", "$(SERVED_MODEL_NAME)"],
            }
        ]
        assert command_lines(commands) == [
            "engine:",
            "  bash -c",
            "    set -e",
            "    exec vllm serve /m",
            "  bash --served-model-name $(SERVED_MODEL_NAME)",
        ]

    def test_current_command_is_a_comment(self) -> None:
        params = {("vllm", "gpu_memory_utilization"): "0.9"}
        text = render_params("cr_1", None, params, [{"component": "engine", "command": ["vllm", "serve"]}])
        assert "#   engine:\n#     vllm serve\n" in text
        assert parse_params(text) == params

    def test_set_keeps_other_parameters(self) -> None:
        base = {("sglang", "mem_fraction_static"): "0.9"}
        assert parse_set(["smg.policy=random", "sglang.enable_mixed_chunk"], base) == {
            ("sglang", "mem_fraction_static"): "0.9",
            ("smg", "policy"): "random",
            ("sglang", "enable_mixed_chunk"): "",
        }
        with pytest.raises(ParamsError, match="engine.name=value"):
            parse_set(["mem_fraction_static=0.9"], base)

    def test_with_error_replaces_the_previous_error(self) -> None:
        once = with_error("sglang:\n  a: 1\n", "first")
        twice = with_error(once, "second")
        assert twice == "# ERROR: second\n#\nsglang:\n  a: 1\n"


class TestEdit:
    @pytest.mark.respx(base_url=base_url)
    @pytest.mark.usefixtures("interactive")
    def test_editor_creates_a_new_config(self, respx_mock: MockRouter, cli_runner: CliRunner, tmp_path: Path) -> None:
        before = [{"component": "engine", "args": ["--mem-fraction-static", "0.85"]}]
        after = [{"component": "engine", "args": ["--mem-fraction-static", "0.9", "--enable-mixed-chunk"]}]
        respx_mock.get("/v2/projects/proj/configs/cr_1").mock(
            return_value=httpx.Response(200, json=_config(engineCommands=before))
        )
        create = respx_mock.post("/v2/projects/proj/configs").mock(
            return_value=httpx.Response(
                200, json=_config("cr_new", project="proj", baseConfig="cr_1", engineCommands=after)
            )
        )
        cli_runner.env["EDITOR"] = str(
            _fake_editor(tmp_path, "sglang:\n  mem_fraction_static: 0.9\n  enable_mixed_chunk: true\n")
        )
        cli_runner.env.pop("VISUAL", None)

        result = cli_runner.invoke(["models", "configs", "edit", "cr_1", "--no-json"])

        assert result.exit_code == 0, result.output
        assert _sent(create) == {
            "baseConfig": "cr_1",
            "engineParameters": [
                {"engineType": SGLANG, "name": "enable_mixed_chunk", "value": ""},
                {"engineType": SGLANG, "name": "mem_fraction_static", "value": "0.9"},
            ],
        }
        assert "cr_new" in result.output
        assert "new config in your project" in result.output
        assert "--mem-fraction-static 0.9 --enable-mixed-chunk" in result.output, "the rendered command is printed"
        shown = (tmp_path / "shown0").read_text()
        assert README_URL in shown
        assert "#     --mem-fraction-static 0.85\n" in shown, "the editor shows the command the engine runs now"

    @pytest.mark.respx(base_url=base_url, assert_all_called=False)
    @pytest.mark.usefixtures("interactive")
    def test_editor_shows_existing_parameters_and_unchanged_cancels(
        self, respx_mock: MockRouter, cli_runner: CliRunner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        respx_mock.get("/v2/projects/proj/configs/cr_mine").mock(
            return_value=httpx.Response(
                200,
                json=_config(
                    "cr_mine",
                    project="proj",
                    baseConfig="cr_root",
                    engineParameters=[{"engineType": SMG, "name": "policy", "value": "round_robin"}],
                ),
            )
        )
        create = respx_mock.post("/v2/projects/proj/configs")
        shown: List[str] = []

        def editor(text: str) -> str:
            shown.append(text)
            return text

        monkeypatch.setattr("together.lib.cli.api.models.configs.edit.run_editor", editor)

        result = cli_runner.invoke(["models", "configs", "edit", "cr_mine", "--no-json"])

        assert result.exit_code == 0, result.output
        assert "policy: round_robin" in shown[0]
        assert "cr_root" in shown[0]
        assert not create.called
        assert "No change" in result.output

    @pytest.mark.respx(base_url=base_url)
    @pytest.mark.usefixtures("interactive")
    def test_refused_value_reopens_the_editor_with_the_reason(
        self, respx_mock: MockRouter, cli_runner: CliRunner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        respx_mock.get("/v2/projects/proj/configs/cr_1").mock(return_value=httpx.Response(200, json=_config()))
        create = respx_mock.post("/v2/projects/proj/configs").mock(
            side_effect=[
                httpx.Response(
                    400,
                    json={
                        "code": "invalid_argument",
                        "message": "engine_parameters: sglang parameter mem_fraction_static: 0.99 is out of range [0.5, 0.95]",
                    },
                ),
                httpx.Response(200, json=_config("cr_mine", project="proj_platform")),
            ]
        )
        edits = iter(["sglang:\n  mem_fraction_static: 0.99\n", "sglang:\n  mem_fraction_static: 0.9\n"])
        shown: List[str] = []

        def editor(text: str) -> str:
            shown.append(text)
            return next(edits)

        monkeypatch.setattr("together.lib.cli.api.models.configs.edit.run_editor", editor)

        result = cli_runner.invoke(["models", "configs", "edit", "cr_1", "--no-json"])

        assert result.exit_code == 0, result.output
        assert len(create.calls) == 2
        assert shown[1].startswith(
            "# ERROR: engine_parameters: sglang parameter mem_fraction_static: 0.99 is out of range"
        )
        assert "mem_fraction_static: 0.99" in shown[1], "the reopened file keeps what was typed"
        assert "new config in your project" in result.output, (
            "deriving from a certified config makes a new config, even for its owner"
        )

    @pytest.mark.respx(base_url=base_url)
    def test_set_skips_the_editor_and_keeps_other_parameters(
        self, respx_mock: MockRouter, cli_runner: CliRunner
    ) -> None:
        respx_mock.get("/v2/projects/proj/configs/cr_mine").mock(
            return_value=httpx.Response(
                200,
                json=_config(
                    "cr_mine",
                    project="proj",
                    baseConfig="cr_root",
                    engineParameters=[{"engineType": SMG, "name": "policy", "value": "round_robin"}],
                ),
            )
        )
        create = respx_mock.post("/v2/projects/proj/configs").mock(
            return_value=httpx.Response(200, json=_config("cr_new", project="proj"))
        )

        result = cli_runner.invoke(
            ["models", "configs", "edit", "cr_mine", "--set", "sglang.context_length=16384", "--json"]
        )

        assert result.exit_code == 0, result.output
        assert _sent(create)["engineParameters"] == [
            {"engineType": SGLANG, "name": "context_length", "value": "16384"},
            {"engineType": SMG, "name": "policy", "value": "round_robin"},
        ]
        assert json.loads(result.output)["id"] == "cr_new"

    @pytest.mark.respx(base_url=base_url)
    def test_re_editing_a_derived_config_is_a_new_revision(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        respx_mock.get("/v2/projects/proj/configs/cr_mine").mock(
            return_value=httpx.Response(200, json=_config("cr_mine", project="proj", baseConfig="cr_root"))
        )
        respx_mock.post("/v2/projects/proj/configs").mock(
            return_value=httpx.Response(200, json=_config("cr_next", project="proj", baseConfig="cr_root"))
        )

        result = cli_runner.invoke(
            ["models", "configs", "edit", "cr_mine", "--set", "sglang.context_length=16384", "--no-json"]
        )

        assert result.exit_code == 0, result.output
        assert "new revision of cr_mine" in result.output

    @pytest.mark.respx(base_url=base_url, assert_all_called=False)
    def test_non_interactive_without_set_is_refused(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        respx_mock.get("/v2/projects/proj/configs/cr_1").mock(return_value=httpx.Response(200, json=_config()))
        create = respx_mock.post("/v2/projects/proj/configs")

        result = cli_runner.invoke(["models", "configs", "edit", "cr_1"])

        assert result.exit_code != 0
        assert "--set" in result.output
        assert not create.called
