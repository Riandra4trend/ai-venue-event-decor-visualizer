from __future__ import annotations

import ipaddress
from functools import lru_cache

from starlette.requests import HTTPConnection

from app.core.config import ANY_PROXY, get_settings

CLIENT_IP_HEADER = "cf-connecting-ip"
UNKNOWN_CLIENT = "unknown"

Network = ipaddress.IPv4Network | ipaddress.IPv6Network


@lru_cache(maxsize=16)
def _networks(entries: tuple[str, ...]) -> tuple[Network, ...]:
    return tuple(ipaddress.ip_network(entry, strict=False) for entry in entries if entry != ANY_PROXY)


def is_trusted_proxy(peer: str, entries: tuple[str, ...]) -> bool:
    if ANY_PROXY in entries:
        return True
    try:
        address = ipaddress.ip_address(peer)
    except ValueError:
        return False
    return any(address.version == network.version and address in network for network in _networks(entries))


def parse_ip(value: str | None) -> str | None:
    try:
        return str(ipaddress.ip_address((value or "").strip()))
    except ValueError:
        return None


def resolve_client_ip(conn: HTTPConnection) -> str:
    peer = conn.client.host if conn.client and conn.client.host else None
    entries = tuple(get_settings().TRUSTED_PROXY_IPS)
    if peer and entries and is_trusted_proxy(peer, entries):
        forwarded = parse_ip(conn.headers.get(CLIENT_IP_HEADER))
        if forwarded:
            return forwarded
    return peer or UNKNOWN_CLIENT


__all__ = ["CLIENT_IP_HEADER", "is_trusted_proxy", "parse_ip", "resolve_client_ip"]
