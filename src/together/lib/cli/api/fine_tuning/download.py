from __future__ import annotations

import re
from typing import Literal, Optional, Annotated
from pathlib import Path

from cyclopts import Parameter

from together.lib.cli.utils.config import CLIConfigParameter
from together.types.finetune_response import TrainingTypeFullTrainingType
from together.lib.cli.utils._json_mode import exit_with_message
from together.lib.cli.components.loader import show_loading_status
from together.lib.cli.api.models.download import download as download_model, check_relative_path

_FT_JOB_WITH_STEP_REGEX = r"^ft-[\dabcdef-]+:\d+$"


# TODO: Validate path exists, is not a file, and resolve the path
#     type=click.Path(exists=True, file_okay=False, resolve_path=True),
OutputDirParam = Annotated[Optional[Path], Parameter(name=["--output-dir", "-o"], help="Output directory")]
CheckpointStepParam = Annotated[
    Optional[int],
    Parameter(name=["--checkpoint-step", "-s"], help="Fine-tuning checkpoint to download; defaults to latest if unset"),
]
CheckpointTypeParam = Annotated[
    Optional[Literal["merged", "adapter", "default"]],
    Parameter(
        name=["--checkpoint-type", "-c"],
        help="Checkpoint type ('merged' and 'adapter' apply to LoRA jobs only)",
    ),
]


async def download(
    fine_tune_id: str,
    output_dir: OutputDirParam = None,
    checkpoint_step: CheckpointStepParam = None,
    checkpoint_type: CheckpointTypeParam = None,
    *,
    config: CLIConfigParameter,
) -> None:
    """Download fine-tuning checkpoint."""
    if re.match(_FT_JOB_WITH_STEP_REGEX, fine_tune_id):
        if checkpoint_step is None:
            checkpoint_step = int(fine_tune_id.split(":")[1])
            fine_tune_id = fine_tune_id.split(":")[0]
        else:
            raise ValueError(
                f"Fine-tuning job ID {fine_tune_id} contains a colon to specify the step to download, but `checkpoint_step` "
                "was also set. Remove one of the step specifiers to proceed."
            )

    ft_job = await show_loading_status(
        "Retrieving fine-tuning job...", config.client.fine_tuning.retrieve(fine_tune_id)
    )
    if isinstance(ft_job.training_type, TrainingTypeFullTrainingType) and checkpoint_type in {"merged", "adapter"}:
        raise ValueError("Only DEFAULT checkpoint type is allowed for FullTrainingType")

    # The job holds the registry ids of its final checkpoint; other steps are in its checkpoint list.
    if checkpoint_step:
        artifact = "adapter" if checkpoint_type == "adapter" else "model"
        checkpoints = await config.client.fine_tuning.list_checkpoints(fine_tune_id)
        object_id = revision_id = None
        # The last match wins: at the final step the list has the intermediate save first, then the final checkpoint.
        for checkpoint in checkpoints.data:
            if checkpoint.step == checkpoint_step and checkpoint.checkpoint == artifact:
                object_id, revision_id = checkpoint.object_id, checkpoint.object_revision_id
    elif checkpoint_type == "adapter":
        object_id, revision_id = ft_job.adapter_object_id, ft_job.adapter_object_revision_id
    else:
        object_id, revision_id = ft_job.api_model_object_id, ft_job.api_model_object_revision_id

    if object_id is None:
        message = "This checkpoint is not in the model registry."
        exit_with_message(f"[red]Error:[/red] {message}", error=message)

    if output_dir is None:
        try:
            check_relative_path(object_id, "model object id")
        except ValueError as exc:
            exit_with_message(f"[red]Error:[/red] {exc}", error=str(exc))

    await download_model(
        model_id=object_id, local_path=output_dir or Path(object_id), revision=revision_id, config=config
    )
