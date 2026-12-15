"""Stored-voltage screen. Synthetic networks only."""

import math

from rpf_validator import health_report, validate
from rpf_validator.screen import (
    RATED_FLOW_MULTIPLE,
    UNRATED_FLOW_PU,
    flow_over_rating,
    series_flow,
)
from tests.fixture_writer import _branch, _bus, _generator, _metadata_row, write_case

FINGERPRINT = "1" * 64


def _lossless(v_from: float, v_to: float, reactance: float, delta_deg: float) -> tuple[complex, complex]:
    """Closed form for r = 0, no charging, tap 1, and no phase shift."""

    delta = math.radians(delta_deg)
    couple = v_from * v_to / reactance
    power = couple * math.sin(delta)
    q_from = (v_from * v_from - v_from * v_to * math.cos(delta)) / reactance
    q_to = (v_to * v_to - v_from * v_to * math.cos(delta)) / reactance
    return complex(power, q_from), complex(-power, q_to)


def _write(path, buses, branches=None, transformers=None, generators=None):
    tables = {
        "buses": buses,
        "metadata": [
            _metadata_row(
                case_mode="flat_start_planning",
                presence="not_computed",
                validation_mode="topology_only",
                fingerprint=FINGERPRINT,
                study_name="screen",
                planning=True,
            )
        ],
    }
    if branches is not None:
        tables["branches"] = branches
    if transformers is not None:
        tables["transformers_2w"] = transformers
    if generators is not None:
        tables["generators"] = generators
    write_case(
        path,
        tables,
        case_mode="flat_start_planning",
        solved_state_presence="not_computed",
        validation_mode="topology_only",
        fingerprint=FINGERPRINT,
        version="v0.14.7",
    )


def _codes(path) -> dict[str, list]:
    findings = health_report(path).findings
    grouped: dict[str, list] = {}
    for item in findings:
        grouped.setdefault(item.code, []).append(item)
    return grouped


def test_series_flow_matches_lossless_closed_form():
    reactance = 0.0012
    delta = 25.0
    expected_from, expected_to = _lossless(1.0, 1.0, reactance, delta)
    flow_from, flow_to = series_flow(0.0, reactance, 0.0, 1.0, 0.0, 1.0, math.radians(delta), 1.0, 0.0)
    assert abs(flow_from - expected_from) < 1e-9
    assert abs(flow_to - expected_to) < 1e-9
    apparent = abs(flow_from)
    over, ratio, phrase = flow_over_rating(apparent, 8.0)
    assert over
    assert ratio > 40.0
    assert phrase.endswith("x rate_a")
    quiet, _, _ = flow_over_rating(apparent, apparent / (RATED_FLOW_MULTIPLE - 0.1))
    assert quiet is False
    loud, _, _ = flow_over_rating(apparent, apparent / (RATED_FLOW_MULTIPLE + 0.1))
    assert loud is True


def test_small_angle_on_ordinary_reactance_is_quiet(tmp_path):
    path = tmp_path / "ordinary.rpf"
    _write(
        path,
        [_bus(1, "From", "PQ") | {"v_ang_set": 5.0}, _bus(2, "To", "PQ")],
        [_branch(1, 1, 2) | {"r": 0.0, "x": 0.1, "rate_a": 2.0}],
    )
    assert "IMPLIED_BRANCH_FLOW" not in _codes(path)
    assert validate(path).ok


def test_large_angle_on_small_reactance_is_counted(tmp_path):
    path = tmp_path / "steep.rpf"
    reactance = 0.0012
    _write(
        path,
        [_bus(1, "From", "PQ") | {"v_ang_set": 25.0}, _bus(2, "To", "PQ")],
        [_branch(1, 1, 2) | {"r": 0.0, "x": reactance, "b_shunt": 0.0, "rate_a": 8.0}],
    )
    flow, _ = series_flow(0.0, reactance, 0.0, 1.0, 0.0, 1.0, math.radians(25.0), 1.0, 0.0)
    findings = _codes(path)["IMPLIED_BRANCH_FLOW"]
    assert len(findings) == 1
    assert abs(findings[0].rank - abs(flow) / 8.0) < 1e-6
    assert "x rate_a" in findings[0].summary
    assert validate(path).ok
    assert _codes(path)["BUS_INJECTION_MISMATCH"]


