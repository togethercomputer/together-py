from __future__ import annotations

from typing import Any, Literal, cast

from rich.rule import Rule
from rich.table import Table
from rich.markup import escape
from rich.padding import Padding

from together.types import Model, ModelWeights
from together.lib.utils import convert_bytes
from together.types.models import Config
from together.lib.utils.tools import format_datetime
from together.lib.cli.utils.config import CLIConfig
from together.lib.cli.utils._console import console
from together.lib.cli.components.list import ListTable
from together.types.model_list_files_response import ModelListFilesResponse
from together.lib.cli.api.endpoints._utils._resolve_model import resolve_model_display_name

_DETAIL_LABEL_WIDTH = 17


def _short_name(fully_qualified_name: str) -> str:
    return fully_qualified_name.rsplit("/", 1)[-1]


def _print_detail_line(label: str, value: str) -> None:
    console.print(f"[dim]│{label:>{_DETAIL_LABEL_WIDTH}}[/dim] {value}")


def _print_detail_header(title: str, name: str) -> None:
    console.rule(
        f"[dim]╭─[/dim] {title} for [bold][primary]{name}[/primary][/bold]",
        style="dim",
        align="left",
    )


def _print_detail_footer() -> None:
    rule = Rule(style="dim")
    console.print("╰" + rule.characters[0] * (console.width - 1), style="dim")


def _readable_visibility(
    visibility: Literal["VISIBILITY_PUBLIC", "VISIBILITY_PRIVATE", "VISIBILITY_INTERNAL"] | None,
) -> str:
    if visibility is None:
        return "Unknown"
    return {
        "VISIBILITY_PUBLIC": "Public",
        "VISIBILITY_PRIVATE": "Private",
        "VISIBILITY_INTERNAL": "Internal",
    }[visibility]


def _format_enum_suffix(value: str, prefix: str) -> str:
    if value.startswith(prefix):
        return value[len(prefix) :].replace("_", " ").title()
    return value


def _format_count(count: str | None) -> str:
    if not count:
        return ""
    try:
        return f"{int(count):,}"
    except ValueError:
        return count


def _print_model_weights(weights: ModelWeights) -> None:
    weights_table = ListTable(show_lines=False)
    weights_table.add_primary_column("Property", ratio=1)
    weights_table.add_column("Value", ratio=2)
    if weights.type:
        weights_table.add_row("Type", _format_enum_suffix(weights.type, "WEIGHTS_TYPE_"))
    if weights.architecture:
        weights_table.add_row("Architecture", weights.architecture)
    if weights.context_length:
        weights_table.add_row("Context length", weights.context_length)
    if weights.draft_speculator_type:
        weights_table.add_row(
            "Draft speculator",
            _format_enum_suffix(weights.draft_speculator_type, "DRAFT_SPECULATOR_TYPE_"),
        )
    if weights.speculator_mechanism:
        weights_table.add_row(
            "Speculator",
            _format_enum_suffix(weights.speculator_mechanism, "SPECULATOR_MECHANISM_"),
        )
    if weights.parameters:
        for entry in weights.parameters.by_dtype or []:
            if entry.dtype and entry.count:
                weights_table.add_row(f"Parameters - {entry.dtype}", _format_count(entry.count))
    if weights_table.table.row_count:
        console.print("\nWeights:")
        console.print(Padding(weights_table, (0, 0)))


async def print_model_detail(
    model: Model,
    *,
    config: CLIConfig | None = None,
    files: ModelListFilesResponse | None = None,
) -> None:
    _print_detail_header("Model Details", _short_name(model.name))
    _print_detail_line("Endpoint string", model.name)
    if model.id:
        _print_detail_line("ID", model.id)
    if model.base_model_id:
        base_model = model.base_model_id
        if config is not None:
            base_model = await resolve_model_display_name(config, model.base_model, fallback=model.base_model_id)
        _print_detail_line("Base model", base_model)
    if model.description:
        _print_detail_line("Description", model.description)
    if model.visibility:
        _print_detail_line("Visibility", _readable_visibility(model.visibility))
    if files is not None:
        if files.revision_id:
            _print_detail_line("Current revision", files.revision_id)
        if files.revision_created_at:
            _print_detail_line("Revision created", format_datetime(files.revision_created_at))
        if files.total_size_bytes:
            size = convert_bytes(float(str(files.total_size_bytes)))
            if size is not None:
                _print_detail_line("Files size", size)
    _print_detail_footer()

    if model.weights:
        _print_model_weights(model.weights)


def print_models_table(models: list[Model], *, empty_message: str) -> None:
    table = ListTable("Models", empty_message=empty_message)
    table.add_primary_column("ID")
    table.add_column("Name", ratio=2)
    for model in models:
        table.add_row(
            model.id or "",
            model.name,
        )
    console.print(table)


_CONFIG_CHANNEL_LABELS = {
    "CONFIG_CHANNEL_STABLE": "Stable",
    "CONFIG_CHANNEL_RC": "Release candidate",
}

_CONFIG_CHANNEL_VALUES = {"stable", "rc"}


