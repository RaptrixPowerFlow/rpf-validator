"""Inventory, topology, and solvability-health report. Not a conformance check and not a solve."""

from __future__ import annotations

import math
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from typing import Any

from rpf_validator.checks import validate_loaded, version_stamp
from rpf_validator.contract import LATEST_VERSION, contract_for_stamp, load_contract
from rpf_validator.reader import LoadedFile, LogicalTable, RpfSource, load
from rpf_validator.screen import screen_findings
from rpf_validator.solved import describe_solved
from rpf_validator.topology import (
    SEVERITY_ORDER,
    HealthFinding,
    Severity,
    column_values,
    component_roots_from_islands,
    connected_components,
    in_service_flags,
    parse_ids,
    service_topology,
    table_rows,
    usable_table,
)


def _balance_note(version: str | None) -> str:
    label = version or LATEST_VERSION
    return f"stored-solution balance: skipped, no branch flow columns in {label}"


def group_findings(findings: list[HealthFinding]) -> OrderedDict[str, list[HealthFinding]]:
    grouped: OrderedDict[str, list[HealthFinding]] = OrderedDict()
    for item in findings:
        grouped.setdefault(item.code, []).append(item)
    return grouped


def worst_summary(items: list[HealthFinding]) -> str:
    ranked = [item for item in items if item.summary and math.isfinite(item.rank)]
    if not ranked:
        return ""
    return max(ranked, key=lambda item: item.rank).summary


@dataclass
class HealthReport:
    path: str
    conforms: bool
    version: str | None
    text: str
    inventory: dict[str, Any]
    topology: dict[str, Any]
    solved: dict[str, Any]
    warnings: list[str] = field(default_factory=list)
    findings: list[HealthFinding] = field(default_factory=list)

    @property
    def error_count(self) -> int:
        return sum(1 for item in self.findings if item.severity == "error")

    @property
    def warning_count(self) -> int:
        return sum(1 for item in self.findings if item.severity == "warning")

    @property
    def info_count(self) -> int:
        return sum(1 for item in self.findings if item.severity == "info")

    @property
    def has_errors(self) -> bool:
        return self.error_count > 0

    def exceeds_threshold(self, threshold: str) -> bool:
        """Return True if any finding meets or exceeds ``threshold`` ('error', 'warning', 'any')."""

        if threshold == "any":
            return bool(self.findings)
        min_rank = SEVERITY_ORDER.get(threshold, 2)  # type: ignore[arg-type]
        return any(SEVERITY_ORDER.get(item.severity, 1) >= min_rank for item in self.findings)

    def groups(self, *, details: bool = False) -> list[dict[str, Any]]:
        payload: list[dict[str, Any]] = []
        for code, items in group_findings(self.findings).items():
            entry: dict[str, Any] = {
                "code": code,
                "severity": items[0].severity,
                "count": len(items),
            }
            worst = worst_summary(items)
            if worst:
                entry["worst"] = worst
            if details:
                entry["messages"] = [finding.message for finding in items]
            payload.append(entry)
        return payload

    def to_dict(self, *, details: bool = True) -> dict[str, Any]:
        return {
            "path": self.path,
            "conforms": self.conforms,
            "version": self.version,
            "counts_by_severity": {
                "error": self.error_count,
                "warning": self.warning_count,
                "info": self.info_count,
            },
            "inventory": self.inventory,
            "topology": self.topology,
            "solved": self.solved,
            "groups": self.groups(details=details),
            "warnings": list(self.warnings),
            "findings": [
                {
                    "code": item.code,
                    "severity": item.severity,
                    "message": item.message,
                    "rank": item.rank,
                    "summary": item.summary,
                }
                for item in self.findings
            ],
        }

    def to_text(self) -> str:
        return self.text


def health_loaded(loaded: LoadedFile, *, conforms: bool | None = None) -> HealthReport:
    """Build the health report from an already-loaded file without re-reading disk."""

    if conforms is None:
        conforms = validate_loaded(loaded).ok
    return _from_loaded(loaded, conforms)


def health(source: RpfSource) -> HealthReport:
    """Build the health report. Raises RpfReadError when the source cannot be read."""

    loaded = load(source)
    validation = validate_loaded(loaded)
    return _from_loaded(loaded, validation.ok)


