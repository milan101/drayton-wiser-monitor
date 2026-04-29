from __future__ import annotations

import argparse
import concurrent.futures
import ipaddress
import re
import socket
import subprocess
import sys
from dataclasses import dataclass
from typing import Iterable


DEFAULT_TIMEOUT_SECONDS = 0.6


@dataclass(frozen=True)
class ProbeResult:
    ip: str
    hostname: str | None
    domain_status: int | None
    network_status: int | None
    setup_status: int | None
    score: int

    @property
    def likely_wiser(self) -> bool:
        return self.score >= 3


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Find a Drayton Wiser Heat Hub on the local Wi-Fi network."
    )
    parser.add_argument(
        "--network",
        help="Network to scan, for example 192.168.0.0/24. Usually not needed.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help="Connection timeout per host in seconds.",
    )
    args = parser.parse_args()

    networks = [ipaddress.ip_network(args.network, strict=False)] if args.network else discover_networks()
    if not networks:
        print("Could not work out your local network. Try: python -m app.discovery --network 192.168.0.0/24")
        return 2

    print("Scanning these local networks:")
    for network in networks:
        print(f"  - {network}")
    print()

    results = scan_networks(networks, args.timeout)
    likely = [result for result in results if result.likely_wiser]

    if not likely:
        print("No Wiser Heat Hub was detected.")
        print("Check that this computer is on the same Wi-Fi/LAN as the Heat Hub, then try again.")
        print("If you know your router subnet, run for example:")
        print("  python -m app.discovery --network 192.168.0.0/24")
        return 1

    print("Likely Wiser Heat Hub found:")
    for result in sorted(likely, key=lambda item: item.score, reverse=True):
        host = f" ({result.hostname})" if result.hostname else ""
        print(f"  - {result.ip}{host}")
        print(f"    WISER_HOST={result.ip}")

    print()
    print("Next step: put the Heat Hub into setup mode and fetch its secret.")
    print("The README has the full step-by-step instructions.")
    return 0


def discover_networks() -> list[ipaddress.IPv4Network]:
    networks: set[ipaddress.IPv4Network] = set()
    networks.update(_windows_ipconfig_networks())

    default_ip = _default_route_ip()
    if default_ip:
        networks.add(ipaddress.ip_network(f"{default_ip}/24", strict=False))

    return sorted(networks, key=lambda network: (int(network.network_address), network.prefixlen))


def scan_networks(networks: Iterable[ipaddress.IPv4Network], timeout: float) -> list[ProbeResult]:
    hosts: list[str] = []
    for network in networks:
        hosts.extend(str(host) for host in bounded_hosts(network))

    with concurrent.futures.ThreadPoolExecutor(max_workers=96) as executor:
        results = list(executor.map(lambda ip: probe_host(ip, timeout), hosts))
    return [result for result in results if result is not None]


def bounded_hosts(network: ipaddress.IPv4Network) -> Iterable[ipaddress.IPv4Address]:
    if network.num_addresses <= 1024:
        return network.hosts()

    default_ip = _default_route_ip()
    if default_ip and ipaddress.ip_address(default_ip) in network:
        return ipaddress.ip_network(f"{default_ip}/24", strict=False).hosts()
    return list(network.hosts())[:1024]


def probe_host(ip: str, timeout: float) -> ProbeResult | None:
    domain_status = http_status(ip, "/data/v2/domain/", timeout)
    network_status = http_status(ip, "/data/v2/network/", timeout)
    setup_status = http_status(ip, "/secret/", timeout)
    if domain_status is None and network_status is None and setup_status is None:
        return None

    hostname = reverse_name(ip)
    score = 0
    if hostname and "wiserheat" in hostname.lower():
        score += 4
    if domain_status == 401:
        score += 2
    if network_status == 401:
        score += 1
    if setup_status == 401:
        score += 1

    return ProbeResult(
        ip=ip,
        hostname=hostname,
        domain_status=domain_status,
        network_status=network_status,
        setup_status=setup_status,
        score=score,
    )


def http_status(ip: str, path: str, timeout: float) -> int | None:
    try:
        with socket.create_connection((ip, 80), timeout=timeout) as sock:
            sock.settimeout(timeout)
            request = (
                f"GET {path} HTTP/1.1\r\n"
                f"Host: {ip}\r\n"
                "Connection: close\r\n"
                "\r\n"
            ).encode("ascii")
            sock.sendall(request)
            response = sock.recv(128).decode("ascii", errors="ignore")
    except OSError:
        return None

    match = re.match(r"HTTP/\d(?:\.\d)?\s+(\d{3})", response)
    return int(match.group(1)) if match else None


def reverse_name(ip: str) -> str | None:
    try:
        return socket.gethostbyaddr(ip)[0]
    except OSError:
        return None


def _default_route_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            ip = sock.getsockname()[0]
    except OSError:
        return None
    return ip if _is_private_ipv4(ip) else None


def _windows_ipconfig_networks() -> set[ipaddress.IPv4Network]:
    if not sys.platform.startswith("win"):
        return set()

    try:
        output = subprocess.check_output(["ipconfig"], text=True, encoding="utf-8", errors="ignore")
    except (OSError, subprocess.SubprocessError):
        return set()

    networks: set[ipaddress.IPv4Network] = set()
    blocks = re.split(r"\n\s*\n", output)
    for block in blocks:
        gateway_match = re.search(r"Default Gateway[^\n:]*:\s*([0-9.]+)", block)
        if not gateway_match:
            continue
        ip_match = re.search(r"IPv4 Address[^\n:]*:\s*([0-9.]+)", block)
        mask_match = re.search(r"Subnet Mask[^\n:]*:\s*([0-9.]+)", block)
        if not ip_match or not mask_match:
            continue
        gateway = gateway_match.group(1)
        if not _is_private_ipv4(gateway):
            continue
        ip = ip_match.group(1)
        mask = mask_match.group(1)
        if not _is_private_ipv4(ip):
            continue
        try:
            networks.add(ipaddress.ip_network(f"{ip}/{mask}", strict=False))
        except ValueError:
            continue
    return networks


def _is_private_ipv4(value: str) -> bool:
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    return bool(ip.version == 4 and ip.is_private and not ip.is_loopback and not ip.is_link_local)


if __name__ == "__main__":
    raise SystemExit(main())
