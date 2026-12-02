from __future__ import annotations

import re
from typing import Literal, Optional, Annotated
from pathlib import Path

from cyclopts import Parameter

from together.lib.cli.utils.config import CLIConfigParameter
from together.types.finetune_response import TrainingTypeFullTrainingType
from together.lib.cli.utils._json_mode import exit_with_message
from together.lib.cli.components.loader import show_loading_status
from together.lib.cli.api.models.download import download as download_model

_FT_JOB_WITH_STEP_REGEX = r"^ft-[\dabcdef-]+:\d+$"


OutputDirParam = Annotated[
    Optional[Path],
    Parameter(
        name=["--output-dir", "-o"],
        help="Directory to write the checkpoint files into; defaults to the checkpoint's name",
    ),
]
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
    """Download a fine-tuning checkpoint from the Together model registry."""
    if re.match(_FT_JOB_WITH_STEP_REGEX, fine_tune_id):
        if checkpoint_step is not None:
            raise ValueError(
                f"Fine-tuning job ID {fine_tune_id} contains a colon to specify the step to download, but `checkpoint_step` "
                "was also set. Remove one of the step specifiers to proceed."
            )
        fine_tune_id, step_text = fine_tune_id.split(":")
        checkpoint_step = int(step_text)

    ft_job = await show_loading_status(
        "Retrieving fine-tuning job...", config.client.fine_tuning.retrieve(fine_tune_id)
    )

    # A full fine-tune saves only the model. A LoRA job saves the merged model and the adapter,
    # and "default" means the merged model.
    is_full_training = isinstance(ft_job.training_type, TrainingTypeFullTrainingType)
    if is_full_training and checkpoint_type in {"merged", "adapter"}:
        raise ValueError("Only DEFAULT checkpoint type is allowed for FullTrainingType")
    artifact = "adapter" if checkpoint_type == "adapter" else "model"

    object_id: str | None = None
    object_name: str | None = None
    revision_id: str | None = None
    # The job holds the registry ids of its final checkpoint; step 0 also means the final one.
    if not checkpoint_step and artifact == "adapter":
        object_id = ft_job.adapter_object_id
        object_name = ft_job.adapter_object_name
        revision_id = ft_job.adapter_object_revision_id
    elif not checkpoint_step:
        object_id = ft_job.api_model_object_id
        object_name = ft_job.api_model_object_name
        revision_id = ft_job.api_model_object_revision_id
    else:
        checkpoints = await config.client.fine_tuning.list_checkpoints(fine_tune_id)
        for checkpoint in checkpoints.data:
            if checkpoint.step != checkpoint_step or checkpoint.checkpoint != artifact:
                continue
            object_id = checkpoint.object_id
            object_name = checkpoint.object_name
            revision_id = checkpoint.object_revision_id

    if object_id is None:
        at_step = f" at step {checkpoint_step}" if checkpoint_step else ""
        message = (
            f"Fine-tuning job {fine_tune_id} has no {artifact} checkpoint{at_step} in the model registry. "
            "The job may not be completed yet, or it did not save this checkpoint."
        )
        exit_with_message(f"[red]Error:[/red] {message}", error=message, diagnostic="Checkpoint not in model registry")

    # Registry names look like "<project_slug>/<name>"; the default directory is the name.
    default_dir = Path((object_name or object_id).split("/")[-1])
    await download_model(
        model_id=object_id,
        local_path=output_dir or default_dir,
        revision=revision_id,
        config=config,
    )
