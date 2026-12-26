"""Rack telemetry analyzer for data center environmental and power checks.

Reads rack sensor readings from CSV or JSON, classifies each rack as
normal, warning, critical, or invalid, and builds incident payloads shaped
for a ServiceNow incident import. It only reads files and prints results;
it does not open tickets or connect to any system.

Usage:
    python3 telemetry_monitor.py data/sample_rack_telemetry.csv
    python3 telemetry_monitor.py data/sample_rack_telemetry.csv --json
    python3 telemetry_monitor.py data/sample_rack_telemetry.csv --incidents-only --output incidents.json
"""

import argparse
import csv
import json
import sys
from datetime import datetime, timezone

# Threshold bands used by this project. They follow the general shape of
# ASHRAE recommended ranges for data center inlets, but a real site sets its
# own limits. Each entry: (critical_low, warning_low, warning_high, critical_high).
THRESHOLDS = {
    "inlet_temp_c": (15.0, 18.0, 27.0, 32.0),
    "humidity_pct": (20.0, 30.0, 60.0, 70.0),
}

REQUIRED_FIELDS = (
    "rack_id",
    "timestamp",
    "inlet_temp_c",
    "humidity_pct",
    "psu_a_status",
    "psu_b_status",
    "uptime_hours",
)

PSU_OK_VALUES = ("ok", "normal", "online")
PSU_FAIL_VALUES = ("failed", "fault", "offline")

# Uptime below this many hours means the server restarted recently.
RECENT_RESTART_HOURS = 24.0
VERY_RECENT_RESTART_HOURS = 1.0

SEVERITY_RANK = {"normal": 0, "warning": 1, "critical": 2}

# ServiceNow incident priority-style codes: 2 = High, 3 = Moderate.
SERVICENOW_SEVERITY = {"critical": "2", "warning": "3"}


class TelemetryError(ValueError):
    """Raised when the input file cannot be read as telemetry."""


def load_readings(path):
    """Load readings from a .csv file or a .json file (a list of objects)."""
    try:
        with open(path, newline="", encoding="utf-8") as fh:
            if path.lower().endswith(".json"):
                data = json.load(fh)
                if isinstance(data, dict) and "readings" in data:
                    data = data["readings"]
                if not isinstance(data, list):
                    raise TelemetryError("JSON input must be a list of readings")
                return data
            return list(csv.DictReader(fh))
    except FileNotFoundError:
        raise TelemetryError(f"file not found: {path}")
    except json.JSONDecodeError as err:
        raise TelemetryError(f"invalid JSON in {path}: {err}")


def _to_float(value, field):
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError(f"missing {field}")
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} is not a number: {value!r}")


def classify_range(value, field):
    """Classify a numeric reading against its threshold band."""
    crit_low, warn_low, warn_high, crit_high = THRESHOLDS[field]
    if value < crit_low or value > crit_high:
        level = "critical"
    elif value < warn_low or value > warn_high:
        level = "warning"
    else:
        return "normal", None

    side = "low" if value < warn_low else "high"
    return level, f"{field} {value:g} is {level} ({side})"


def classify_psu(psu_a, psu_b):
    """Power redundancy: both OK is normal, one failed is warning, both failed is critical."""
    states = []
    for name, raw in (("psu_a", psu_a), ("psu_b", psu_b)):
        value = str(raw or "").strip().lower()
        if value in PSU_OK_VALUES:
            states.append(True)
        elif value in PSU_FAIL_VALUES:
            states.append(False)
        else:
            raise ValueError(f"{name}_status has unknown value: {raw!r}")

    failed = states.count(False)
    if failed == 0:
        return "normal", None
    if failed == 1:
        which = "psu_a" if not states[0] else "psu_b"
        return "warning", f"{which} failed, rack running without power redundancy"
    return "critical", "both power supplies failed"


def classify_uptime(hours):
    if hours < 0:
        raise ValueError(f"uptime_hours cannot be negative: {hours:g}")
    if hours < VERY_RECENT_RESTART_HOURS:
        return "critical", f"uptime {hours:g} h, restarted within the last hour"
    if hours < RECENT_RESTART_HOURS:
        return "warning", f"uptime {hours:g} h, restarted within the last 24 hours"
    return "normal", None


