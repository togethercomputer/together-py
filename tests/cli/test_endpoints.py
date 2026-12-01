from __future__ import annotations

import os
import json
from typing import Any, cast
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from respx import MockRouter
from respx.models import Call

from tests.cli.utils import CliRunner

base_url = os.environ.get("TEST_API_BASE_URL", "http://127.0.0.1:4010")


def _endpoint_body(endpoint_id: str = "ep_1", name: str = "my-project/my-endpoint", **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": endpoint_id,
        "projectId": "proj",
        "name": name,
        "createdAt": "2026-01-01T00:00:00Z",
        "updatedAt": "2026-01-01T00:00:00Z",
        "visibility": "VISIBILITY_PRIVATE",
        "endpointType": "ENDPOINT_TYPE_DEDICATED",
        "etag": "etag-1",
        "trafficSplit": [],
        "deployments": [],
    }
    body.update(overrides)
    return body


def _deployment_body(
    deployment_id: str = "dep_1",
    name: str = "my-dep",
    **overrides: Any,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": deployment_id,
        "projectId": "proj",
        "endpointId": "ep_1",
        "name": name,
        "modelId": "ml_1",
        "configId": "cr_1",
        "autoscaling": {"minReplicas": 1, "maxReplicas": 1},
        "createdAt": "2026-01-01T00:00:00Z",
        "status": {
            "state": "DEPLOYMENT_STATE_READY",
            "readyReplicas": 1,
            "message": "ready",
        },
    }
    body.update(overrides)
    return body


def _model_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": "ml_1",
        "projectId": "proj",
        "organizationId": "org-1",
        "name": "my-project/my-model",
        "baseModelId": "ml_base",
        "visibility": "VISIBILITY_PRIVATE",
        "weights": {"architecture": "llama", "type": "WEIGHTS_TYPE_DEFAULT"},
    }
    body.update(overrides)
    return body


def _config_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": "cr_1",
        "projectId": "proj",
        "referenceModel": "projects/proj/models/ml_1",
        "referenceModelId": "ml_1",
        "selectors": [
            {"key": "accelerator_count", "value": "1"},
            {"key": "accelerator_type", "value": "nvidia-h100-80gb"},
        ],
        "certifications": [],
    }
    body.update(overrides)
    return body


def _hardware_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": "it_h100",
        "name": "1xnvidia-h100-80gb",
        "description": "1x NVIDIA H100 80GB",
        "gpuCount": 1,
        "gpuMemoryGib": 80,
        "gpuType": "NVIDIA-H100-80GB-HBM3",
        "priceCentsPerHour": 2400,
        "regions": [],
    }
    body.update(overrides)
    return body


def _mock_hardware_catalog(respx_mock: MockRouter) -> None:
    # Tests override TOGETHER_BASE_URL, so the SDK hits the relative public path.
    respx_mock.get("/v2/public/inference-instance-types").mock(
        return_value=httpx.Response(
            200,
            json={"object": "list", "data": [_hardware_body()], "next_cursor": None},
        )
    )


def _whoami_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "type": "project_api_key",
        "api_key": {"id": "key-1"},
        "organization": {"id": "org-1", "name": "Acme"},
        "project": {"id": "proj", "name": "My Project", "slug": "my-project"},
    }
    body.update(overrides)
    return body


def _event_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": "evt_1",
        "createdAt": "2026-01-01T00:00:00Z",
        "endpointId": "ep_1",
        "level": "LEVEL_INFO",
        "source": "endpoint-controller",
        "sourceKind": "SOURCE_KIND_ENDPOINT",
        "type": "endpoint.updated",
        "message": "Endpoint updated",
    }
    body.update(overrides)
    return body


def _mock_model_and_config(respx_mock: MockRouter) -> None:
    respx_mock.get("/v2/projects/proj/models/ml_1").mock(return_value=httpx.Response(200, json=_model_body()))
    respx_mock.get("/v2/projects/proj/configs").mock(
        return_value=httpx.Response(
            200,
            json={"object": "list", "data": [_config_body()], "next_cursor": None},
        )
    )