def test_transformer_phase_shift_cancels_bus_angle(tmp_path):
    buses = [_bus(1, "From", "PQ") | {"v_ang_set": 30.0}, _bus(2, "To", "PQ")]
    compensated = tmp_path / "compensated.rpf"
    _write(
        compensated,
        buses,
        transformers=[
            {
                "from_bus_id": 1,
                "to_bus_id": 2,
                "status": True,
                "r": 0.0,
                "x": 0.0012,
                "tap_ratio": 1.0,
                "phase_shift": 30.0,
                "rate_a": 8.0,
            }
        ],
    )
    assert "IMPLIED_BRANCH_FLOW" not in _codes(compensated)

    raw = tmp_path / "unshifted.rpf"
    _write(
        raw,
        buses,
        transformers=[
            {
                "from_bus_id": 1,
                "to_bus_id": 2,
                "status": True,
                "r": 0.0,
                "x": 0.0012,
                "tap_ratio": 1.0,
                "phase_shift": 0.0,
                "rate_a": 8.0,
            }
        ],
    )
    assert _codes(raw)["IMPLIED_BRANCH_FLOW"]


def test_voltage_band_collapses_and_details_list_rows(tmp_path):
    path = tmp_path / "voltage.rpf"
    _write(
        path,
        [
            _bus(1, "High", "PQ") | {"v_mag_set": 2.2},
            _bus(2, "Mild", "PQ") | {"v_mag_set": 1.8},
            _bus(3, "Low", "PQ") | {"v_mag_set": 0.4},
            _bus(4, "Ok", "PQ") | {"v_mag_set": 1.02},
        ],
        [_branch(1, 1, 2)],
    )
    findings = _codes(path)["VOLTAGE_SET_OUT_OF_RANGE"]
    assert len(findings) == 3
    assert max(findings, key=lambda item: item.rank).summary == "2.20 pu"
    assert "IMPLIED_BRANCH_FLOW" not in _codes(path)
    from rpf_validator.cli import validate_main
    import io
    import contextlib

    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        try:
            validate_main([str(path)])
        except SystemExit as exc:
            assert exc.code in (0, None)
    text = buffer.getvalue()
    assert "VOLTAGE_SET_OUT_OF_RANGE  3  worst 2.20 pu" in text
    assert "row" not in text.split("VOLTAGE_SET_OUT_OF_RANGE", 1)[1].split("topology", 1)[0]
    detailed = io.StringIO()
    with contextlib.redirect_stdout(detailed):
        try:
            validate_main(["--details", str(path)])
        except SystemExit:
            pass
    body = detailed.getvalue()
    assert "2.2000" in body
    assert "0.4000" in body
    assert validate(path).ok


def test_zero_reactance_is_not_an_implied_flow(tmp_path):
    path = tmp_path / "zero.rpf"
    _write(
        path,
        [_bus(1, "From", "PQ") | {"v_ang_set": 25.0}, _bus(2, "To", "PQ")],
        [_branch(1, 1, 2) | {"r": 0.0, "x": 0.0, "rate_a": 8.0}],
    )
    codes = _codes(path)
    assert "IMPLIED_BRANCH_FLOW" not in codes
    assert any("r and x both 0" in item.message for item in codes["BRANCH_ZERO_IMPEDANCE"])