def _note(
    findings: list[HealthFinding],
    code: str,
    message: str,
    rank: float = 0.0,
    summary: str = "",
    severity: Severity | None = None,
) -> None:
    if severity is None:
        findings.append(HealthFinding(code, message, rank, summary))
    else:
        findings.append(HealthFinding(code, message, rank, summary, severity=severity))


def _inventory(loaded: LoadedFile, contract: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    lines: list[str] = []
    counts: dict[str, Any] = {}
    equipment = (
        ("buses", "buses", False),
        ("branches", "branches", True),
        ("transformers_2w", "two-winding transformers", True),
        ("transformers_3w", "three-winding transformers", True),
        ("generators", "generators", True),
        ("loads", "loads", True),
        ("fixed_shunts", "fixed shunts", False),
        ("switched_shunts", "switched shunts", False),
        ("areas", "areas", False),
        ("zones", "zones", False),
        ("owners", "owners", False),
    )
    phrases: list[str] = []
    for name, label, with_status in equipment:
        table = usable_table(loaded, name)
        count = table_rows(table)
        record: dict[str, Any] = {"count": count}
        phrase = f"{count} {label}"
        if with_status and count:
            in_service = sum(1 for flag in in_service_flags(table) if flag)
            record["in_service"] = in_service
            phrase += f" ({in_service} in service)"
        counts[name] = record
        phrases.append(phrase)
    lines.append(", ".join(phrases[:6]))
    lines.append(", ".join(phrases[6:]))

    def presence(name: str) -> str:
        count = table_rows(usable_table(loaded, name))
        counts[name] = {"count": count, "present": count > 0}
        if count > 0:
            return f"present ({count})"
        return "absent"

    diagram = table_rows(usable_table(loaded, "diagram_objects")) + table_rows(
        usable_table(loaded, "diagram_points")
    )
    diagram_state = "present" if diagram else "absent"
    gis = _gis_present(usable_table(loaded, "buses"))
    lines.append(f"contingencies: {presence('contingencies')}")
    lines.append(f"dynamics models: {presence('dynamics_models')}")
    lines.append(f"computational load profiles: {presence('computational_load_profiles')}")
    lines.append(f"RAS: {presence('remedial_action_schemes')}")
    lines.append(f"diagram layout: {diagram_state}")
    lines.append(f"GIS coordinates: {'present' if gis else 'absent'}")
    counts["diagram_layout"] = {"present": diagram_state == "present"}
    counts["gis"] = {"present": gis}

    empty = [
        name
        for name in contract["required_tables"]
        if table_rows(usable_table(loaded, name)) == 0
    ]
    counts["empty_tables"] = empty
    if empty:
        lines.append("empty tables: " + ", ".join(empty))
    return {"lines": lines, "counts": counts}, lines


def _gis_present(buses: LogicalTable | None) -> bool:
    latitudes = column_values(buses, "latitude")
    longitudes = column_values(buses, "longitude")
    if latitudes is None or longitudes is None:
        return False
    return any(
        left is not None and right is not None
        for left, right in zip(latitudes, longitudes, strict=False)
    )


def _topology(
    loaded: LoadedFile,
    findings: list[HealthFinding],
) -> tuple[dict[str, Any], list[str], set[int], dict[int, int]]:
    buses = usable_table(loaded, "buses")
    bus_ids = [bus_id for bus_id in parse_ids(column_values(buses, "bus_id")) if bus_id is not None]
    edges, incident = service_topology(loaded, findings)

    components = connected_components(bus_ids, edges)
    component_roots = component_roots_from_islands(components)
    if not components:
        payload: dict[str, Any] = {
            "islands": 0,
            "largest": 0,
            "isolated_buses": 0,
            "isolated_ids": [],
            "smaller_islands": [],
        }
        return payload, ["0 islands"], incident, component_roots
    largest = max(len(component) for component in components)
    smaller = [sorted(component) for component in components if len(component) < largest]
    isolated = sorted(bus_id for bus_id in dict.fromkeys(bus_ids) if bus_id not in incident)
    payload = {
        "islands": len(components),
        "largest": largest,
        "isolated_buses": len(isolated),
        "isolated_ids": isolated[:10],
        "smaller_islands": [
            {
                "size": len(component),
                "buses": component if len(component) <= 5 and len(smaller) <= 10 else [],
            }
            for component in smaller[:10]
        ],
    }
    lines = []
    if len(components) == 1:
        lines.append(f"1 island ({largest} buses)")
    else:
        lines.append(f"{len(components)} islands, largest {largest} buses")
    if not isolated:
        lines.append("no isolated buses")
    else:
        shown = ", ".join(str(bus_id) for bus_id in isolated[:10])
        lines.append(f"{len(isolated)} isolated buses: {shown}")
    if smaller:
        lines.append(f"{len(smaller)} smaller islands")
        if len(smaller) <= 10:
            for component in smaller:
                if len(component) <= 5:
                    lines.append(
                        f"  {len(component)} buses: "
                        + ", ".join(str(bus_id) for bus_id in sorted(component))
                    )
                else:
                    lines.append(f"  {len(component)} buses")
    return payload, lines, incident, component_roots


def _structural(loaded: LoadedFile, findings: list[HealthFinding]) -> None:
    buses = usable_table(loaded, "buses")
    bus_ids = [bus_id for bus_id in parse_ids(column_values(buses, "bus_id")) if bus_id is not None]
    for bus_id, count in sorted(Counter(bus_ids).items()):
        if count > 1:
            _note(findings, "DUPLICATE_BUS_ID", f"duplicate bus_id {bus_id} appears {count} times")
    for index, kv in enumerate(column_values(buses, "nominal_kv") or []):
        if kv is None or isinstance(kv, bool):
            continue
        try:
            kv_value = float(kv)
        except (TypeError, ValueError):
            _note(
                findings,
                "NOMINAL_KV_NONPOSITIVE",
                f"buses row {index} nominal_kv {kv!r} is not positive",
            )
            continue
        if not math.isfinite(kv_value) or kv_value <= 0.0:
            _note(
                findings,
                "NOMINAL_KV_NONPOSITIVE",
                f"buses row {index} nominal_kv {kv} is not positive",
            )
    _contingencies(loaded, findings)
    _shunt_steps(loaded, findings)


def _contingencies(loaded: LoadedFile, findings: list[HealthFinding]) -> None:
    table = usable_table(loaded, "contingencies")
    elements = column_values(table, "elements")
    if not elements:
        return
    branches = usable_table(loaded, "branches")
    branch_ids = {
        branch_id for branch_id in parse_ids(column_values(branches, "branch_id")) if branch_id is not None
    }
    generators = usable_table(loaded, "generators")
    names = column_values(generators, "name")
    generator_ids = column_values(generators, "generator_id")
    generator_buses = parse_ids(column_values(generators, "bus_id"))
    can_match = generators is not None and (names is not None or generator_ids is not None)
    keys: set[tuple[int | None, str]] = set()
    if can_match:
        width = max(len(names or []), len(generator_ids or []), len(generator_buses))
        for index in range(width):
            bus_id = generator_buses[index] if index < len(generator_buses) else None
            if names is not None and index < len(names) and names[index] not in (None, ""):
                keys.add((bus_id, str(names[index])))
            if generator_ids is not None and index < len(generator_ids) and generator_ids[index] is not None:
                keys.add((bus_id, str(int(generator_ids[index]))))
    for row_index, row in enumerate(elements):
        if not row:
            continue
        for element in row:
            if not isinstance(element, dict):
                continue
            branch_id = element.get("branch_id")
            if branch_id is not None and int(branch_id) not in branch_ids:
                _note(
                    findings,
                    "CONTINGENCY_MISSING_BRANCH",
                    f"contingencies row {row_index} references missing branch_id {branch_id}",
                )
            gen_id = element.get("gen_id")
            if gen_id in (None, ""):
                continue
            if not can_match:
                _note(
                    findings,
                    "CONTINGENCY_GENERATOR_UNMATCHABLE",
                    f"contingencies row {row_index} generator {gen_id} cannot be matched; "
                    "generators name and generator_id are unavailable",
                )
                continue
            bus_id = element.get("bus_id")
            token = str(gen_id)
            if bus_id is None:
                matched = any(key == token for _, key in keys)
            else:
                matched = (int(bus_id), token) in keys
            if not matched:
                _note(
                    findings,
                    "CONTINGENCY_MISSING_GENERATOR",
                    f"contingencies row {row_index} references missing generator {gen_id}",
                )


def _shunt_steps(loaded: LoadedFile, findings: list[HealthFinding]) -> None:
    table = usable_table(loaded, "switched_shunts")
    steps = column_values(table, "b_steps")
    current = column_values(table, "current_step")
    if steps is None and current is None:
        return
    width = max(len(steps or []), len(current or []))
    for index in range(width):
        step_list = steps[index] if steps is not None and index < len(steps) else None
        step_index = current[index] if current is not None and index < len(current) else None
        if isinstance(step_list, list) and len(step_list) == 0:
            _note(findings, "SHUNT_EMPTY_STEPS", f"switched_shunts row {index} has an empty b_steps list")
        if step_index is None:
            continue
        limit = len(step_list) if isinstance(step_list, list) else 0
        if int(step_index) < 1 or int(step_index) > limit:
            _note(
                findings,
                "SHUNT_STEP_OUT_OF_RANGE",
                f"switched_shunts row {index} current_step {step_index} is outside 1..{limit}",
            )


def _solved_section(
    loaded: LoadedFile, contract: dict[str, Any], version: str | None
) -> tuple[dict[str, Any], list[str]]:
    solved_tables = tuple(
        contract.get("solved_tables") or ("buses_solved", "generators_solved", "switched_shunts_solved")
    )
    present = any(table_rows(usable_table(loaded, name)) > 0 for name in solved_tables)
    if not present:
        return {"tables": "absent"}, ["solved tables: absent"]
    lines = []
    summary = describe_solved(loaded)
    balance_note = _balance_note(version)
    payload: dict[str, Any] = {"tables": "present", "balance": balance_note}
    if summary:
        lines.append(summary)
        payload["summary"] = summary
    lines.append(balance_note)
    buses = usable_table(loaded, "buses_solved")
    voltages = column_values(buses, "v_mag_pu") if table_rows(buses) else None
    if voltages:
        numbers = [
            float(value)
            for value in voltages
            if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))
        ]
        bands = {
            "below_0_90": sum(1 for value in numbers if value < 0.90),
            "below_0_95": sum(1 for value in numbers if value < 0.95),
            "above_1_05": sum(1 for value in numbers if value > 1.05),
            "above_1_10": sum(1 for value in numbers if value > 1.10),
        }
        payload["voltage_bands"] = bands
        lines.append(
            "voltages below 0.90 pu: {below_0_90}; below 0.95: {below_0_95}; "
            "above 1.05: {above_1_05}; above 1.10: {above_1_10}".format(**bands)
        )
    return payload, lines


