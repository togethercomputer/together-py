# File generated from our OpenAPI spec by Stainless. See CONTRIBUTING.md for details.

from __future__ import annotations

from typing_extensions import Required, TypedDict

from .._types import SequenceNotStr

__all__ = ["EndpointIPAllowlistParam"]


class EndpointIPAllowlistParam(TypedDict, total=False):
    """Addresses allowed to call an endpoint for inference.

    While an endpoint has a list, inference requests from an address not on it are refused with HTTP 403.
    """

    cidrs: Required[SequenceNotStr[str]]
    """
    At most 200 IPv4 or IPv6 addresses or CIDR ranges, such as `203.0.113.7` or
    `203.0.113.0/24`. Responses return each entry as a CIDR range in canonical form
    (`203.0.113.7/32`).
    """
