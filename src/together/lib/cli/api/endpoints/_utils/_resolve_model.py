from __future__ import annotations

import re
from typing import NamedTuple

from together import NotFoundError
from together.types import Model, Endpoint
from together.types.models.config import Config
from together.lib.cli.utils.config import CLIConfigParameter
from together.lib.cli.utils._whoami import project_of
from together.types.supported_model import SupportedModel
from together.lib.cli.utils._console import console
from together.lib.cli.utils._json_mode import is_json_mode
from together.types.supported_model_deployment_profile import SupportedModelDeploymentProfile
from together.lib.cli.api.endpoints._utils._resolve_config import (
    find_config,
    choose_config,
    resolve_configs,
    config_from_profile,
    config_from_explicit_ref,
    validate_requested_config,
)

# Logic for resolving a model + config from a user input string
#
# 1. Raw model id (e.g. ml_...)
#    → retrieve from --project when it was passed; config via baseModelId / id
#    → else GET /configs?referenceModelId=... (public / reference models)
#    The client's default project is not a --project. A public id that is also
#    retrievable there must stay on the catalog path (ab and shadow included).
# 2. Full model path (projects/.../models/...)
#    → retrieve that model (keep it as the deploy target), resolve config via
#      baseModelId (or the model id when it is itself a reference model).
#      Preserve an optional /revisions/... pin on the deploy path.
# 3. Named model (prefix/model-name)
#    a. prefix == project slug → list private models by name, resolve config via
#       baseModelId (path 1), but deploy the custom model path
#    b. otherwise → search supported-models (exactly one), resolve config from
#       deployment profiles
#
# Deployment-profile config selection:
#   - one profile + no --config → use that profile's config
#   - --config given → use the profile whose config matches
# After either path, re-validate against the user's --config when provided.
MODEL_PATH_RE = re.compile(r"^projects/([^/]+)/models/([^/]+)(?:/revisions/([^/]+))?$")


class ResolvedModelAndConfig(NamedTuple):
    model: Model
    config: Config
    revision_id: str | None = None


class ResolvedModelReference(NamedTuple):
    reference_model: str | None
    reference_model_id: str | None


async def resolve_model_reference(config: CLIConfigParameter, model_input: str) -> ResolvedModelReference:
    """Resolve a model ID, resource path, or name for a configs API filter."""
    path_match = MODEL_PATH_RE.match(model_input)
    if path_match:
        project_id, model_id = path_match.group(1), path_match.group(2)
        return ResolvedModelReference(f"projects/{project_id}/models/{model_id}", None)

    if "/" not in model_input:
        return ResolvedModelReference(None, model_input)

    project = project_of(await config.client.whoami())
    prefix, _, _name = model_input.partition("/")
    if project is not None and prefix == project.slug:
        model = await _find_private_model_by_name(config, model_input)
        if model.base_model:
            return ResolvedModelReference(model.base_model, None)
        if model.base_model_id:
            return ResolvedModelReference(None, model.base_model_id)
        return ResolvedModelReference(construct_model_path(model), None)

    supported_models = await config.client.models.list_supported(search=model_input)
    exact_matches = [m for m in supported_models.data if m.name == model_input]
    matches = exact_matches or supported_models.data
    if not matches:
        raise ValueError(f"Model {model_input} not found.")
    if len(matches) > 1:
        raise ValueError(f"""Multiple models found for "{model_input}".

Please specify a more specific model name. To find a matching model, try this:
- tg models public --search {model_input}""")

    supported_model = matches[0]
    if supported_model.base_model:
        return ResolvedModelReference(supported_model.base_model, None)
    if supported_model.base_model_id:
        return ResolvedModelReference(None, supported_model.base_model_id)
    raise ValueError(f"Model {model_input} has no usable base model reference.")


async def resolve_model_display_name(
    config: CLIConfigParameter,
    model_path: str | None,
    *,
    fallback: str | None = None,
) -> str:
    """Look up a friendly model name without pairing a deploy config.

    GET/list only need the display name. Going through ``resolve_model_and_config``
    fails when the model has multiple configs, even though the deployment already
    has one pinned.
    """
    fallback_name = fallback or model_path or ""
    match = MODEL_PATH_RE.match(model_path or "")
    if match is None:
        return fallback_name
    try:
        model = await config.client.models.retrieve(id=match.group(2), project_id=match.group(1))
    except Exception:
        return fallback_name
    return model.name or fallback_name


