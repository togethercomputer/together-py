# File generated from our OpenAPI spec by Stainless. See CONTRIBUTING.md for details.

from __future__ import annotations

from typing_extensions import Required, TypedDict

from .lora_config_param import LoraConfigParam
from .session_metadata_param import SessionMetadataParam

__all__ = ["SessionCreateParams"]


class SessionCreateParams(TypedDict, total=False):
    model_resources_id: Required[str]
    """ID of the model resource to use for this training session."""

    display_name: str
    """Optional display name used to identify the training session"""

    load_optimizer: bool
    """Whether to restore optimizer state and step from a training checkpoint.

    Omitted or true restores them; false loads weights only with a fresh optimizer
    and step 0. Not valid for inference checkpoints, which have no optimizer state.
    """

    lora_config: LoraConfigParam
    """LoRA adapter configuration for the session.

    Omit for generator-only resources, which use the checkpoint's LoRA settings.
    """

    metadata: SessionMetadataParam
    """Optional auxiliary metadata to associate with the training session"""

    resume_from_checkpoint_id: str
    """Checkpoint ID to resume from.

    LoRA training checkpoints may resume on another model resource with compatible
    base-model weights. Full-weight training checkpoints require the original base
    model. Required for generator-only resources, which accept inference checkpoints
    only.
    """

    resume_from_checkpoint_ref: str
    """
    LoRA adapter in this project's model registry to start the session from, such as
    the adapter of a LoRA fine-tuning job: `together://<adapter_object_id>` or
    `together://<adapter_object_id>@<adapter_object_revision_id>`. The session takes
    the adapter's rank and alpha, and starts at step 0 with a fresh optimizer. The
    adapter must be trained on the resource's base model, which must accept adapters,
    and the resource must be a LoRA resource with a trainer. Mutually exclusive with
    `resume_from_checkpoint_id`.
    """
