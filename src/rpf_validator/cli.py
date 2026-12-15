"""Command-line entry points for rpf-validate, rpf-health, and rpf-inspect."""

from __future__ import annotations

import argparse
import json
import sys
from collections import OrderedDict
from pathlib import Path
from typing import Any

from rpf_validator.checks import check_compatibility_loaded, validate_loaded
from rpf_validator.compare import compare_loaded
from rpf_validator.contract import LATEST_VERSION, SUPPORTED_VERSIONS, supported_versions
from rpf_validator.health import HealthReport, group_findings, health_loaded, worst_summary
from rpf_validator.html_report import render_html_report
from rpf_validator.reader import LoadedFile, RpfReadError, load
from rpf_validator.report import (
    REPORT_FORMAT_VERSION,
    ComparisonReport,
    CompatibilityReport,
    Finding,
    ValidationReport,
)
from rpf_validator.summary import summarize_loaded
from rpf_validator.topology import HealthFinding


def _validate_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rpf-validate")
    parser.add_argument("files", nargs="*", metavar="file", help="Path(s) to .rpf file(s)")
    parser.add_argument("--json", action="store_true", help="Print JSON")
    parser.add_argument("--schema", action="store_true", help="Run the contract check only")
    parser.add_argument("--health", action="store_true", help="Run the health report only")
    parser.add_argument("--details", action="store_true", help="Print every finding instead of a count")
    parser.add_argument(
        "--as",
        dest="target_version",
        metavar="VERSION",
        help=f"Validate against a specific schema snapshot (e.g. {LATEST_VERSION})",
    )
    parser.add_argument(
        "--compat",
        action="store_true",
        help="Check compatibility against every vendored schema version",
    )
    parser.add_argument(
        "--fail-on-health",
        nargs="?",
        const="error",
        choices=("error", "warning", "any"),
        default=None,
        help="Exit 1 when health findings meet or exceed this severity (default: error)",
    )
    parser.add_argument("--golden", help="Compare logical content with this golden .rpf file")
    parser.add_argument(
        "--html",
        metavar="OUT",
        help="Write a self-contained offline HTML report to OUT (single input file)",
    )
    parser.add_argument(
        "--redact",
        action="store_true",
        help="Omit paths, fingerprints, and row details in --html output (CEII-safe)",
    )
    parser.add_argument(
        "--versions",
        action="store_true",
        help="List vendored schema contract versions and exit",
    )
    return parser


def _health_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rpf-health")
    parser.add_argument("files", nargs="+", metavar="file", help="Path(s) to .rpf file(s)")
    parser.add_argument("--json", action="store_true", help="Print JSON")
    parser.add_argument("--details", action="store_true", help="Print every finding instead of a count")
    parser.add_argument(
        "--fail-on-health",
        nargs="?",
        const="error",
        choices=("error", "warning", "any"),
        default=None,
        help="Exit 1 when health findings meet or exceed this severity (default: error)",
    )
    parser.add_argument("--html", metavar="OUT", help="Write a self-contained offline HTML report to OUT")
    parser.add_argument(
        "--redact",
        action="store_true",
        help="Omit paths, fingerprints, and row details in --html output (CEII-safe)",
    )
    return parser


def _inspect_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rpf-inspect")
    parser.add_argument("file", help="Path to an .rpf file")
    parser.add_argument("--json", action="store_true", help="Print JSON")
    return parser


def _modes(schema_flag: bool, health_flag: bool) -> tuple[bool, bool]:
    if schema_flag and health_flag:
        return True, True
    if schema_flag:
        return True, False
    if health_flag:
        return False, True
    return True, True


def _schema_key(item: Finding) -> str:
    return item.code or item.message


def _groups(items: list[tuple[str, str]]) -> OrderedDict[str, list[str]]:
    grouped: OrderedDict[str, list[str]] = OrderedDict()
    for code, message in items:
        grouped.setdefault(code, []).append(message)
    return grouped


