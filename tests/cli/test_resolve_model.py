from __future__ import annotations

from typing import Any, AsyncIterator
from unittest.mock import AsyncMock, MagicMock

import pytest

from together import NotFoundError
from together.types import Model, WhoamiAPIKey, WhoamiProject, WhoamiOrganization, WhoamiProjectAPIKey
from together.types.models.config import Config
from together.lib.cli.utils.config import CLIConfig
from together.types.supported_model import SupportedModel
from together.types.supported_model_deployment_profile import SupportedModelDeploymentProfile
from together.lib.cli.api.endpoints._utils._resolve_model import (
    construct_model_path,
    resolve_model_and_config,
    resolve_model_display_name,
)
from together.lib.cli.api.endpoints._utils._resolve_config import construct_config_path


def _whoami(slug: str = "my-slug") -> WhoamiProjectAPIKey:
    return WhoamiProjectAPIKey(
        type="project_api_key",
        api_key=WhoamiAPIKey(id="key-1"),
        organization=WhoamiOrganization(id="org-1", name="Acme"),
        project=WhoamiProject(id="proj", name="Project", slug=slug),
    )


def _config(**overrides: Any) -> Config:
    body: dict[str, Any] = {
        "id": "cr_1",
        "projectId": "proj_public",
        "referenceModelId": "ml_base",
        "referenceModel": "projects/proj_public/models/ml_base",
        "selectors": [],
        "certifications": [],
    }
    body.update(overrides)
    return Config.construct(**body)


def _private_model(**overrides: Any) -> Model:
    body: dict[str, Any] = {
        "id": "ml_custom",
        "projectId": "proj_mine",
        "name": "my-slug/custom-model",
        "baseModelId": "ml_base",
        "organizationId": "org_1",
        "visibility": "VISIBILITY_PRIVATE",
        "weights": {},
    }
    body.update(overrides)
    return Model.construct(**body)


def _profile(**overrides: Any) -> SupportedModelDeploymentProfile:
    body: dict[str, Any] = {
        "certifiedConfigRevisionId": "cr_pub",
        "certifiedModelRevisionId": "rev_1",
        "config": "projects/proj_public/configs/cr_pub",
        "gpuCount": 1,
        "gpuType": "H100",
        "model": "projects/proj_public/models/ml_pub",
        "modelName": "meta-llama/Llama-3-8B-FP16",
        "parallelism": "TP1",
        "performanceBenchmarks": {},
        "profileId": "cr_pub",
        "quantization": "fp16",
    }
    body.update(overrides)
    return SupportedModelDeploymentProfile.construct(**body)


def _supported_model(**overrides: Any) -> SupportedModel:
    body: dict[str, Any] = {
        "id": "sm_1",
        "baseModel": "projects/proj_public/models/ml_pub",
        "baseModelId": "ml_pub",
        "capabilities": [],
        "createdAt": "2026-01-01T00:00:00Z",
        "deploymentProfiles": [_profile()],
        "displayName": "Pub Model",
        "displayType": "chat",
        "inputModalities": [],
        "name": "meta-llama/Llama-3-8b",
        "outputModalities": [],
        "products": [],
        "publisher": "meta-llama",
        "status": "SUPPORTED_MODEL_STATUS_SUPPORTED",
        "updatedAt": "2026-01-01T00:00:00Z",
    }
    body.update(overrides)
    return SupportedModel.construct(**body)


def _cli_config(client: Any) -> CLIConfig:
    return CLIConfig(client=client, non_interactive=True, json=True, project_id="proj_mine")


@pytest.mark.asyncio
async def test_raw_model_id_resolves_via_configs() -> None:
    retrieved = _private_model(
        id="ml_base",
        projectId="proj_public",
        name="together/some-named-model",
        baseModelId=None,
    )
    client = MagicMock()
    # Not found under --project → fall back to configs reference-model lookup.
    client.models.retrieve = AsyncMock(
        side_effect=[
            NotFoundError(message="Model not found", response=MagicMock(), body=None),
            retrieved,
        ]
    )
    client.models.configs.list = AsyncMock(
        return_value=MagicMock(data=[_config()]),
    )
    client.whoami = AsyncMock()

    resolved = await resolve_model_and_config(_cli_config(client), "ml_base", config_id=None)

    client.models.configs.list.assert_awaited_once_with(reference_model_id="ml_base")
    assert client.models.retrieve.await_args_list[0].kwargs == {
        "id": "ml_base",
        "project_id": "proj_mine",
    }
    assert client.models.retrieve.await_args_list[1].kwargs == {
        "id": "ml_base",
        "project_id": "proj_public",
    }
    client.whoami.assert_not_awaited()
    assert resolved.model.name == "together/some-named-model"
    assert construct_model_path(resolved.model, resolved.revision_id) == "projects/proj_public/models/ml_base"
    assert construct_config_path(resolved.config) == "projects/proj_public/configs/cr_1"


