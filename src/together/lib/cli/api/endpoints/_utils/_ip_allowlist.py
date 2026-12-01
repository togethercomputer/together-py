from __future__ import annotations

import ipaddress
from typing import Sequence

from together.types import Endpoint
from together.types.endpoint_ip_allowlist_param import EndpointIPAllowlistParam

# Field / leaf masks match the public update contract: a non-empty set masks the
# whole field; clearing sends an empty cidrs list under the leaf mask.
_FIELD = "ipAllowlist"
_LEAF = f"{_FIELD}.cidrs"


def parse_cidrs(entries: Sequence[str]) -> list[str]:
    """Split space/comma-separated values and return canonical CIDR strings.

    Bare addresses become /32 (IPv4) or /128 (IPv6). Blank fragments between
    separators are dropped; a wholly empty value raises.
    """
    parts = [part for entry in entries for part in entry.replace(",", " ").split()]
    if not parts:
        raise ValueError("needs at least one IP address or CIDR range")
    if any(not entry.replace(",", " ").split() for entry in entries):
        raise ValueError("got an empty value, often from an unset shell variable. The change was not sent.")
    return [_canonical_cidr(part) for part in parts]


def endpoint_ip_allowlist(endpoint: Endpoint) -> list[str]:
    """Entries of the endpoint's IP allowlist; empty when it has none."""
    if endpoint.ip_allowlist is None:
        return []
    return list(endpoint.ip_allowlist.cidrs)


def apply_ip_allowlist_delta(
    current: Sequence[str],
    *,
    allow: Sequence[str] | None,
    remove: Sequence[str] | None,
) -> list[str]:
    """Return the allowlist after --allow-ip / --remove-ip (remove, then allow)."""
    if not allow and not remove:
        raise ValueError("Pass --allow-ip and/or --remove-ip.")

    try:
        allowed = parse_cidrs(allow) if allow else []
    except ValueError as exc:
        raise ValueError(f"--allow-ip {exc}") from exc
    removed: set[str]
    try:
        removed = set(parse_cidrs(remove)) if remove else set()
    except ValueError as exc:
        raise ValueError(f"--remove-ip {exc}") from exc

    # Preserve current order; drop removed; append newly allowed that are not already present.
    current_canonical = [_canonical_cidr(c) for c in current]
    next_cidrs = [c for c in current_canonical if c not in removed]
    seen = set(next_cidrs)
    for cidr in allowed:
        if cidr not in seen:
            next_cidrs.append(cidr)
            seen.add(cidr)
    return next_cidrs


def ip_allowlist_param(cidrs: Sequence[str]) -> EndpointIPAllowlistParam:
    return {"cidrs": list(cidrs)}


def ip_allowlist_update_mask(cidrs: Sequence[str]) -> str:
    """updateMask for a replace: field when non-empty, leaf when clearing."""
    return _FIELD if cidrs else _LEAF


def _canonical_cidr(value: str) -> str:
    try:
        return str(ipaddress.ip_network(value, strict=False))
    except ValueError as exc:
        raise ValueError(f"invalid IP address or CIDR range: {value}") from exc
