# File generated from our OpenAPI spec by Stainless. See CONTRIBUTING.md for details.

from __future__ import annotations

from typing_extensions import Required, TypedDict

__all__ = ["StabilityInfoSegment"]


class StabilityInfoSegment(TypedDict, total=False):
    """
    Places the stability information captured while sampling one sequence on a run of a training sample's target tokens.
    """

    key: Required[str]
    """The `capture_key` returned with the sampled sequence, relayed unchanged."""

    offset: Required[int]
    """Index in this sample's `target_tokens` of the sequence's first generated token."""

    length: int
    """Number of the sequence's generated tokens to place, starting from its first.

    Defaults to all of them; set it lower when this sample keeps only the start of
    the sequence.
    """