def evaluate_reading(reading):
    """Evaluate one rack reading and return a result dictionary."""
    rack_id = str(reading.get("rack_id") or "").strip()
    result = {
        "rack_id": rack_id or None,
        "site": str(reading.get("site") or "").strip() or None,
        "timestamp": str(reading.get("timestamp") or "").strip() or None,
        "status": "normal",
        "findings": [],
        "errors": [],
    }

    missing = [f for f in REQUIRED_FIELDS if reading.get(f) is None or str(reading.get(f)).strip() == ""]
    if missing:
        result["status"] = "invalid"
        result["errors"] = [f"missing {f}" for f in missing]
        return result

    checks = []
    try:
        for field in ("inlet_temp_c", "humidity_pct"):
            checks.append(classify_range(_to_float(reading[field], field), field))
        checks.append(classify_psu(reading["psu_a_status"], reading["psu_b_status"]))
        checks.append(classify_uptime(_to_float(reading["uptime_hours"], "uptime_hours")))
    except ValueError as err:
        result["status"] = "invalid"
        result["errors"] = [str(err)]
        return result

    worst = "normal"
    for level, finding in checks:
        if finding:
            result["findings"].append(finding)
        if SEVERITY_RANK[level] > SEVERITY_RANK[worst]:
            worst = level
    result["status"] = worst
    return result


def build_incident(result):
    """Build a ServiceNow-ready incident payload for a warning or critical rack."""
    status = result["status"]
    if status not in SERVICENOW_SEVERITY:
        return None
    findings = "; ".join(result["findings"])
    return {
        "short_description": f"Rack {result['rack_id']} {status}: environmental or power check",
        "description": (
            f"Rack {result['rack_id']} at {result['site'] or 'unknown site'} reported {status} "
            f"at {result['timestamp']}. Findings: {findings}."
        ),
        "severity": SERVICENOW_SEVERITY[status],
        "category": "Data Center Environment",
        "cmdb_ci": result["rack_id"],
        "u_source": "linux-datacenter-health-monitor",
    }


def analyze(readings):
    """Evaluate all readings and return a summary report."""
    results = [evaluate_reading(r) for r in readings]
    incidents = [inc for inc in (build_incident(r) for r in results) if inc]
    counts = {key: 0 for key in ("normal", "warning", "critical", "invalid")}
    for r in results:
        counts[r["status"]] += 1
    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "racks_checked": len(results),
        "summary": counts,
        "results": results,
        "incidents": incidents,
    }


def format_text(report):
    lines = [
        f"Racks checked: {report['racks_checked']}",
        "Summary:       " + ", ".join(f"{k} {v}" for k, v in report["summary"].items()),
        "",
    ]
    for r in report["results"]:
        detail = "; ".join(r["findings"] or r["errors"]) or "within thresholds"
        lines.append(f"  {str(r['rack_id']):<6} {r['status']:<9} {detail}")
    lines.append("")
    lines.append(f"Incident payloads for escalation: {len(report['incidents'])}")
    for inc in report["incidents"]:
        lines.append(f"  [severity {inc['severity']}] {inc['short_description']}")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Analyze rack telemetry and build incident payloads.")
    parser.add_argument("input", help="Telemetry file (.csv or .json)")
    parser.add_argument("--json", action="store_true", help="Print the full report as JSON")
    parser.add_argument("--incidents-only", action="store_true", help="Print only the incident payloads as JSON")
    parser.add_argument("--output", help="Write JSON output to this file instead of stdout")
    args = parser.parse_args(argv)

    try:
        report = analyze(load_readings(args.input))
    except TelemetryError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2

    if args.incidents_only:
        text = json.dumps(report["incidents"], indent=2)
    elif args.json or args.output:
        text = json.dumps(report, indent=2)
    else:
        text = format_text(report)

    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    else:
        print(text)

    # Exit 1 when any rack is critical, so a monitoring wrapper can react.
    return 1 if report["summary"]["critical"] else 0


if __name__ == "__main__":
    sys.exit(main())