@pytest.mark.asyncio
async def test_full_model_path_keeps_model_and_revision_pin() -> None:
    client = MagicMock()
    client.models.retrieve = AsyncMock(
        return_value=_private_model(id="ml_base", projectId="proj_public", name="together/base", baseModelId=None),
    )
    client.models.configs.list = AsyncMock(
        return_value=MagicMock(data=[_config()]),
    )

    resolved = await resolve_model_and_config(
        _cli_config(client),
        "projects/proj_public/models/ml_base/revisions/rev_9",
        config_id="cr_1",
    )

    client.models.retrieve.assert_awaited_once_with(id="ml_base", project_id="proj_public")
    client.models.configs.list.assert_awaited_once_with(reference_model_id="ml_base")
    assert resolved.model.id == "ml_base"
    assert resolved.model.name == "together/base"
    assert resolved.revision_id == "rev_9"
    assert resolved.config.id == "cr_1"
    assert (
        construct_model_path(resolved.model, resolved.revision_id)
        == "projects/proj_public/models/ml_base/revisions/rev_9"
    )


@pytest.mark.asyncio
async def test_finetuned_resource_path_keeps_custom_model_not_config_base() -> None:
    """Regression: resource-path input must not silently deploy config.referenceModel."""
    ft = _private_model(
        id="ml_ft",
        projectId="proj_mine",
        name="my-slug/ft-model",
        baseModelId="ml_base",
    )
    client = MagicMock()
    client.models.retrieve = AsyncMock(return_value=ft)
    client.models.configs.list = AsyncMock(
        return_value=MagicMock(data=[_config()]),
    )

    resolved = await resolve_model_and_config(
        _cli_config(client),
        "projects/proj_mine/models/ml_ft/revisions/rv_pin",
        config_id="cr_1",
    )

    client.models.retrieve.assert_awaited_once_with(id="ml_ft", project_id="proj_mine")
    client.models.configs.list.assert_awaited_once_with(reference_model_id="ml_base")
    assert resolved.model.id == "ml_ft"
    assert resolved.revision_id == "rv_pin"
    assert (
        construct_model_path(resolved.model, resolved.revision_id) == "projects/proj_mine/models/ml_ft/revisions/rv_pin"
    )
    assert construct_config_path(resolved.config) == "projects/proj_public/configs/cr_1"


@pytest.mark.asyncio
async def test_raw_finetuned_model_id_under_project_keeps_custom_model() -> None:
    ft = _private_model()
    client = MagicMock()
    client.models.retrieve = AsyncMock(return_value=ft)
    client.models.configs.list = AsyncMock(
        return_value=MagicMock(data=[_config()]),
    )

    resolved = await resolve_model_and_config(_cli_config(client), "ml_custom", config_id=None)

    client.models.retrieve.assert_awaited_once_with(id="ml_custom", project_id="proj_mine")
    client.models.configs.list.assert_awaited_once_with(reference_model_id="ml_base")
    assert construct_model_path(resolved.model, resolved.revision_id) == "projects/proj_mine/models/ml_custom"
    assert construct_config_path(resolved.config) == "projects/proj_public/configs/cr_1"


@pytest.mark.asyncio
async def test_private_named_model_uses_base_model_id_for_config_but_custom_path() -> None:
    private = _private_model()

    async def _list_models() -> AsyncIterator[Model]:
        yield private

    client = MagicMock()
    client.whoami = AsyncMock(return_value=_whoami())
    client.models.list = MagicMock(return_value=_list_models())
    client.models.configs.list = AsyncMock(
        return_value=MagicMock(data=[_config()]),
    )
    client.models.retrieve = AsyncMock()

    resolved = await resolve_model_and_config(
        _cli_config(client),
        "my-slug/custom-model",
        config_id=None,
    )

    client.models.configs.list.assert_awaited_once_with(reference_model_id="ml_base")
    client.models.retrieve.assert_not_awaited()
    assert construct_model_path(resolved.model, resolved.revision_id) == "projects/proj_mine/models/ml_custom"
    assert construct_config_path(resolved.config) == "projects/proj_public/configs/cr_1"
    assert resolved.model.name == "my-slug/custom-model"