def _count_line(code: str, messages: list[str], *, warning: bool) -> str:
    if len(messages) == 1:
        if warning:
            return f"  warning  {messages[0]}"
        if code == messages[0]:
            return f"  {messages[0]}"
        return f"  {code}  {messages[0]}"
    return f"  {code}  {len(messages)}"


def _detail_lines(code: str, messages: list[str], *, warning: bool) -> list[str]:
    if len(messages) == 1:
        return [_count_line(code, messages, warning=warning)]
    lines = [f"  {code}  {len(messages)}"]
    prefix = "    warning  " if warning else "    "
    lines.extend(f"{prefix}{message}" for message in messages)
    return lines


def _schema_lines(report: ValidationReport, details: bool) -> list[str]:
    error_groups = _groups([(_schema_key(item), item.message) for item in report.errors])
    warning_groups = _groups([(_schema_key(item), item.message) for item in report.warnings])
    error_word = "error" if len(report.errors) == 1 else "errors"
    warning_word = "warning" if len(report.warnings) == 1 else "warnings"
    lines = [f"schema: {len(report.errors)} {error_word}, {len(report.warnings)} {warning_word}"]
    renderer = _detail_lines if details else _count_line
    for code, messages in error_groups.items():
        rendered = renderer(code, messages, warning=False)
        lines.extend(rendered if isinstance(rendered, list) else [rendered])
    for code, messages in warning_groups.items():
        rendered = renderer(code, messages, warning=True)
        lines.extend(rendered if isinstance(rendered, list) else [rendered])
    return lines


def _finding_header(items: list[HealthFinding]) -> str:
    code = items[0].code
    worst = worst_summary(items)
    if len(items) == 1:
        message = items[0].message
        text = message if code == message else f"{code}  {message}"
        return f"  {text}"
    text = f"  {code}  {len(items)}"
    if worst:
        text += f"  worst {worst}"
    return text


def _health_lines(report: HealthReport, details: bool) -> list[str]:
    grouped = group_findings(report.findings)
    finding_word = "finding" if len(report.findings) == 1 else "findings"
    code_word = "code" if len(grouped) == 1 else "codes"
    lines = [f"health: {len(report.findings)} {finding_word}, {len(grouped)} {code_word}"]
    for items in grouped.values():
        lines.append(_finding_header(items))
        if details and len(items) > 1:
            lines.extend(f"    {item.message}" for item in items)
    topology = report.topology or {}
    islands = int(topology.get("islands") or 0)
    island_word = "island" if islands == 1 else "islands"
    lines.append(
        "topology: {islands} {island_word}, largest {largest}, isolated {isolated}".format(
            islands=islands,
            island_word=island_word,
            largest=topology.get("largest", 0),
            isolated=topology.get("isolated_buses", 0),
        )
    )
    return lines


def _topology_summary(report: HealthReport) -> dict[str, object]:
    topology = report.topology or {}
    return {
        "islands": topology.get("islands", 0),
        "largest": topology.get("largest", 0),
        "isolated_buses": topology.get("isolated_buses", 0),
    }


def _build_json_payload(
    *,
    schema: ValidationReport | None,
    health: HealthReport | None,
    comparison: ComparisonReport | None,
    compatibility: CompatibilityReport | None,
    details: bool,
) -> dict[str, Any]:
    if schema is None and health is not None:
        payload: dict[str, Any] = {
            "report_format_version": REPORT_FORMAT_VERSION,
            "path": health.path,
            "conforms": health.conforms,
            "version": health.version,
            "counts_by_severity": {
                "error": health.error_count,
                "warning": health.warning_count,
                "info": health.info_count,
            },
            "topology": _topology_summary(health),
            "groups": health.groups(details=details),
        }
        return payload

    assert schema is not None
    payload = {"report_format_version": REPORT_FORMAT_VERSION, **schema.to_dict()}
    if health is not None:
        payload["health"] = {
            "counts_by_severity": {
                "error": health.error_count,
                "warning": health.warning_count,
                "info": health.info_count,
            },
            "groups": health.groups(details=details),
            "topology": _topology_summary(health),
        }
    if compatibility is not None:
        payload["compatibility"] = compatibility.to_dict(details=details)
    if comparison is not None:
        return {
            "report_format_version": REPORT_FORMAT_VERSION,
            "validation": payload,
            "comparison": comparison.to_dict(),
        }
    return payload


