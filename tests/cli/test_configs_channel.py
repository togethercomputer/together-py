from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from together import omit
from together.types.models.config import Config
from together.lib.cli.api.models._utils import config_channel_args, config_channel_query, format_config_channels
from together.lib.cli.api.models.configs.list import list as list_configs


def _config(**overrides: Any) -> Config:
    body: dict[str, Any] = {
        "id": "cr_1",
        "projectId": "proj",
        "referenceModel": "projects/proj/models/ml_1",
        "referenceModelId": "ml_1",
        "selectors": [{"key": "accelerator_type", "value": "nvidia-h100-80gb"}],
        "certifications": [],
    }
    body.update(overrides)
    return Config.construct(**body)


def test_config_channel_query_maps_the_flag_to_the_enum() -> None:
    assert config_channel_query(None) is None
    assert config_channel_query("stable") == {"channel": "CONFIG_CHANNEL_STABLE"}
    assert config_channel_query("rc") == {"channel": "CONFIG_CHANNEL_RC"}
    # The public listing rejects the serverless channel, so the CLI never sends it.
    for unsupported in ("serverless", "nightly"):
        with pytest.raises(ValueError):
            config_channel_query(unsupported)


def test_config_channel_args_types_stable_and_queries_the_rest() -> None:
    assert config_channel_args(None) == (omit, None)
    assert config_channel_args("stable") == ("CONFIG_CHANNEL_STABLE", None)
    assert config_channel_args("rc") == (omit, {"channel": "CONFIG_CHANNEL_RC"})
    # The public listing rejects the serverless channel, so the CLI never sends it.
    with pytest.raises(ValueError):
        config_channel_args("serverless")


def test_format_config_channels_reads_the_membership_label() -> None:
    assert format_config_channels(_config()) == ""
    assert (
        format_config_channels(_config(channels=["CONFIG_CHANNEL_STABLE", "CONFIG_CHANNEL_RC"]))
        == "Stable, Release candidate"
    )
    assert format_config_channels(_config(channels=["CONFIG_CHANNEL_RC"])) == "Release candidate"
    assert format_config_channels(_config(channels=["CONFIG_CHANNEL_NEW"])) == "New"


@pytest.mark.asyncio
async def test_list_passes_the_channel_as_typed_argument_or_query(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "together.lib.cli.api.models.configs.list.resolve_model_reference",
        AsyncMock(return_value=SimpleNamespace(reference_model=None, reference_model_id="ml_1")),
    )
    config = MagicMock()
    config.json = False
    config.client.models.configs.list = AsyncMock(
        return_value=SimpleNamespace(data=[_config(channels=["CONFIG_CHANNEL_STABLE"])], next_cursor=None)
    )

    await list_configs("ml_1", channel="stable", config=config)
    kwargs = config.client.models.configs.list.call_args.kwargs
    assert kwargs["channel"] == "CONFIG_CHANNEL_STABLE"
    assert kwargs["extra_query"] is None

    await list_configs("ml_1", channel="rc", config=config)
    kwargs = config.client.models.configs.list.call_args.kwargs
    assert kwargs["channel"] is omit
    assert kwargs["extra_query"] == {"channel": "CONFIG_CHANNEL_RC"}

    await list_configs("ml_1", config=config)
    kwargs = config.client.models.configs.list.call_args.kwargs
    assert kwargs["channel"] is omit
    assert kwargs["extra_query"] is None