@pytest.mark.asyncio
async def test_bare_id_ignores_client_default_project() -> None:
    """A public id that is also in the default project stays on the catalog path."""
    catalog = _private_model(
        id="ml_base",
        projectId="proj_public",
        name="together/some-named-model",
        baseModelId=None,
    )
    client = MagicMock()
    client.project_id = "proj_from_client"
    client.models.retrieve = AsyncMock(return_value=catalog)
    client.models.configs.list = AsyncMock(return_value=MagicMock(data=[_config()]))
    cli = CLIConfig(client=client, non_interactive=True, json=True, project_id=None)

    resolved = await resolve_model_and_config(cli, "ml_base", config_id=None)

    client.models.configs.list.assert_awaited_once_with(reference_model_id="ml_base")
    client.models.retrieve.assert_awaited_once_with(id="ml_base", project_id="proj_public")
    assert construct_model_path(resolved.model, resolved.revision_id) == "projects/proj_public/models/ml_base"


@pytest.mark.asyncio
async def test_public_named_model_uses_deployment_profile() -> None:
    client = MagicMock()
    client.whoami = AsyncMock(return_value=_whoami())
    client.models.list_supported = AsyncMock(
        return_value=MagicMock(data=[_supported_model()]),
    )

    resolved = await resolve_model_and_config(
        _cli_config(client),
        "meta-llama/Llama-3-8b",
        config_id=None,
    )

    client.models.list_supported.assert_awaited_once_with(search="meta-llama/Llama-3-8b")
    assert construct_model_path(resolved.model, resolved.revision_id) == "projects/proj_public/models/ml_pub"
    assert construct_config_path(resolved.config) == "projects/proj_public/configs/cr_pub"
    assert resolved.model.name == "meta-llama/Llama-3-8B-FP16"


@pytest.mark.asyncio
async def test_public_model_requires_exactly_one_supported_match() -> None:
    client = MagicMock()
    client.whoami = AsyncMock(return_value=_whoami())
    client.models.list_supported = AsyncMock(
        return_value=MagicMock(data=[_supported_model(), _supported_model(id="sm_2")]),
    )

    with pytest.raises(ValueError, match="Multiple models found"):
        await resolve_model_and_config(_cli_config(client), "meta-llama/Llama")


@pytest.mark.asyncio
async def test_public_profile_model_name_selects_matching_profile_without_config() -> None:
    profiles = [
        _profile(
            certifiedConfigRevisionId="cr_a",
            config="projects/proj_public/configs/cr_a",
            model="projects/proj_public/models/ml_a/revisions/rv_1",
            modelName="meta-llama/Llama-3-8B-BF16",
            profileId="cr_a",
        ),
        _profile(
            certifiedConfigRevisionId="cr_b",
            config="projects/proj_public/configs/cr_b",
            model="projects/proj_public/models/ml_b/revisions/rv_2",
            modelName="meta-llama/Llama-3-8B-FP8",
            profileId="cr_b",
        ),
    ]
    client = MagicMock()
    client.whoami = AsyncMock(return_value=_whoami())
    client.models.list_supported = AsyncMock(
        return_value=MagicMock(data=[_supported_model(deploymentProfiles=profiles)]),
    )

    resolved = await resolve_model_and_config(_cli_config(client), "meta-llama/Llama-3-8B-FP8")

    client.models.list_supported.assert_awaited_once_with(search="meta-llama/Llama-3-8B-FP8")
    assert resolved.config.id == "cr_b"
    assert resolved.model.name == "meta-llama/Llama-3-8B-FP8"
    assert (
        construct_model_path(resolved.model, resolved.revision_id) == "projects/proj_public/models/ml_b/revisions/rv_2"
    )


@pytest.mark.asyncio
async def test_public_model_selects_profile_by_config_id() -> None:
    profiles = [
        _profile(certifiedConfigRevisionId="cr_a", config="projects/proj_public/configs/cr_a", profileId="cr_a"),
        _profile(
            certifiedConfigRevisionId="cr_b",
            config="projects/proj_public/configs/cr_b",
            profileId="cr_b",
            model="projects/proj_public/models/ml_pub_b",
            modelName="meta-llama/Llama-3-8B-FP8",
        ),
    ]
    client = MagicMock()
    client.whoami = AsyncMock(return_value=_whoami())
    client.models.list_supported = AsyncMock(
        return_value=MagicMock(data=[_supported_model(deploymentProfiles=profiles)]),
    )

    resolved = await resolve_model_and_config(
        _cli_config(client),
        "meta-llama/Llama-3-8b",
        config_id="cr_b",
    )

    assert resolved.config.id == "cr_b"
    assert construct_model_path(resolved.model, resolved.revision_id) == "projects/proj_public/models/ml_pub_b"