def _format_text_report(
    *,
    schema: ValidationReport | None,
    health: HealthReport | None,
    comparison: ComparisonReport | None,
    compatibility: CompatibilityReport | None,
    details: bool,
) -> str:
    sections: list[str] = []
    if schema is not None:
        sections.append(schema.to_text().splitlines()[0])
        if schema.solved:
            sections.append(schema.solved)
        sections.extend(_schema_lines(schema, details))
    if compatibility is not None:
        sections.append(compatibility.to_text(details=details))
    if health is not None:
        sections.extend(_health_lines(health, details))
    if comparison is not None:
        sections.append(comparison.to_text())
    return "\n".join(sections)


def _run_single_file(
    file_path: str,
    *,
    run_schema: bool,
    run_health: bool,
    run_compat: bool,
    target_version: str | None,
    golden_loaded: LoadedFile | None,
) -> tuple[
    LoadedFile,
    ValidationReport | None,
    HealthReport | None,
    ComparisonReport | None,
    CompatibilityReport | None,
]:
    loaded = load(file_path)
    schema_res: ValidationReport | None = None
    health_res: HealthReport | None = None
    comparison_res: ComparisonReport | None = None
    compat_res: CompatibilityReport | None = None

    if run_schema:
        schema_res = validate_loaded(loaded, target_version=target_version)
    if run_health:
        conforms = schema_res.ok if schema_res is not None else validate_loaded(loaded).ok
        health_res = health_loaded(loaded, conforms=conforms)
    if run_compat:
        compat_res = check_compatibility_loaded(loaded)
    if golden_loaded is not None and run_schema:
        comparison_res = compare_loaded(loaded, golden_loaded)

    return loaded, schema_res, health_res, comparison_res, compat_res


