#!/usr/bin/env bash
# Read-only Linux host health check.
# Collects CPU load, memory, disk usage, and network interface link state,
# and prints structured key=value diagnostics. It does not change anything.
#
# Usage: bash scripts/host_health.sh [disk_path]

set -u

DISK_PATH="${1:-/}"

echo "host=$(hostname 2>/dev/null || echo unknown)"
echo "checked_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo "kernel=$(uname -r)"

# CPU load averages over 1, 5, and 15 minutes, plus the CPU count.
if [ -r /proc/loadavg ]; then
    read -r load1 load5 load15 _ < /proc/loadavg
    echo "load_1m=${load1}"
    echo "load_5m=${load5}"
    echo "load_15m=${load15}"
fi
echo "cpu_count=$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo unknown)"

# Memory from /proc/meminfo, reported in MiB.
if [ -r /proc/meminfo ]; then
    mem_total_kb=$(awk '/^MemTotal:/ {print $2}' /proc/meminfo)
    mem_avail_kb=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
    echo "mem_total_mib=$((mem_total_kb / 1024))"
    echo "mem_available_mib=$((mem_avail_kb / 1024))"
    if [ "${mem_total_kb}" -gt 0 ]; then
        echo "mem_used_pct=$(( (mem_total_kb - mem_avail_kb) * 100 / mem_total_kb ))"
    fi
fi

# Disk usage for the chosen path. df -P keeps one line per filesystem.
if disk_line=$(df -P "${DISK_PATH}" 2>/dev/null | awk 'NR==2'); then
    echo "disk_path=${DISK_PATH}"
    echo "disk_filesystem=$(echo "${disk_line}" | awk '{print $1}')"
    echo "disk_used_pct=$(echo "${disk_line}" | awk '{print $5}' | tr -d '%')"
    echo "disk_available_kb=$(echo "${disk_line}" | awk '{print $4}')"
else
    echo "disk_path=${DISK_PATH}"
    echo "disk_status=unavailable"
fi

# Network interface link state from sysfs.
for iface_path in /sys/class/net/*; do
    [ -e "${iface_path}" ] || continue
    iface=$(basename "${iface_path}")
    state=$(cat "${iface_path}/operstate" 2>/dev/null || echo unknown)
    echo "nic_${iface}=${state}"
done

echo "uptime_seconds=$(awk '{printf "%d", $1}' /proc/uptime 2>/dev/null || echo unknown)"