@pytest.mark.asyncio
async def test_public_model_multiple_profiles_requires_flags(capsys: pytest.CaptureFixture[str]) -> None:
    profiles = [
        _profile(
            certifiedConfigRevisionId="cr_a",
            config="projects/proj_public/configs/cr_a",
            profileId="cr_a",
            quantization="BF16",
            model="projects/proj_public/models/ml_a/revisions/rv_1",
            modelName="meta-llama/Llama-3-8B-BF16",
        ),
        _profile(
            certifiedConfigRevisionId="cr_b",
            config="projects/proj_public/configs/cr_b",
            profileId="cr_b",
            quantization="FP8",
            model="projects/proj_public/models/ml_b/revisions/rv_2",
            modelName="meta-llama/Llama-3-8B-FP8",
        ),
    ]
    client = MagicMock()
    client.whoami = AsyncMock(return_value=_whoami())
    client.models.list_supported = AsyncMock(
        return_value=MagicMock(data=[_supported_model(deploymentProfiles=profiles)]),
    )

    with pytest.raises(ValueError, match="Multiple configs found"):
        await resolve_model_and_config(_cli_config(client), "meta-llama/Llama-3-8b")

    output = capsys.readouterr().out
    assert "Available configs for meta-llama/Llama-3-8b" in output
    assert "cr_a" in output
    assert "cr_b" in output
    assert "meta-llama/Llama-3-8B-BF16" in output
    assert "--model meta-llama/Llama-3-8B-BF16 --config cr_a" in output


@pytest.mark.asyncio
async def test_raw_model_rejects_mismatched_config_id_when_model_unresolved() -> None:
    """Without a loaded model we need the config body for referenceModel — still reject."""
    client = MagicMock()
    client.models.retrieve = AsyncMock(
        side_effect=NotFoundError(message="Model not found", response=MagicMock(), body=None),
    )
    client.models.configs.list = AsyncMock(
        return_value=MagicMock(data=[_config()]),
    )

    with pytest.raises(ValueError, match="Config cr_other is not valid"):
        await resolve_model_and_config(_cli_config(client), "ml_base", config_id="cr_other")


@pytest.mark.asyncio
async def test_derived_model_forwards_explicit_config_registered_on_own_id() -> None:
    """Per-model configs live on model.id; base_model_id-only lookup used to reject them."""
    derived = _private_model(
        id="ml_derived",
        projectId="proj_mine",
        name="my-slug/derived",
        baseModelId="ml_base",
    )
    per_model = _config(
        id="cr_custom",
        projectId="proj_mine",
        referenceModelId="ml_derived",
        referenceModel="projects/proj_mine/models/ml_derived",
    )

    async def _list_configs(*, reference_model_id: str) -> MagicMock:
        if reference_model_id == "ml_derived":
            return MagicMock(data=[per_model])
        return MagicMock(data=[_config()])  # base configs only

    client = MagicMock()
    client.models.retrieve = AsyncMock(return_value=derived)
    client.models.configs.list = AsyncMock(side_effect=_list_configs)

    resolved = await resolve_model_and_config(
        _cli_config(client),
        "ml_derived",
        config_id="cr_custom",
    )

    assert resolved.model.id == "ml_derived"
    assert resolved.config.id == "cr_custom"
    assert construct_config_path(resolved.config) == "projects/proj_mine/configs/cr_custom"
    assert [call.kwargs["reference_model_id"] for call in client.models.configs.list.await_args_list] == [
        "ml_base",
        "ml_derived",
    ]


@pytest.mark.asyncio
async def test_loaded_model_forwards_explicit_config_missing_from_lists() -> None:
    """Explicit --config is qualified with --project when missing from client lists."""
    derived = _private_model()
    client = MagicMock()
    client.models.retrieve = AsyncMock(return_value=derived)
    client.models.configs.list = AsyncMock(return_value=MagicMock(data=[_config()]))

    resolved = await resolve_model_and_config(
        _cli_config(client),
        "ml_custom",
        config_id="cr_unknown",
    )

    assert resolved.model.id == "ml_custom"
    assert resolved.config.id == "cr_unknown"
    assert construct_config_path(resolved.config) == "projects/proj_mine/configs/cr_unknown"


