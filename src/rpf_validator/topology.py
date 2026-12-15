"""Shared table accessors, finding types, and network topology helpers."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Literal

from rpf_validator.arrowutil import column_python, struct_field
from rpf_validator.reader import LoadedFile, LogicalTable

Severity = Literal["error", "warning", "info"]

# Default severity classification for health findings.
# "error": likely corrupt data or unsolvable model condition.
# "warning": likely converter issue or condition the solver will rewrite.
# "info": advisory or incomplete metadata.
SEVERITY_BY_CODE: dict[str, Severity] = {
    "DUPLICATE_BUS_ID": "error",
    "NOMINAL_KV_NONPOSITIVE": "error",
    "BRANCH_SELF_LOOP": "error",
    "BRANCH_ZERO_IMPEDANCE": "error",
    "TRANSFORMER_3W_REPEATED_WINDING": "error",
    "ENERGIZED_PV_VOLTAGE_OUT_OF_RANGE": "error",
    "GENERATOR_VS_OUT_OF_RANGE": "error",
    "SOLVED_VOLTAGE_OUT_OF_RANGE": "error",
    "GENERATOR_Q_LIMITS_INVERTED": "error",
    "BUS_INJECTION_MISMATCH": "error",
    "VOLTAGE_SET_OUT_OF_RANGE": "warning",
    "IMPLIED_BRANCH_FLOW": "warning",
    "IREG_TARGET_ISOLATED": "warning",
    "IREG_TARGET_DIFFERENT_ISLAND": "warning",
    "PV_WITHOUT_ONLINE_GENERATOR": "warning",
    "GENERATOR_P_OUT_OF_LIMITS": "warning",
    "SHUNT_STEP_OUT_OF_RANGE": "warning",
    "CONTINGENCY_MISSING_BRANCH": "warning",
    "CONTINGENCY_MISSING_GENERATOR": "warning",
    "SHUNT_EMPTY_STEPS": "info",
    "CONTINGENCY_GENERATOR_UNMATCHABLE": "info",
}

SEVERITY_ORDER: dict[Severity, int] = {"error": 2, "warning": 1, "info": 0}


def severity_for_code(code: str) -> Severity:
    return SEVERITY_BY_CODE.get(code, "warning")


@dataclass(frozen=True)
class HealthFinding:
    code: str
    message: str
    rank: float = 0.0
    summary: str = ""
    severity: Severity = "warning"

    def __post_init__(self) -> None:
        # Keep severity consistent with SEVERITY_BY_CODE unless explicitly overridden
        # to a non-default value when the code maps elsewhere.
        if self.severity == "warning" and self.code in SEVERITY_BY_CODE:
            object.__setattr__(self, "severity", SEVERITY_BY_CODE[self.code])


def usable_table(loaded: LoadedFile, name: str) -> LogicalTable | None:
    table = loaded.tables.get(name)
    if table is None or not table.is_struct or table.array is None or table.logical_rows is None:
        return None
    return table


def table_rows(table: LogicalTable | None) -> int:
    if table is None or table.logical_rows is None:
        return 0
    return table.logical_rows


def column_values(table: LogicalTable | None, column: str) -> list[Any] | None:
    if table is None or table.array is None:
        return None
    array = struct_field(table.array, column)
    if array is None:
        return None
    return column_python(array)


def in_service_flags(table: LogicalTable | None) -> list[bool]:
    """True or non-zero status is in service. A missing column treats every row as in service.

    A null status does not connect and does not count as in service.
    """

    count = table_rows(table)
    if count == 0:
        return []
    status = column_values(table, "status")
    if status is None:
        return [True] * count
    flags: list[bool] = []
    for value in status:
        if value is None:
            flags.append(False)
        elif isinstance(value, bool):
            flags.append(value)
        elif isinstance(value, (int, float)):
            flags.append(math.isfinite(value) and value != 0)
        else:
            flags.append(bool(value))
    return flags


def parse_ids(values: list[Any] | None) -> list[int | None]:
    if values is None:
        return []
    parsed: list[int | None] = []
    for value in values:
        if value is None or isinstance(value, bool):
            parsed.append(None)
            continue
        try:
            if isinstance(value, float) and not math.isfinite(value):
                parsed.append(None)
            else:
                parsed.append(int(value))
        except (TypeError, ValueError):
            parsed.append(None)
    return parsed


def parse_floats(values: list[Any] | None, width: int) -> list[float | None]:
    parsed: list[float | None] = []
    source = values or []
    for index in range(width):
        if index >= len(source) or source[index] is None or isinstance(source[index], bool):
            parsed.append(None)
            continue
        try:
            number = float(source[index])
        except (TypeError, ValueError):
            parsed.append(None)
            continue
        parsed.append(number)
    return parsed


def _find(parent: dict[int, int], node: int) -> int:
    while parent[node] != node:
        parent[node] = parent[parent[node]]
        node = parent[node]
    return node


def connected_components(bus_ids: list[int], edges: list[tuple[int, int]]) -> list[list[int]]:
    """Return connected bus islands preserving first-seen bus ordering."""

    unique: list[int] = []
    seen: set[int] = set()
    for bus_id in bus_ids:
        if bus_id in seen:
            continue
        seen.add(bus_id)
        unique.append(bus_id)
    parent = {bus_id: bus_id for bus_id in unique}
    for left, right in edges:
        if left not in parent or right not in parent or left == right:
            continue
        root_left = _find(parent, left)
        root_right = _find(parent, right)
        if root_left != root_right:
            parent[root_right] = root_left
    groups: dict[int, list[int]] = {}
    for bus_id in unique:
        groups.setdefault(_find(parent, bus_id), []).append(bus_id)
    return list(groups.values())


def component_roots_from_islands(components: list[list[int]]) -> dict[int, int]:
    return {
        bus_id: comp_index
        for comp_index, component in enumerate(components)
        for bus_id in component
    }


def pair_edges(
    table: LogicalTable | None,
    left_name: str,
    right_name: str,
    findings: list[HealthFinding] | None,
    label: str,
) -> tuple[list[tuple[int, int]], set[int]]:
    edges: list[tuple[int, int]] = []
    incident: set[int] = set()
    if table_rows(table) == 0:
        return edges, incident
    left = parse_ids(column_values(table, left_name))
    right = parse_ids(column_values(table, right_name))
    active = in_service_flags(table)
    resistance = column_values(table, "r") if findings is not None else None
    reactance = column_values(table, "x") if findings is not None else None
    for index, (start, end, serving) in enumerate(zip(left, right, active, strict=False)):
        if not serving or start is None or end is None:
            continue
        incident.add(start)
        incident.add(end)
        if start == end:
            if findings is not None:
                findings.append(
                    HealthFinding(
                        "BRANCH_SELF_LOOP",
                        f"{label} row {index} is an in-service self-loop on bus {start}",
                    )
                )
        else:
            edges.append((start, end))
        if findings is not None and resistance is not None and reactance is not None and label != "transformers_3w":
            if index < len(resistance) and index < len(reactance):
                r_raw = resistance[index]
                x_raw = reactance[index]
                if r_raw is not None and x_raw is not None and not isinstance(r_raw, bool) and not isinstance(x_raw, bool):
                    r_value = float(r_raw)
                    x_value = float(x_raw)
                    if r_value == 0.0 and x_value == 0.0:
                        findings.append(
                            HealthFinding(
                                "BRANCH_ZERO_IMPEDANCE",
                                f"{label} row {index} is in service with r and x both 0",
                            )
                        )
    return edges, incident


def three_winding_edges(
    table: LogicalTable | None,
    findings: list[HealthFinding] | None,
) -> tuple[list[tuple[int, int]], set[int]]:
    """Connect the three winding buses. The fictional star point is not a node."""

    edges: list[tuple[int, int]] = []
    incident: set[int] = set()
    if table_rows(table) == 0:
        return edges, incident
    high = parse_ids(column_values(table, "bus_h_id"))
    mid = parse_ids(column_values(table, "bus_m_id"))
    low = parse_ids(column_values(table, "bus_l_id"))
    active = in_service_flags(table)
    for index, serving in enumerate(active):
        if not serving:
            continue
        ends = [
            high[index] if index < len(high) else None,
            mid[index] if index < len(mid) else None,
            low[index] if index < len(low) else None,
        ]
        present = [bus_id for bus_id in ends if bus_id is not None]
        if findings is not None and len(present) != len(set(present)):
            findings.append(
                HealthFinding(
                    "TRANSFORMER_3W_REPEATED_WINDING",
                    f"transformers_3w row {index} repeats a winding bus",
                )
            )
        for bus_id in present:
            incident.add(bus_id)
        for left_bus, right_bus in zip(present, present[1:], strict=False):
            if left_bus != right_bus:
                edges.append((left_bus, right_bus))
        if len(present) == 3 and present[0] != present[2]:
            edges.append((present[0], present[2]))
    return edges, incident


def service_topology(
    loaded: LoadedFile,
    findings: list[HealthFinding] | None = None,
) -> tuple[list[tuple[int, int]], set[int]]:
    """Collect in-service branch and transformer edges and incident bus IDs."""

    edges: list[tuple[int, int]] = []
    incident: set[int] = set()
    for table_name in ("branches", "transformers_2w"):
        table_edges, table_incident = pair_edges(
            usable_table(loaded, table_name),
            "from_bus_id",
            "to_bus_id",
            findings,
            table_name,
        )
        edges.extend(table_edges)
        incident.update(table_incident)
    winding_edges, winding_incident = three_winding_edges(
        usable_table(loaded, "transformers_3w"),
        findings,
    )
    edges.extend(winding_edges)
    incident.update(winding_incident)
    return edges, incident
