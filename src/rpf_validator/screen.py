"""Stored-voltage screen. Not a power-flow solution and not a schema check.

The series stamp matches the Raptrix solver network model: conductance
``r/(r²+x²)``, susceptance ``-x/(r²+x²)``, half of the line charging on each
end, tap on the from side, and a phase rotation when the angle is nonzero.

Note: three-winding transformers are included in the connectivity graph for
island and energized-bus checks, while series flow and bus injection screening
currently evaluate ``branches`` and ``transformers_2w``.
"""

from __future__ import annotations

import math

from rpf_validator.arrowutil import as_param_map
from rpf_validator.reader import LoadedFile, LogicalTable
from rpf_validator.topology import (
    HealthFinding,
    column_values,
    component_roots_from_islands,
    connected_components,
    in_service_flags,
    parse_floats,
    parse_ids,
    service_topology,
    table_rows,
    usable_table,
)

VOLTAGE_MIN_PU = 0.50
VOLTAGE_MAX_PU = 1.50
RATED_FLOW_MULTIPLE = 5.0
UNRATED_FLOW_PU = 50.0
INJECTION_MISMATCH_PU = 100.0
_ZERO_IMPEDANCE = 1e-12


def _finite_or_zero(value: float | None) -> float:
    if value is None or not math.isfinite(value):
        return 0.0
    return value


def series_flow(
    r: float,
    x: float,
    b_shunt: float,
    tap: float,
    phase_rad: float,
    v_from: float,
    angle_from_rad: float,
    v_to: float,
    angle_to_rad: float,
) -> tuple[complex, complex]:
    """From-end and to-end complex power in per-unit for one series branch."""

    denom = r * r + x * x
    if not math.isfinite(denom) or denom <= _ZERO_IMPEDANCE:
        return 0j, 0j
    conductance = r / denom
    susceptance = -x / denom
    charging = b_shunt * 0.5
    ratio = tap if math.isfinite(tap) and abs(tap) > 1e-6 else 1.0
    ratio_sq = ratio * ratio
    y_from = conductance / ratio_sq
    b_from = susceptance / ratio_sq + charging
    y_to = conductance
    b_to = susceptance + charging
    if math.isfinite(phase_rad) and abs(phase_rad) > 1e-12:
        cosine = math.cos(phase_rad)
        sine = math.sin(phase_rad)
        y_ft = (-conductance * cosine + susceptance * sine) / ratio
        b_ft = (-susceptance * cosine - conductance * sine) / ratio
        y_tf = (-conductance * cosine - susceptance * sine) / ratio
        b_tf = (conductance * sine - susceptance * cosine) / ratio
    else:
        y_ft = y_tf = -conductance / ratio
        b_ft = b_tf = -susceptance / ratio
    voltage_from = complex(v_from * math.cos(angle_from_rad), v_from * math.sin(angle_from_rad))
    voltage_to = complex(v_to * math.cos(angle_to_rad), v_to * math.sin(angle_to_rad))
    current_from = complex(y_from, b_from) * voltage_from + complex(y_ft, b_ft) * voltage_to
    current_to = complex(y_tf, b_tf) * voltage_from + complex(y_to, b_to) * voltage_to
    return voltage_from * current_from.conjugate(), voltage_to * current_to.conjugate()


def flow_over_rating(apparent_pu: float, rate_a: float) -> tuple[bool, float, str]:
    """Return whether ``apparent_pu`` is past the published-state limit, plus rank and phrase."""

    if not math.isfinite(apparent_pu):
        return False, 0.0, ""
    if math.isfinite(rate_a) and rate_a > 0.0:
        ratio = apparent_pu / rate_a
        return ratio > RATED_FLOW_MULTIPLE, ratio, f"{ratio:.4g} x rate_a"
    over = apparent_pu > UNRATED_FLOW_PU
    return over, apparent_pu, f"{apparent_pu:.4g} pu"