@pytest.mark.asyncio
async def test_loaded_model_forwards_fully_qualified_explicit_config() -> None:
    derived = _private_model()
    client = MagicMock()
    client.models.retrieve = AsyncMock(return_value=derived)
    client.models.configs.list = AsyncMock(return_value=MagicMock(data=[_config()]))

    resolved = await resolve_model_and_config(
        _cli_config(client),
        "ml_custom",
        config_id="projects/proj_other/configs/cr_unknown",
    )

    assert construct_config_path(resolved.config) == "projects/proj_other/configs/cr_unknown"


@pytest.mark.asyncio
async def test_raw_model_selects_among_multiple_configs() -> None:
    retrieved = _private_model(
        id="ml_base",
        projectId="proj_public",
        name="together/some-named-model",
        baseModelId=None,
    )
    client = MagicMock()
    client.models.retrieve = AsyncMock(
        side_effect=[
            NotFoundError(message="Model not found", response=MagicMock(), body=None),
            retrieved,
        ]
    )
    client.models.configs.list = AsyncMock(
        return_value=MagicMock(data=[_config(), _config(id="cr_lora")]),
    )
    client.whoami = AsyncMock()

    resolved = await resolve_model_and_config(_cli_config(client), "ml_base", config_id="cr_lora")

    assert resolved.config.id == "cr_lora"
    assert construct_config_path(resolved.config) == "projects/proj_public/configs/cr_lora"
    assert construct_model_path(resolved.model, resolved.revision_id) == "projects/proj_public/models/ml_base"


@pytest.mark.asyncio
async def test_public_model_uses_configs_api_when_config_is_not_a_profile() -> None:
    """Project-specific configs (e.g. LoRA) are not in deploymentProfiles."""
    profiles = [
        _profile(
            certifiedConfigRevisionId="cr_disabled",
            config="projects/proj_public/configs/cr_disabled",
            profileId="cr_disabled",
            quantization="BF16",
            model="projects/proj_public/models/ml_pub/revisions/rv_1",
            modelName="Qwen/Qwen3.5-9B-BF16",
        ),
        _profile(
            certifiedConfigRevisionId="cr_fp8",
            config="projects/proj_public/configs/cr_fp8",
            profileId="cr_fp8",
            quantization="FP8",
            model="projects/proj_public/models/ml_fp8/revisions/rv_2",
            modelName="Qwen/Qwen3.5-9B-FP8",
        ),
    ]
    lora = _config(
        id="cr_lora",
        projectId="proj_mine",
        referenceModelId="ml_pub",
        referenceModel="projects/proj_public/models/ml_pub",
    )
    retrieved = _private_model(
        id="ml_pub",
        projectId="proj_public",
        name="Qwen/Qwen3.5-9B-BF16",
        baseModelId=None,
    )
    client = MagicMock()
    client.whoami = AsyncMock(return_value=_whoami())
    client.models.list_supported = AsyncMock(
        return_value=MagicMock(
            data=[_supported_model(name="Qwen/Qwen3.5-9B", baseModelId="ml_pub", deploymentProfiles=profiles)]
        ),
    )
    client.models.configs.list = AsyncMock(return_value=MagicMock(data=[lora, _config(id="cr_disabled")]))
    client.models.retrieve = AsyncMock(return_value=retrieved)

    resolved = await resolve_model_and_config(
        _cli_config(client),
        "Qwen/Qwen3.5-9B",
        config_id="cr_lora",
    )

    client.models.configs.list.assert_awaited_once_with(reference_model_id="ml_pub")
    assert resolved.config.id == "cr_lora"
    assert construct_config_path(resolved.config) == "projects/proj_mine/configs/cr_lora"
    assert (
        construct_model_path(resolved.model, resolved.revision_id)
        == "projects/proj_public/models/ml_pub/revisions/rv_1"
    )
    assert resolved.model.name == "Qwen/Qwen3.5-9B-BF16"


