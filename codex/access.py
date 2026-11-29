"""Host-only, allow-list, and internal-network access checks."""

import ipaddress
from pathlib import Path
from typing import Any

from flask import request

from codex.storage.json_store import read_json

_INTERNAL_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "fc00::/7",
        "::1/128",
        "fe80::/10",
    )
)


def _parse_address(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | ipaddress.IPv4Network | ipaddress.IPv6Network:
    try:
        if "/" in value:
            return ipaddress.ip_network(value, strict=False)
        return ipaddress.ip_address(value)
    except ValueError as error:
        raise ValueError(f"Invalid IP address or CIDR range: {value}") from error


def is_loopback(address: str) -> bool:
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def is_address_allowed(address: str, allowed: list[str]) -> bool:
    try:
        remote = ipaddress.ip_address(address)
    except ValueError:
        return False

    for configured in allowed:
        parsed = _parse_address(configured)
        if isinstance(parsed, (ipaddress.IPv4Address, ipaddress.IPv6Address)):
            if remote == parsed:
                return True
        elif remote.version == parsed.version and remote in parsed:
            return True
    return False


def is_internal_address(address: str) -> bool:
    try:
        remote = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(remote, ipaddress.IPv6Address) and remote.ipv4_mapped:
        remote = remote.ipv4_mapped
    return any(
        remote.version == network.version and remote in network
        for network in _INTERNAL_NETWORKS
    )


def load_access_settings(data_dir: str | Path) -> dict[str, Any]:
    return read_json(Path(data_dir) / "settings.json", document_type="settings")


def bind_host_for_settings(settings: dict[str, Any]) -> str:
    return "127.0.0.1" if settings["access_mode"] == "host_only" else "0.0.0.0"


def deny_unapproved_request(settings: dict[str, Any]) -> tuple[str, int] | None:
    remote_address = request.remote_addr
    if not remote_address:
        return "Forbidden", 403

    if settings["access_mode"] == "host_only":
        if is_loopback(remote_address):
            return None
    elif settings["access_mode"] == "allow_list":
        if is_address_allowed(remote_address, settings["allowed_ips"]):
            return None
    elif settings["access_mode"] == "internal":
        if is_internal_address(remote_address):
            return None

    return "Forbidden", 403