def config_channel_query(channel: str | None) -> dict[str, str] | None:
    """Map a ``--channel`` value (stable, rc) to the ``?channel=`` query parameter.

    ``None`` leaves the server's default. Until the SDK's typed ``channel`` argument is
    generated from the spec, the CLI sends it through ``extra_query``.
    """
    if channel is None:
        return None
    if channel not in _CONFIG_CHANNEL_VALUES:
        raise ValueError(f"unknown channel {channel!r}: want stable or rc")
    return {"channel": "CONFIG_CHANNEL_" + channel.upper()}


def format_config_channels(model_config: Config) -> str:
    """Render the release channels a config belongs to, e.g. ``Stable, Release candidate``.

    ``channels`` is read off the response as an extra field until the SDK type carries it.
    """
    raw = getattr(model_config, "channels", None)
    if not isinstance(raw, list):
        return ""
    channels = [str(c) for c in cast("list[object]", raw)]
    return ", ".join(_CONFIG_CHANNEL_LABELS.get(c, _format_enum_suffix(c, "CONFIG_CHANNEL_")) for c in channels)


def print_configs_table(configs: list[Config], *, empty_message: str) -> None:
    table = ListTable("Model Configs", empty_message=empty_message)
    table.add_primary_column("Config ID")
    table.add_column("Description")
    table.add_column("Engine")
    table.add_column("Channels")
    table.add_column("Selectors")
    for config in configs:
        selector_table = Table(show_lines=False, show_header=False, box=None, expand=True)
        selector_table.add_column("Key", style="dim bold", justify="right", ratio=1)
        selector_table.add_column("Value", style="white", justify="left", ratio=2)
        for selector in config.selectors or []:
            selector_table.add_row(selector.key or "", selector.value or "")
        table.add_row(
            config.id or "",
            escape(config_description(config)),
            config_engine(config),
            format_config_channels(config),
            selector_table,
        )
    console.print(table)


_CERTIFICATION_TARGET_LABELS = {
    "CERTIFICATION_TARGET_DE_SERVERLESS": "Serverless",
    "CERTIFICATION_TARGET_MRE": "Dedicated",
}


def _readable_certification_target(target: str) -> str:
    return _CERTIFICATION_TARGET_LABELS.get(target, _format_enum_suffix(target, "CERTIFICATION_TARGET_"))


def _raw_config(model_config: Config) -> dict[str, Any]:
    """The response as sent; description and customEngine aren't in the SDK types yet."""
    return model_config.to_dict()


def config_description(model_config: Config) -> str:
    return str(_raw_config(model_config).get("description") or "")


def config_engine(model_config: Config) -> str:
    return "Custom" if _raw_config(model_config).get("customEngine") else "Managed"


def _tree_lines(value: Any, indent: int = 0) -> list[str]:
    """Render a JSON value as indented ``key: value`` lines, skipping empty fields."""
    pad = "  " * indent
    out: list[str] = []
    if isinstance(value, dict):
        for key, item in cast("dict[str, Any]", value).items():
            if item in (None, "", [], {}):
                continue
            if isinstance(item, (dict, list)):
                out.append(f"{pad}[dim]{escape(str(key))}:[/dim]")
                out.extend(_tree_lines(item, indent + 1))
            else:
                out.append(f"{pad}[dim]{escape(str(key))}:[/dim] {escape(str(item))}")
    elif isinstance(value, list):
        for item in cast("list[Any]", value):
            if isinstance(item, (dict, list)):
                out.append(f"{pad}[dim]-[/dim]")
                out.extend(_tree_lines(item, indent + 1))
            else:
                out.append(f"{pad}[dim]-[/dim] {escape(str(item))}")
    return out


def custom_engine_lines(model_config: Config) -> list[str]:
    return _tree_lines(_raw_config(model_config).get("customEngine") or {}, indent=1)


def print_config_detail(model_config: Config) -> None:
    _print_detail_header("Config Details", model_config.id)
    _print_detail_line("ID", model_config.id)
    _print_detail_line("Project", model_config.project_id)
    _print_detail_line("Reference model", model_config.reference_model)
    if model_config.draft_model:
        _print_detail_line("Draft model", model_config.draft_model)
    if channels := format_config_channels(model_config):
        _print_detail_line("Channels", channels)
    if description := config_description(model_config):
        _print_detail_line("Description", escape(description))
    _print_detail_line("Engine", config_engine(model_config))
    _print_detail_footer()

    if engine := custom_engine_lines(model_config):
        console.print("\nCustom engine:")
        for line in engine:
            console.print(line, highlight=False)

    if model_config.selectors:
        selectors_table = ListTable(show_lines=False)
        selectors_table.add_primary_column("Selector", ratio=1)
        selectors_table.add_column("Value", ratio=2)
        for selector in model_config.selectors:
            selectors_table.add_row(selector.key, selector.value)
        console.print("\nSelectors:")
        console.print(Padding(selectors_table, (0, 0)))

    if model_config.certifications:
        certifications_table = ListTable(show_lines=False)
        certifications_table.add_primary_column("Model", ratio=2)
        certifications_table.add_column("Target")
        certifications_table.add_column("Status")
        certifications_table.add_column("Certified at", width=22, no_wrap=True)
        for certification in model_config.certifications:
            certifications_table.add_row(
                certification.model,
                _readable_certification_target(certification.target),
                _format_enum_suffix(certification.certification_type, "CERTIFICATION_TYPE_"),
                format_datetime(certification.certified_at),
            )
        console.print("\nCertifications:")
        console.print(Padding(certifications_table, (0, 0)))
