"""Translate Tinker's StableReinforce provenance and KL settings to Score Centering."""

from __future__ import annotations

import math
from collections.abc import Mapping

import numpy as np

from .. import StabilityInfoSegment, ScoreCenteringLossParams
from ._compat import types
from .._losses import validate_keys
from ...types.post_training.tensor_data_param import TensorDataParam


def stable_reinforce_params(values: Mapping[str, float | str]) -> ScoreCenteringLossParams:
    # Tinker enables k1 by default. The native API defaults to no KL and k3.
    validate_keys(
        "loss_fn_config for 'stable_reinforce'",
        values.keys(),
        required=frozenset(),
        optional=frozenset({"kl_coeff", "kl_estimator"}),
    )
    coeff = values.get("kl_coeff", 0.01)
    if isinstance(coeff, bool) or not isinstance(coeff, (int, float)) or not math.isfinite(coeff) or coeff < 0:
        raise ValueError("stable_reinforce requires a finite, non-negative kl_coeff")
    estimator = values.get("kl_estimator", "k1")
    if estimator not in ("k1", "k3"):
        raise ValueError("stable_reinforce requires kl_estimator='k1' or 'k3'")
    return ScoreCenteringLossParams(
        kl_coeff=coeff,
        kl_estimator="SCORE_CENTERING_KL_ESTIMATOR_K1" if estimator == "k1" else "SCORE_CENTERING_KL_ESTIMATOR_K3",
    )


def recorded_sequence_id(key: str | None, length: int) -> str:
    """Keep the original length with the opaque key so a datum can be built in another process."""
    if not key:
        raise RuntimeError("record_stability_info=True but the sampled sequence has no capture_key")
    return f"stable:{length}:{key}"


def _capture_key(span: types.SampledProvenanceSpan) -> str:
    prefix, _, rest = span.sequence_id.partition(":")
    length, _, key = rest.partition(":")
    if prefix != "stable" or not key:
        raise ValueError("stable_reinforce needs sequence IDs sampled with record_stability_info=True")
    if span.offset != 0 or span.length <= 0 or str(span.length) != length:
        raise ValueError("Each sampled loss span must cover its full recorded sequence starting at offset 0")
    return key


def stable_reinforce_inputs(datum: types.Datum) -> tuple[list[StabilityInfoSegment], TensorDataParam]:
    """Translate already-shifted loss spans. Only sampled targets contribute to the loss."""
    spans = datum.loss_fn_input_spans
    if datum.model_input_spans is None or spans is None:
        raise ValueError("stable_reinforce requires both provenance span lists. Use Datum.with_provenance().")
    # Datum's constructor accepts spans directly, bypassing with_provenance's length checks.
    size = datum.model_input.length
    if sum(span.length for span in datum.model_input_spans) != size:
        raise ValueError("stable_reinforce model_input_spans must cover the model input")
    if sum(span.length for span in spans) != size or any(
        len(datum.loss_fn_inputs[name].to_numpy()) != size for name in ("target_tokens", "advantages", "logprobs")
    ):
        raise ValueError("stable_reinforce loss_fn_input_spans and tensors must cover every target")

    # The sampler-learner KL term also applies to sampled tokens with zero advantage.
    weights = np.zeros(size, dtype=np.float32)
    segments: list[StabilityInfoSegment] = []
    offset = 0
    for span in spans:
        if isinstance(span, types.SampledProvenanceSpan):
            segments.append(StabilityInfoSegment(key=_capture_key(span), offset=offset, length=span.length))
            weights[offset : offset + span.length] = 1
        offset += span.length
    if not segments:
        raise ValueError("stable_reinforce requires a SampledProvenanceSpan on the targets")
    if np.any(datum.loss_fn_inputs["advantages"].to_numpy()[weights == 0] != 0):
        raise ValueError("stable_reinforce requires zero advantage on prompt targets")
    for name in ("mask", "weights"):
        if name in datum.loss_fn_inputs and not np.array_equal(datum.loss_fn_inputs[name].to_numpy(), weights):
            raise ValueError(f"stable_reinforce {name} must match the sampled target spans")
    return segments, TensorDataParam(data=weights.tolist(), dtype="float32")
