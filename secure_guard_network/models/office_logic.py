# -*- coding: utf-8 -*-
"""Office address-range rules. Pure Python (no Odoo imports) so they are unit-tested standalone
and shared by secure_guard_network (validation) and secure_guard_device (suggesting an office
from the public IP the server observed)."""
# sg-allow-ip: the RFC 1918 / CGNAT / ULA ranges below are protocol constants, not company addresses.
import ipaddress
import re


def parse_cidrs(text):
    """Office public address ranges, one per line / comma. Bad lines are reported, not ignored."""
    nets, bad = [], []
    for raw in re.split(r'[\n,;]+', text or ''):
        raw = raw.strip()
        if not raw or raw.startswith('#'):
            continue
        try:
            nets.append(ipaddress.ip_network(raw, strict=False))
        except ValueError:
            bad.append(raw)
    return nets, bad


_NON_PUBLIC = [ipaddress.ip_network(n) for n in (
    '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '100.64.0.0/10', 'fc00::/7')]


def _is_non_public(addr):
    return (addr.is_loopback or addr.is_link_local or addr.is_multicast or addr.is_unspecified
            or any(addr.version == n.version and addr in n for n in _NON_PUBLIC))


def match_office(ip, offices):
    """``offices``: iterable of (office_id, cidr_text). Longest-prefix match wins.
    -> office_id or None. Private (RFC 1918 / CGNAT / ULA), loopback, link-local and invalid
    addresses never match, so an office range can never be hit by an internal address.
    (Documentation ranges such as 203.0.113.0/24 do match, which keeps tests and examples simple.)"""
    try:
        addr = ipaddress.ip_address((ip or '').strip())
    except ValueError:
        return None
    if _is_non_public(addr):
        return None
    best_id, best_len = None, -1
    for office_id, text in offices:
        nets, _bad = parse_cidrs(text)
        for net in nets:
            if addr.version == net.version and addr in net and net.prefixlen > best_len:
                best_id, best_len = office_id, net.prefixlen
    return best_id