class TestBetaEndpointsDeploy:
    @pytest.mark.parametrize("model_revision", ["rev_in_path", "rev_from_flag"])
    def test_deploy_rejects_model_path_and_revision_flag(
        self,
        cli_runner: CliRunner,
        model_revision: str,
    ) -> None:
        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "ep_1",
                "--model",
                "projects/proj/models/ml_1/revisions/rev_in_path",
                "--model-revision",
                model_revision,
                "--config",
                "cr_1",
                "--json",
            ]
        )

        assert result.exit_code != 0
        assert "Do not pass --model-revision when --model already includes a revision" in result.output

    @pytest.mark.usefixtures("plain_cli_help")
    @pytest.mark.parametrize(
        ("argv", "example"),
        [
            (["endpoints", "deploy", "--help"], "tg endpoints deploy"),
            (["models", "deploy", "--help"], "tg models deploy"),
        ],
    )
    def test_deploy_help_omits_scale_to_zero_window(self, argv: list[str], example: str, cli_runner: CliRunner) -> None:
        result = cli_runner.invoke(argv)

        output = " ".join(result.output.split())
        assert result.exit_code == 0
        assert "--scale-up-window" in output
        assert "--scale-down-window" in output
        assert "--inactive-timeout" in output
        assert "--max-concurrent-requests-per-replica" in output
        assert "--placement.hipaa" in output
        assert "--scale-to-zero-window" not in output
        assert "--enable-lora" not in output
        assert example in output

    @pytest.mark.usefixtures("plain_cli_help")
    def test_models_deploy_help_matches_endpoints_deploy(self, cli_runner: CliRunner) -> None:
        endpoints = cli_runner.invoke(["endpoints", "deploy", "--help"])
        models = cli_runner.invoke(["models", "deploy", "--help"])

        assert endpoints.exit_code == 0, endpoints.output
        assert models.exit_code == 0, models.output
        assert models.output == endpoints.output.replace("tg endpoints deploy", "tg models deploy")

    @pytest.mark.usefixtures("plain_cli_help")
    def test_models_help_lists_deploy_alias(self, cli_runner: CliRunner) -> None:
        result = cli_runner.invoke(["models", "--help"])

        output = " ".join(result.output.split())
        assert result.exit_code == 0, result.output
        assert "Create a deployment on a new or existing endpoint" in output
        assert "tg models deploy" in output

    def test_deploy_rejects_scale_to_zero_window(self, cli_runner: CliRunner) -> None:
        result = cli_runner.invoke(["endpoints", "deploy", "--scale-to-zero-window"])

        assert result.exit_code != 0
        assert "Unknown option" in result.output
        assert "--scale-to-zero-window" in result.output

    def test_deploy_rejects_placement_profile_with_inline_options(self, cli_runner: CliRunner) -> None:
        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "ml_1",
                "--project",
                "proj",
                "--endpoint",
                "ep_1",
                "--placement",
                "pp_1",
                "--placement.hipaa",
                "--json",
            ]
        )

        assert result.exit_code != 0
        assert "Use either --placement or inline placement options" in result.output

    @pytest.mark.respx(base_url=base_url)
    def test_deploy_ignores_leftover_scale_to_zero_window(
        self,
        respx_mock: MockRouter,
        cli_runner: CliRunner,
    ) -> None:
        _mock_model_and_config(respx_mock)
        respx_mock.get("/v2/projects/proj/endpoints/ep_1").mock(return_value=httpx.Response(200, json=_endpoint_body()))
        create_deployment_route = respx_mock.post("/v2/projects/proj/endpoints/ep_1/deployments").mock(
            return_value=httpx.Response(200, json=_deployment_body())
        )

        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "ep_1",
                "--model",
                "ml_1",
                "--config",
                "cr_1",
                "--deployment-name",
                "my-dep",
                "--scale-to-zero-window",
                "300s",
                "--json",
            ]
        )

        assert result.exit_code == 0, result.output
        deployment_body = json.loads(cast(Call, create_deployment_route.calls[0]).request.content.decode())
        assert "scaleToZeroWindow" not in deployment_body.get("autoscaling", {})
        assert "scale_to_zero_window" not in deployment_body.get("autoscaling", {})

    @pytest.mark.respx(base_url=base_url)
    def test_deploy_creates_endpoint_deployment_and_traffic_split(
        self,
        respx_mock: MockRouter,
        cli_runner: CliRunner,
    ) -> None:
        _mock_model_and_config(respx_mock)
        create_endpoint_route = respx_mock.post("/v2/projects/proj/endpoints").mock(
            return_value=httpx.Response(200, json=_endpoint_body())
        )
        create_deployment_route = respx_mock.post("/v2/projects/proj/endpoints/ep_1/deployments").mock(
            return_value=httpx.Response(200, json=_deployment_body())
        )
        update_endpoint_route = respx_mock.patch("/v2/projects/proj/endpoints/ep_1").mock(
            return_value=httpx.Response(
                200,
                json=_endpoint_body(
                    trafficSplit=[{"deploymentId": "dep_1", "weight": 1}],
                    deployments=[
                        {
                            "id": "dep_1",
                            "name": "my-dep",
                            "model": "projects/proj/models/ml_1/revisions/latest",
                            "modelId": "ml_1",
                            "hardware": "1x-h100",
                            "estimatedEffectiveTrafficShare": 1,
                            "state": "DEPLOYMENT_STATE_READY",
                            "readyReplicas": 1,
                            "desiredReplicas": 1,
                            "createdAt": "2026-01-01T00:00:00Z",
                            "autoscaling": {"minReplicas": 1, "maxReplicas": 1},
                        }
                    ],
                ),
            )
        )

        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "fresh-endpoint",
                "--model",
                "ml_1",
                "--config",
                "cr_1",
                "--deployment-name",
                "my-dep",
                "--inactive-timeout",
                "30",
                "--max-concurrent-requests-per-replica",
                "16",
                "--traffic-weight",
                "1",
                "--json",
            ]
        )

        assert result.exit_code == 0, result.output
        assert create_endpoint_route.call_count == 1
        deployment_body = json.loads(cast(Call, create_deployment_route.calls[0]).request.content.decode())
        assert deployment_body["name"] == "my-dep"
        assert deployment_body["model"] == "projects/proj/models/ml_1"
        assert deployment_body["config"] == "projects/proj/configs/cr_1"
        assert deployment_body["autoscaling"] == {"minReplicas": 1, "maxReplicas": 1}
        assert deployment_body["inactiveTimeout"] == 30
        assert deployment_body["maxConcurrentRequestsPerReplica"] == "16"
        update_body = json.loads(cast(Call, update_endpoint_route.calls[0]).request.content.decode())
        assert update_body["trafficSplit"] == [{"deploymentId": "dep_1", "weight": 1.0}]

    @pytest.mark.respx(base_url=base_url)
    def test_deploy_sends_ip_allowlist_when_creating_endpoint(
        self, respx_mock: MockRouter, cli_runner: CliRunner
    ) -> None:
        _mock_model_and_config(respx_mock)
        create_endpoint_route = respx_mock.post("/v2/projects/proj/endpoints").mock(
            return_value=httpx.Response(200, json=_endpoint_body())
        )
        respx_mock.post("/v2/projects/proj/endpoints/ep_1/deployments").mock(
            return_value=httpx.Response(200, json=_deployment_body())
        )

        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "fresh-endpoint",
                "--model",
                "ml_1",
                "--config",
                "cr_1",
                "--deployment-name",
                "my-dep",
                "--ip-allowlist",
                "203.0.113.7,10.0.0.0/24",
                "--json",
            ]
        )

        assert result.exit_code == 0, result.output
        create_body = json.loads(cast(Call, create_endpoint_route.calls[0]).request.content.decode())
        assert create_body["ipAllowlist"] == {"cidrs": ["203.0.113.7", "10.0.0.0/24"]}

    @pytest.mark.respx(base_url=base_url)
    def test_deploy_updates_ip_allowlist_on_existing_endpoint_after_deployment(
        self, respx_mock: MockRouter, cli_runner: CliRunner
    ) -> None:
        _mock_model_and_config(respx_mock)
        respx_mock.get("/v2/projects/proj/endpoints/ep_1").mock(return_value=httpx.Response(200, json=_endpoint_body()))
        respx_mock.post("/v2/projects/proj/endpoints/ep_1/deployments").mock(
            return_value=httpx.Response(200, json=_deployment_body())
        )
        update_endpoint_route = respx_mock.patch("/v2/projects/proj/endpoints/ep_1").mock(
            return_value=httpx.Response(200, json=_endpoint_body(ipAllowlist={"cidrs": ["203.0.113.7/32"]}))
        )

        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "ep_1",
                "--model",
                "ml_1",
                "--config",
                "cr_1",
                "--deployment-name",
                "my-dep",
                "--ip-allowlist",
                "203.0.113.7",
                "--json",
            ]
        )

        assert result.exit_code == 0, result.output
        update_body = json.loads(cast(Call, update_endpoint_route.calls[0]).request.content.decode())
        assert update_body == {"etag": "etag-1", "ipAllowlist": {"cidrs": ["203.0.113.7"]}}
        calls = [(c.request.method, c.request.url.path) for c in cast(list[Call], respx_mock.calls)]
        assert calls.index(("PATCH", "/v2/projects/proj/endpoints/ep_1")) > calls.index(
            ("POST", "/v2/projects/proj/endpoints/ep_1/deployments")
        )

    @pytest.mark.respx(base_url=base_url)
    def test_deploy_sends_hipaa_compliance_policy(
        self,
        respx_mock: MockRouter,
        cli_runner: CliRunner,
    ) -> None:
        _mock_model_and_config(respx_mock)
        respx_mock.get("/v2/projects/proj/endpoints/ep_1").mock(return_value=httpx.Response(200, json=_endpoint_body()))
        create_deployment_route = respx_mock.post("/v2/projects/proj/endpoints/ep_1/deployments").mock(
            return_value=httpx.Response(200, json=_deployment_body())
        )

        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "ep_1",
                "--model",
                "ml_1",
                "--config",
                "cr_1",
                "--deployment-name",
                "my-dep",
                "--placement.regions",
                "us-east-1,us-west-2",
                "--placement.constraint",
                "required",
                "--placement.hipaa",
                "--json",
            ]
        )

        assert result.exit_code == 0, result.output
        deployment_body = json.loads(cast(Call, create_deployment_route.calls[0]).request.content.decode())
        assert deployment_body["placement"] == {
            "inline": {
                "regions": ["us-east-1", "us-west-2"],
                "constraint": "ENFORCEMENT_REQUIRED",
                "compliancePolicy": {"hipaa": True},
            }
        }

    @pytest.mark.respx(base_url=base_url)
    def test_deploy_preview_shows_gpu_and_estimated_price_before_project_confirm(
        self,
        respx_mock: MockRouter,
        cli_runner: CliRunner,
    ) -> None:
        # Interactive project confirm only runs when --project / env are omitted.
        cli_runner.env.pop("TOGETHER_PROJECT_ID", None)
        _mock_model_and_config(respx_mock)
        _mock_hardware_catalog(respx_mock)
        respx_mock.get("/v3/whoami").mock(return_value=httpx.Response(200, json=_whoami_body()))

        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--endpoint",
                "fresh-endpoint",
                "--model",
                "ml_1",
                "--config",
                "cr_1",
                "--deployment-name",
                "my-dep",
                "--min-replicas",
                "1",
                "--max-replicas",
                "2",
                "--non-interactive",
            ]
        )

        # Non-interactive mode without an explicit project aborts at confirm —
        # after the deploy preview has already shown GPU + estimated price.
        # Collapse Rich line-wrap whitespace so phrase checks stay stable.
        output = " ".join(result.output.split())
        assert result.exit_code != 0
        assert "Deploy" in output
        assert "preview" in output
        assert "projects/proj/models/ml_1" in output
        assert "projects/proj/configs/cr_1" in output
        assert "This deployment will utilize 1x H100" in output
        assert "estimated to cost approximately" in output
        assert "$24.00/hr - $48.00/hr" in output
        assert "Project argument is required" in output
        assert not any(call.request.method == "POST" for call in cast(list[Call], respx_mock.calls))

    @pytest.mark.respx(base_url=base_url)
    @pytest.mark.parametrize("group", ["endpoints", "models"])
    def test_deploy_onto_existing_endpoint(self, group: str, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        _mock_model_and_config(respx_mock)
        respx_mock.get("/v2/projects/proj/endpoints/ep_1").mock(return_value=httpx.Response(200, json=_endpoint_body()))
        create_deployment_route = respx_mock.post("/v2/projects/proj/endpoints/ep_1/deployments").mock(
            return_value=httpx.Response(200, json=_deployment_body())
        )

        result = cli_runner.invoke(
            [
                group,
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "ep_1",
                "--model",
                "ml_1",
                "--config",
                "cr_1",
                "--deployment-name",
                "my-dep",
                "--json",
            ]
        )

        assert result.exit_code == 0, result.output
        assert create_deployment_route.call_count == 1

    @pytest.mark.respx(base_url=base_url)
    def test_deploy_selects_explicit_config_when_model_has_multiple(
        self, respx_mock: MockRouter, cli_runner: CliRunner
    ) -> None:
        respx_mock.get("/v2/projects/proj/models/ml_1").mock(return_value=httpx.Response(200, json=_model_body()))
        respx_mock.get("/v2/projects/proj/configs").mock(
            return_value=httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        _config_body(id="cr_disabled"),
                        _config_body(id="cr_1"),
                    ],
                    "next_cursor": None,
                },
            )
        )
        respx_mock.get("/v2/projects/proj/endpoints/ep_1").mock(return_value=httpx.Response(200, json=_endpoint_body()))
        create_deployment_route = respx_mock.post("/v2/projects/proj/endpoints/ep_1/deployments").mock(
            return_value=httpx.Response(200, json=_deployment_body())
        )

        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "ep_1",
                "--model",
                "ml_1",
                "--config",
                "cr_1",
                "--deployment-name",
                "my-dep",
                "--json",
            ]
        )

        assert result.exit_code == 0, result.output
        deployment_body = json.loads(cast(Call, create_deployment_route.calls[0]).request.content.decode())
        assert deployment_body["config"] == "projects/proj/configs/cr_1"

    @pytest.mark.respx(base_url=base_url)
    def test_deploy_accepts_active_sessions_scaling_metric(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        _mock_model_and_config(respx_mock)
        respx_mock.get("/v2/projects/proj/endpoints/ep_1").mock(return_value=httpx.Response(200, json=_endpoint_body()))
        create_deployment_route = respx_mock.post("/v2/projects/proj/endpoints/ep_1/deployments").mock(
            return_value=httpx.Response(200, json=_deployment_body())
        )

        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "ep_1",
                "--model",
                "ml_1",
                "--config",
                "cr_1",
                "--deployment-name",
                "my-dep",
                "--scaling-metric",
                "active_sessions",
                "--scaling-target",
                "25",
                "--json",
            ]
        )

        assert result.exit_code == 0, result.output
        deployment_body = json.loads(cast(Call, create_deployment_route.calls[0]).request.content.decode())
        assert deployment_body["autoscaling"]["scalingMetrics"] == [
            {
                "name": "active_sessions",
                "type": "METRIC_TARGET_TYPE_VALUE",
                "target": 25.0,
            }
        ]

    @pytest.mark.respx(base_url=base_url)
    def test_deploy_reuses_endpoint_when_name_already_exists(
        self, respx_mock: MockRouter, cli_runner: CliRunner
    ) -> None:
        _mock_model_and_config(respx_mock)
        respx_mock.post("/v2/projects/proj/endpoints").mock(
            return_value=httpx.Response(
                409,
                json={
                    "code": 6,
                    "message": "Already Exists",
                    "details": [
                        {
                            "@type": "type.googleapis.com/common.errors.v1.ProblemDetail",
                            "type": "https://api.together.ai/problems/already-exists",
                            "title": "Already Exists",
                            "status": 409,
                            "detail": "Already Exists",
                        }
                    ],
                },
            )
        )
        respx_mock.get("/v3/whoami").mock(return_value=httpx.Response(200, json=_whoami_body()))
        list_route = respx_mock.get("/v2/projects/proj/endpoints").mock(
            return_value=httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [_endpoint_body(name="my-project/test")],
                    "next_cursor": None,
                },
            )
        )
        create_deployment_route = respx_mock.post("/v2/projects/proj/endpoints/ep_1/deployments").mock(
            return_value=httpx.Response(200, json=_deployment_body())
        )

        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "test",
                "--model",
                "ml_1",
                "--config",
                "cr_1",
                "--deployment-name",
                "my-dep",
                "--json",
            ]
        )

        assert result.exit_code == 0, result.output
        assert create_deployment_route.call_count == 1
        assert "filter=name%3D%22test%22" in str(cast(Call, list_route.calls[0]).request.url)


