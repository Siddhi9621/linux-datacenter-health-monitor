"""Tests for rack telemetry classification and incident payload generation."""

import json
import os
import subprocess
import sys

import pytest

from telemetry_monitor import (
    TelemetryError,
    analyze,
    build_incident,
    classify_psu,
    classify_range,
    classify_uptime,
    evaluate_reading,
    load_readings,
    main,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE_CSV = os.path.join(ROOT, "data", "sample_rack_telemetry.csv")


def reading(**overrides):
    """A healthy baseline reading; tests override only the fields they care about."""
    base = {
        "rack_id": "T01",
        "site": "DC1",
        "timestamp": "2026-12-26T06:00:00Z",
        "inlet_temp_c": "22.0",
        "humidity_pct": "45",
        "psu_a_status": "ok",
        "psu_b_status": "ok",
        "uptime_hours": "500",
    }
    base.update(overrides)
    return base


def test_healthy_reading_is_normal():
    result = evaluate_reading(reading())
    assert result["status"] == "normal"
    assert result["findings"] == []
    assert result["rack_id"] == "T01"


@pytest.mark.parametrize("temp,expected", [
    ("22.0", "normal"),
    ("18.0", "normal"),
    ("27.0", "normal"),
    ("17.9", "warning"),
    ("28.6", "warning"),
    ("32.0", "warning"),
    ("14.9", "critical"),
    ("33.5", "critical"),
])
def test_temperature_thresholds(temp, expected):
    assert evaluate_reading(reading(inlet_temp_c=temp))["status"] == expected


@pytest.mark.parametrize("humidity,expected", [
    ("45", "normal"),
    ("30", "normal"),
    ("60", "normal"),
    ("25", "warning"),
    ("66", "warning"),
    ("19", "critical"),
    ("71", "critical"),
])
def test_humidity_thresholds(humidity, expected):
    assert evaluate_reading(reading(humidity_pct=humidity))["status"] == expected


def test_classify_range_reports_side():
    level, finding = classify_range(16.2, "inlet_temp_c")
    assert level == "warning"
    assert "low" in finding


def test_single_psu_failure_is_warning_and_names_supply():
    level, finding = classify_psu("ok", "failed")
    assert level == "warning"
    assert "psu_b" in finding
    assert evaluate_reading(reading(psu_a_status="failed"))["status"] == "warning"


def test_both_psu_failed_is_critical():
    assert classify_psu("failed", "offline")[0] == "critical"
    assert evaluate_reading(reading(psu_a_status="failed", psu_b_status="failed"))["status"] == "critical"


def test_psu_status_is_case_insensitive():
    assert classify_psu("OK", "Normal")[0] == "normal"


@pytest.mark.parametrize("hours,expected", [
    (500, "normal"),
    (24, "normal"),
    (12, "warning"),
    (1, "warning"),
    (0.5, "critical"),
])
def test_uptime_classification(hours, expected):
    assert classify_uptime(hours)[0] == expected


def test_worst_check_sets_overall_status():
    result = evaluate_reading(reading(inlet_temp_c="28.6", psu_a_status="failed", psu_b_status="failed"))
    assert result["status"] == "critical"
    assert len(result["findings"]) == 2


@pytest.mark.parametrize("field", [
    "rack_id", "timestamp", "inlet_temp_c", "humidity_pct", "psu_a_status", "psu_b_status", "uptime_hours",
])
def test_missing_required_field_is_invalid(field):
    result = evaluate_reading(reading(**{field: ""}))
    assert result["status"] == "invalid"
    assert f"missing {field}" in result["errors"]


def test_non_numeric_value_is_invalid():
    result = evaluate_reading(reading(inlet_temp_c="hot"))
    assert result["status"] == "invalid"
    assert "not a number" in result["errors"][0]


def test_unknown_psu_value_is_invalid():
    result = evaluate_reading(reading(psu_b_status="unknown"))
    assert result["status"] == "invalid"


def test_negative_uptime_is_invalid():
    assert evaluate_reading(reading(uptime_hours="-3"))["status"] == "invalid"


def test_incident_payload_for_critical_rack():
    incident = build_incident(evaluate_reading(reading(rack_id="A04", inlet_temp_c="33.5")))
    assert incident["severity"] == "2"
    assert incident["cmdb_ci"] == "A04"
    assert incident["category"] == "Data Center Environment"
    assert "A04" in incident["short_description"]
    assert "inlet_temp_c 33.5" in incident["description"]
    assert set(incident) == {
        "short_description", "description", "severity", "category", "cmdb_ci", "u_source",
    }


def test_incident_payload_for_warning_rack_has_moderate_severity():
    incident = build_incident(evaluate_reading(reading(humidity_pct="66")))
    assert incident["severity"] == "3"


@pytest.mark.parametrize("overrides", [{}, {"inlet_temp_c": ""}])
def test_no_incident_for_normal_or_invalid_rack(overrides):
    assert build_incident(evaluate_reading(reading(**overrides))) is None


def test_load_sample_csv():
    readings = load_readings(SAMPLE_CSV)
    assert len(readings) == 11
    assert readings[0]["rack_id"] == "A01"


def test_load_json_matches_csv(tmp_path):
    readings = load_readings(SAMPLE_CSV)
    json_path = tmp_path / "telemetry.json"
    json_path.write_text(json.dumps({"readings": readings}), encoding="utf-8")
    assert load_readings(str(json_path)) == readings
    assert analyze(load_readings(str(json_path)))["summary"] == analyze(readings)["summary"]


def test_missing_file_raises_telemetry_error(tmp_path):
    with pytest.raises(TelemetryError):
        load_readings(str(tmp_path / "nope.csv"))


def test_invalid_json_raises_telemetry_error(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(TelemetryError):
        load_readings(str(bad))


def test_sample_report_summary_and_incidents():
    report = analyze(load_readings(SAMPLE_CSV))
    assert report["racks_checked"] == 11
    assert report["summary"] == {"normal": 2, "warning": 4, "critical": 3, "invalid": 2}
    assert len(report["incidents"]) == 7
    statuses = {r["rack_id"]: r["status"] for r in report["results"]}
    assert statuses["C01"] == "critical"
    assert statuses["C02"] == "invalid"


def test_cli_json_output_and_exit_code(capsys):
    code = main([SAMPLE_CSV, "--json"])
    out = json.loads(capsys.readouterr().out)
    assert code == 1  # sample data contains critical racks
    assert out["summary"]["critical"] == 3


def test_cli_incidents_only_written_to_file(tmp_path):
    target = tmp_path / "incidents.json"
    main([SAMPLE_CSV, "--incidents-only", "--output", str(target)])
    incidents = json.loads(target.read_text(encoding="utf-8"))
    assert len(incidents) == 7
    assert all(i["severity"] in ("2", "3") for i in incidents)


def test_cli_missing_file_returns_2(tmp_path, capsys):
    assert main([str(tmp_path / "missing.csv")]) == 2
    assert "file not found" in capsys.readouterr().err


def test_host_health_script_outputs_key_value_diagnostics():
    script = os.path.join(ROOT, "scripts", "host_health.sh")
    proc = subprocess.run(["bash", script], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    values = dict(line.split("=", 1) for line in proc.stdout.splitlines() if "=" in line)
    for key in ("host", "checked_at", "load_1m", "mem_total_mib", "disk_used_pct"):
        assert key in values, f"{key} missing from host health output"
    assert 0 <= int(values["disk_used_pct"]) <= 100
    assert any(k.startswith("nic_") for k in values)


def test_module_runs_as_script():
    proc = subprocess.run(
        [sys.executable, os.path.join(ROOT, "telemetry_monitor.py"), SAMPLE_CSV],
        capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 1
    assert "Racks checked: 11" in proc.stdout
