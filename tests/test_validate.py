import json
from pathlib import Path

import pyarrow as pa
import pytest

from rpf_validator import validate
from tests.helpers import (
    add_buses_solved,
    bad_branch_bus,
    bad_version,
    blank_table_fingerprint,
    converter_export_mode,
    drop_dc_converters,
    dynamics_named_with_positional,
    dynamics_p0,
    dynamics_wttqa1_current,
    dynamics_wttqa1_old,
    hour_ahead,
    inflate_bus_rows,
    replace_table_field,
    rewrite,
    unprefixed_version,
)

ROOT = Path(__file__).resolve().parents[1]
GOLDENS = ROOT / "goldens"
MANIFEST = json.loads((GOLDENS / "manifest.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", ["planning_tiny.rpf", "contingency_tiny.rpf", "solved_tiny.rpf"])
def test_goldens_pass(name):
    report = validate(GOLDENS / name)
    assert report.ok, report.to_text()
    assert report.errors == []


def test_manifest_matches_golden_summaries():
    from rpf_validator import summarize

    for name, spec in MANIFEST["files"].items():
        summary = summarize(GOLDENS / name)
        assert summary.case_mode == spec["case_mode"]
        assert summary.fingerprint == spec["fingerprint"]
        counts = dict(summary.tables)
        for table, rows in spec["rows"].items():
            assert counts[table] == rows


def _codes(path: Path) -> set[str]:
    report = validate(path)
    return {item.code for item in report.errors if item.code}


def test_bus_reference_message_includes_circuit(tmp_path):
    dest = tmp_path / "bus.rpf"
    rewrite(GOLDENS / "planning_tiny.rpf", dest, bad_branch_bus)
    report = validate(dest)
    message = next(item.message for item in report.errors if item.code == "BUS_ID_REFERENCE")
    assert "ckt=1" in message


def test_unmatched_dynamics_warning_includes_model_type(tmp_path):
    def orphan(schema, batch):
        table_index = schema.get_field_index("dynamics_models")
        struct = batch.column(table_index)
        field_index = struct.type.get_field_index("bus_id")
        values = struct.field(field_index).to_pylist()
        values[0] = 9999
        return replace_table_field(schema, batch, "dynamics_models", "bus_id", pa.array(values, type=pa.int32()))

    dest = tmp_path / "orphan.rpf"
    rewrite(GOLDENS / "planning_tiny.rpf", dest, orphan)
    report = validate(dest)
    assert any("model_type=GENCLS" in item.message for item in report.warnings)


def test_negative_mutations(tmp_path):
    source = GOLDENS / "planning_tiny.rpf"
    cases = [
        ("version.rpf", bad_version, "VERSION_UNSUPPORTED"),
        ("dropped.rpf", drop_dc_converters, "MISSING_REQUIRED_TABLE"),
        ("solved-on-planning.rpf", add_buses_solved, "CASE_MODE_SOLVED_TABLES"),
        ("p0.rpf", dynamics_p0, "DYNAMICS_VOCABULARY"),
        ("rows.rpf", inflate_bus_rows, "INVALID_ROW_COUNT"),
        ("bus.rpf", bad_branch_bus, "BUS_ID_REFERENCE"),
    ]
    for filename, mutate, code in cases:
        dest = tmp_path / filename
        rewrite(source, dest, mutate)
        assert code in _codes(dest), validate(dest).to_text()


def test_named_params_may_include_positional_tail(tmp_path):
    dest = tmp_path / "named.rpf"
    rewrite(GOLDENS / "planning_tiny.rpf", dest, dynamics_named_with_positional)
    report = validate(dest)
    assert report.ok, report.to_text()
    assert not any(item.code == "DYNAMICS_VOCABULARY" for item in report.errors)


def test_wttqa1_pwr_breakpoints_allow_positional_tail(tmp_path):
    dest = tmp_path / "wttqa1.rpf"
    rewrite(GOLDENS / "planning_tiny.rpf", dest, dynamics_wttqa1_current)
    report = validate(dest)
    assert report.ok, report.to_text()


def test_wttqa1_old_breakpoint_names_fail(tmp_path):
    dest = tmp_path / "wttqa1_old.rpf"
    rewrite(GOLDENS / "planning_tiny.rpf", dest, dynamics_wttqa1_old)
    assert "DYNAMICS_VOCABULARY" in _codes(dest)


def test_hour_ahead_token_is_accepted(tmp_path):
    dest = tmp_path / "hour_ahead.rpf"
    rewrite(GOLDENS / "planning_tiny.rpf", dest, hour_ahead)
    report = validate(dest)
    assert report.ok, report.to_text()


def test_blank_table_cell_uses_file_level_key(tmp_path):
    dest = tmp_path / "blank_fp.rpf"
    rewrite(GOLDENS / "planning_tiny.rpf", dest, blank_table_fingerprint)
    report = validate(dest)
    assert report.ok, report.to_text()
    assert any("metadata.case_fingerprint is blank" in item.message for item in report.warnings)


def test_converter_export_validation_mode_is_accepted(tmp_path):
    dest = tmp_path / "converter_export.rpf"
    rewrite(GOLDENS / "planning_tiny.rpf", dest, converter_export_mode)
    report = validate(dest)
    assert report.ok, report.to_text()


def test_v0147_screening_fields_and_custom_preset(tmp_path):
    from datetime import datetime, timezone
    from tests.fixture_writer import build_screening_case

    good = tmp_path / "good.rpf"
    build_screening_case(
        good,
        "a" * 64,
        [
            {
                "bus_id": 1,
                "it_pe_fraction": 0.72,
                "cooling_fraction": 0.22,
                "cooling_trip_v_pu": 0.35,
                "multi_sag_count": 2,
                "multi_sag_window_s": 10.0,
                "envelope_preset": "ercot_nogrr_282_2026",
                "model_verified_utc": datetime(2026, 11, 1, tzinfo=timezone.utc),
                "qualified_change_pending": False,
            },
            {
                "bus_id": 2,
                "envelope_preset": "utility_internal_v3",
            },
        ],
    )
    report = validate(good)
    assert report.ok, report.to_text()
    assert any(item.code == "UNRECOGNIZED_ENVELOPE_PRESET" for item in report.warnings)

    bad = tmp_path / "bad.rpf"
    build_screening_case(
        bad,
        "b" * 64,
        [{"bus_id": 1, "it_pe_fraction": 0.8, "cooling_fraction": 0.3}],
    )
    assert "COMPUTATIONAL_LOAD_PROFILE_RANGE" in _codes(bad)


def test_v0147_planning_file_validates(tmp_path):
    from tests.fixture_writer import build_planning

    dest = tmp_path / "planning.rpf"
    build_planning(dest, "c" * 64)
    report = validate(dest)
    assert report.ok, report.to_text()


def test_unprefixed_version_stamp_is_accepted(tmp_path):
    dest = tmp_path / "plain.rpf"
    rewrite(GOLDENS / "planning_tiny.rpf", dest, unprefixed_version)
    report = validate(dest)
    assert report.ok, report.to_text()


def test_check_compatibility_and_target_version_rejects_legacy_stamps(tmp_path):
    from rpf_validator import check, check_compatibility
    from tests.fixture_writer import build_screening_case

    compat = check_compatibility(GOLDENS / "planning_tiny.rpf")
    assert compat.declared_version == "v0.14.7"
    assert compat.latest_version == "v0.14.7"
    assert compat.compatible_versions == ["v0.14.7"]

    # Unsupported legacy stamp fails VERSION_UNSUPPORTED even under explicit target_version.
    legacy = tmp_path / "legacy_v0146.rpf"
    rewrite(GOLDENS / "planning_tiny.rpf", legacy, bad_version)
    against_target = validate(legacy, target_version="v0.14.7")
    assert not against_target.ok
    assert any(item.code == "VERSION_UNSUPPORTED" for item in against_target.errors)

    screening = tmp_path / "screening.rpf"
    build_screening_case(
        screening,
        "d" * 64,
        [{"bus_id": 1, "it_pe_fraction": 0.5, "envelope_preset": "wecc_llb_2026"}],
    )
    raw_bytes = screening.read_bytes()
    case_report = check(raw_bytes, include_compat=True)
    assert case_report.ok
    assert case_report.validation.validated_against == "v0.14.7"
    assert case_report.health is not None
    assert case_report.compatibility is not None
    assert case_report.compatibility.compatible_versions == ["v0.14.7"]
    assert "<html" in case_report.to_html(redact=True).lower()


def test_dynamics_generator_warning_checks_gen_id(tmp_path):
    def wrong_gen_id(schema, batch):
        table_index = schema.get_field_index("dynamics_models")
        struct = batch.column(table_index)
        field_index = struct.type.get_field_index("gen_id")
        values = struct.field(field_index).to_pylist()
        values[0] = "99"
        return replace_table_field(
            schema,
            batch,
            "dynamics_models",
            "gen_id",
            pa.array(values, type=struct.field(field_index).type),
        )

    dest = tmp_path / "wrong_gen.rpf"
    rewrite(GOLDENS / "planning_tiny.rpf", dest, wrong_gen_id)
    report = validate(dest)
    assert report.ok
    assert any("gen_id=99" in item.message for item in report.warnings)

