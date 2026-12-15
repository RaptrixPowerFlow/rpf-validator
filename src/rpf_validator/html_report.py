"""Self-contained offline HTML diagnostic report for .rpf files.

Zero external assets or CDN calls — safe for air-gapped and CEII workflows.
Pass ``redact=True`` to omit file paths, fingerprints, and row-level identifiers
so aggregate diagnostics can be shared safely outside a utility perimeter.
"""

from __future__ import annotations

import html
import math
from typing import Any

from rpf_validator.health import HealthReport
from rpf_validator.reader import LoadedFile
from rpf_validator.report import CaseSummary, CompatibilityReport, ValidationReport
from rpf_validator.topology import column_values, table_rows, usable_table


def _esc(text: Any) -> str:
    return html.escape(str(text), quote=True)


def _voltage_histogram(loaded: LoadedFile | None) -> tuple[str, list[tuple[str, int, str]]]:
    if loaded is None:
        return "", []
    solved_buses = usable_table(loaded, "buses_solved")
    if solved_buses is not None and table_rows(solved_buses) > 0:
        raw = column_values(solved_buses, "v_mag_pu") or []
        source_label = "buses_solved.v_mag_pu"
    else:
        buses = usable_table(loaded, "buses")
        raw = column_values(buses, "v_mag_set") or [] if buses is not None else []
        source_label = "buses.v_mag_set"
    if not raw:
        return "", []

    buckets = [
        ("< 0.50 / NaN", 0, "#dc2626"),
        ("0.50–0.90", 0, "#ea580c"),
        ("0.90–0.95", 0, "#d97706"),
        ("0.95–1.05", 0, "#16a34a"),
        ("1.05–1.10", 0, "#d97706"),
        ("1.10–1.50", 0, "#ea580c"),
        ("> 1.50", 0, "#dc2626"),
    ]
    counts = [0] * len(buckets)
    for item in raw:
        if item is None or isinstance(item, bool):
            counts[0] += 1
            continue
        try:
            v = float(item)
        except (TypeError, ValueError):
            counts[0] += 1
            continue
        if not math.isfinite(v) or v < 0.50:
            counts[0] += 1
        elif v < 0.90:
            counts[1] += 1
        elif v < 0.95:
            counts[2] += 1
        elif v <= 1.05:
            counts[3] += 1
        elif v <= 1.10:
            counts[4] += 1
        elif v <= 1.50:
            counts[5] += 1
        else:
            counts[6] += 1

    return source_label, [(label, counts[i], color) for i, (label, _, color) in enumerate(buckets)]


def _render_histogram_svg(source_label: str, bins: list[tuple[str, int, str]]) -> str:
    if not bins:
        return "<p class='muted'>No bus voltage data available.</p>"
    peak = max((count for _, count, _ in bins), default=1) or 1
    width = 640
    height = 200
    bar_area_h = 130
    top_pad = 24
    col_w = width / len(bins)
    bars: list[str] = []
    for idx, (label, count, color) in enumerate(bins):
        bar_h = (count / peak) * bar_area_h if count > 0 else 2
        x = idx * col_w + 14
        w = col_w - 28
        y = top_pad + (bar_area_h - bar_h)
        bars.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{bar_h:.1f}" '
            f'rx="4" fill="{color}" opacity="{1.0 if count else 0.2}"/>'
            f'<text x="{x + w / 2:.1f}" y="{y - 6:.1f}" text-anchor="middle" '
            f'font-size="11" fill="#1e293b">{count}</text>'
            f'<text x="{x + w / 2:.1f}" y="{top_pad + bar_area_h + 18:.1f}" '
            f'text-anchor="middle" font-size="10" fill="#475569">{_esc(label)}</text>'
        )
    return (
        f'<div class="chart-caption">Source: <code>{_esc(source_label)}</code></div>'
        f'<svg viewBox="0 0 {width} {height}" width="100%" height="200" '
        f'role="img" aria-label="Bus voltage magnitude distribution">'
        f'{"".join(bars)}</svg>'
    )


def _badge(label: str, kind: str) -> str:
    return f'<span class="badge badge-{_esc(kind)}">{_esc(label)}</span>'


