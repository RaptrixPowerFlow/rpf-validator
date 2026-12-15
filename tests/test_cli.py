import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "goldens" / "planning_tiny.rpf"
SOLVED_GOLDEN = ROOT / "goldens" / "solved_tiny.rpf"
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src")}


def _run(module_call: str, *args: str) -> subprocess.CompletedProcess[str]:
    code = f"from rpf_validator.cli import {module_call}; {module_call}({list(args)!r})"
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        env=ENV,
        text=True,
        capture_output=True,
        check=False,
    )


def test_validate_and_inspect_exit_zero():
    validated = _run("validate_main", str(GOLDEN))
    assert validated.returncode == 0, validated.stderr
    assert validated.stdout.startswith("PASS")
    assert "(v0.14.7)" in validated.stdout.splitlines()[0]
    inspected = _run("inspect_main", str(GOLDEN))
    assert inspected.returncode == 0, inspected.stderr
    assert "4 buses" in inspected.stdout


def test_validate_json_includes_error_code(tmp_path):
    from tests.helpers import bad_version, rewrite

    dest = tmp_path / "bad.rpf"
    rewrite(GOLDEN, dest, bad_version)
    result = _run("validate_main", "--json", str(dest))
    assert result.returncode == 1
    payload = json.loads(result.stdout)
    assert payload["report_format_version"] == 1
    assert payload["ok"] is False
    assert any(item["code"] == "VERSION_UNSUPPORTED" for item in payload["errors"])


def test_missing_file_exits_2():
    result = _run("validate_main", str(ROOT / "goldens" / "missing.rpf"))
    assert result.returncode == 2


def test_golden_compare_cli():
    result = _run("validate_main", "--golden", str(GOLDEN), str(GOLDEN))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "MATCH" in result.stdout


def test_default_prints_schema_and_health_summary():
    result = _run("validate_main", str(GOLDEN))
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("PASS")
    assert "schema: 0 errors, 0 warnings" in result.stdout
    assert "health: 0 findings, 0 codes" in result.stdout
    assert "topology: 1 island, largest 4, isolated 0" in result.stdout


def test_schema_flag_omits_health():
    result = _run("validate_main", "--schema", str(GOLDEN))
    assert result.returncode == 0, result.stderr
    assert "schema: 0 errors, 0 warnings" in result.stdout
    assert "health:" not in result.stdout


def test_health_flag_omits_schema():
    result = _run("validate_main", "--health", str(GOLDEN))
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("health:")
    assert "schema:" not in result.stdout


def test_repeated_findings_are_counted_until_details(tmp_path):
    from tests.fixture_writer import _metadata_row, _network, write_case

    tables = _network()
    tables["metadata"] = [
        _metadata_row(
            case_mode="flat_start_planning",
            presence="not_computed",
            validation_mode="topology_only",
            fingerprint="1" * 64,
            study_name="shunt_counts",
            planning=True,
        )
    ]
    tables["switched_shunts"] = [
        {
            "bus_id": 2,
            "status": True,
            "v_low": 0.95,
            "v_high": 1.05,
            "b_steps": [0.1],
            "current_step": 5,
        }
        for _ in range(4)
    ]
    dest = tmp_path / "shunts.rpf"
    write_case(
        dest,
        tables,
        case_mode="flat_start_planning",
        solved_state_presence="not_computed",
        validation_mode="topology_only",
        fingerprint="1" * 64,
    )
    summary = _run("validate_main", str(dest))
    assert summary.returncode == 0, summary.stdout + summary.stderr
    assert "SHUNT_STEP_OUT_OF_RANGE  4" in summary.stdout
    assert "row 0" not in summary.stdout
    details = _run("validate_main", "--details", str(dest))
    assert "row 0" in details.stdout
    assert "row 3" in details.stdout
    payload = json.loads(_run("validate_main", "--json", str(dest)).stdout)
    assert payload["report_format_version"] == 1
    assert payload["ok"] is True
    assert payload["health"]["groups"] == [
        {"code": "SHUNT_STEP_OUT_OF_RANGE", "severity": "warning", "count": 4}
    ]
    assert "messages" not in payload["health"]["groups"][0]

    # --fail-on-health error passes (warnings only); --fail-on-health warning fails
    assert _run("validate_main", "--fail-on-health", "error", str(dest)).returncode == 0
    assert _run("validate_main", "--fail-on-health", "warning", str(dest)).returncode == 1


