"""Integer IPv4 range arithmetic for the CIDR pipeline.

Pools hold 100k+ prefixes; ``ipaddress`` objects make every pass over them
several times slower. Ranges are inclusive ``(start, end)`` integers.
"""
import ipaddress
from socket import AF_INET, inet_ntoa, inet_pton

IPV4_MAX = (1 << 32) - 1


def parse_ipv4_cidr(value):
    """``ip_network(value, strict=False)`` as ``(start, end)``; ValueError unless IPv4."""
    address, slash, prefix = value.partition("/")
    if not slash:
        prefix = "32"
    if prefix.isascii() and prefix.isdigit() and len(prefix) <= 2 and int(prefix) <= 32:
        try:
            packed = inet_pton(AF_INET, address)
        except (OSError, ValueError):
            pass
        else:
            host_mask = (1 << (32 - int(prefix))) - 1
            end = int.from_bytes(packed, "big") | host_mask
            return end - host_mask, end
    # Netmask notation and the exact error text stay with the standard library.
    network = ipaddress.IPv4Network(value, strict=False)
    return int(network.network_address), int(network.broadcast_address)


def format_ipv4_cidr(start, end):
    """Text of a range that is exactly one CIDR block."""
    return f"{inet_ntoa(start.to_bytes(4, 'big'))}/{32 - (end - start).bit_length()}"


def merge_ranges(ranges):
    """Sorted disjoint ranges; overlapping and adjacent ones are joined."""
    merged = []
    current_start = current_end = None
    for start, end in sorted(ranges):
        if current_start is None:
            current_start, current_end = start, end
        elif start <= current_end + 1:
            if end > current_end:
                current_end = end
        else:
            merged.append((current_start, current_end))
            current_start, current_end = start, end
    if current_start is not None:
        merged.append((current_start, current_end))
    return merged


def split_range(start, end):
    """Minimal CIDR blocks covering the range exactly, as ``(start, end)`` pairs."""
    blocks = []
    while start <= end:
        size = 1 << ((end - start + 1).bit_length() - 1)
        if start:
            size = min(size, start & -start)
        blocks.append((start, start + size - 1))
        start += size
    return blocks


def collapse_ranges(ranges):
    """``ipaddress.collapse_addresses`` for integer ranges."""
    return [block for start, end in merge_ranges(ranges) for block in split_range(start, end)]


def collapse_cidrs(cidrs):
    """Collapse CIDR strings; ValueError if any of them is not IPv4."""
    return [format_ipv4_cidr(*block) for block in collapse_ranges(map(parse_ipv4_cidr, cidrs))]
