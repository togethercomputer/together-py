from __future__ import annotations

from typing import Optional

from together import omit
from together.types import Endpoint
from together.lib.cli.utils.config import CLIConfigParameter
from together.types.endpoint_ip_allowlist_param import EndpointIPAllowlistParam


def parse_ip_allowlist(value: Optional[str]) -> Optional[EndpointIPAllowlistParam]:
    if value is None:
        return None
    cidrs = [entry.strip() for entry in value.split(",") if entry.strip()]
    if not cidrs:
        raise ValueError("--ip-allowlist requires at least one IP address or CIDR range.")
    return {"cidrs": cidrs}


async def update_endpoint_ip_allowlist(
    config: CLIConfigParameter,
    endpoint: Endpoint,
    ip_allowlist: EndpointIPAllowlistParam,
) -> Endpoint:
    return await config.client.endpoints.update(
        endpoint.id,
        ip_allowlist=ip_allowlist,
        update_mask="ipAllowlist",
        etag=endpoint.etag or omit,
    )
