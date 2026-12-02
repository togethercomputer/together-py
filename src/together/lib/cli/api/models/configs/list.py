from __future__ import annotations

from typing import Literal, Optional
from typing_extensions import Annotated

from cyclopts import Parameter

from together import omit
from together._utils._json import openapi_dumps
from together.lib.cli.utils.config import CLIConfigParameter
from together.lib.cli.utils._console import console
from together.lib.cli.api.models._utils import print_configs_table, config_channel_query
from together.lib.cli.components.loader import show_loading_status
from together.lib.cli.utils._mock_pagination import AfterParameter
from together.lib.cli.api.endpoints._utils._resolve_model import resolve_model_reference


async def list(
    model: Annotated[
        str,
        Parameter(help="Model ID, resource path, or name to filter configs for", required=True),
    ],
    *,
    limit: Annotated[Optional[int], Parameter(help="Maximum configs to return")] = None,
    after: AfterParameter = None,
    channel: Annotated[
        Optional[Literal["stable", "serverless", "rc"]],
        Parameter(
            help=(
                "Release channel to list: stable (what the Model Garden pins), serverless "
                "(what serverless production serves) or rc (newest certified; internal). "
                "Omit for the server's default."
            )
        ),
    ] = None,
    config: CLIConfigParameter,
) -> None:
    """List model configs usable by endpoint deployments."""
    reference = await resolve_model_reference(config, model)
    response = await show_loading_status(
        "Loading model configs...",
        config.client.models.configs.list(
            reference_model=reference.reference_model or omit,
            reference_model_id=reference.reference_model_id or omit,
            limit=limit if limit is not None else omit,
            after=after or omit,
            # The channel rides as a raw query parameter until the SDK's typed
            # `channel` argument is generated from the spec.
            extra_query=config_channel_query(channel),
        ),
    )

    if config.json:
        console.print_json(openapi_dumps(response).decode("utf-8"))
        return

    print_configs_table(response.data or [], empty_message="No model configs found.")
    if response.next_cursor:
        console.print("\n[blue dim]To display the next page, run:[/blue dim]")
        channel_flag = f" --channel {channel}" if channel else ""
        console.print(
            f"  [dim]-[/dim] [white]tg models configs {model}{channel_flag} --after {response.next_cursor}[/white]"
        )
