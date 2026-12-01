from __future__ import annotations

import os
import json
from typing import Any, cast

import httpx
import pytest
from respx import MockRouter
from respx.models import Call, Route

from together.types import Endpoint
from tests.cli.utils import CliRunner
from together._models import construct_type
from together.lib.cli.api.endpoints._utils._ip_allowlist import (
    parse_cidrs,
    ip_allowlist_param,
    endpoint_ip_allowlist,
    apply_ip_allowlist_delta,
    ip_allowlist_update_mask,
)

base_url = os.environ.get("TEST_API_BASE_URL", "http://127.0.0.1:4010")


def _endpoint_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": "ep_1",
        "projectId": "proj",
        "name": "my-project/my-endpoint",
        "etag": "etag-1",
        "visibility": "VISIBILITY_PRIVATE",
        "endpointType": "ENDPOINT_TYPE_DEDICATED",
        "trafficSplit": [],
        "deployments": [],
        "createdAt": "2026-01-01T00:00:00Z",
        "updatedAt": "2026-01-01T00:00:00Z",
    }
    body.update(overrides)
    return body


def _endpoint(**overrides: Any) -> Endpoint:
    return cast(Endpoint, construct_type(type_=Endpoint, value=_endpoint_body(**overrides)))


def _mock_endpoint_get(respx_mock: MockRouter, body: dict[str, Any], *, details: bool = True) -> Route:
    route = respx_mock.get("/v2/projects/proj/endpoints/ep_1").mock(return_value=httpx.Response(200, json=body))
    if details:
        respx_mock.get("/v2/projects/proj/endpoints/ep_1/abExperiments").mock(
            return_value=httpx.Response(200, json={"object": "list", "data": [], "next_cursor": None})
        )
        respx_mock.get("/v2/projects/proj/endpoints/ep_1/shadowExperiments").mock(
            return_value=httpx.Response(200, json={"object": "list", "data": [], "next_cursor": None})
        )
    return route


def _mock_patch(respx_mock: MockRouter, body: dict[str, Any]) -> Route:
    return respx_mock.patch("/v2/projects/proj/endpoints/ep_1").mock(return_value=httpx.Response(200, json=body))


def _sent(route: Route) -> tuple[str, dict[str, Any]]:
    request = cast(Call, route.calls[0]).request
    return request.url.params["updateMask"], json.loads(request.content.decode())


def _update_args(*extra: str) -> list[str]:
    return ["endpoints", "update", "--project", "proj", *extra]


class TestParseCidrs:
    def test_canonicalizes_and_splits(self) -> None:
        assert parse_cidrs(["203.0.113.7, 198.51.100.0/24", "192.0.2.1"]) == [
            "203.0.113.7/32",
            "198.51.100.0/24",
            "192.0.2.1/32",
        ]

    def test_rejects_empty(self) -> None:
        with pytest.raises(ValueError, match="at least one"):
            parse_cidrs([" , "])

    def test_rejects_blank_adjacent_to_entries(self) -> None:
        with pytest.raises(ValueError, match="empty value"):
            parse_cidrs(["203.0.113.7", ""])


class TestApplyIpAllowlistDelta:
    def test_adds_and_removes(self) -> None:
        assert apply_ip_allowlist_delta(
            ["203.0.113.7/32", "198.51.100.7/32"],
            allow=["192.0.2.1"],
            remove=["203.0.113.7"],
        ) == ["198.51.100.7/32", "192.0.2.1/32"]

    def test_allow_wins_over_remove_for_the_same_entry(self) -> None:
        assert apply_ip_allowlist_delta(
            [],
            allow=["203.0.113.7"],
            remove=["203.0.113.7/32"],
        ) == ["203.0.113.7/32"]

    def test_clearing_the_last_entry_yields_an_empty_list(self) -> None:
        assert apply_ip_allowlist_delta(["203.0.113.7/32"], allow=None, remove=["203.0.113.7"]) == []

    def test_requires_an_option(self) -> None:
        with pytest.raises(ValueError, match="--allow-ip"):
            apply_ip_allowlist_delta([], allow=None, remove=None)


