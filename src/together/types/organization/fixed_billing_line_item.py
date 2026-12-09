# File generated from our OpenAPI spec by Stainless. See CONTRIBUTING.md for details.

from typing import Dict, Optional
from typing_extensions import Literal

from ..._models import BaseModel

__all__ = ["FixedBillingLineItem", "AppliedCredit"]


class AppliedCredit(BaseModel):
    """Credit covering this usage. Omitted for uncovered usage."""

    type: Literal["PREPAID", "POSTPAID", "CREDIT"]
    """Kind of credit covering this line item."""


class FixedBillingLineItem(BaseModel):
    """A fixed commitment charge in a billing window, such as a reservation."""

    attributes: Dict[str, str]
    """Resource identifiers for attribution, varying by product."""

    cost: str
    """Total cost for this line item in USD as a decimal string."""

    pricing_dimensions: Dict[str, str]
    """Rate-determining dimensions (varies by product).

    Passthrough from Metronome pricing group values.
    """

    product_name: str
    """Metronome product name (e.g. 'Serverless Inference - Input Tokens')."""

    type: Literal["fixed"]
    """A fixed commitment charge, such as a reservation."""

    applied_credit: Optional[AppliedCredit] = None
    """Credit covering this usage. Omitted for uncovered usage."""

    prorated: Optional[bool] = None
    """
    True when the line item is one window's share of a fixed commitment spread
    across its billing period.
    """