@pytest.mark.asyncio
async def test_public_profile_name_accepts_non_profile_config() -> None:
    profiles = [
        _profile(
            certifiedConfigRevisionId="cr_disabled",
            config="projects/proj_public/configs/cr_disabled",
            profileId="cr_disabled",
            model="projects/proj_public/models/ml_pub/revisions/rv_1",
            modelName="Qwen/Qwen3.5-9B-BF16",
        ),
    ]
    lora = _config(
        id="cr_lora",
        projectId="proj_mine",
        referenceModelId="ml_pub",
        referenceModel="projects/proj_public/models/ml_pub",
    )
    retrieved = _private_model(id="ml_pub", projectId="proj_public", name="Qwen/Qwen3.5-9B-BF16", baseModelId=None)
    client = MagicMock()
    client.whoami = AsyncMock(return_value=_whoami())
    client.models.list_supported = AsyncMock(
        return_value=MagicMock(
            data=[
                _supported_model(
                    name="Qwen/Qwen3.5-9B",
                    baseModelId="ml_pub",
                    deploymentProfiles=profiles,
                )
            ]
        ),
    )
    client.models.configs.list = AsyncMock(return_value=MagicMock(data=[lora, _config(id="cr_disabled")]))
    client.models.retrieve = AsyncMock(return_value=retrieved)

    resolved = await resolve_model_and_config(
        _cli_config(client),
        "Qwen/Qwen3.5-9B-BF16",
        config_id="cr_lora",
    )

    assert resolved.config.id == "cr_lora"
    assert (
        construct_model_path(resolved.model, resolved.revision_id)
        == "projects/proj_public/models/ml_pub/revisions/rv_1"
    )


def _bf16_fp8_profiles() -> list[SupportedModelDeploymentProfile]:
    return [
        _profile(
            certifiedConfigRevisionId="cr_bf16",
            config="projects/proj_public/configs/cr_bf16",
            profileId="cr_bf16",
            quantization="BF16",
            model="projects/proj_public/models/ml_pub/revisions/rv_1",
            modelName="Qwen/Qwen3.5-9B-BF16",
        ),
        _profile(
            certifiedConfigRevisionId="cr_fp8",
            config="projects/proj_public/configs/cr_fp8",
            profileId="cr_fp8",
            quantization="FP8",
            model="projects/proj_public/models/ml_fp8/revisions/rv_2",
            modelName="Qwen/Qwen3.5-9B-FP8",
        ),
    ]


@pytest.mark.asyncio
async def test_public_model_finds_config_referenced_by_non_base_profile() -> None:
    """A LoRA on the FP8 weights is listed under ml_fp8, not the catalog base."""
    lora = _config(
        id="cr_lora",
        projectId="proj_mine",
        referenceModelId="ml_fp8",
        referenceModel="projects/proj_public/models/ml_fp8",
    )
    retrieved = _private_model(id="ml_fp8", projectId="proj_public", name="Qwen/Qwen3.5-9B-FP8", baseModelId=None)

    async def _list_configs(*, reference_model_id: str) -> MagicMock:
        if reference_model_id == "ml_fp8":
            return MagicMock(data=[lora])
        return MagicMock(data=[])

    client = MagicMock()
    client.whoami = AsyncMock(return_value=_whoami())
    client.models.list_supported = AsyncMock(
        return_value=MagicMock(
            data=[
                _supported_model(
                    name="Qwen/Qwen3.5-9B",
                    baseModel="projects/proj_public/models/ml_pub",
                    baseModelId="ml_pub",
                    deploymentProfiles=_bf16_fp8_profiles(),
                )
            ]
        ),
    )
    client.models.configs.list = AsyncMock(side_effect=_list_configs)
    client.models.retrieve = AsyncMock(return_value=retrieved)

    resolved = await resolve_model_and_config(
        _cli_config(client),
        "Qwen/Qwen3.5-9B",
        config_id="cr_lora",
    )

    assert [call.kwargs["reference_model_id"] for call in client.models.configs.list.await_args_list] == [
        "ml_pub",
        "ml_fp8",
    ]
    assert resolved.config.id == "cr_lora"
    assert (
        construct_model_path(resolved.model, resolved.revision_id)
        == "projects/proj_public/models/ml_fp8/revisions/rv_2"
    )
    assert resolved.model.name == "Qwen/Qwen3.5-9B-FP8"


