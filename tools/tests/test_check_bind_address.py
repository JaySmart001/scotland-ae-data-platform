"""infra/sqlserver/check_bind_address.sh, run against fixed ifconfig output."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "infra" / "sqlserver" / "check_bind_address.sh"

# Shaped like macOS ifconfig: en0 is the Wi-Fi LAN, bridge100 a Parallels
# shared network, vmnet8 a VMware one, bridge0 the Thunderbolt bridge.
IFCONFIG = """\
lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384
\tinet 127.0.0.1 netmask 0xff000000
en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tinet 192.168.55.50 netmask 0xffffff00 broadcast 192.168.55.255
bridge0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tinet 169.254.10.1 netmask 0xffff0000
bridge100: flags=8a63<UP,BROADCAST,SMART,RUNNING,ALLMULTI,SIMPLEX,MULTICAST> mtu 1500
\tinet 10.211.55.2 netmask 0xffffff00 broadcast 10.211.55.255
vmnet8: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tinet 172.16.100.1 netmask 0xffffff00 broadcast 172.16.100.255
utun3: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1500
\tinet 10.8.0.2 --> 10.8.0.1 netmask 0xffffff00
"""


def run(tmp_path: Path, address: str | None, env_file: str | None = None) -> subprocess.CompletedProcess[str]:
    fake = tmp_path / "ifconfig.txt"
    fake.write_text(IFCONFIG)
    if env_file is not None:
        (tmp_path / ".env").write_text(env_file)
    env = {"PATH": "/usr/bin:/bin", "IFCONFIG": f"cat {fake}"}
    if address is not None:
        env["SQLSERVER_BIND_ADDRESS"] = address
    return subprocess.run(
        ["sh", str(SCRIPT)], cwd=tmp_path, env=env, capture_output=True, text=True, check=False
    )


@pytest.mark.parametrize("address", [None, "", "127.0.0.1", "10.211.55.2", "172.16.100.1"])
def test_allows_loopback_and_vm_networks(tmp_path: Path, address: str | None) -> None:
    result = run(tmp_path, address)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("address", "reason"),
    [
        ("0.0.0.0", "every interface"),
        ("::", "every interface"),
        ("192.168.55.50", "belongs to en0"),  # the Mac's own LAN address
        ("10.8.0.2", "belongs to utun3"),  # a VPN tunnel
        ("169.254.10.1", "not a private IPv4"),
        ("10.37.129.2", "isn't assigned"),  # a VM network that isn't up
        ("8.8.8.8", "not a private IPv4"),
        ("fe80::1", "not a private IPv4"),
        ("localhost", "not a private IPv4"),
    ],
)
def test_refuses_anything_reachable_beyond_the_mac(tmp_path: Path, address: str, reason: str) -> None:
    result = run(tmp_path, address)
    assert result.returncode == 1
    assert reason in result.stderr


def test_reads_dot_env_when_the_environment_has_no_value(tmp_path: Path) -> None:
    assert run(tmp_path, None, "SQLSERVER_BIND_ADDRESS=0.0.0.0\n").returncode == 1
    assert run(tmp_path, None, 'SQLSERVER_BIND_ADDRESS="10.211.55.2"\n').returncode == 0


def test_environment_wins_over_dot_env(tmp_path: Path) -> None:
    assert run(tmp_path, "127.0.0.1", "SQLSERVER_BIND_ADDRESS=0.0.0.0\n").returncode == 0