def screen_findings(
    loaded: LoadedFile,
    *,
    energized: set[int] | None = None,
    component_roots: dict[int, int] | None = None,
) -> list[HealthFinding]:
    """Voltage, control-target, limit, implied branch flow, and injection screens."""

    buses = usable_table(loaded, "buses")
    bus_ids = parse_ids(column_values(buses, "bus_id"))
    voltage = parse_floats(column_values(buses, "v_mag_set"), len(bus_ids))
    angle = parse_floats(column_values(buses, "v_ang_set"), len(bus_ids))
    p_sched = parse_floats(column_values(buses, "p_sched"), len(bus_ids))
    q_sched = parse_floats(column_values(buses, "q_sched"), len(bus_ids))
    g_shunt = parse_floats(column_values(buses, "g_shunt"), len(bus_ids))
    b_shunt = parse_floats(column_values(buses, "b_shunt"), len(bus_ids))

    findings: list[HealthFinding] = []
    by_id: dict[int, int] = {}
    for index, bus_id in enumerate(bus_ids):
        if bus_id is None or bus_id in by_id:
            continue
        by_id[bus_id] = index
        _voltage(findings, index, voltage[index])

    if energized is None or component_roots is None:
        edges, incident = service_topology(loaded)
        if energized is None:
            energized = incident
        if component_roots is None:
            components = connected_components(list(by_id), edges)
            component_roots = component_roots_from_islands(components)

    _energized_pv_voltage(findings, buses, by_id, voltage, energized)
    _generator_vs(findings, loaded)
    _solved_voltage(findings, loaded)
    _remote_control_and_limits(findings, loaded, buses, by_id, energized, component_roots)

    branch_p = {bus_id: 0.0 for bus_id in by_id}
    branch_q = {bus_id: 0.0 for bus_id in by_id}
    _series_table(
        findings,
        loaded,
        "branches",
        phase_degrees=False,
        by_id=by_id,
        voltage=voltage,
        angle=angle,
        branch_p=branch_p,
        branch_q=branch_q,
    )
    _series_table(
        findings,
        loaded,
        "transformers_2w",
        phase_degrees=True,
        by_id=by_id,
        voltage=voltage,
        angle=angle,
        branch_p=branch_p,
        branch_q=branch_q,
    )
    _injections(findings, by_id, voltage, p_sched, q_sched, g_shunt, b_shunt, branch_p, branch_q)
    return findings


def _outside_band(value: float | None) -> tuple[bool, float, str]:
    if value is None or not math.isfinite(value):
        return True, 1e9, "non-finite"
    if VOLTAGE_MIN_PU <= value <= VOLTAGE_MAX_PU:
        return False, 0.0, ""
    outside = value - VOLTAGE_MAX_PU if value > VOLTAGE_MAX_PU else VOLTAGE_MIN_PU - value
    return True, outside, f"{value:.2f} pu"


def _remote_control_and_limits(
    findings: list[HealthFinding],
    loaded: LoadedFile,
    buses: LogicalTable | None,
    by_id: dict[int, int],
    energized: set[int],
    roots: dict[int, int],
) -> None:
    """Remote-control targets and generator schedules the solver will adjust."""

    generators = usable_table(loaded, "generators")
    if generators is None:
        return
    active = in_service_flags(generators)
    gen_buses = parse_ids(column_values(generators, "bus_id"))
    controlled = parse_ids(column_values(generators, "controlled_bus_id"))
    p_sched = parse_floats(column_values(generators, "p_sched_mw"), len(active))
    p_min = parse_floats(column_values(generators, "p_min_mw"), len(active))
    p_max = parse_floats(column_values(generators, "p_max_mw"), len(active))
    q_min = parse_floats(column_values(generators, "q_min_mvar"), len(active))
    q_max = parse_floats(column_values(generators, "q_max_mvar"), len(active))
    online_gen_buses = {
        gen_buses[index]
        for index, serving in enumerate(active)
        if serving and index < len(gen_buses) and gen_buses[index] is not None
    }
    types = column_values(buses, "type") or []
    for bus_id, index in by_id.items():
        kind = str(types[index]) if index < len(types) and types[index] is not None else ""
        if kind == "PV" and bus_id in energized and bus_id not in online_gen_buses:
            findings.append(
                HealthFinding(
                    "PV_WITHOUT_ONLINE_GENERATOR",
                    f"energized PV bus_id {bus_id} has no in-service generator",
                )
            )
    for index, serving in enumerate(active):
        if not serving or index >= len(gen_buses):
            continue
        plant = gen_buses[index]
        if index < len(controlled):
            target = controlled[index]
            if plant is not None and target is not None and target > 0 and target != plant:
                if target not in by_id or target not in energized:
                    findings.append(
                        HealthFinding(
                            "IREG_TARGET_ISOLATED",
                            f"generators row {index} at bus_id {plant} regulates isolated bus_id {target}",
                        )
                    )
                elif roots.get(plant) != roots.get(target):
                    findings.append(
                        HealthFinding(
                            "IREG_TARGET_DIFFERENT_ISLAND",
                            f"generators row {index} at bus_id {plant} regulates bus_id {target} "
                            "in another island",
                        )
                    )
        scheduled = p_sched[index] if index < len(p_sched) else None
        low = p_min[index] if index < len(p_min) else None
        high = p_max[index] if index < len(p_max) else None
        if (
            scheduled is not None
            and low is not None
            and high is not None
            and math.isfinite(scheduled)
            and math.isfinite(low)
            and math.isfinite(high)
            and high > low + 1e-9
            and (scheduled < low or scheduled > high)
        ):
            violation = scheduled - high if scheduled > high else low - scheduled
            findings.append(
                HealthFinding(
                    "GENERATOR_P_OUT_OF_LIMITS",
                    f"generators row {index} p_sched_mw {scheduled:.4g} is outside "
                    f"[{low:.4g}, {high:.4g}]",
                    rank=violation,
                    summary=f"{violation:.4g} MW",
                )
            )
        qlow = q_min[index] if index < len(q_min) else None
        qhigh = q_max[index] if index < len(q_max) else None
        if (
            qlow is not None
            and qhigh is not None
            and math.isfinite(qlow)
            and math.isfinite(qhigh)
            and qlow > qhigh + 1e-9
        ):
            width = qlow - qhigh
            findings.append(
                HealthFinding(
                    "GENERATOR_Q_LIMITS_INVERTED",
                    f"generators row {index} q_min_mvar {qlow:.4g} exceeds q_max_mvar {qhigh:.4g}",
                    rank=width,
                    summary=f"{width:.4g} Mvar",
                )
            )