@pytest.mark.asyncio
async def test_public_model_searches_later_profile_when_base_model_unset() -> None:
    """With no base model, profile[0] must not be the only reference id we list."""
    profiles = list(reversed(_bf16_fp8_profiles()))
    lora = _config(
        id="cr_lora",
        projectId="proj_mine",
        referenceModelId="ml_pub",
        referenceModel="projects/proj_public/models/ml_pub",
    )
    retrieved = _private_model(id="ml_pub", projectId="proj_public", name="Qwen/Qwen3.5-9B-BF16", baseModelId=None)

    async def _list_configs(*, reference_model_id: str) -> MagicMock:
        if reference_model_id == "ml_pub":
            return MagicMock(data=[lora])
        return MagicMock(data=[])

    client = MagicMock()
    client.whoami = AsyncMock(return_value=_whoami())
    client.models.list_supported = AsyncMock(
        return_value=MagicMock(
            data=[
                _supported_model(
                    name="Qwen/Qwen3.5-9B",
                    baseModel="",
                    baseModelId="",
                    deploymentProfiles=profiles,
                )
            ]
        ),
    )
    client.models.configs.list = AsyncMock(side_effect=_list_configs)
    client.models.retrieve = AsyncMock(return_value=retrieved)

    resolved = await resolve_model_and_config(
        _cli_config(client),
        "Qwen/Qwen3.5-9B",
        config_id="cr_lora",
    )

    assert [call.kwargs["reference_model_id"] for call in client.models.configs.list.await_args_list] == [
        "ml_fp8",
        "ml_pub",
    ]
    assert resolved.config.id == "cr_lora"
    assert (
        construct_model_path(resolved.model, resolved.revision_id)
        == "projects/proj_public/models/ml_pub/revisions/rv_1"
    )


@pytest.mark.asyncio
async def test_public_model_prefers_base_model_path_over_profile_order() -> None:
    """baseModel set and baseModelId empty still searches the path's model id first."""
    lora = _config(
        id="cr_lora",
        projectId="proj_mine",
        referenceModelId="ml_pub",
        referenceModel="projects/proj_public/models/ml_pub",
    )
    retrieved = _private_model(id="ml_pub", projectId="proj_public", name="Qwen/Qwen3.5-9B-BF16", baseModelId=None)
    client = MagicMock()
    client.whoami = AsyncMock(return_value=_whoami())
    client.models.list_supported = AsyncMock(
        return_value=MagicMock(
            data=[
                _supported_model(
                    name="Qwen/Qwen3.5-9B",
                    baseModel="projects/proj_public/models/ml_pub",
                    baseModelId="",
                    deploymentProfiles=list(reversed(_bf16_fp8_profiles())),
                )
            ]
        ),
    )
    client.models.configs.list = AsyncMock(return_value=MagicMock(data=[lora]))
    client.models.retrieve = AsyncMock(return_value=retrieved)

    resolved = await resolve_model_and_config(
        _cli_config(client),
        "Qwen/Qwen3.5-9B",
        config_id="cr_lora",
    )

    client.models.configs.list.assert_awaited_once_with(reference_model_id="ml_pub")
    assert resolved.config.id == "cr_lora"
    assert (
        construct_model_path(resolved.model, resolved.revision_id)
        == "projects/proj_public/models/ml_pub/revisions/rv_1"
    )


@pytest.mark.asyncio
async def test_resolve_model_display_name_skips_config_lookup() -> None:
    retrieved = _private_model(
        id="ml_pub",
        projectId="proj_public",
        name="Qwen/Qwen3.5-9B-BF16",
        baseModelId=None,
    )
    client = MagicMock()
    client.models.retrieve = AsyncMock(return_value=retrieved)
    client.models.configs.list = AsyncMock()

    name = await resolve_model_display_name(
        _cli_config(client),
        "projects/proj_public/models/ml_pub/revisions/rv_1",
        fallback="ml_pub",
    )

    assert name == "Qwen/Qwen3.5-9B-BF16"
    client.models.retrieve.assert_awaited_once_with(id="ml_pub", project_id="proj_public")
    client.models.configs.list.assert_not_awaited()