def _adapter_model_body(**overrides: Any) -> dict[str, Any]:
    return _model_body(
        id="ml_adapter",
        name="my-project/my-adapter",
        baseModelId="ml_base",
        baseModel="projects/proj/models/ml_base",
        weights={"architecture": "llama", "type": "WEIGHTS_TYPE_ADAPTER"},
        **overrides,
    )


def _base_model_body(**overrides: Any) -> dict[str, Any]:
    return _model_body(
        id="ml_base",
        name="my-project/base-model",
        baseModelId=None,
        weights={"architecture": "llama", "type": "WEIGHTS_TYPE_DEFAULT"},
        **overrides,
    )


def _lora_config_body(config_id: str = "cr_lora", mode: str = "fixed", **overrides: Any) -> dict[str, Any]:
    return _config_body(
        id=config_id,
        referenceModel="projects/proj/models/ml_base",
        referenceModelId="ml_base",
        selectors=[
            {"key": "accelerator_count", "value": "1"},
            {"key": "accelerator_type", "value": "nvidia-h100-80gb"},
            {"key": "adapter_mode", "value": mode},
        ],
        **overrides,
    )


def _adapter_entry_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "adapterModelId": "ml_adapter",
        "desiredRevisionId": "rv_adapter",
        "etag": "etag-adapter",
        "perCluster": [],
    }
    body.update(overrides)
    return body


