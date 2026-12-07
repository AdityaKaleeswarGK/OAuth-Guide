"""Only let the agent open pages on the public internet.

Visitors and web pages both choose addresses for us. Without this check, someone
could make our server open private addresses, such as its own admin pages.

Known limit: we look the address up just before the request, not during it.
"""

import asyncio
import ipaddress
import socket

import httpx

NAT64 = ipaddress.ip_network("64:ff9b::/96")  # IPv6 addresses that can hide a private IPv4 one


class UnsafeUrl(ValueError):
    """The address must not be opened."""


def is_private_address(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return True
    if ip.version == 6:
        if ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        elif ip in NAT64:
            return True
    return not ip.is_global or ip.is_multicast


async def assert_public_url(raw: str) -> httpx.URL:
    """Return the address if it is safe to open, otherwise raise UnsafeUrl."""
    try:
        url = httpx.URL(raw)
    except (httpx.InvalidURL, TypeError):
        raise UnsafeUrl("Not a valid web address") from None

    host = url.host.lower().rstrip(".")
    if url.scheme not in ("http", "https") or not host:
        raise UnsafeUrl("Only web pages can be read")
    if url.userinfo:
        raise UnsafeUrl("Addresses with logins are not allowed")
    if url.port not in (None, 80, 443):
        raise UnsafeUrl("Unusual ports are not allowed")

    try:
        addresses = {str(ipaddress.ip_address(host))}  # the host is already an IP address
    except ValueError:
        if "." not in host or host.endswith((".local", ".internal", ".localhost", ".test")):
            raise UnsafeUrl("Private addresses are not allowed") from None
        try:
            found = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
        except (OSError, UnicodeError):
            raise UnsafeUrl(f"Could not find {host}") from None
        addresses = {str(item[4][0]) for item in found}

    if not addresses or any(is_private_address(a) for a in addresses):
        raise UnsafeUrl("Private addresses are not allowed")
    return url