async def load_model(config: CLIConfigParameter, model_input: str) -> Model | None:
    """Load a project model. None means public-name or reference-id resolution."""
    path_match = MODEL_PATH_RE.match(model_input)
    if path_match:
        try:
            return await config.client.models.retrieve(id=path_match.group(2), project_id=path_match.group(1))
        except NotFoundError:
            return None

    if "/" not in model_input:
        # A bare id is a project model only when --project was passed. The
        # client's default project is not a substitute: a public id that is
        # also retrievable there would deploy projects/<user>/models/...
        # instead of the catalog path. A miss falls through to configs.
        if not config.project_id:
            return None
        try:
            return await config.client.models.retrieve(id=model_input, project_id=config.project_id)
        except (NotFoundError, ValueError):
            return None

    project = project_of(await config.client.whoami())
    project_slug = project.slug if project is not None else None
    prefix, _, _name = model_input.partition("/")
    if project_slug is None or prefix != project_slug:
        return None
    return await _find_private_model_by_name(config, model_input)


async def resolve_model_and_config(
    config: CLIConfigParameter,
    model_input: str,
    *,
    config_id: str | None = None,
) -> ResolvedModelAndConfig:
    """Resolve a deployable model and the config revision to pair with it."""
    return await resolve_loaded_model(
        config,
        model_input,
        await load_model(config, model_input),
        config_id=config_id,
    )


async def resolve_loaded_model(
    config: CLIConfigParameter,
    model_input: str,
    model: Model | None,
    *,
    config_id: str | None = None,
) -> ResolvedModelAndConfig:
    """Pair a model from :func:`load_model` with a config. Does not look it up again."""
    path_match = MODEL_PATH_RE.match(model_input)
    if path_match:
        if model is None:
            raise ValueError(f"Model {model_input} not found.")
        return await _resolve_config_for_model(
            config,
            model,
            reference_model_id=_reference_model_id(model),
            config_id=config_id,
            model_input=model_input,
            revision_id=path_match.group(3),
        )

    if "/" not in model_input:
        if model is not None:
            return await _resolve_config_for_model(
                config,
                model,
                reference_model_id=_reference_model_id(model),
                config_id=config_id,
                model_input=model_input,
            )
        return await _resolve_via_configs(config, model_input, config_id=config_id, model_input=model_input)

    if model is not None:
        # Config comes from the base/reference model; deploy path stays the custom model.
        return await _resolve_config_for_model(
            config,
            model,
            reference_model_id=_reference_model_id(model),
            config_id=config_id,
            model_input=model_input,
        )
    return await _resolve_public_model_and_config(config, model_input, config_id=config_id)


def _reference_model_id(model: Model) -> str:
    reference_model_id = model.base_model_id or model.id
    assert reference_model_id is not None
    return reference_model_id


async def _resolve_config_for_model(
    config: CLIConfigParameter,
    model: Model,
    *,
    reference_model_id: str,
    config_id: str | None,
    model_input: str,
    revision_id: str | None = None,
) -> ResolvedModelAndConfig:
    if config_id is not None:
        # Explicit --config: never membership-check against the client-side list.
        # Enrich from known reference ids when possible (owning projectId / selectors);
        # otherwise forward the bare id and let the API validate compatibility.
        selected = await _lookup_explicit_config(
            config,
            config_id,
            reference_model_ids=_model_config_reference_ids(model, reference_model_id),
        )
        return ResolvedModelAndConfig(model=model, config=selected, revision_id=revision_id)

    selected = await choose_config(
        config,
        await resolve_configs(config, reference_model_id),
        None,
        model=model_input,
    )
    return ResolvedModelAndConfig(model=model, config=selected, revision_id=revision_id)


def _model_config_reference_ids(model: Model, reference_model_id: str) -> list[str]:
    """Ids to list configs against for an explicit ``--config`` enrichment lookup.

    Derived models may register configs on their own id while ``base_model_id`` is
    still set, so searching only the base misses valid per-model configs.
    """
    ids: list[str] = []
    for candidate in (reference_model_id, model.id, model.base_model_id):
        if candidate and candidate not in ids:
            ids.append(candidate)
    return ids