def _mock_adapter_models(respx_mock: MockRouter) -> None:
    respx_mock.get("/v2/projects/proj/models/ml_adapter").mock(
        return_value=httpx.Response(200, json=_adapter_model_body())
    )
    respx_mock.get("/v2/projects/proj/models/ml_base").mock(return_value=httpx.Response(200, json=_base_model_body()))


class TestBetaEndpointsDeployAdapter:
    @pytest.mark.respx(base_url=base_url)
    def test_deploy_adapter_requires_merge_or_attach_adapter(
        self, respx_mock: MockRouter, cli_runner: CliRunner
    ) -> None:
        respx_mock.get("/v2/projects/proj/models/ml_adapter").mock(
            return_value=httpx.Response(200, json=_adapter_model_body())
        )

        result = cli_runner.invoke(
            ["endpoints", "deploy", "--project", "proj", "--endpoint", "ep_1", "--model", "ml_adapter"]
        )

        assert result.exit_code != 0
        assert result.output.index("--attach-adapter") < result.output.index("--merge")
        assert "is a LoRA adapter" in result.output
        assert not any(call.request.method == "POST" for call in cast(list[Call], respx_mock.calls))

    def test_deploy_rejects_merge_with_attach_adapter(self, cli_runner: CliRunner) -> None:
        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "ep_1",
                "--model",
                "ml_adapter",
                "--merge",
                "--attach-adapter",
            ]
        )

        assert result.exit_code != 0
        assert "not both" in result.output

    @pytest.mark.respx(base_url=base_url)
    @pytest.mark.parametrize("flag", ["--merge", "--attach-adapter"])
    def test_deploy_rejects_adapter_flags_for_non_adapter_model(
        self, flag: str, respx_mock: MockRouter, cli_runner: CliRunner
    ) -> None:
        respx_mock.get("/v2/projects/proj/models/ml_1").mock(return_value=httpx.Response(200, json=_model_body()))

        result = cli_runner.invoke(
            ["endpoints", "deploy", "--project", "proj", "--endpoint", "ep_1", "--model", "ml_1", flag]
        )

        assert result.exit_code != 0
        assert "is not an adapter" in " ".join(result.output.split())

    @pytest.mark.respx(base_url=base_url)
    def test_deploy_attaches_adapter_to_existing_lora_deployment(
        self, respx_mock: MockRouter, cli_runner: CliRunner
    ) -> None:
        _mock_adapter_models(respx_mock)
        respx_mock.get("/v2/projects/proj/configs").mock(
            return_value=httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [_lora_config_body(), _lora_config_body("cr_disabled", "disabled")],
                    "next_cursor": None,
                },
            )
        )
        respx_mock.get("/v2/projects/proj/endpoints/ep_1").mock(return_value=httpx.Response(200, json=_endpoint_body()))
        respx_mock.get("/v2/projects/proj/endpoints/ep_1/deployments").mock(
            return_value=httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        _deployment_body(
                            id="dep_shadow",
                            name="shadow",
                            model="projects/proj/models/ml_base/revisions/rv_base",
                            modelId="ml_base",
                            config="projects/proj/configs/cr_lora",
                            configId="cr_lora",
                            trafficMode="TRAFFIC_MODE_SHADOW",
                        ),
                        _deployment_body(
                            id="dep_other",
                            name="other-model",
                            model="projects/proj/models/ml_other/revisions/rv_other",
                            modelId="ml_other",
                            config="projects/proj/configs/cr_lora",
                            configId="cr_lora",
                            trafficMode="TRAFFIC_MODE_LIVE",
                        ),
                        _deployment_body(
                            id="dep_live",
                            name="my-project/my-endpoint/live",
                            model="projects/proj/models/ml_base/revisions/rv_base",
                            modelId="ml_base",
                            config="projects/proj/configs/cr_lora",
                            configId="cr_lora",
                            trafficMode="TRAFFIC_MODE_LIVE",
                            status={
                                "state": "DEPLOYMENT_STATE_PROVISIONING",
                                "readyReplicas": 0,
                                "message": "starting",
                            },
                        ),
                    ],
                    "next_cursor": None,
                },
            )
        )
        attach_route = respx_mock.post("/v2/projects/proj/endpoints/ep_1/deployments/dep_live/adapters").mock(
            return_value=httpx.Response(200, json=_adapter_entry_body())
        )

        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "ep_1",
                "--model",
                "ml_adapter",
                "--attach-adapter",
                "--json",
            ]
        )

        assert result.exit_code == 0, result.output
        assert attach_route.call_count == 1
        attach_body = json.loads(cast(Call, attach_route.calls[0]).request.content.decode())
        assert attach_body == {"adapterModelId": "ml_adapter"}
        assert not any(
            call.request.method == "POST" and call.request.url.path.endswith("/v1/deployments")
            for call in cast(list[Call], respx_mock.calls)
        )
        payload = json.loads(result.output)
        assert payload["adapter"]["adapterModelId"] == "ml_adapter"
        assert payload["deployment"]["id"] == "dep_live"

    @pytest.mark.respx(base_url=base_url)
    def test_deploy_creates_base_deployment_then_attaches_adapter(
        self, respx_mock: MockRouter, cli_runner: CliRunner
    ) -> None:
        _mock_adapter_models(respx_mock)
        respx_mock.get("/v2/projects/proj/configs").mock(
            return_value=httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [_lora_config_body("cr_disabled", "disabled"), _lora_config_body(mode="dynamic")],
                    "next_cursor": None,
                },
            )
        )
        respx_mock.get("/v2/projects/proj/endpoints/ep_1").mock(return_value=httpx.Response(200, json=_endpoint_body()))
        respx_mock.get("/v2/projects/proj/endpoints/ep_1/deployments").mock(
            return_value=httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        _deployment_body(
                            model="projects/proj/models/ml_base/revisions/rv_base",
                            modelId="ml_base",
                            config="projects/proj/configs/cr_disabled",
                            configId="cr_disabled",
                            trafficMode="TRAFFIC_MODE_LIVE",
                        )
                    ],
                    "next_cursor": None,
                },
            )
        )
        create_deployment_route = respx_mock.post("/v2/projects/proj/endpoints/ep_1/deployments").mock(
            return_value=httpx.Response(
                200,
                json=_deployment_body(
                    model="projects/proj/models/ml_base",
                    modelId="ml_base",
                    config="projects/proj/configs/cr_lora",
                    configId="cr_lora",
                    etag="etag-new",
                ),
            )
        )
        attach_route = respx_mock.post("/v2/projects/proj/endpoints/ep_1/deployments/dep_1/adapters").mock(
            return_value=httpx.Response(200, json=_adapter_entry_body(desiredRevisionId="rv_pin"))
        )
        update_endpoint_route = respx_mock.patch("/v2/projects/proj/endpoints/ep_1").mock(
            return_value=httpx.Response(200, json=_endpoint_body())
        )

        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "ep_1",
                "--model",
                "projects/proj/models/ml_adapter/revisions/rv_pin",
                "--attach-adapter",
                "--deployment-name",
                "base-dep",
                "--traffic-weight",
                "1",
                "--json",
            ]
        )

        assert result.exit_code == 0, result.output
        deployment_body = json.loads(cast(Call, create_deployment_route.calls[0]).request.content.decode())
        assert deployment_body["name"] == "base-dep"
        assert deployment_body["model"] == "projects/proj/models/ml_base"
        assert deployment_body["config"] == "projects/proj/configs/cr_lora"
        attach_body = json.loads(cast(Call, attach_route.calls[0]).request.content.decode())
        assert attach_body["adapterModelId"] == "ml_adapter"
        assert attach_body["adapterRevisionId"] == "rv_pin"
        update_body = json.loads(cast(Call, update_endpoint_route.calls[0]).request.content.decode())
        assert update_body["trafficSplit"] == [{"deploymentId": "dep_1", "weight": 1.0}]

    @pytest.mark.respx(base_url=base_url)
    def test_deploy_adapter_uses_named_existing_deployment(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        _mock_adapter_models(respx_mock)
        respx_mock.get("/v2/projects/proj/configs").mock(
            return_value=httpx.Response(
                200,
                json={"object": "list", "data": [_lora_config_body()], "next_cursor": None},
            )
        )
        respx_mock.get("/v2/projects/proj/endpoints/ep_1").mock(return_value=httpx.Response(200, json=_endpoint_body()))
        lora_deployment: dict[str, Any] = {
            "model": "projects/proj/models/ml_base/revisions/rv_base",
            "modelId": "ml_base",
            "config": "projects/proj/configs/cr_lora",
            "configId": "cr_lora",
            "trafficMode": "TRAFFIC_MODE_LIVE",
        }
        stopped_lora_deployment: dict[str, Any] = {
            **lora_deployment,
            "status": {"state": "DEPLOYMENT_STATE_STOPPED"},
        }
        respx_mock.get("/v2/projects/proj/endpoints/ep_1/deployments").mock(
            return_value=httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        _deployment_body(id="dep_preferred", name="preferred", **lora_deployment),
                        _deployment_body(
                            id="dep_named",
                            name="my-project/my-endpoint/base-dep",
                            **stopped_lora_deployment,
                        ),
                    ],
                    "next_cursor": None,
                },
            )
        )
        attach_route = respx_mock.post("/v2/projects/proj/endpoints/ep_1/deployments/dep_named/adapters").mock(
            return_value=httpx.Response(200, json=_adapter_entry_body())
        )

        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "ep_1",
                "--model",
                "ml_adapter",
                "--attach-adapter",
                "--deployment-name",
                "base-dep",
                "--json",
            ]
        )

        assert result.exit_code == 0, result.output
        assert attach_route.call_count == 1
        assert not any(
            call.request.method == "POST" and call.request.url.path.endswith("/v1/deployments")
            for call in cast(list[Call], respx_mock.calls)
        )
        assert json.loads(result.output)["deployment"]["id"] == "dep_named"

    @pytest.mark.respx(base_url=base_url)
    def test_deploy_adapter_attaches_to_named_deployment_without_validating_config(
        self, respx_mock: MockRouter, cli_runner: CliRunner
    ) -> None:
        _mock_adapter_models(respx_mock)
        respx_mock.get("/v2/projects/proj/configs").mock(
            return_value=httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [_lora_config_body(), _lora_config_body("cr_disabled", "disabled")],
                    "next_cursor": None,
                },
            )
        )
        respx_mock.get("/v2/projects/proj/endpoints/ep_1").mock(return_value=httpx.Response(200, json=_endpoint_body()))
        respx_mock.get("/v2/projects/proj/endpoints/ep_1/deployments").mock(
            return_value=httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        _deployment_body(
                            name="base-dep",
                            model="projects/proj/models/ml_base/revisions/rv_base",
                            modelId="ml_base",
                            config="projects/proj/configs/cr_disabled",
                            configId="cr_disabled",
                        )
                    ],
                    "next_cursor": None,
                },
            )
        )
        attach_route = respx_mock.post("/v2/projects/proj/endpoints/ep_1/deployments/dep_1/adapters").mock(
            return_value=httpx.Response(
                400,
                json={"error": {"message": "deployment does not serve adapters", "type": "invalid_request_error"}},
            )
        )

        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "ep_1",
                "--model",
                "ml_adapter",
                "--attach-adapter",
                "--deployment-name",
                "base-dep",
                "--json",
            ]
        )

        assert result.exit_code != 0
        assert attach_route.call_count == 1
        assert "deployment does not serve adapters" in result.output
        assert not any(
            call.request.method == "POST" and call.request.url.path.endswith("/v1/deployments")
            for call in cast(list[Call], respx_mock.calls)
        )
        assert not any(call.request.method == "DELETE" for call in cast(list[Call], respx_mock.calls))

    @pytest.mark.respx(base_url=base_url)
    def test_deploy_adapter_with_merge_creates_new_deployment(
        self, respx_mock: MockRouter, cli_runner: CliRunner
    ) -> None:
        respx_mock.get("/v2/projects/proj/models/ml_adapter").mock(
            return_value=httpx.Response(200, json=_adapter_model_body())
        )
        respx_mock.get("/v2/projects/proj/configs").mock(
            return_value=httpx.Response(
                200,
                json={"object": "list", "data": [_lora_config_body("cr_merged", "disabled")], "next_cursor": None},
            )
        )
        respx_mock.get("/v2/projects/proj/endpoints/ep_1").mock(return_value=httpx.Response(200, json=_endpoint_body()))
        create_deployment_route = respx_mock.post("/v2/projects/proj/endpoints/ep_1/deployments").mock(
            return_value=httpx.Response(200, json=_deployment_body())
        )

        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "ep_1",
                "--model",
                "ml_adapter",
                "--merge",
                "--json",
            ]
        )

        assert result.exit_code == 0, result.output
        assert create_deployment_route.call_count == 1
        deployment_body = json.loads(cast(Call, create_deployment_route.calls[0]).request.content.decode())
        assert deployment_body["model"] == "projects/proj/models/ml_adapter"
        assert deployment_body["config"] == "projects/proj/configs/cr_merged"
        assert not any(call.request.url.path.endswith("/adapters") for call in cast(list[Call], respx_mock.calls))

    @pytest.mark.respx(base_url=base_url)
    def test_deploy_adapter_fails_when_no_lora_config(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        _mock_adapter_models(respx_mock)
        respx_mock.get("/v2/projects/proj/configs").mock(
            return_value=httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [_lora_config_body("cr_disabled", "disabled")],
                    "next_cursor": None,
                },
            )
        )
        respx_mock.get("/v2/projects/proj/endpoints/ep_1").mock(return_value=httpx.Response(200, json=_endpoint_body()))
        respx_mock.get("/v2/projects/proj/endpoints/ep_1/deployments").mock(
            return_value=httpx.Response(200, json={"object": "list", "data": [], "next_cursor": None})
        )

        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "ep_1",
                "--model",
                "ml_adapter",
                "--attach-adapter",
                "--json",
            ]
        )

        assert result.exit_code != 0
        assert "fixed or dynamic" in json.loads(result.output)["error"]
        assert not any(call.request.method == "POST" for call in cast(list[Call], respx_mock.calls))

    @pytest.mark.respx(base_url=base_url)
    def test_deploy_adapter_rejects_disabled_config(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        _mock_adapter_models(respx_mock)
        respx_mock.get("/v2/projects/proj/configs").mock(
            return_value=httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [_lora_config_body(), _lora_config_body("cr_disabled", "disabled")],
                    "next_cursor": None,
                },
            )
        )
        respx_mock.get("/v2/projects/proj/endpoints/ep_1").mock(return_value=httpx.Response(200, json=_endpoint_body()))
        respx_mock.get("/v2/projects/proj/endpoints/ep_1/deployments").mock(
            return_value=httpx.Response(200, json={"object": "list", "data": [], "next_cursor": None})
        )

        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "ep_1",
                "--model",
                "ml_adapter",
                "--attach-adapter",
                "--config",
                "cr_disabled",
                "--json",
            ]
        )

        assert result.exit_code != 0
        assert "adapter_mode disabled" in json.loads(result.output)["error"]

    @pytest.mark.respx(base_url=base_url)
    def test_deploy_adapter_requires_config_when_fixed_and_dynamic_exist(
        self, respx_mock: MockRouter, cli_runner: CliRunner
    ) -> None:
        _mock_adapter_models(respx_mock)
        respx_mock.get("/v2/projects/proj/configs").mock(
            return_value=httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [_lora_config_body("cr_fixed", "fixed"), _lora_config_body("cr_dynamic", "dynamic")],
                    "next_cursor": None,
                },
            )
        )
        respx_mock.get("/v2/projects/proj/endpoints/ep_1").mock(return_value=httpx.Response(200, json=_endpoint_body()))
        respx_mock.get("/v2/projects/proj/endpoints/ep_1/deployments").mock(
            return_value=httpx.Response(200, json={"object": "list", "data": [], "next_cursor": None})
        )

        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "ep_1",
                "--model",
                "ml_adapter",
                "--attach-adapter",
                "--json",
            ]
        )

        assert result.exit_code != 0
        assert "Multiple configs found" in result.output
        assert "--config" in result.output
        assert not any(call.request.method == "POST" for call in cast(list[Call], respx_mock.calls))

    @pytest.mark.respx(base_url=base_url)
    def test_deploy_adapter_prefers_dynamic_deployment_over_fixed(
        self, respx_mock: MockRouter, cli_runner: CliRunner
    ) -> None:
        _mock_adapter_models(respx_mock)
        respx_mock.get("/v2/projects/proj/configs").mock(
            return_value=httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [_lora_config_body("cr_fixed", "fixed"), _lora_config_body("cr_dynamic", "dynamic")],
                    "next_cursor": None,
                },
            )
        )
        respx_mock.get("/v2/projects/proj/endpoints/ep_1").mock(return_value=httpx.Response(200, json=_endpoint_body()))
        lora_deployment: dict[str, Any] = {
            "model": "projects/proj/models/ml_base/revisions/rv_base",
            "modelId": "ml_base",
            "trafficMode": "TRAFFIC_MODE_LIVE",
            "status": {"state": "DEPLOYMENT_STATE_READY", "readyReplicas": 1, "message": "ready"},
        }
        respx_mock.get("/v2/projects/proj/endpoints/ep_1/deployments").mock(
            return_value=httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        _deployment_body(
                            id="dep_fixed",
                            name="fixed",
                            config="projects/proj/configs/cr_fixed",
                            configId="cr_fixed",
                            **lora_deployment,
                        ),
                        _deployment_body(
                            id="dep_dynamic",
                            name="dynamic",
                            config="projects/proj/configs/cr_dynamic",
                            configId="cr_dynamic",
                            **lora_deployment,
                        ),
                    ],
                    "next_cursor": None,
                },
            )
        )
        attach_route = respx_mock.post("/v2/projects/proj/endpoints/ep_1/deployments/dep_dynamic/adapters").mock(
            return_value=httpx.Response(200, json=_adapter_entry_body())
        )

        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "ep_1",
                "--model",
                "ml_adapter",
                "--attach-adapter",
                "--json",
            ]
        )

        assert result.exit_code == 0, result.output
        assert attach_route.call_count == 1
        assert json.loads(result.output)["deployment"]["id"] == "dep_dynamic"
        assert not any(
            call.request.method == "POST" and call.request.url.path.endswith("/v1/deployments")
            for call in cast(list[Call], respx_mock.calls)
        )

    @pytest.mark.respx(base_url=base_url)
    def test_deploy_adapter_requires_config_when_several_dynamic_configs_exist(
        self, respx_mock: MockRouter, cli_runner: CliRunner
    ) -> None:
        _mock_adapter_models(respx_mock)
        respx_mock.get("/v2/projects/proj/configs").mock(
            return_value=httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        _lora_config_body("cr_dynamic_a", "dynamic"),
                        _lora_config_body("cr_dynamic_b", "dynamic"),
                        _lora_config_body("cr_fixed", "fixed"),
                    ],
                    "next_cursor": None,
                },
            )
        )
        respx_mock.get("/v2/projects/proj/endpoints/ep_1").mock(return_value=httpx.Response(200, json=_endpoint_body()))
        respx_mock.get("/v2/projects/proj/endpoints/ep_1/deployments").mock(
            return_value=httpx.Response(200, json={"object": "list", "data": [], "next_cursor": None})
        )

        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "ep_1",
                "--model",
                "ml_adapter",
                "--attach-adapter",
                "--json",
            ]
        )

        assert result.exit_code != 0
        assert "Multiple configs found" in result.output

    @pytest.mark.respx(base_url=base_url)
    def test_deploy_adapter_rolls_back_new_endpoint_when_attach_fails(
        self, respx_mock: MockRouter, cli_runner: CliRunner
    ) -> None:
        _mock_adapter_models(respx_mock)
        respx_mock.get("/v3/whoami").mock(return_value=httpx.Response(200, json=_whoami_body()))
        respx_mock.get("/v2/projects/proj/configs").mock(
            return_value=httpx.Response(
                200,
                json={"object": "list", "data": [_lora_config_body()], "next_cursor": None},
            )
        )
        respx_mock.get("/v2/projects/proj/endpoints").mock(
            return_value=httpx.Response(200, json={"object": "list", "data": [], "next_cursor": None})
        )
        respx_mock.post("/v2/projects/proj/endpoints").mock(return_value=httpx.Response(200, json=_endpoint_body()))
        respx_mock.post("/v2/projects/proj/endpoints/ep_1/deployments").mock(
            return_value=httpx.Response(200, json=_deployment_body(etag="etag-new"))
        )
        respx_mock.post("/v2/projects/proj/endpoints/ep_1/deployments/dep_1/adapters").mock(
            return_value=httpx.Response(500, json={"error": {"message": "attach failed", "type": "api_error"}})
        )
        delete_deployment = respx_mock.delete("/v2/projects/proj/endpoints/ep_1/deployments/dep_1").mock(
            return_value=httpx.Response(200, json={})
        )
        delete_endpoint = respx_mock.delete("/v2/projects/proj/endpoints/ep_1").mock(
            return_value=httpx.Response(200, json={})
        )

        result = cli_runner.invoke(
            [
                "endpoints",
                "deploy",
                "--project",
                "proj",
                "--endpoint",
                "fresh-endpoint",
                "--model",
                "ml_adapter",
                "--attach-adapter",
                "--deployment-name",
                "base-dep",
                "--json",
            ]
        )

        assert result.exit_code != 0
        assert delete_deployment.call_count == 1
        assert delete_endpoint.call_count == 1
        assert "Rolling back" not in result.output