def _energized_pv_voltage(
    findings: list[HealthFinding],
    buses: LogicalTable | None,
    by_id: dict[int, int],
    voltage: list[float | None],
    energized: set[int],
) -> None:
    """PV/Slack setpoints on the in-service network, not isolated pocket buses."""

    types = column_values(buses, "type") or []
    for bus_id, index in by_id.items():
        if bus_id not in energized:
            continue
        kind = str(types[index]) if index < len(types) and types[index] is not None else ""
        if kind not in {"PV", "Slack"}:
            continue
        value = voltage[index] if index < len(voltage) else None
        outside, rank, summary = _outside_band(value)
        if not outside:
            continue
        shown = "non-finite" if summary == "non-finite" or value is None else f"{value:.4f} pu"
        findings.append(
            HealthFinding(
                "ENERGIZED_PV_VOLTAGE_OUT_OF_RANGE",
                f"energized {kind} bus_id {bus_id} v_mag_set {shown} is outside "
                f"[{VOLTAGE_MIN_PU:.2f}, {VOLTAGE_MAX_PU:.2f}]",
                rank=rank,
                summary=summary,
            )
        )


def _generator_vs(findings: list[HealthFinding], loaded: LoadedFile) -> None:
    table = usable_table(loaded, "generators")
    if table is None:
        return
    params = column_values(table, "params")
    if params is None:
        return
    active = in_service_flags(table)
    for index, serving in enumerate(active):
        if not serving or index >= len(params):
            continue
        try:
            mapped = as_param_map(params[index])
        except TypeError:
            continue
        if not mapped or "vs" not in mapped:
            continue
        raw = mapped["vs"]
        value = float(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) else None
        outside, rank, summary = _outside_band(value)
        if not outside:
            continue
        shown = "non-finite" if summary == "non-finite" or value is None else f"{value:.4f} pu"
        findings.append(
            HealthFinding(
                "GENERATOR_VS_OUT_OF_RANGE",
                f"generators row {index} vs {shown} is outside "
                f"[{VOLTAGE_MIN_PU:.2f}, {VOLTAGE_MAX_PU:.2f}]",
                rank=rank,
                summary=summary,
            )
        )


def _solved_voltage(findings: list[HealthFinding], loaded: LoadedFile) -> None:
    table = usable_table(loaded, "buses_solved")
    if table is None or table_rows(table) == 0:
        return
    voltages = column_values(table, "v_mag_pu")
    if voltages is None:
        return
    for index, raw in enumerate(voltages):
        value = float(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) else None
        outside, rank, summary = _outside_band(value)
        if not outside:
            continue
        shown = "non-finite" if summary == "non-finite" or value is None else f"{value:.4f} pu"
        findings.append(
            HealthFinding(
                "SOLVED_VOLTAGE_OUT_OF_RANGE",
                f"buses_solved row {index} v_mag_pu {shown} is outside "
                f"[{VOLTAGE_MIN_PU:.2f}, {VOLTAGE_MAX_PU:.2f}]",
                rank=rank,
                summary=summary,
            )
        )


def _voltage(findings: list[HealthFinding], index: int, vm: float | None) -> None:
    outside, rank, summary = _outside_band(vm)
    if not outside:
        return
    if summary == "non-finite" or vm is None:
        findings.append(
            HealthFinding(
                "VOLTAGE_SET_OUT_OF_RANGE",
                f"buses row {index} v_mag_set is not finite",
                rank=rank,
                summary=summary,
            )
        )
        return
    findings.append(
        HealthFinding(
            "VOLTAGE_SET_OUT_OF_RANGE",
            f"buses row {index} v_mag_set {vm:.4f} pu is outside "
            f"[{VOLTAGE_MIN_PU:.2f}, {VOLTAGE_MAX_PU:.2f}]",
            rank=rank,
            summary=summary,
        )
    )


