"""Validation, summary, compatibility, and comparison reports."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

REPORT_FORMAT_VERSION = 1


@dataclass
class Finding:
    message: str
    code: str | None = None

    def to_dict(self) -> dict[str, Any]:
        if self.code is None:
            return {"message": self.message}
        return {"code": self.code, "message": self.message}


@dataclass
class ValidationReport:
    path: str
    errors: list[Finding] = field(default_factory=list)
    warnings: list[Finding] = field(default_factory=list)
    solved: str | None = None
    declared_version: str | None = None
    validated_against: str | None = None
    latest_version: str | None = None

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def is_latest_version(self) -> bool:
        return (
            self.validated_against is not None
            and self.latest_version is not None
            and self.validated_against == self.latest_version
        )

    def version_note(self) -> str:
        if not self.validated_against:
            return ""
        if self.latest_version and self.validated_against != self.latest_version:
            return f" ({self.validated_against}; latest is {self.latest_version})"
        return f" ({self.validated_against})"

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "path": self.path,
            "ok": self.ok,
            "declared_version": self.declared_version,
            "validated_against": self.validated_against,
            "latest_version": self.latest_version,
            "errors": [item.to_dict() for item in self.errors],
            "warnings": [item.to_dict() for item in self.warnings],
            "solved": self.solved,
        }
        return payload

    def to_text(self) -> str:
        status = "PASS" if self.ok else "FAIL"
        lines = [f"{status} {self.path}{self.version_note() if self.ok else ''}"]
        if self.solved:
            lines.append(self.solved)
        for item in self.errors:
            lines.append(f"  {item.code}  {item.message}")
        for item in self.warnings:
            lines.append(f"  warning  {item.message}")
        lines.append(f"{len(self.errors)} error(s), {len(self.warnings)} warning(s)")
        return "\n".join(lines)


@dataclass
class CompatibilityEntry:
    version: str
    compatible: bool
    error_count: int
    warning_count: int
    errors: list[Finding] = field(default_factory=list)
    warnings: list[Finding] = field(default_factory=list)

    def to_dict(self, *, details: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "version": self.version,
            "compatible": self.compatible,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
        }
        if details or not self.compatible:
            payload["errors"] = [item.to_dict() for item in self.errors]
        if details and self.warnings:
            payload["warnings"] = [item.to_dict() for item in self.warnings]
        return payload


@dataclass
class CompatibilityReport:
    path: str
    declared_version: str | None
    latest_version: str
    results: list[CompatibilityEntry] = field(default_factory=list)

    @property
    def compatible_versions(self) -> list[str]:
        return [entry.version for entry in self.results if entry.compatible]

    @property
    def ok(self) -> bool:
        return bool(self.compatible_versions)

    def to_dict(self, *, details: bool = False) -> dict[str, Any]:
        return {
            "path": self.path,
            "declared_version": self.declared_version,
            "latest_version": self.latest_version,
            "compatible_versions": self.compatible_versions,
            "versions": [entry.to_dict(details=details) for entry in self.results],
        }

    def to_text(self, *, details: bool = False) -> str:
        compat = ", ".join(self.compatible_versions) if self.compatible_versions else "none"
        declared = self.declared_version or "none"
        lines = [
            f"compatibility: declared {declared}, compatible with [{compat}] "
            f"(latest {self.latest_version})"
        ]
        for entry in self.results:
            tag = "COMPATIBLE" if entry.compatible else "INCOMPATIBLE"
            suffix = ""
            if not entry.compatible:
                word = "error" if entry.error_count == 1 else "errors"
                suffix = f" ({entry.error_count} {word})"
            elif entry.warning_count:
                word = "warning" if entry.warning_count == 1 else "warnings"
                suffix = f" ({entry.warning_count} {word})"
            lines.append(f"  {entry.version}  {tag}{suffix}")
            if details and entry.errors:
                for item in entry.errors:
                    lines.append(f"    {item.code}  {item.message}")
        return "\n".join(lines)


@dataclass
class CaseSummary:
    path: str
    version: str | None
    case_mode: str | None
    solved_state_presence: str | None
    validation_mode: str | None
    fingerprint: str | None
    tables: list[tuple[str, int]]
    feature_flags: dict[str, str]
    summary: str
    solved: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "version": self.version,
            "case_mode": self.case_mode,
            "solved_state_presence": self.solved_state_presence,
            "validation_mode": self.validation_mode,
            "fingerprint": self.fingerprint,
            "tables": [{"name": name, "rows": rows} for name, rows in self.tables],
            "feature_flags": self.feature_flags,
            "summary": self.summary,
            "solved": self.solved,
        }

    def to_text(self) -> str:
        lines = [self.summary]
        if self.solved:
            lines.append(self.solved)
        lines.append("")
        lines.append(f"version: {self.version or ''}")
        lines.append(f"case_mode: {self.case_mode or ''}")
        lines.append(f"solved_state_presence: {self.solved_state_presence or ''}")
        lines.append(f"validation_mode: {self.validation_mode or ''}")
        lines.append(f"fingerprint: {self.fingerprint or ''}")
        lines.append("tables:")
        for name, rows in self.tables:
            lines.append(f"  {name}  {rows}")
        if self.feature_flags:
            lines.append("features:")
            for key, value in self.feature_flags.items():
                lines.append(f"  {key}={value}")
        return "\n".join(lines)


@dataclass
class ComparisonReport:
    path: str
    golden: str
    mismatches: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.mismatches

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "golden": self.golden,
            "ok": self.ok,
            "mismatches": list(self.mismatches),
        }

    def to_text(self) -> str:
        status = "MATCH" if self.ok else "DIFFER"
        lines = [f"{status} {self.path} against {self.golden}"]
        for item in self.mismatches:
            lines.append(f"  {item}")
        return "\n".join(lines)