@pytest.mark.asyncio
async def test_public_model_prefers_exact_name_match_over_substring_matches() -> None:
    """When list_supported(search=...) returns multiple models, prefer exact name match."""
    exact = _supported_model(
        id="sm_exact",
        name="deepseek-ai/DeepSeek-R1",
        deploymentProfiles=[
            _profile(
                model="projects/proj_public/models/ml_r1",
                modelName="deepseek-ai/DeepSeek-R1",
                certifiedConfigRevisionId="cr_r1",
                profileId="cr_r1",
                config="projects/proj_public/configs/cr_r1",
            )
        ],
    )
    variant = _supported_model(
        id="sm_variant",
        name="deepseek-ai/DeepSeek-R1-0528",
        deploymentProfiles=[
            _profile(
                model="projects/proj_public/models/ml_r1_0528",
                modelName="deepseek-ai/DeepSeek-R1-0528",
                certifiedConfigRevisionId="cr_r1_0528",
                profileId="cr_r1_0528",
                config="projects/proj_public/configs/cr_r1_0528",
            )
        ],
    )
    client = MagicMock()
    client.whoami = AsyncMock(return_value=_whoami())
    client.models.list_supported = AsyncMock(return_value=MagicMock(data=[variant, exact]))

    resolved = await resolve_model_and_config(
        _cli_config(client),
        "deepseek-ai/DeepSeek-R1",
        config_id=None,
    )

    assert resolved.model.id == "ml_r1"
    assert resolved.model.name == "deepseek-ai/DeepSeek-R1"
    assert resolved.config.id == "cr_r1"


@pytest.mark.asyncio
async def test_public_model_prefers_exact_profile_model_name_match() -> None:
    """When list_supported(search=...) returns multiple models, prefer exact profile modelName match."""
    exact = _supported_model(
        id="sm_exact",
        name="meta-llama/Llama-3-8b",
        deploymentProfiles=[
            _profile(
                model="projects/proj_public/models/ml_fp16",
                modelName="meta-llama/Llama-3-8B-FP16",
                certifiedConfigRevisionId="cr_fp16",
                profileId="cr_fp16",
                config="projects/proj_public/configs/cr_fp16",
            )
        ],
    )
    variant = _supported_model(
        id="sm_variant",
        name="meta-llama/Llama-3-8B-FP16-Turbo",
        deploymentProfiles=[
            _profile(
                model="projects/proj_public/models/ml_turbo",
                modelName="meta-llama/Llama-3-8B-FP16-Turbo",
                certifiedConfigRevisionId="cr_turbo",
                profileId="cr_turbo",
                config="projects/proj_public/configs/cr_turbo",
            )
        ],
    )
    client = MagicMock()
    client.whoami = AsyncMock(return_value=_whoami())
    client.models.list_supported = AsyncMock(return_value=MagicMock(data=[variant, exact]))

    resolved = await resolve_model_and_config(
        _cli_config(client),
        "meta-llama/Llama-3-8B-FP16",
        config_id=None,
    )

    assert resolved.model.id == "ml_fp16"
    assert resolved.model.name == "meta-llama/Llama-3-8B-FP16"
    assert resolved.config.id == "cr_fp16"


@pytest.mark.asyncio
async def test_public_model_prefers_exact_name_match_over_profile_match() -> None:
    """Exact SupportedModel.name match takes precedence over a profile modelName match on another model."""
    exact_name = _supported_model(
        id="sm_exact",
        name="org/M",
        deploymentProfiles=[
            _profile(
                model="projects/proj_public/models/ml_m",
                modelName="org/M",
                certifiedConfigRevisionId="cr_m",
                profileId="cr_m",
                config="projects/proj_public/configs/cr_m",
            )
        ],
    )
    profile_alias = _supported_model(
        id="sm_turbo",
        name="org/M-Turbo",
        deploymentProfiles=[
            _profile(
                model="projects/proj_public/models/ml_turbo",
                modelName="org/M",
                certifiedConfigRevisionId="cr_turbo",
                profileId="cr_turbo",
                config="projects/proj_public/configs/cr_turbo",
            )
        ],
    )
    client = MagicMock()
    client.whoami = AsyncMock(return_value=_whoami())
    client.models.list_supported = AsyncMock(return_value=MagicMock(data=[profile_alias, exact_name]))

    resolved = await resolve_model_and_config(
        _cli_config(client),
        "org/M",
        config_id=None,
    )

    assert resolved.model.id == "ml_m"
    assert resolved.model.name == "org/M"
    assert resolved.config.id == "cr_m"


@pytest.mark.asyncio
async def test_public_model_handles_none_supported_models_data() -> None:
    """When list_supported returns data=None, raise ValueError instead of TypeError."""
    client = MagicMock()
    client.whoami = AsyncMock(return_value=_whoami())
    client.models.list_supported = AsyncMock(return_value=MagicMock(data=None))

    with pytest.raises(ValueError, match="Model org/M not found."):
        await resolve_model_and_config(
            _cli_config(client),
            "org/M",
            config_id=None,
        )