def _run_batch(
    *,
    files: list[str],
    run_schema: bool,
    run_health: bool,
    run_compat: bool,
    target_version: str | None,
    golden_path: str | None,
    fail_on_health: str | None,
    as_json: bool,
    details: bool,
    html_out: str | None,
    redact: bool,
) -> int:
    golden_loaded: LoadedFile | None = None
    if golden_path is not None:
        try:
            golden_loaded = load(golden_path)
        except RpfReadError as exc:
            print(exc, file=sys.stderr)
            return 2

    any_failed = False
    any_read_error = False
    json_items: list[dict[str, Any]] = []
    text_blocks: list[str] = []

    for file_path in files:
        try:
            loaded, schema_res, health_res, comparison_res, compat_res = _run_single_file(
                file_path,
                run_schema=run_schema,
                run_health=run_health,
                run_compat=run_compat,
                target_version=target_version,
                golden_loaded=golden_loaded,
            )
        except RpfReadError as exc:
            if len(files) == 1:
                print(exc, file=sys.stderr)
                return 2
            any_read_error = True
            if as_json:
                json_items.append({"path": file_path, "ok": False, "read_error": str(exc)})
            else:
                text_blocks.append(f"ERROR {file_path}\n  {exc}")
            continue

        file_failed = (
            (schema_res is not None and not schema_res.ok)
            or (comparison_res is not None and not comparison_res.ok)
            or (
                fail_on_health is not None
                and health_res is not None
                and health_res.exceeds_threshold(fail_on_health)
            )
        )
        if file_failed:
            any_failed = True

        if html_out is not None and len(files) == 1:
            html_content = render_html_report(
                validation=schema_res,
                health=health_res,
                summary=summarize_loaded(loaded),
                compatibility=compat_res,
                loaded=loaded,
                redact=redact,
            )
            out_path = Path(html_out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(html_content, encoding="utf-8")

        if as_json:
            json_items.append(
                _build_json_payload(
                    schema=schema_res,
                    health=health_res,
                    comparison=comparison_res,
                    compatibility=compat_res,
                    details=details,
                )
            )
        else:
            text_blocks.append(
                _format_text_report(
                    schema=schema_res,
                    health=health_res,
                    comparison=comparison_res,
                    compatibility=compat_res,
                    details=details,
                )
            )

    if as_json:
        if len(files) == 1:
            print(json.dumps(json_items[0], indent=2))
        else:
            print(
                json.dumps(
                    {
                        "report_format_version": REPORT_FORMAT_VERSION,
                        "ok": not any_failed and not any_read_error,
                        "files": json_items,
                    },
                    indent=2,
                )
            )
    else:
        print("\n\n".join(text_blocks))

    if any_read_error:
        return 2
    return 1 if any_failed else 0


def validate_main(argv: list[str] | None = None) -> None:
    parser = _validate_parser()
    args = parser.parse_args(argv)

    if args.versions:
        versions = supported_versions()
        if args.json:
            print(
                json.dumps(
                    {
                        "report_format_version": REPORT_FORMAT_VERSION,
                        "latest_version": LATEST_VERSION,
                        "supported_versions": versions,
                    },
                    indent=2,
                )
            )
        else:
            print(f"latest: {LATEST_VERSION}")
            for entry in versions:
                print(
                    f"  {entry['version']}  commit {entry['source_commit']}  ({entry['snapshot_file']})"
                )
        raise SystemExit(0)

    if not args.files:
        parser.error("the following arguments are required: file")

    run_schema, run_health = _modes(args.schema, args.health)
    if args.golden and not run_schema:
        parser.error("--golden cannot be used with --health alone")
    if args.golden and len(args.files) > 1:
        parser.error("--golden can only be used with a single input file")
    if args.html and len(args.files) > 1:
        parser.error("--html can only be used with a single input file")
    if args.target_version is not None:
        if not run_schema:
            parser.error("--as cannot be used with --health alone")
        if args.target_version.strip().removeprefix("v") not in {
            v.removeprefix("v") for v in SUPPORTED_VERSIONS
        }:
            parser.error(
                f"unsupported target version {args.target_version!r}; "
                f"expected one of: {', '.join(SUPPORTED_VERSIONS)}"
            )
    if args.fail_on_health is not None and not run_health:
        parser.error("--fail-on-health cannot be used with --schema alone")

    exit_code = _run_batch(
        files=args.files,
        run_schema=run_schema,
        run_health=run_health,
        run_compat=args.compat,
        target_version=args.target_version,
        golden_path=args.golden,
        fail_on_health=args.fail_on_health,
        as_json=args.json,
        details=args.details,
        html_out=args.html,
        redact=args.redact,
    )
    raise SystemExit(exit_code)


def health_main(argv: list[str] | None = None) -> None:
    parser = _health_parser()
    args = parser.parse_args(argv)
    if args.html and len(args.files) > 1:
        parser.error("--html can only be used with a single input file")
    exit_code = _run_batch(
        files=args.files,
        run_schema=False,
        run_health=True,
        run_compat=False,
        target_version=None,
        golden_path=None,
        fail_on_health=args.fail_on_health,
        as_json=args.json,
        details=args.details,
        html_out=args.html,
        redact=args.redact,
    )
    raise SystemExit(exit_code)


def inspect_main(argv: list[str] | None = None) -> None:
    parser = _inspect_parser()
    args = parser.parse_args(argv)
    try:
        summary = summarize_loaded(load(args.file))
    except RpfReadError as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(2) from exc
    if args.json:
        print(
            json.dumps(
                {"report_format_version": REPORT_FORMAT_VERSION, **summary.to_dict()},
                indent=2,
            )
        )
    else:
        print(summary.to_text())
    raise SystemExit(0)
