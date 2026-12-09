# File generated from our OpenAPI spec by Stainless. See CONTRIBUTING.md for details.

from typing import Union
from typing_extensions import Annotated, TypeAlias

from ..._utils import PropertyInfo
from .fixed_billing_line_item import FixedBillingLineItem
from .usage_billing_line_item import UsageBillingLineItem

__all__ = ["BillingUsageLineItem"]

BillingUsageLineItem: TypeAlias = Annotated[
    Union[UsageBillingLineItem, FixedBillingLineItem], PropertyInfo(discriminator="type")
]