async def _lookup_explicit_config(
    config: CLIConfigParameter,
    config_id: str,
    *,
    reference_model_ids: list[str],
) -> Config:
    for reference_model_id in reference_model_ids:
        selected = find_config(await resolve_configs(config, reference_model_id), config_id)
        if selected is not None:
            return selected
    return config_from_explicit_ref(config_id, project_id=config.project_id)


async def _resolve_via_configs(
    config: CLIConfigParameter,
    reference_model_id: str,
    *,
    config_id: str | None,
    model_input: str,
) -> ResolvedModelAndConfig:
    """Resolve a public/reference model id through the configs API.

    The deploy target is the config's reference model — correct when the user
    passed a bare reference-model id that is not retrievable under --project.
    """
    configs = await resolve_configs(config, reference_model_id)
    if config_id is not None:
        # Need the config body for referenceModel before we can load the model.
        # If it's missing from the list, we cannot forward a bare stub here.
        selected = find_config(configs, config_id)
        if selected is None:
            raise ValueError(
                f"Config {config_id} is not valid for model {model_input}. "
                "Use `tg models configs <model-id>` to list configs."
            )
    else:
        selected = await choose_config(config, configs, None, model=model_input)
    model = await _retrieve_model_from_reference(config, selected, model_input=model_input)
    return ResolvedModelAndConfig(model=model, config=selected)


async def _retrieve_model_from_reference(
    config: CLIConfigParameter,
    selected: Config,
    *,
    model_input: str,
) -> Model:
    """Load the named model via config.referenceModel (projects/.../models/...)."""
    path = selected.reference_model or ""
    match = MODEL_PATH_RE.match(path)
    if match:
        project_id, model_id = match.group(1), match.group(2)
    elif selected.reference_model_id and selected.project_id:
        project_id, model_id = selected.project_id, selected.reference_model_id
    else:
        raise ValueError(f"Config {selected.id} has no usable reference model path.")

    try:
        return await config.client.models.retrieve(id=model_id, project_id=project_id)
    except NotFoundError:
        raise ValueError(f"Model {model_input} not found.") from None


async def _find_private_model_by_name(config: CLIConfigParameter, name: str) -> Model:
    bare = name.rsplit("/", 1)[-1]
    matches: list[Model] = []
    async for model in config.client.models.list():
        if model.name == name or model.name == bare or model.name.rsplit("/", 1)[-1] == bare:
            matches.append(model)

    if not matches:
        raise ValueError(f"Model {name} not found.")
    if len(matches) > 1:
        raise ValueError(f"""Multiple models found for "{name}".
Please specify a more specific model ID. To find a more specific model variant to use, try this:

- tg models public --search {name}
""")
    return matches[0]


def _profile_matches_config(profile: SupportedModelDeploymentProfile, config_id: str) -> bool:
    if profile.certified_config_revision_id == config_id:
        return True
    if profile.profile_id == config_id:
        return True
    if profile.config and (profile.config == config_id or profile.config.endswith(f"/configs/{config_id}")):
        return True
    return False


def _profile_model_id(profile: SupportedModelDeploymentProfile) -> str:
    match = MODEL_PATH_RE.match(profile.model or "")
    if match:
        return match.group(2)
    if profile.model and "/" in profile.model:
        return profile.model.rsplit("/", 1)[-1]
    return profile.model or ""


def _config_reference_ids(
    public_model: SupportedModel,
    profiles: list[SupportedModelDeploymentProfile],
) -> list[str]:
    """Model ids to list configs against. Base first, then each distinct profile model.

    Per-quantization profiles can point at different model resources (BF16 → ml_pub,
    FP8 → ml_fp8). A project config is filtered by whichever of those it references,
    so searching only ``base_model_id`` or ``profiles[0]`` misses a valid LoRA.
    """
    ids: list[str] = []

    def add(model_id: str | None) -> None:
        if model_id and model_id not in ids:
            ids.append(model_id)

    add(public_model.base_model_id)
    match = MODEL_PATH_RE.match(public_model.base_model or "")
    if match:
        add(match.group(2))
    for profile in profiles:
        add(_profile_model_id(profile))
    return ids


def _profile_cli_model(profile: SupportedModelDeploymentProfile) -> str:
    return getattr(profile, "api_model_name", None) or _profile_model_id(profile)


