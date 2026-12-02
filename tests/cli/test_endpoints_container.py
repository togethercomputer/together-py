from __future__ import annotations

import os
import json
from typing import Any, cast

import httpx
import pytest
from respx import MockRouter
from respx.models import Call

from tests.cli.utils import CliRunner

base_url = os.environ.get("TEST_API_BASE_URL", "http://127.0.0.1:4010")


def _endpoint_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": "ep_1",
        "projectId": "proj",
        "name": "my-project/fern",
        "trafficSplit": [],
        "deployments": [],
        "createdAt": "2026-01-01T00:00:00Z",
        "etag": "etag-1",
    }
    body.update(overrides)
    return body


def _deployment_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": "dep_new",
        "projectId": "proj",
        "endpointId": "ep_1",
        "name": "my-project/fern/fern-v2",
        "autoscaling": {"minReplicas": 1, "maxReplicas": 4},
        "createdAt": "2026-01-01T00:00:00Z",
        "status": {"state": "DEPLOYMENT_STATE_PENDING", "readyReplicas": 0, "message": "starting"},
    }
    body.update(overrides)
    return body


class TestDeployContainer:
    @pytest.mark.respx(base_url=base_url)
    def test_container_create_sends_container_and_no_model(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        respx_mock.post("/v2/projects/proj/endpoints").mock(return_value=httpx.Response(200, json=_endpoint_body()))
        create_route = respx_mock.post("/v2/projects/proj/endpoints/ep_1/deployments").mock(
            return_value=httpx.Response(200, json=_deployment_body())
        )

        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "fern",
                "--container",
                "fern-v2",
                "--deployment-name",
                "fern-v2",
                "--min-replicas",
                "1",
                "--max-replicas",
                "4",
                "--json",
            ]
        )

        assert result.exit_code == 0, result.output
        req = cast(Call, create_route.calls[0]).request
        body = json.loads(req.content.decode())
        assert body["container"] == "fern-v2"
        assert body["name"] == "fern-v2"
        assert body["autoscaling"] == {"minReplicas": 1, "maxReplicas": 4}
        assert "model" not in body and "config" not in body and "placement" not in body

    @pytest.mark.respx(base_url=base_url)
    def test_container_names_the_model_the_engine_serves(
        self, respx_mock: MockRouter, cli_runner: CliRunner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        respx_mock.post("/v2/projects/proj/endpoints").mock(return_value=httpx.Response(200, json=_endpoint_body()))
        respx_mock.post("/v2/projects/proj/endpoints/ep_1/deployments").mock(
            return_value=httpx.Response(200, json=_deployment_body())
        )

        async def _no_retrieve(*_args: Any, **_kwargs: Any) -> None:
            return None

        monkeypatch.setattr("together.lib.cli.api.endpoints.deploy.retrieve", _no_retrieve)
        result = cli_runner.invoke(
            ["endpoints", "deploy", "--project", "proj", "--endpoint", "fern", "--container", "fern-v2"]
        )

        assert result.exit_code == 0, result.output
        assert 'Requests reach the engine with model "fern-v2"; serve that name.' in result.output

    def test_container_refuses_a_model(self, cli_runner: CliRunner) -> None:
        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "fern",
                "--container",
                "fern-v2",
                "--model",
                "ml_1",
            ]
        )
        assert result.exit_code != 0
        assert "cannot be combined with a model" in result.output

    def test_container_refuses_a_config(self, cli_runner: CliRunner) -> None:
        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "fern",
                "--container",
                "fern-v2",
                "--config",
                "cr_1",
            ]
        )
        assert result.exit_code != 0
        assert "cannot be combined with --config" in result.output

    def test_model_or_container_required(self, cli_runner: CliRunner) -> None:
        # Non-interactive, so the missing model is an error rather than a prompt.
        result = cli_runner.invoke(
            ["--non-interactive", "endpoints", "deploy", "--project", "proj", "--endpoint", "fern"]
        )
        assert result.exit_code != 0
        assert "Pass a model to deploy, or --container" in result.output
