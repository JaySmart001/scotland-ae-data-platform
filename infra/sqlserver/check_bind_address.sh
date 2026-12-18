#!/bin/sh
# Refuses any SQLSERVER_BIND_ADDRESS that would expose SQL Server beyond
# this machine (ADR 0014). Allowed: empty or 127.0.0.1 (the default,
# loopback only), or a private IPv4 address that belongs to one of this
# Mac's virtual machine network interfaces, so a Windows VM can reach
# the port and nothing on the LAN or the internet can.
#
# Reads the variable from the environment first, then .env, the same
# precedence docker compose uses. IFCONFIG overrides the command that
# lists interfaces, so the tests can feed it fixed output.
set -eu

address="${SQLSERVER_BIND_ADDRESS-}"
if [ -z "$address" ] && [ -f .env ]; then
    address="$(sed -n 's/^SQLSERVER_BIND_ADDRESS=//p' .env | tail -n 1 | tr -d "\"'" | tr -d '[:space:]')"
fi

case "$address" in
    "" | 127.0.0.1)
        exit 0
        ;;
    0.0.0.0 | "::" | "[::]")
        echo "SQLSERVER_BIND_ADDRESS=$address would publish SQL Server on every interface, including the local network. Use the Mac's address on the VM network instead (docs/powerbi/README.md)." >&2
        exit 1
        ;;
esac

# Private IPv4 ranges only: 10/8, 172.16/12, 192.168/16.
if ! echo "$address" | grep -Eq '^(10\.[0-9]{1,3}|172\.(1[6-9]|2[0-9]|3[01])|192\.168)\.[0-9]{1,3}\.[0-9]{1,3}$'; then
    echo "SQLSERVER_BIND_ADDRESS=$address is not a private IPv4 address. Only 127.0.0.1 or the Mac's address on a VM network is allowed." >&2
    exit 1
fi

# The address has to sit on a hypervisor's virtual interface: bridge100
# and up (Parallels and VMware Fusion through macOS's vmnet), vmnet* or
# vnic*. A private address on en0 is the Mac's own LAN address, which
# the rest of the local network can reach.
interface="$(${IFCONFIG:-ifconfig} | awk -v want="$address" '
    /^[^ \t]/ { name = $1; sub(/:$/, "", name) }
    $1 == "inet" && $2 == want { print name; exit }
')"

case "$interface" in
    bridge1[0-9][0-9] | vmnet[0-9]* | vnic[0-9]*)
        exit 0
        ;;
    "")
        echo "SQLSERVER_BIND_ADDRESS=$address isn't assigned to any interface on this machine. Start the VM first, then read the address with ifconfig." >&2
        exit 1
        ;;
    *)
        echo "SQLSERVER_BIND_ADDRESS=$address belongs to $interface, which isn't a virtual machine network. Binding there would expose SQL Server to whatever that interface connects to." >&2
        exit 1
        ;;
esac