def _from_loaded(loaded: LoadedFile, conforms: bool) -> HealthReport:
    version = version_stamp(loaded.metadata)
    contract = contract_for_stamp(version) or load_contract(LATEST_VERSION)
    findings: list[HealthFinding] = []
    inventory, inventory_lines = _inventory(loaded, contract)
    topology, topology_lines, incident, component_roots = _topology(loaded, findings)
    _structural(loaded, findings)
    findings.extend(
        screen_findings(loaded, energized=incident, component_roots=component_roots)
    )
    warnings = [item.message for item in findings]
    solved, solved_lines = _solved_section(loaded, contract, version)
    status = (
        f"conforms to {version}"
        if conforms and version
        else ("conforms" if conforms else "does not conform")
    )
    lines = [
        f"Health report  {loaded.path}",
        status,
        "",
        "Inventory",
        *[f"  {line}" for line in inventory_lines],
    ]
    lines += ["", "Topology", *[f"  {line}" for line in topology_lines]]
    lines += ["", "Solved", *[f"  {line}" for line in solved_lines]]
    lines += ["", "Warnings"]
    if warnings:
        lines.extend(f"  {warning}" for warning in warnings)
    else:
        lines.append("  none")
    return HealthReport(
        path=loaded.path,
        conforms=conforms,
        version=version,
        text="\n".join(lines),
        inventory=inventory,
        topology=topology,
        solved=solved,
        warnings=warnings,
        findings=findings,
    )