def _profile_matches_model_name(profile: SupportedModelDeploymentProfile, model_input: str) -> bool:
    return getattr(profile, "api_model_name", None) == model_input


def _filter_supported_models(models: list[SupportedModel], model_input: str) -> list[SupportedModel]:
    exact_name_matches = [m for m in models if m.name == model_input]
    if exact_name_matches:
        return exact_name_matches
    exact_profile_matches = [
        m
        for m in models
        if any(_profile_matches_model_name(profile, model_input) for profile in (m.deployment_profiles or []))
    ]
    if exact_profile_matches:
        return exact_profile_matches
    return models


def _profile_config_id(profile: SupportedModelDeploymentProfile) -> str:
    return profile.certified_config_revision_id or profile.profile_id or ""


def _profile_gpu(profile: SupportedModelDeploymentProfile) -> str:
    if profile.gpu_count or profile.gpu_type:
        return f"{profile.gpu_count or '?'}x {profile.gpu_type or '?'}"
    return ""


def _ambiguous_profile_error(profiles: list[SupportedModelDeploymentProfile], *, detail: str) -> str:
    choices = "; ".join(
        f"model={_profile_cli_model(profile)} config={_profile_config_id(profile)}" for profile in profiles
    )
    return f"{detail} Choices: {choices}" if choices else detail


def _print_deployment_profiles(profiles: list[SupportedModelDeploymentProfile], *, model_input: str) -> None:
    from together.lib.cli.components.list import ListTable

    table = ListTable(f"Available configs for {model_input}")
    table.add_primary_column("Model", ratio=3)
    table.add_column("Config", ratio=2)
    table.add_column("Quant")
    table.add_column("GPUs")
    table.add_column("Parallelism")

    for profile in profiles:
        table.add_row(
            _profile_cli_model(profile),
            _profile_config_id(profile),
            profile.quantization or "",
            _profile_gpu(profile),
            profile.parallelism or "",
        )
    console.print(table)

    example = profiles[0]
    example_model = _profile_cli_model(example)
    example_config = _profile_config_id(example)
    console.print("\n[blue dim]Pick one and rerun with both flags, for example:[/blue dim]")
    console.print(
        f"  [dim]-[/dim] [white]tg endpoints deploy --model {example_model} "
        f"--config {example_config} --endpoint <ENDPOINT>[/white]"
    )


def _select_deployment_profile(
    profiles: list[SupportedModelDeploymentProfile],
    *,
    model_input: str,
    config_id: str | None,
) -> SupportedModelDeploymentProfile | None:
    """Return a uniquely matching public profile, or ``None`` to try the configs API.

    ``None`` means ``--config`` was given but matched no public profile. The caller
    should look up project-specific configs (LoRA / custom hardware) before erroring.
    """
    if len(profiles) == 1:
        profile = profiles[0]
        if config_id is not None and not _profile_matches_config(profile, config_id):
            return None
        return profile

    if config_id is None:
        detail = f"Multiple configs found for {model_input}. Pass --model <model-id> and --config <config-id>."
        if is_json_mode():
            raise ValueError(_ambiguous_profile_error(profiles, detail=detail))
        _print_deployment_profiles(profiles, model_input=model_input)
        raise ValueError(detail)

    matching = [profile for profile in profiles if _profile_matches_config(profile, config_id)]
    if len(matching) == 0:
        return None
    if len(matching) > 1:
        detail = (
            f"Multiple profiles for {model_input} match config {config_id}. "
            "Pass a more specific --model <model-id> from the table above."
        )
        if is_json_mode():
            raise ValueError(_ambiguous_profile_error(matching, detail=detail))
        _print_deployment_profiles(matching, model_input=model_input)
        raise ValueError(detail)
    return matching[0]