class TestBetaEndpointsList:
    def test_list_alias_is_hidden_from_help(self, cli_runner: CliRunner) -> None:
        result = cli_runner.invoke(["endpoints", "--help"])

        output = " ".join(result.output.split())
        assert result.exit_code == 0
        # Agent formatter: "ls: …"; human/Rich formatter: "ls …" (no colon).
        assert "List project, organization, or public endpoints" in output
        assert (
            "ls: List project, organization, or public endpoints" in output
            or "ls List project, organization, or public endpoints" in output
        )
        assert "list: List project, organization, or public endpoints" not in output
        assert "list List project, organization, or public endpoints" not in output

    @pytest.mark.parametrize("command", ["list", "ls"])
    @pytest.mark.respx(base_url=base_url)
    def test_list_sends_cursor_pagination(self, command: str, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        route = respx_mock.get("/v2/projects/proj/endpoints").mock(
            return_value=httpx.Response(
                200,
                json={"object": "list", "data": [_endpoint_body()], "next_cursor": "next"},
            )
        )

        result = cli_runner.invoke(
            ["endpoints", command, "--project", "proj", "--limit", "10", "--after", "tok", "--json"]
        )

        assert result.exit_code == 0, result.output
        url = str(cast(Call, route.calls[0]).request.url)
        assert "limit=10" in url
        assert "after=tok" in url
        assert json.loads(result.output)["next_cursor"] == "next"

    @pytest.mark.respx(base_url=base_url)
    def test_list_handles_deployment_without_hardware(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        # List only resolves model display names; it does not fetch configs.
        respx_mock.get("/v2/projects/proj/models/ml_1").mock(return_value=httpx.Response(200, json=_model_body()))
        respx_mock.get("/v2/projects/proj/endpoints").mock(
            return_value=httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        _endpoint_body(
                            deployments=[
                                {
                                    "id": "dep_1",
                                    "name": "my-project/my-endpoint/my-dep",
                                    "model": "projects/proj/models/ml_1/revisions/latest",
                                    "modelId": "ml_1",
                                    "estimatedEffectiveTrafficShare": 1,
                                    "state": "DEPLOYMENT_STATE_READY",
                                    "readyReplicas": 1,
                                    "desiredReplicas": 1,
                                    "createdAt": "2026-01-01T00:00:00Z",
                                    "autoscaling": {"minReplicas": 1, "maxReplicas": 1},
                                }
                            ],
                        )
                    ],
                    "next_cursor": None,
                },
            )
        )

        result = cli_runner.invoke(["endpoints", "ls", "--project", "proj"])

        assert result.exit_code == 0, result.output

    @pytest.mark.respx(base_url=base_url)
    def test_list_org_scoped(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        respx_mock.get("/v3/whoami").mock(return_value=httpx.Response(200, json=_whoami_body()))
        route = respx_mock.get("/v2/organizations/org-1/endpoints").mock(
            return_value=httpx.Response(
                200,
                json={"object": "list", "data": [_endpoint_body()], "next_cursor": None},
            )
        )

        result = cli_runner.invoke(["endpoints", "ls", "--project", "proj", "--org", "--json"])

        assert result.exit_code == 0, result.output
        assert route.call_count == 1
        assert json.loads(result.output)["data"][0]["id"] == "ep_1"


class TestBetaEndpointsListEvents:
    @pytest.mark.respx(base_url=base_url)
    def test_events_sends_sdk_filters(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        respx_mock.get("/v2/projects/proj/endpoints/ep_1").mock(return_value=httpx.Response(200, json=_endpoint_body()))
        route = respx_mock.get("/v2/projects/proj/endpoints/ep_1/events").mock(
            return_value=httpx.Response(
                200,
                json={"object": "list", "data": [_event_body()], "next_cursor": "next"},
            )
        )

        result = cli_runner.invoke(
            [
                "endpoints",
                "events",
                "ep_1",
                "--project",
                "proj",
                "--limit",
                "10000",
                "--after",
                "tok",
                "--deployment-ids",
                "dep_1,dep_2",
                "--min-level",
                "warn",
                "--since",
                "2026-01-01T00:00:00+00:00",
                "--subject-id",
                "rollout_1",
                "--types",
                "deployment.scaled,condition.set",
                "--until",
                "2026-01-02T00:00:00+00:00",
                "--json",
            ]
        )

        assert result.exit_code == 0, result.output
        query = parse_qs(urlparse(str(cast(Call, route.calls[0]).request.url)).query)
        assert query["limit"] == ["10000"]
        assert query["after"] == ["tok"]
        assert query["deploymentIds"] == ["dep_1,dep_2"]
        assert query["minLevel"] == ["LEVEL_WARN"]
        assert query["since"] == ["2026-01-01T00:00:00+00:00"]
        assert "sourceKinds" not in query
        assert query["subjectId"] == ["rollout_1"]
        assert query["types"] == ["deployment.scaled", "condition.set"]
        assert query["until"] == ["2026-01-02T00:00:00+00:00"]
        payload = json.loads(result.output)
        assert payload["data"][0]["id"] == "evt_1"
        assert payload["next_cursor"] == "next"

    def test_events_help_mentions_current_limit(self, cli_runner: CliRunner) -> None:
        result = cli_runner.invoke(["endpoints", "events", "--help"])

        # Rich help wraps table cells across panel borders and can interleave the
        # type/description columns; strip borders and assert contiguous fragments
        # that survive both agent (plain) and human (rich) formatters.
        output = " ".join(result.output.replace("│", " ").split())
        assert result.exit_code == 0
        assert "Max 10000, defaults to 50." in output
        assert "Minimum severity" in output
        assert "Omit to disable severity filtering." in output
        assert "--source-kinds" not in output

    @pytest.mark.respx(base_url=base_url)
    def test_events_table_colors_message_and_shows_deployment_name(
        self, respx_mock: MockRouter, cli_runner: CliRunner
    ) -> None:
        respx_mock.get("/v2/projects/proj/endpoints/ep_1/events").mock(
            return_value=httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        _event_body(
                            id="evt_warn",
                            level="LEVEL_WARN",
                            type="deployment.status_updated",
                            sourceKind="SOURCE_KIND_DEPLOYMENT",
                            deploymentId="dep_1",
                            message="replica unhealthy",
                            subjectId="dep_1",
                        ),
                        _event_body(
                            id="evt_err",
                            level="LEVEL_ERROR",
                            type="pod.log",
                            sourceKind="SOURCE_KIND_DEPLOYMENT",
                            deploymentId="dep_1",
                            message="oom killed",
                        ),
                        _event_body(
                            id="evt_ep",
                            level="LEVEL_INFO",
                            type="endpoint.updated",
                            sourceKind="SOURCE_KIND_ENDPOINT",
                            message="Endpoint updated",
                        ),
                    ],
                    "next_cursor": None,
                },
            )
        )
        respx_mock.get("/v2/projects/proj/endpoints/ep_1").mock(
            return_value=httpx.Response(
                200,
                json=_endpoint_body(
                    deployments=[
                        {
                            "id": "dep_1",
                            "name": "my-project/my-endpoint/canary",
                            "model": "projects/proj/models/ml_1/revisions/latest",
                            "modelId": "ml_1",
                            "hardware": "1x-h100",
                            "state": "DEPLOYMENT_STATE_READY",
                            "readyReplicas": 1,
                            "desiredReplicas": 1,
                            "estimatedEffectiveTrafficShare": 1.0,
                            "createdAt": "2026-01-01T00:00:00Z",
                            "autoscaling": {"minReplicas": 1, "maxReplicas": 1},
                        }
                    ],
                ),
            )
        )

        result = cli_runner.invoke(["endpoints", "events", "ep_1", "--project", "proj"])

        assert result.exit_code == 0, result.output
        assert "canary" in result.output
        assert "my-end" in result.output  # endpoint short name; may truncate in narrow tables
        assert "replica unhealthy" in result.output
        assert "oom killed" in result.output
        assert "SOURCE_KIND_DEPLOYMENT" not in result.output
        assert "LEVEL_" not in result.output
        assert "Subject" not in result.output
