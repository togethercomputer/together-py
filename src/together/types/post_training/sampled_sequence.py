# File generated from our OpenAPI spec by Stainless. See CONTRIBUTING.md for details.

from typing import List, Union, Optional

from ..._models import BaseModel
from .stop_reason import StopReason

__all__ = ["SampledSequence"]


class SampledSequence(BaseModel):
    """A single generated completion sequence with tokens and logprobs"""

    prompt_cache_hit_tokens: int
    """
    Number of model input tokens served from the prefix cache while generating this
    sequence.
    """

    stop_reason: StopReason
    """Reason for stopping generation"""

    tokens: List[Union[str, int]]
    """Generated token IDs"""

    capture_key: Optional[str] = None
    """
    Names everything captured while generating this sequence: its MoE routing (with
    `return_routed_experts`), stability information (with `capture_stability_info`),
    or both. Present whenever anything was captured, and equal to
    `routed_experts_key` whenever routing was. Treat it as opaque and relay it
    unchanged: when the sequence's `routed_experts_key` is present, in
    `TrainingSample.routed_experts_key` to replay this sequence's expert selection
    during training; when stability information was captured, in a
    `TrainingSample.stability_info_segments` entry to train with
    LOSS_TYPE_SCORE_CENTERING against the distribution this sequence was sampled
    from.
    """

    logprobs: Optional[List[float]] = None
    """Log probabilities for each generated token.

    With `capture_stability_info` enabled, these use the sampling temperature.
    Otherwise they use temperature 1.
    """

    routed_experts_key: Optional[str] = None
    """Opaque key for reusing this sequence's expert selections during training.

    Pass it unchanged with the corresponding training sample. Absent for
    non-mixture-of-experts models or when `return_routed_experts` is disabled.
    """