async def _resolve_public_model_and_config(
    config: CLIConfigParameter,
    model_input: str,
    *,
    config_id: str | None = None,
) -> ResolvedModelAndConfig:
    supported_models = await config.client.models.list_supported(search=model_input)
    matches = _filter_supported_models(supported_models.data or [], model_input)
    if not matches:
        raise ValueError(f"Model {model_input} not found.")
    if len(matches) != 1:
        raise ValueError(f"""Multiple models found for "{model_input}".

Please specify a more specific model ID. To find a more specific model variant to use, try this:
- tg models public --search {model_input}""")

    public_model = matches[0]
    profiles = public_model.deployment_profiles or []
    if not profiles:
        raise ValueError(f"Model {model_input} has no deployment profiles.")

    matching_profile_names = [profile for profile in profiles if _profile_matches_model_name(profile, model_input)]
    candidate_profiles = matching_profile_names or profiles
    profile = _select_deployment_profile(
        candidate_profiles,
        model_input=model_input,
        config_id=config_id,
    )
    if profile is None:
        # --config didn't match a public profile (LoRA / project-specific configs live
        # on the configs API, not in deploymentProfiles).
        assert config_id is not None
        fallback = await _resolve_explicit_config_for_public_model(
            config,
            public_model_name=public_model.name,
            reference_model_ids=_config_reference_ids(public_model, candidate_profiles),
            config_id=config_id,
            model_input=model_input,
            profiles=candidate_profiles,
        )
        if fallback is not None:
            return fallback
        _print_deployment_profiles(candidate_profiles, model_input=model_input)
        raise ValueError(
            f"Config {config_id} is not valid for model {model_input}. Use a --config from the table above."
        )

    match = MODEL_PATH_RE.match(profile.model or "")
    if not match:
        raise ValueError(f"Invalid model path: {profile.model}")
    project_id, model_id, revision_id = match.group(1), match.group(2), match.group(3)

    selected_config = validate_requested_config(
        config_from_profile(profile),
        config_id,
        project_id=config.project_id,
    )
    model = Model.construct(
        id=model_id,
        projectId=project_id,
        name=_profile_cli_model(profile) or public_model.name or model_id,
    )
    return ResolvedModelAndConfig(model=model, config=selected_config, revision_id=revision_id)


async def _resolve_explicit_config_for_public_model(
    config: CLIConfigParameter,
    *,
    public_model_name: str | None,
    reference_model_ids: list[str],
    config_id: str,
    model_input: str,
    profiles: list[SupportedModelDeploymentProfile],
) -> ResolvedModelAndConfig | None:
    """Resolve ``--config`` via the configs API when it isn't a public profile id.

    Lists configs for each reference model id, base first, and stops on the first hit.
    """
    selected: Config | None = None
    for reference_model_id in reference_model_ids:
        selected = find_config(await resolve_configs(config, reference_model_id), config_id)
        if selected is not None:
            break
    if selected is None:
        return None
    selected = validate_requested_config(
        selected,
        config_id,
        project_id=config.project_id,
    )
    model = await _retrieve_model_from_reference(config, selected, model_input=model_input)
    revision_id: str | None = None
    for profile in profiles:
        match = MODEL_PATH_RE.match(profile.model or "")
        if match and match.group(2) == model.id:
            revision_id = match.group(3)
            profile_name = _profile_cli_model(profile)
            if profile_name:
                model = Model.construct(
                    id=model.id,
                    projectId=model.project_id,
                    name=profile_name,
                )
            break
    if not model.name:
        model = Model.construct(
            id=model.id,
            projectId=model.project_id,
            name=public_model_name or model.id,
        )
    return ResolvedModelAndConfig(model=model, config=selected, revision_id=revision_id)


def construct_model_path(model: Model, revision_id: str | None = None) -> str:
    path = f"projects/{model.project_id}/models/{model.id}"
    if revision_id:
        return f"{path}/revisions/{revision_id}"
    return path


async def resolve_endpoint(config: CLIConfigParameter, endpoint_id_or_name: str) -> Endpoint:
    if endpoint_id_or_name.startswith("ep_"):
        return await config.client.endpoints.retrieve(id=endpoint_id_or_name)

    bare_name = endpoint_id_or_name.rsplit("/", 1)[-1]
    # Exact name filter avoids missing endpoints beyond the first list page.
    endpoints = await config.client.endpoints.list(filter=f'name="{bare_name}"')

    project = project_of(await config.client.whoami())
    slug = project.slug if project is not None else None
    qualified_name = (
        endpoint_id_or_name
        if slug is not None and endpoint_id_or_name.startswith(f"{slug}/")
        else f"{slug}/{bare_name}"
        if slug is not None
        else bare_name
    )

    for endpoint in endpoints.data or []:
        if endpoint.name == qualified_name or endpoint.name.rsplit("/", 1)[-1] == bare_name:
            return endpoint

    raise ValueError(f"Endpoint {endpoint_id_or_name} not found.")