def render_html_report(
    *,
    validation: ValidationReport | None = None,
    health: HealthReport | None = None,
    summary: CaseSummary | None = None,
    compatibility: CompatibilityReport | None = None,
    loaded: LoadedFile | None = None,
    redact: bool = False,
) -> str:
    """Render a standalone, offline HTML report."""

    raw_path = (
        (validation.path if validation else None)
        or (health.path if health else None)
        or (summary.path if summary else None)
        or (loaded.path if loaded else "<unknown>")
    )
    display_path = "<redacted>" if redact else raw_path
    passed = validation.ok if validation is not None else (health.conforms if health is not None else True)
    status_badge = _badge("PASS" if passed else "FAIL", "pass" if passed else "fail")
    redact_badge = _badge("REDACTED (CEII-SAFE)", "info") if redact else ""

    declared = (
        (validation.declared_version if validation else None)
        or (health.version if health else None)
        or (summary.version if summary else None)
        or "unknown"
    )
    latest = (
        (validation.latest_version if validation else None)
        or (compatibility.latest_version if compatibility else None)
        or ""
    )
    version_note = f"Schema: <strong>{_esc(declared)}</strong>"
    if latest and declared != latest:
        version_note += f" (latest supported: <strong>{_esc(latest)}</strong>)"

    # KPI cards
    cards: list[tuple[str, str]] = []
    if health is not None:
        counts = health.inventory.get("counts", {})
        cards.append(("Buses", str(counts.get("buses", {}).get("count", 0))))
        cards.append(("Branches", str(counts.get("branches", {}).get("count", 0))))
        xfmrs = counts.get("transformers_2w", {}).get("count", 0) + counts.get("transformers_3w", {}).get("count", 0)
        cards.append(("Transformers", str(xfmrs)))
        cards.append(("Generators", str(counts.get("generators", {}).get("count", 0))))
        topo = health.topology or {}
        cards.append(("Islands", str(topo.get("islands", 0))))
        cards.append(("Isolated Buses", str(topo.get("isolated_buses", 0))))
        cards.append(("Health Errors", str(health.error_count)))
        cards.append(("Health Warnings", str(health.warning_count)))
    if validation is not None:
        cards.append(("Schema Errors", str(len(validation.errors))))
        cards.append(("Schema Warnings", str(len(validation.warnings))))

    card_html = "".join(
        f'<div class="card"><div class="card-label">{_esc(label)}</div>'
        f'<div class="card-value">{_esc(value)}</div></div>'
        for label, value in cards
    )

    # Compatibility section
    compat_html = ""
    if compatibility is not None:
        rows = []
        for entry in compatibility.results:
            badge = _badge("COMPATIBLE", "pass") if entry.compatible else _badge("INCOMPATIBLE", "fail")
            rows.append(
                f"<tr><td><code>{_esc(entry.version)}</code></td><td>{badge}</td>"
                f"<td>{entry.error_count}</td><td>{entry.warning_count}</td></tr>"
            )
        compat_html = (
            "<section><h2>Schema Version Compatibility</h2>"
            "<table><thead><tr><th>Version</th><th>Status</th><th>Errors</th><th>Warnings</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></section>"
        )

    # Schema findings section
    schema_html = ""
    if validation is not None:
        err_rows = []
        for item in validation.errors:
            msg = "<redacted detail>" if redact else item.message
            err_rows.append(
                f"<tr><td>{_badge('ERROR', 'fail')}</td><td><code>{_esc(item.code or '')}</code></td>"
                f"<td>{_esc(msg)}</td></tr>"
            )
        for item in validation.warnings:
            msg = "<redacted detail>" if redact else item.message
            err_rows.append(
                f"<tr><td>{_badge('WARNING', 'warn')}</td><td><code>{_esc(item.code or '')}</code></td>"
                f"<td>{_esc(msg)}</td></tr>"
            )
        if err_rows:
            body = (
                "<table><thead><tr><th>Level</th><th>Code</th><th>Message</th></tr></thead>"
                f"<tbody>{''.join(err_rows)}</tbody></table>"
            )
        else:
            body = "<p class='muted'>No schema errors or warnings.</p>"
        solved_note = ""
        if validation.solved:
            solved_note = f"<p class='solved-note'>{_esc(validation.solved)}</p>"
        schema_html = f"<section><h2>Schema Conformance</h2>{solved_note}{body}</section>"

    # Health findings section
    health_html = ""
    if health is not None:
        groups = health.groups(details=not redact)
        if groups:
            g_rows = []
            for group in groups:
                sev = group["severity"]
                kind = "fail" if sev == "error" else ("warn" if sev == "warning" else "info")
                worst = group.get("worst", "—")
                sample = ""
                if not redact and group.get("messages"):
                    sample = _esc(group["messages"][0])
                    if len(group["messages"]) > 1:
                        sample += f" <span class='muted'>(+{len(group['messages']) - 1} more)</span>"
                elif redact:
                    sample = "<span class='muted'>redacted</span>"
                g_rows.append(
                    f"<tr><td>{_badge(sev.upper(), kind)}</td>"
                    f"<td><code>{_esc(group['code'])}</code></td>"
                    f"<td>{group['count']}</td>"
                    f"<td>{_esc(worst)}</td>"
                    f"<td>{sample}</td></tr>"
                )
            table_html = (
                "<table><thead><tr><th>Severity</th><th>Code</th><th>Count</th>"
                "<th>Worst</th><th>Sample</th></tr></thead>"
                f"<tbody>{''.join(g_rows)}</tbody></table>"
            )
        else:
            table_html = "<p class='muted'>No health findings.</p>"
        health_html = f"<section><h2>Solvability &amp; Data Health</h2>{table_html}</section>"

    # Voltage chart
    v_source, v_bins = _voltage_histogram(loaded)
    chart_html = (
        f"<section><h2>Bus Voltage Distribution</h2>{_render_histogram_svg(v_source, v_bins)}</section>"
        if v_bins
        else ""
    )

    # Metadata / inventory summary
    meta_rows = []
    if summary is not None:
        meta_rows.append(("Case Mode", summary.case_mode or ""))
        meta_rows.append(("Validation Mode", summary.validation_mode or ""))
        meta_rows.append(("Solved State", summary.solved_state_presence or ""))
        meta_rows.append(("Fingerprint", "<redacted>" if redact else (summary.fingerprint or "")))
    if health is not None and not redact:
        counts = health.inventory.get("counts", {})
        meta_rows.append(("GIS Coordinates", "present" if counts.get("gis", {}).get("present") else "absent"))
        meta_rows.append(("Diagram Layout", "present" if counts.get("diagram_layout", {}).get("present") else "absent"))
    meta_html = ""
    if meta_rows:
        m_items = "".join(
            f"<tr><th>{_esc(k)}</th><td><code>{_esc(v)}</code></td></tr>" for k, v in meta_rows
        )
        meta_html = f"<section><h2>Case Metadata</h2><table class='kv'><tbody>{m_items}</tbody></table></section>"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>RPF Validation Report — {_esc(display_path)}</title>
