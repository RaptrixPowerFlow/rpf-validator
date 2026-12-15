"""Auto-discovered registry for vendored RPF schema contract snapshots."""

from __future__ import annotations

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

_CONTRACTS_DIR = Path(__file__).parent / "contracts"
_SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")


def _parse_semver(version: str) -> tuple[int, int, int]:
    match = _SEMVER_RE.fullmatch(version.strip())
    if match is None:
        raise ValueError(f"unsupported contract version format {version!r}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def _discover_snapshots() -> tuple[tuple[str, ...], dict[str, Path], dict[str, str]]:
    found: list[tuple[tuple[int, int, int], str, Path]] = []
    for path in _CONTRACTS_DIR.glob("v*.json"):
        version = path.stem
        semver = _parse_semver(version)
        found.append((semver, version, path))
    if not found:
        raise RuntimeError(f"no vendored contract snapshots found in {_CONTRACTS_DIR}")
    # Newest version first so defaults and error messages highlight the latest contract.
    found.sort(key=lambda item: item[0], reverse=True)

    canonical_versions: list[str] = []
    files_by_stamp: dict[str, Path] = {}
    canonical_by_stamp: dict[str, str] = {}
    for _, version, path in found:
        canonical_versions.append(version)
        unprefixed = version.removeprefix("v")
        for alias in (version, unprefixed):
            files_by_stamp[alias] = path
            canonical_by_stamp[alias] = version
    return tuple(canonical_versions), files_by_stamp, canonical_by_stamp


SUPPORTED_VERSIONS, _SNAPSHOT_PATHS, _CANONICAL_STAMPS = _discover_snapshots()
SUPPORTED_VERSION_STAMPS: tuple[str, ...] = tuple(_SNAPSHOT_PATHS)
LATEST_VERSION: str = SUPPORTED_VERSIONS[0]


def normalize_version(stamp: str | None) -> str | None:
    """Return the canonical ``vX.Y.Z`` stamp when ``stamp`` is supported, else ``None``."""

    if stamp is None:
        return None
    return _CANONICAL_STAMPS.get(stamp.strip())


@lru_cache(maxsize=None)
def _load_path(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def load_contract(stamp: str | None = None) -> dict[str, Any]:
    """Load one vendored contract snapshot.

    Defaults to :data:`LATEST_VERSION` when ``stamp`` is omitted.
    """

    target = LATEST_VERSION if stamp is None else stamp.strip()
    path = _SNAPSHOT_PATHS.get(target)
    if path is None:
        raise KeyError(f"no vendored contract snapshot for {stamp!r}")
    return _load_path(path)


def contract_for_stamp(stamp: str | None) -> dict[str, Any] | None:
    """Return the snapshot for a version stamp, or ``None`` when the stamp is unknown."""

    canonical = normalize_version(stamp)
    if canonical is None:
        return None
    return load_contract(canonical)


def known_table_names(contract: dict[str, Any] | None = None) -> set[str]:
    contract = contract if contract is not None else load_contract()
    return set(contract["tables"])


def supported_versions() -> list[dict[str, str]]:
    """Return metadata for every vendored contract snapshot, newest first."""

    entries: list[dict[str, str]] = []
    for version in SUPPORTED_VERSIONS:
        contract = load_contract(version)
        entries.append(
            {
                "version": version,
                "source_commit": str(contract.get("source_commit", "")),
                "source_repo": str(contract.get("source_repo", "")),
                "snapshot_file": _SNAPSHOT_PATHS[version].name,
            }
        )
    return entries


def verify_contract_snapshots() -> list[str]:
    """Verify every vendored snapshot against its ``.sha256`` sidecar.

    Returns a list of error strings (empty when all snapshots verify cleanly).
    """

    errors: list[str] = []
    for version in SUPPORTED_VERSIONS:
        json_path = _SNAPSHOT_PATHS[version]
        sha_path = json_path.with_suffix(".sha256")
        if not sha_path.exists():
            errors.append(f"missing checksum file {sha_path.name}")
            continue
        expected = sha_path.read_text(encoding="utf-8").strip().split()[0]
        actual = hashlib.sha256(json_path.read_bytes()).hexdigest()
        if actual != expected:
            errors.append(f"{json_path.name}: sha256 {actual} != expected {expected}")
    return errors
