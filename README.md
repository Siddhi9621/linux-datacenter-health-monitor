# Linux Data Center Health Monitor

A Python telemetry analyzer and a read-only Linux health script for routine data center checks. The analyzer reads rack sensor data (inlet temperature, humidity, power supply status, and uptime), classifies each rack as normal, warning, critical, or invalid, and builds incident payloads shaped for ServiceNow escalation.

This is a personal engineering project based on environmental and power checks used in data center operations. It reads files and prints results. It does not open tickets or connect to any monitoring system.

## Architecture

| Component | Responsibility |
| --- | --- |
| `telemetry_monitor.py` | Loads CSV or JSON telemetry, applies threshold bands, combines the checks into one rack status, and writes text or JSON output, including ServiceNow-ready incident payloads. |
| `scripts/host_health.sh` | Read-only Bash script that reports CPU load, memory, disk usage, and network interface link state as `key=value` lines. |
| `data/sample_rack_telemetry.csv` | Sample readings for 11 racks covering normal, warning, critical, and invalid cases. |
| `tests/test_telemetry_monitor.py` | Pytest suite for thresholds, power redundancy, uptime, missing or invalid fields, incident payloads, JSON input, the command line, and the Bash script. |

```
linux-datacenter-health-monitor/
├── telemetry_monitor.py
├── scripts/
│   └── host_health.sh
├── data/
│   └── sample_rack_telemetry.csv
├── pytest.ini
├── tests/
│   └── test_telemetry_monitor.py
└── README.md
```

## Thresholds

The bands follow the general shape of ASHRAE recommended ranges for data center inlets. A real site sets its own limits.

| Check | Normal | Warning | Critical |
| --- | --- | --- | --- |
| Inlet temperature | 18–27 °C | below 18 °C or above 27 °C | below 15 °C or above 32 °C |
| Humidity | 30–60 % | below 30 % or above 60 % | below 20 % or above 70 % |
| Power supplies | both OK | one failed (no redundancy) | both failed |
| Uptime | 24 h or more | restarted within 24 h | restarted within 1 h |

A rack takes the worst status of its checks. A row with a missing field, a non-numeric value, or an unknown power supply state is marked `invalid` and does not produce an incident.

Incident payloads use ServiceNow-style fields: `short_description`, `description`, `severity` (2 = High for critical, 3 = Moderate for warning), `category`, `cmdb_ci` (the rack id), and `u_source`.

## How to Run

Requires Python 3.9 or newer and Bash.

```bash
python3 telemetry_monitor.py data/sample_rack_telemetry.csv
python3 telemetry_monitor.py data/sample_rack_telemetry.csv --json
python3 telemetry_monitor.py data/sample_rack_telemetry.csv --incidents-only --output incidents.json
bash scripts/host_health.sh /
```

The analyzer exits with status 1 when any rack is critical, and 2 when the input file cannot be read.

## Sample Output

```
Racks checked: 11
Summary:       normal 2, warning 4, critical 3, invalid 2

  A01    normal    within thresholds
  A02    normal    within thresholds
  A03    warning   inlet_temp_c 28.6 is warning (high)
  A04    critical  inlet_temp_c 33.5 is critical (high)
  B01    warning   humidity_pct 66 is warning (high)
  B02    warning   psu_b failed, rack running without power redundancy
  B03    critical  both power supplies failed
  B04    warning   uptime 12 h, restarted within the last 24 hours
  C01    critical  inlet_temp_c 16.2 is warning (low); humidity_pct 25 is warning (low); uptime 0.5 h, restarted within the last hour
  C02    invalid   missing inlet_temp_c
  C03    invalid   psu_b_status has unknown value: 'unknown'

Incident payloads for escalation: 7
  [severity 3] Rack A03 warning: environmental or power check
  [severity 2] Rack A04 critical: environmental or power check
  [severity 3] Rack B01 warning: environmental or power check
  [severity 3] Rack B02 warning: environmental or power check
  [severity 2] Rack B03 critical: environmental or power check
  [severity 3] Rack B04 warning: environmental or power check
  [severity 2] Rack C01 critical: environmental or power check
```

Host health script:

```
host=grok-bot-vm-593546872
checked_at=2026-12-26T20:35:32Z
kernel=6.12.115+
load_1m=0.34
load_5m=0.44
load_15m=0.45
cpu_count=8
mem_total_mib=16002
mem_available_mib=12722
mem_used_pct=20
disk_path=/
disk_filesystem=/dev/vdc
disk_used_pct=5
disk_available_kb=127070388
nic_docker0=down
nic_enp0s3=up
nic_lo=unknown
uptime_seconds=54654
```

## Test Results

```
..................................................                       [100%]
50 passed in 0.10s
```

## Skills Demonstrated

- Data center environmental, power redundancy, and uptime checks
- Threshold-based alerting and incident escalation data for ServiceNow
- CSV and JSON parsing, input validation, and command-line tools in Python
- Read-only Linux diagnostics with Bash and `/proc`, `df`, and sysfs
- Automated testing with pytest