<style>
  :root {{
    color-scheme: light;
    font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
  }}
  body {{ margin: 0; padding: 24px; background: #f8fafc; color: #0f172a; line-height: 1.5; }}
  main {{ max-width: 980px; margin: 0 auto; }}
  header {{ background: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 20px 24px; margin-bottom: 18px; }}
  h1 {{ margin: 0 0 8px 0; font-size: 20px; display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }}
  h2 {{ margin: 0 0 12px 0; font-size: 16px; color: #1e293b; }}
  .path {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 13px; color: #475569; word-break: break-all; }}
  .version-note {{ margin-top: 6px; font-size: 13px; color: #334155; }}
  section {{ background: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 18px 22px; margin-bottom: 16px; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 10px; margin-bottom: 16px; }}
  .card {{ background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 12px 14px; }}
  .card-label {{ font-size: 11px; text-transform: uppercase; letter-spacing: 0.04em; color: #64748b; }}
  .card-value {{ font-size: 22px; font-weight: 600; color: #0f172a; margin-top: 2px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid #e2e8f0; vertical-align: top; }}
  th {{ font-weight: 600; color: #475569; background: #f8fafc; }}
  table.kv th {{ width: 200px; }}
  code {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; background: #f1f5f9; padding: 1px 5px; border-radius: 4px; }}
  .badge {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 600; letter-spacing: 0.03em; }}
  .badge-pass {{ background: #dcfce7; color: #166534; }}
  .badge-fail {{ background: #fee2e2; color: #991b1b; }}
  .badge-warn {{ background: #fef3c7; color: #92400e; }}
  .badge-info {{ background: #e0f2fe; color: #075985; }}
  .muted {{ color: #64748b; font-size: 13px; }}
  .solved-note {{ background: #f0fdf4; border: 1px solid #bbf7d0; border-radius: 6px; padding: 10px 12px; font-size: 13px; }}
  .chart-caption {{ font-size: 12px; color: #475569; margin-bottom: 8px; }}
  footer {{ text-align: center; color: #94a3b8; font-size: 12px; margin-top: 20px; }}
</style>
</head>
<body>
<main>
  <header>
    <h1>RPF Validation Report {status_badge} {redact_badge}</h1>
    <div class="path">{_esc(display_path)}</div>
    <div class="version-note">{version_note}</div>
  </header>
  <div class="grid">{card_html}</div>
  {compat_html}
  {schema_html}
  {health_html}
  {chart_html}
  {meta_html}
  <footer>Generated offline by rpf-validator (zero external requests).</footer>
</main>
</body>
</html>
"""