def test_unrated_branch_uses_absolute_flow(tmp_path):
    modest = tmp_path / "modest.rpf"
    _write(
        modest,
        [_bus(1, "From", "PQ") | {"v_ang_set": 5.0}, _bus(2, "To", "PQ")],
        [_branch(1, 1, 2) | {"r": 0.0, "x": 0.1, "rate_a": 0.0}],
    )
    assert "IMPLIED_BRANCH_FLOW" not in _codes(modest)

    steep = tmp_path / "unrated_steep.rpf"
    _write(
        steep,
        [_bus(1, "From", "PQ") | {"v_ang_set": 10.0}, _bus(2, "To", "PQ")],
        [_branch(1, 1, 2) | {"r": 0.0, "x": 0.001, "rate_a": 0.0}],
    )
    finding = _codes(steep)["IMPLIED_BRANCH_FLOW"][0]
    assert finding.rank > UNRATED_FLOW_PU
    assert finding.summary.endswith("pu")
    assert "x rate_a" not in finding.summary


def test_matching_schedule_has_no_injection_finding(tmp_path):
    reactance = 0.1
    delta = 10.0
    flow_from, flow_to = series_flow(0.0, reactance, 0.0, 1.0, 0.0, 1.0, math.radians(delta), 1.0, 0.0)
    path = tmp_path / "balanced.rpf"
    _write(
        path,
        [
            _bus(1, "From", "PQ") | {"v_ang_set": delta, "p_sched": flow_from.real, "q_sched": flow_from.imag},
            _bus(2, "To", "PQ") | {"p_sched": flow_to.real, "q_sched": flow_to.imag},
        ],
        [_branch(1, 1, 2) | {"r": 0.0, "x": reactance, "rate_a": 20.0}],
    )
    assert "BUS_INJECTION_MISMATCH" not in _codes(path)
    assert "IMPLIED_BRANCH_FLOW" not in _codes(path)


def test_energized_pv_and_generator_vs_and_solved_voltage(tmp_path):
    path = tmp_path / "corrupted_controls.rpf"
    _write(
        path,
        [
            _bus(1, "Slack", "Slack") | {"v_mag_set": 2.20},
            _bus(2, "Pv", "PV") | {"v_mag_set": 0.40},
            _bus(3, "Isolated", "PV") | {"v_mag_set": 1.90},
            _bus(4, "Ok", "PQ") | {"v_mag_set": 1.02},
        ],
        [_branch(1, 1, 2) | {"status": True}, _branch(2, 2, 3) | {"status": False}],
        generators=[
            _generator(1, 1, "Bad") | {"params": {"vs": 2.40}},
            _generator(2, 2, "Good") | {"params": {"vs": 1.02}},
            _generator(3, 4, "Offline") | {"status": False, "params": {"vs": 2.10}},
        ],
    )
    codes = _codes(path)
    energized = codes["ENERGIZED_PV_VOLTAGE_OUT_OF_RANGE"]
    assert {item.summary for item in energized} == {"2.20 pu", "0.40 pu"}
    assert "1.90 pu" not in {item.summary for item in energized}
    vs = codes["GENERATOR_VS_OUT_OF_RANGE"]
    assert len(vs) == 1
    assert vs[0].summary == "2.40 pu"
    assert "SOLVED_VOLTAGE_OUT_OF_RANGE" not in codes

    solved = tmp_path / "solved_high.rpf"
    write_case(
        solved,
        {
            "buses": [_bus(1, "Slack", "Slack"), _bus(2, "Load", "PQ")],
            "metadata": [
                _metadata_row(
                    case_mode="solved_snapshot",
                    presence="actual_solved",
                    validation_mode="solved_ready",
                    fingerprint=FINGERPRINT,
                    study_name="solved_high",
                    planning=False,
                )
            ],
            "buses_solved": [
                {"bus_id": 1, "v_mag_pu": 2.30, "v_ang_deg": 0.0},
                {"bus_id": 2, "v_mag_pu": 1.01, "v_ang_deg": 0.0},
            ],
            "generators_solved": [
                {"bus_id": 1, "id": "1", "p_mw": 10.0, "q_mvar": 0.0, "status": True},
            ],
        },
        case_mode="solved_snapshot",
        solved_state_presence="actual_solved",
        validation_mode="solved_ready",
        fingerprint=FINGERPRINT,
        version="v0.14.7",
    )
    solved_codes = _codes(solved)
    assert len(solved_codes["SOLVED_VOLTAGE_OUT_OF_RANGE"]) == 1
    assert solved_codes["SOLVED_VOLTAGE_OUT_OF_RANGE"][0].summary == "2.30 pu"


