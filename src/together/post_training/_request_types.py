"""Stable handwritten request types shared across generated operation variants."""

from __future__ import annotations

from collections.abc import Mapping, Iterable
from typing_extensions import Required, TypedDict

from ..types.post_training.loss_type import LossType
from ..types.post_training.dro_loss_params import DroLossParams
from ..types.post_training.ppo_loss_params import PpoLossParams
from ..types.post_training.dppo_loss_params import DppoLossParams
from ..types.post_training.grpo_loss_params import GrpoLossParams
from ..types.post_training.cispo_loss_params import CispoLossParams
from ..types.post_training.model_input_param import ModelInput
from ..types.post_training.tensor_data_param import TensorDataParam as TensorData
from ..types.post_training.cross_entropy_loss_params import CrossEntropyLossParams
from ..types.post_training.score_centering_loss_params import ScoreCenteringLossParams
from ..types.post_training.stability_info_segment_param import StabilityInfoSegment


class LossConfig(TypedDict, total=False):
    """Loss selector and built-in loss parameters.

    Attributes:
        type: Selects the loss, and with it which ``*_params`` field is read. Setting
            a params field belonging to another loss is rejected client-side: it is
            always a mistake, and the server would otherwise drop it silently.
        cross_entropy_params: Read when ``type`` is ``LOSS_TYPE_CROSS_ENTROPY``.
        grpo_params: Read when ``type`` is ``LOSS_TYPE_GRPO``.
        ppo_params: Read when ``type`` is ``LOSS_TYPE_PPO``.
        cispo_params: Read when ``type`` is ``LOSS_TYPE_CISPO``.
        dro_params: Read when ``type`` is ``LOSS_TYPE_DRO``.
        dppo_params: Read when ``type`` is ``LOSS_TYPE_DPPO``.
        score_centering_params: Optional importance weighting and KL penalty for
            ``LOSS_TYPE_SCORE_CENTERING``.
    """

    type: Required[LossType]
    cross_entropy_params: CrossEntropyLossParams
    grpo_params: GrpoLossParams
    ppo_params: PpoLossParams
    cispo_params: CispoLossParams
    dro_params: DroLossParams
    dppo_params: DppoLossParams
    score_centering_params: ScoreCenteringLossParams


class Sample(TypedDict, total=False):
    """One training sample in a forward or forward-backward request.

    Attributes:
        model_input: The tokens the sample predicts *from*: ``(prompt + response)[:-1]``.
        loss_fn_inputs: Per-target loss tensors, each with one slot per token of
            ``model_input``, keyed by their public input names. Slot ``i`` describes the
            token predicted at ``model_input`` position ``i``, i.e.
            ``(prompt + response)[i + 1]``. At runtime each value may also be a
            one-dimensional torch tensor, numpy array, or numeric list; the clients coerce
            it to a ``TensorData`` before submitting. The annotation stays narrow, as
            tinker's own ``LossFnInputs`` does, so a type-checked caller passing an array
            needs a ``cast``.
        routed_experts_key: Opaque routing key returned with the sampled sequence.
            Relay it unchanged to replay the same expert selections during training.
        stability_info_segments: Required only for ``LOSS_TYPE_SCORE_CENTERING``.
            Pass each sequence's ``capture_key`` with the offset of its first generated
            token in ``target_tokens`` (the prompt length minus one for a single turn).
            The segments must cover all trained targets without overlapping.
            Use one sampling temperature per training request and pass the
            corresponding generated-token ``logprobs`` unchanged.
    """

    model_input: Required[ModelInput]
    loss_fn_inputs: Required[Mapping[str, TensorData]]
    routed_experts_key: str
    stability_info_segments: Iterable[StabilityInfoSegment]