def test_singular_finding_pluralization(tmp_path):
    from tests.fixture_writer import _metadata_row, _network, write_case

    tables = _network()
    tables["metadata"] = [
        _metadata_row(
            case_mode="flat_start_planning",
            presence="not_computed",
            validation_mode="topology_only",
            fingerprint="1" * 64,
            study_name="one_finding",
            planning=True,
        )
    ]
    tables["switched_shunts"] = [
        {
            "bus_id": 2,
            "status": True,
            "v_low": 0.95,
            "v_high": 1.05,
            "b_steps": [0.1],
            "current_step": 5,
        }
    ]
    dest = tmp_path / "one.rpf"
    write_case(
        dest,
        tables,
        case_mode="flat_start_planning",
        solved_state_presence="not_computed",
        validation_mode="topology_only",
        fingerprint="1" * 64,
    )
    result = _run("validate_main", str(dest))
    assert "health: 1 finding, 1 code" in result.stdout


def test_versions_flag_and_compat_and_target_version():
    versions_out = _run("validate_main", "--versions")
    assert versions_out.returncode == 0
    assert "latest: v0.14.7" in versions_out.stdout

    versions_json = json.loads(_run("validate_main", "--versions", "--json").stdout)
    assert versions_json["latest_version"] == "v0.14.7"
    assert len(versions_json["supported_versions"]) == 1

    compat = _run("validate_main", "--compat", str(GOLDEN))
    assert compat.returncode == 0
    assert "v0.14.7  COMPATIBLE" in compat.stdout

    as_latest = _run("validate_main", "--as", "v0.14.7", str(GOLDEN))
    assert as_latest.returncode == 0
    assert "(v0.14.7)" in as_latest.stdout.splitlines()[0]


def test_batch_mode_and_incompatible_flags():
    batch = _run("validate_main", "--json", str(GOLDEN), str(SOLVED_GOLDEN))
    assert batch.returncode == 0
    payload = json.loads(batch.stdout)
    assert payload["ok"] is True
    assert len(payload["files"]) == 2

    bad_combo = _run("validate_main", "--health", "--golden", str(GOLDEN), str(GOLDEN))
    assert bad_combo.returncode == 2
    assert "--golden cannot be used with --health alone" in bad_combo.stderr

    health_help = _run("health_main", "--help")
    assert health_help.returncode == 0
    assert "usage: rpf-health" in health_help.stdout
    assert "--golden" not in health_help.stdout


def test_html_and_redacted_report(tmp_path):
    html_full = tmp_path / "full.html"
    res = _run("validate_main", "--compat", "--html", str(html_full), str(SOLVED_GOLDEN))
    assert res.returncode == 0, res.stderr
    content = html_full.read_text(encoding="utf-8")
    assert "<svg" in content
    assert "3333333333333333333333333333333333333333333333333333333333333333" in content
    assert "http://" not in content
    assert "https://" not in content

    html_redacted = tmp_path / "redacted.html"
    res_r = _run("validate_main", "--html", str(html_redacted), "--redact", str(SOLVED_GOLDEN))
    assert res_r.returncode == 0, res_r.stderr
    redacted = html_redacted.read_text(encoding="utf-8")
    assert "REDACTED (CEII-SAFE)" in redacted
    assert "solved_tiny.rpf" not in redacted
    assert "3333333333333333333333333333333333333333333333333333333333333333" not in redacted