class TestIpAllowlistHelpers:
    def test_param_and_masks(self) -> None:
        assert ip_allowlist_param(["203.0.113.7/32"]) == {"cidrs": ["203.0.113.7/32"]}
        assert ip_allowlist_update_mask(["203.0.113.7/32"]) == "ipAllowlist"
        assert ip_allowlist_update_mask([]) == "ipAllowlist.cidrs"

    def test_reads_typed_entries(self) -> None:
        endpoint = _endpoint(ipAllowlist={"cidrs": ["203.0.113.0/24", "198.51.100.7/32"]})
        assert endpoint_ip_allowlist(endpoint) == ["203.0.113.0/24", "198.51.100.7/32"]

    @pytest.mark.parametrize("value", [None, {"cidrs": []}])
    def test_absent_or_empty_reads_as_no_list(self, value: Any) -> None:
        overrides = {} if value is None else {"ipAllowlist": value}
        assert endpoint_ip_allowlist(_endpoint(**overrides)) == []


class TestEndpointsUpdateIpAllowlist:
    @pytest.mark.respx(base_url=base_url)
    def test_allow_ip_fetches_then_patches_with_sdk_body(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        current = _endpoint_body(ipAllowlist={"cidrs": ["203.0.113.7/32"]})
        updated = _endpoint_body(ipAllowlist={"cidrs": ["203.0.113.7/32", "198.51.100.7/32"]}, etag="etag-2")
        _mock_endpoint_get(respx_mock, current, details=False)
        route = _mock_patch(respx_mock, updated)

        result = cli_runner.invoke(_update_args("ep_1", "--allow-ip", "198.51.100.7", "--json"))

        assert result.exit_code == 0, result.output
        assert _sent(route) == (
            "ipAllowlist",
            {"etag": "etag-1", "ipAllowlist": {"cidrs": ["203.0.113.7/32", "198.51.100.7/32"]}},
        )
        assert json.loads(result.out_out)["ipAllowlist"] == {"cidrs": ["203.0.113.7/32", "198.51.100.7/32"]}

    @pytest.mark.respx(base_url=base_url)
    def test_remove_ip_can_clear_the_list(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        current = _endpoint_body(ipAllowlist={"cidrs": ["203.0.113.7/32"]})
        _mock_endpoint_get(respx_mock, current, details=False)
        route = _mock_patch(respx_mock, _endpoint_body())

        result = cli_runner.invoke(_update_args("ep_1", "--remove-ip", "203.0.113.7", "--json"))

        assert result.exit_code == 0, result.output
        assert _sent(route) == ("ipAllowlist.cidrs", {"etag": "etag-1", "ipAllowlist": {"cidrs": []}})

    @pytest.mark.respx(base_url=base_url)
    def test_allow_and_remove_together(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        current = _endpoint_body(ipAllowlist={"cidrs": ["203.0.113.7/32", "198.51.100.7/32"]})
        updated = _endpoint_body(ipAllowlist={"cidrs": ["192.0.2.1/32"]})
        _mock_endpoint_get(respx_mock, current, details=False)
        route = _mock_patch(respx_mock, updated)

        result = cli_runner.invoke(
            _update_args(
                "ep_1",
                "--remove-ip",
                "203.0.113.7",
                "--remove-ip",
                "198.51.100.7/32",
                "--allow-ip",
                "192.0.2.1",
                "--json",
            )
        )

        assert result.exit_code == 0, result.output
        assert _sent(route) == (
            "ipAllowlist",
            {"etag": "etag-1", "ipAllowlist": {"cidrs": ["192.0.2.1/32"]}},
        )

    @pytest.mark.respx(base_url=base_url)
    def test_caller_etag_is_sent(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        _mock_endpoint_get(respx_mock, _endpoint_body(), details=False)
        route = _mock_patch(respx_mock, _endpoint_body(ipAllowlist={"cidrs": ["203.0.113.7/32"]}))

        result = cli_runner.invoke(_update_args("ep_1", "--allow-ip", "203.0.113.7", "--etag", "etag-7", "--json"))

        assert result.exit_code == 0, result.output
        assert _sent(route) == (
            "ipAllowlist",
            {"etag": "etag-7", "ipAllowlist": {"cidrs": ["203.0.113.7/32"]}},
        )

    @pytest.mark.respx(base_url=base_url)
    def test_prints_confirmation(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        listed = _endpoint_body(ipAllowlist={"cidrs": ["203.0.113.0/24"]})
        respx_mock.get("/v2/projects/proj/endpoints/ep_1").mock(
            side_effect=[
                httpx.Response(200, json=_endpoint_body()),
                httpx.Response(200, json=listed),
            ]
        )
        respx_mock.get("/v2/projects/proj/endpoints/ep_1/abExperiments").mock(
            return_value=httpx.Response(200, json={"object": "list", "data": [], "next_cursor": None})
        )
        respx_mock.get("/v2/projects/proj/endpoints/ep_1/shadowExperiments").mock(
            return_value=httpx.Response(200, json={"object": "list", "data": [], "next_cursor": None})
        )
        _mock_patch(respx_mock, listed)

        result = cli_runner.invoke(_update_args("ep_1", "--allow-ip", "203.0.113.0/24"))

        assert result.exit_code == 0, result.output
        output = " ".join(result.output.split())
        assert "Updated the IP allowlist on endpoint ep_1." in output
        assert "IP allowlist 203.0.113.0/24" in output

    @pytest.mark.parametrize(
        "args, message",
        [
            (("dep_control", "--allow-ip", "203.0.113.7"), "take an endpoint ID (ep_...)"),
            (("dep_control", "--remove-ip", "203.0.113.7"), "take an endpoint ID (ep_...)"),
            (("ep_1", "--allow-ip", "203.0.113.7", "--min-replicas", "2"), "cannot be combined"),
            (("ep_1", "--remove-ip", "203.0.113.7", "--detach"), "cannot be combined"),
            (("ep_1", "--allow-ip", "203.0.113.7", "--etag", ""), "--etag is empty."),
            (("ep_1", "--allow-ip", "not-an-ip"), "invalid IP address or CIDR range"),
        ],
    )
    @pytest.mark.respx(base_url=base_url, assert_all_called=False)
    def test_refused_without_a_request(
        self,
        respx_mock: MockRouter,
        cli_runner: CliRunner,
        args: tuple[str, ...],
        message: str,
    ) -> None:
        endpoint_route = respx_mock.route(path__regex=r"^/v2/projects/proj/endpoints").mock(
            return_value=httpx.Response(200, json=_endpoint_body())
        )

        result = cli_runner.invoke(_update_args(*args))

        assert result.exit_code != 0
        assert message in " ".join(result.output.split())
        # Invalid CIDR still GETs before validating the delta.
        if "invalid IP" in message:
            assert endpoint_route.called
            assert cast(Call, endpoint_route.calls[0]).request.method == "GET"
        else:
            assert not endpoint_route.called

    @pytest.mark.usefixtures("plain_cli_help")
    def test_help_lists_the_options(self, cli_runner: CliRunner) -> None:
        result = cli_runner.invoke(["endpoints", "update", "--help"])

        output = " ".join(result.output.split())
        assert result.exit_code == 0
        assert "--allow-ip" in output
        assert "--remove-ip" in output
        assert "--ip-allowlist" not in output
        assert "--remove-ip-allowlist" not in output
        assert "Add a public IP address or CIDR range" in output
        assert "Remove a public IP address or CIDR range" in output


class TestEndpointsGetIpAllowlist:
    @pytest.mark.respx(base_url=base_url)
    def test_get_prints_the_list(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        _mock_endpoint_get(respx_mock, _endpoint_body(ipAllowlist={"cidrs": ["203.0.113.0/24", "198.51.100.7/32"]}))

        result = cli_runner.invoke(["endpoints", "get", "ep_1", "--project", "proj"])

        assert result.exit_code == 0, result.output
        assert "IP allowlist 203.0.113.0/24, 198.51.100.7/32" in " ".join(result.output.split())

    @pytest.mark.respx(base_url=base_url)
    def test_get_without_a_list_prints_no_line(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        _mock_endpoint_get(respx_mock, _endpoint_body())

        result = cli_runner.invoke(["endpoints", "get", "ep_1", "--project", "proj"])

        assert result.exit_code == 0, result.output
        assert "IP allowlist" not in result.output

    @pytest.mark.respx(base_url=base_url)
    def test_get_json_carries_the_list(self, respx_mock: MockRouter, cli_runner: CliRunner) -> None:
        _mock_endpoint_get(respx_mock, _endpoint_body(ipAllowlist={"cidrs": ["203.0.113.0/24"]}))

        result = cli_runner.invoke(["endpoints", "get", "ep_1", "--project", "proj", "--json"])

        assert result.exit_code == 0, result.output
        assert json.loads(result.out_out)["ipAllowlist"] == {"cidrs": ["203.0.113.0/24"]}


class TestEndpointsDeployIpAllowlist:
    @pytest.mark.usefixtures("plain_cli_help")
    def test_help_lists_create_option(self, cli_runner: CliRunner) -> None:
        result = cli_runner.invoke(["endpoints", "deploy", "--help"])

        output = " ".join(result.output.split())
        assert result.exit_code == 0
        assert "--ip-allowlist" in output
        assert "When creating a new endpoint" in output