def _series_table(
    findings: list[HealthFinding],
    loaded: LoadedFile,
    table_name: str,
    *,
    phase_degrees: bool,
    by_id: dict[int, int],
    voltage: list[float | None],
    angle: list[float | None],
    branch_p: dict[int, float],
    branch_q: dict[int, float],
) -> None:
    table = usable_table(loaded, table_name)
    count = table_rows(table)
    if count == 0:
        return
    left = parse_ids(column_values(table, "from_bus_id"))
    right = parse_ids(column_values(table, "to_bus_id"))
    resistance = parse_floats(column_values(table, "r"), count)
    reactance = parse_floats(column_values(table, "x"), count)
    if table_name == "branches":
        charging = parse_floats(column_values(table, "b_shunt"), count)
        tap = parse_floats(column_values(table, "tap"), count)
        phase = parse_floats(column_values(table, "phase"), count)
    else:
        charging = [0.0] * count
        tap = parse_floats(column_values(table, "tap_ratio"), count)
        phase = parse_floats(column_values(table, "phase_shift"), count)
    rating = parse_floats(column_values(table, "rate_a"), count)
    serving = in_service_flags(table)
    for index in range(count):
        if index >= len(serving) or not serving[index]:
            continue
        start = left[index] if index < len(left) else None
        end = right[index] if index < len(right) else None
        if start not in by_id or end not in by_id:
            continue
        r_value = resistance[index]
        x_value = reactance[index]
        if r_value is None or x_value is None:
            continue
        if not math.isfinite(r_value) or not math.isfinite(x_value):
            continue
        if abs(r_value) <= _ZERO_IMPEDANCE and abs(x_value) <= _ZERO_IMPEDANCE:
            continue
        from_index = by_id[start]
        to_index = by_id[end]
        v_from = voltage[from_index]
        v_to = voltage[to_index]
        a_from = angle[from_index]
        a_to = angle[to_index]
        if v_from is None or v_to is None or a_from is None or a_to is None:
            continue
        if not all(math.isfinite(value) for value in (v_from, v_to, a_from, a_to)):
            continue
        phase_rad = _phase_rad(_finite_or_zero(phase[index]), degrees=phase_degrees)
        flow_from, flow_to = series_flow(
            r_value,
            x_value,
            _finite_or_zero(charging[index]),
            _finite_or_zero(tap[index]),
            phase_rad,
            v_from,
            math.radians(a_from),
            v_to,
            math.radians(a_to),
        )
        branch_p[start] += flow_from.real
        branch_q[start] += flow_from.imag
        branch_p[end] += flow_to.real
        branch_q[end] += flow_to.imag
        rate = _finite_or_zero(rating[index])
        apparent = abs(flow_from)
        over, rank, phrase = flow_over_rating(apparent, rate)
        if not over:
            continue
        findings.append(
            HealthFinding(
                "IMPLIED_BRANCH_FLOW",
                (
                    f"{table_name} row {index} from {start} to {end} implied |S| {apparent:.4g} pu "
                    f"is {phrase}"
                ),
                rank=rank,
                summary=phrase,
            )
        )


def _injections(
    findings: list[HealthFinding],
    by_id: dict[int, int],
    voltage: list[float | None],
    p_sched: list[float | None],
    q_sched: list[float | None],
    g_shunt: list[float | None],
    b_shunt: list[float | None],
    branch_p: dict[int, float],
    branch_q: dict[int, float],
) -> None:
    for bus_id, index in by_id.items():
        vm = voltage[index]
        if vm is None or not math.isfinite(vm):
            continue
        scheduled_p = _finite_or_zero(p_sched[index])
        scheduled_q = _finite_or_zero(q_sched[index])
        conductance = _finite_or_zero(g_shunt[index])
        susceptance = _finite_or_zero(b_shunt[index])
        vm2 = vm * vm
        mismatch_p = scheduled_p - branch_p[bus_id] - conductance * vm2
        mismatch_q = scheduled_q - branch_q[bus_id] + susceptance * vm2
        worst = max(abs(mismatch_p), abs(mismatch_q))
        if not math.isfinite(worst) or worst <= INJECTION_MISMATCH_PU:
            continue
        findings.append(
            HealthFinding(
                "BUS_INJECTION_MISMATCH",
                (
                    f"buses row {index} bus {bus_id} stored-voltage residual "
                    f"P {mismatch_p:.4g} pu Q {mismatch_q:.4g} pu"
                ),
                rank=worst,
                summary=f"{worst:.4g} pu",
            )
        )


def _phase_rad(value: float, *, degrees: bool) -> float:
    if not degrees:
        return value
    clamped = max(-90.0, min(90.0, value))
    return math.radians(clamped)