def test_remote_control_limits_and_orphan_pv(tmp_path):
    path = tmp_path / "controls.rpf"
    _write(
        path,
        [
            _bus(1, "Plant", "PV"),
            _bus(2, "Near", "PQ"),
            _bus(3, "OtherPlant", "Slack"),
            _bus(4, "Other", "PQ"),
            _bus(5, "Isolated", "PQ"),
            _bus(6, "Orphan", "PV"),
        ],
        [
            _branch(1, 1, 2),
            _branch(2, 2, 6),
            _branch(3, 3, 4),
        ],
        generators=[
            _generator(1, 1, "RemoteIsolated") | {"controlled_bus_id": 5},
            _generator(2, 3, "RemoteIsland") | {"controlled_bus_id": 1},
            _generator(3, 1, "OverP") | {"p_sched_mw": 180.0, "p_min_mw": 0.0, "p_max_mw": 100.0},
            _generator(4, 3, "InvertedQ") | {"q_min_mvar": 40.0, "q_max_mvar": 10.0},
        ],
    )
    codes = _codes(path)
    assert codes["IREG_TARGET_ISOLATED"][0].summary == ""
    assert "bus_id 1 regulates isolated bus_id 5" in codes["IREG_TARGET_ISOLATED"][0].message
    assert codes["IREG_TARGET_DIFFERENT_ISLAND"][0].summary == ""
    assert "bus_id 3 regulates bus_id 1" in codes["IREG_TARGET_DIFFERENT_ISLAND"][0].message
    assert codes["PV_WITHOUT_ONLINE_GENERATOR"][0].summary == ""
    assert any("bus_id 6" in item.message for item in codes["PV_WITHOUT_ONLINE_GENERATOR"])
    assert codes["GENERATOR_P_OUT_OF_LIMITS"][0].summary == "80 MW"
    assert codes["GENERATOR_Q_LIMITS_INVERTED"][0].summary == "30 Mvar"


def test_planning_golden_has_no_screen_codes():
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "goldens" / "planning_tiny.rpf"
    codes = _codes(path)
    assert "VOLTAGE_SET_OUT_OF_RANGE" not in codes
    assert "IREG_TARGET_ISOLATED" not in codes
    assert "PV_WITHOUT_ONLINE_GENERATOR" not in codes
    assert "GENERATOR_P_OUT_OF_LIMITS" not in codes
    assert "IMPLIED_BRANCH_FLOW" not in codes
    assert "BUS_INJECTION_MISMATCH" not in codes
    assert validate(path).ok


def test_nan_values_do_not_crash_or_poison_screening(tmp_path):
    path = tmp_path / "nans.rpf"
    _write(
        path,
        [
            _bus(1, "A", "Slack") | {"v_mag_set": math.nan, "nominal_kv": math.nan},
            _bus(2, "B", "PQ") | {"v_mag_set": 1.0, "p_sched": math.nan},
        ],
        [
            _branch(1, 1, 2) | {"r": math.nan, "x": 0.1, "rate_a": math.nan},
        ],
        generators=[
            _generator(1, 1, "G1")
            | {"p_sched_mw": math.nan, "q_min_mvar": math.nan, "q_max_mvar": 50.0}
        ],
    )
    report = health_report(path)
    codes = {item.code for item in report.findings}
    assert "VOLTAGE_SET_OUT_OF_RANGE" in codes
    assert "ENERGIZED_PV_VOLTAGE_OUT_OF_RANGE" in codes
    assert "NOMINAL_KV_NONPOSITIVE" in codes
    assert report.has_errors
    assert report.exceeds_threshold("error")

