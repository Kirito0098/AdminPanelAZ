"""`_compress_cidrs_to_limit`: subquadratic dedup with an unchanged contract."""

from __future__ import annotations

import ipaddress
import random

import netaddr
import pytest

from app.services.cidr.pipeline import route_limits
from app.services.cidr.pipeline.ipv4_ranges import collapse_cidrs, format_ipv4_cidr, parse_ipv4_cidr
from app.services.cidr.pipeline.parsers import _normalize_cidrs


def _distinct_cidrs(count, base=10):
    return [f"{base}.{index // 256}.{index % 256}.0/24" for index in range(count)]


class _ContainsCounter:
    def __init__(self):
        self.calls = 0
        self._original = None

    def __enter__(self):
        counter = self
        self._original = netaddr.IPNetwork.__contains__

        def wrapped(self_net, other):
            counter.calls += 1
            return counter._original(self_net, other)

        netaddr.IPNetwork.__contains__ = wrapped
        return self

    def __exit__(self, *exc):
        netaddr.IPNetwork.__contains__ = self._original


def _reference_compress(cidrs, limit):
    """Original quadratic implementation used as a differential oracle."""
    normalized = _normalize_cidrs(cidrs)
    if not normalized:
        return [], None

    if limit is None or int(limit) <= 0:
        return [], {
            "strategy": "supernet_compaction",
            "original_cidr_count": len(normalized),
            "compressed_cidr_count": 0,
            "target_limit": 0,
            "aggregation_method": "netaddr",
        }

    target_limit = int(limit)
    networks = [netaddr.IPNetwork(value) for value in normalized]

    non_redundant = []
    sorted_networks = sorted(networks, key=lambda n: (int(n.ip), -n.prefixlen))

    for net in sorted_networks:
        is_redundant = False
        for other in non_redundant:
            if net in other:
                is_redundant = True
                break
        if not is_redundant:
            non_redundant = [n for n in non_redundant if n not in net]
            non_redundant.append(net)

    if len(non_redundant) < len(normalized):
        if len(non_redundant) <= target_limit:
            compressed = [
                str(net) for net in sorted(non_redundant, key=lambda n: (int(n.ip), n.prefixlen))
            ]
            return compressed, {
                "strategy": "netaddr_deduplicate_overlaps",
                "original_cidr_count": len(normalized),
                "compressed_cidr_count": len(compressed),
                "target_limit": target_limit,
                "aggregation_method": "netaddr",
            }
    else:
        if len(normalized) <= target_limit:
            return normalized, None

    trimmed = sorted(non_redundant, key=lambda n: (n.prefixlen, int(n.ip)))[:target_limit]
    compressed = [str(net) for net in trimmed]
    return compressed, {
        "strategy": "netaddr_trim_to_limit",
        "original_cidr_count": len(normalized),
        "compressed_cidr_count": len(compressed),
        "target_limit": target_limit,
        "aggregation_method": "netaddr",
        "trimmed_to_limit": True,
    }


def test_compress_cidrs_is_subquadratic():
    n = 5000
    cidrs = _distinct_cidrs(n)

    with _ContainsCounter() as counter:
        compressed, meta = route_limits._compress_cidrs_to_limit(cidrs, 2_000_000)

    assert counter.calls < 10 * n, counter.calls
    assert meta is None
    assert len(compressed) == n
    assert set(compressed) == set(_normalize_cidrs(cidrs))


@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5])
def test_compress_cidrs_matches_reference_algorithm(seed):
    rng = random.Random(seed)
    cidrs = []
    for _ in range(120):
        first = rng.choice([10, 11, 172, 192])
        second = rng.randrange(0, 256)
        prefix = rng.randint(8, 30)
        cidrs.append(f"{first}.{second}.{rng.randrange(0, 256)}.{rng.randrange(0, 256)}/{prefix}")
    cidrs.extend([cidrs[0], cidrs[1], "10.0.0.0/8", "11.0.0.0/8"])

    for limit in (None, 0, 1, 5, 20, 60, 1000):
        expected = _reference_compress(cidrs, limit)
        actual = route_limits._compress_cidrs_to_limit(cidrs, limit)
        assert actual == expected, (seed, limit)


@pytest.mark.parametrize(
    "raw",
    [
        "10.1.2.3/8", "10.1.2.3", "0.0.0.0/0", "255.255.255.255/32", "10.0.0.0/08",
        "10.0.0.0/255.255.0.0", "10.0.0.0/0.0.0.255",
        "", "/", "10.0.0.0/", "10.0.0.0/33", "10.0.0.0/-1", "10.0.0.0/8/8", "10.0.0/8", "10.0.0.256/8",
        "010.0.0.0/8", "10.0.0.0 /8", " 10.0.0.0/8", "10.0.0.0/٨", "١٠.0.0.0/8", "10.0.0.0\x00/8", "::/64",
    ],
)
def test_parse_ipv4_cidr_matches_stdlib(raw):
    try:
        expected = str(ipaddress.IPv4Network(raw, strict=False))
    except ValueError:
        with pytest.raises(ValueError):
            parse_ipv4_cidr(raw)
    else:
        assert format_ipv4_cidr(*parse_ipv4_cidr(raw)) == expected


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_collapse_cidrs_matches_stdlib(seed):
    rng = random.Random(seed)
    cidrs = [f"10.0.{rng.randrange(8)}.{rng.randrange(256)}/{rng.randint(20, 32)}" for _ in range(300)]
    cidrs += ["0.0.0.0/9", "0.128.0.0/9", "255.255.255.254/32", "255.255.255.255/32"]
    cidrs = rng.sample(cidrs, rng.randrange(20, len(cidrs)))
    expected = ipaddress.collapse_addresses(ipaddress.ip_network(c, strict=False) for c in cidrs)
    assert collapse_cidrs(cidrs) == [str(network) for network in expected]
