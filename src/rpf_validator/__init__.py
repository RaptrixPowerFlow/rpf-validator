"""Validate and inspect Raptrix Power Interchange (.rpf) files."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from rpf_validator.checks import check_compatibility_loaded, validate_loaded
from rpf_validator.compare import compare_loaded
from rpf_validator.contract import (
    LATEST_VERSION,
    SUPPORTED_VERSIONS,
    SUPPORTED_VERSION_STAMPS,
    supported_versions,
)
from rpf_validator.health import HealthReport, health, health_loaded
from rpf_validator.html_report import render_html_report
from rpf_validator.reader import LoadedFile, RpfReadError, RpfSource, load
from rpf_validator.report import (
    REPORT_FORMAT_VERSION,
    CaseSummary,
    ComparisonReport,
    CompatibilityEntry,
    CompatibilityReport,
    Finding,
    ValidationReport,
)
from rpf_validator.summary import summarize_loaded
from rpf_validator.topology import HealthFinding

__all__ = [
    "LATEST_VERSION",
    "REPORT_FORMAT_VERSION",
    "SUPPORTED_VERSIONS",
    "SUPPORTED_VERSION_STAMPS",
    "CaseReport",
    "CaseSummary",
    "ComparisonReport",
    "CompatibilityEntry",
    "CompatibilityReport",
    "Finding",
    "HealthFinding",
    "HealthReport",
    "LoadedFile",
    "RpfReadError",
    "ValidationReport",
    "check",
    "check_compatibility",
    "compare",
    "health_report",
    "load",
    "render_html_report",
    "summarize",
    "supported_versions",
    "validate",
]


@dataclass
class CaseReport:
    """Single-pass validation, health, summary, and optional compatibility result."""

    validation: ValidationReport
    health: HealthReport | None
    summary: CaseSummary
    compatibility: CompatibilityReport | None = None
    _loaded: LoadedFile | None = None

    @property
    def ok(self) -> bool:
        return self.validation.ok

    def to_dict(self, *, details: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "report_format_version": REPORT_FORMAT_VERSION,
            "validation": self.validation.to_dict(),
            "summary": self.summary.to_dict(),
        }
        if self.health is not None:
            payload["health"] = self.health.to_dict(details=details)
        if self.compatibility is not None:
            payload["compatibility"] = self.compatibility.to_dict(details=details)
        return payload

    def to_html(self, *, redact: bool = False) -> str:
        return render_html_report(
            validation=self.validation,
            health=self.health,
            summary=self.summary,
            compatibility=self.compatibility,
            loaded=self._loaded,
            redact=redact,
        )


def validate(source: RpfSource, *, target_version: str | None = None) -> ValidationReport:
    """Check ``source`` against its version stamp or an explicit ``target_version``."""

    return validate_loaded(load(source), target_version=target_version)


def check_compatibility(source: RpfSource) -> CompatibilityReport:
    """Evaluate structural compatibility of ``source`` against all vendored schema versions."""

    return check_compatibility_loaded(load(source))


def summarize(source: RpfSource) -> CaseSummary:
    """Describe the case mode, row counts, fingerprint, and feature flags."""

    return summarize_loaded(load(source))


def health_report(source: RpfSource) -> HealthReport:
    """Inventory, islands, and structural/solvability notes. Does not change conformance."""

    return health(source)


def check(
    source: RpfSource,
    *,
    target_version: str | None = None,
    include_health: bool = True,
    include_compat: bool = False,
) -> CaseReport:
    """Load ``source`` once and run schema validation, summary, and optional health/compatibility."""

    loaded = load(source)
    validation = validate_loaded(loaded, target_version=target_version)
    health_res = health_loaded(loaded, conforms=validation.ok) if include_health else None
    summary_res = summarize_loaded(loaded)
    compat_res = check_compatibility_loaded(loaded) if include_compat else None
    return CaseReport(
        validation=validation,
        health=health_res,
        summary=summary_res,
        compatibility=compat_res,
        _loaded=loaded,
    )


def compare(source: RpfSource, golden: RpfSource) -> ComparisonReport:
    """Compare logical table content with a golden file. Column order is ignored."""

    return compare_loaded(load(source), load(golden))
