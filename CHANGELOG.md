# Changelog

## Unreleased

### Added
- **Stored-voltage & solvability screening (`screen.py`)**:
  - Voltage bounds `[0.50, 1.50]` pu: `VOLTAGE_SET_OUT_OF_RANGE`, `ENERGIZED_PV_VOLTAGE_OUT_OF_RANGE`, `GENERATOR_VS_OUT_OF_RANGE`, and `SOLVED_VOLTAGE_OUT_OF_RANGE`.
  - Remote control & generator schedule screens: `IREG_TARGET_ISOLATED`, `IREG_TARGET_DIFFERENT_ISLAND`, `PV_WITHOUT_ONLINE_GENERATOR`, `GENERATOR_P_OUT_OF_LIMITS`, and `GENERATOR_Q_LIMITS_INVERTED`.
  - Series implied branch flow (`IMPLIED_BRANCH_FLOW`) and bus injection residual (`BUS_INJECTION_MISMATCH`) checks matching the Raptrix solver network model (including tap and transformer phase shift).
- **Severity classification & converter gating**:
  - Every `HealthFinding` now carries a `severity` (`error`, `warning`, or `info`).
  - CLI `--fail-on-health [error|warning|any]` allows converter CI suites to fail on solvability issues while preserving default conformance-only exit behavior.
- **Multi-version schema registry & compatibility checks**:
  - Auto-discovered contract snapshots under `src/rpf_validator/contracts/` sorted by semantic version (`LATEST_VERSION`, `SUPPORTED_VERSIONS`, `supported_versions()`, `rpf-validate --versions`).
  - `ValidationReport` now records `declared_version`, `validated_against`, and `latest_version`, and clearly notes when a file conforms to an older supported version.
  - `validate(..., target_version=...)` / `--as VERSION` and `check_compatibility(...)` / `--compat` evaluate compatibility across all vendored schema snapshots.
- **Single-pass API, batch CLI, and in-memory loading**:
  - `check(source)` loads an `.rpf` once and returns validation, health, summary, and optional compatibility results.
  - `load()` and top-level helpers now accept in-memory `bytes`, `memoryview`, `pyarrow.Buffer`, and binary streams in addition to paths.
  - `rpf-validate` and `rpf-health` accept multiple input files in a single process.
  - JSON output includes `"report_format_version": 1` for stable downstream parsing.
- **Offline HTML diagnostic report (`--html`, `--redact`)**:
  - Self-contained single-file HTML report with inline CSS and SVG voltage distribution chart (zero external requests).
  - `--redact` strips paths, fingerprints, GIS indicators, and row-level details for CEII-safe sharing.
- **CI & packaging**:
  - Added cross-platform GitHub Actions test workflow (`ubuntu-latest`, `windows-latest`; Python 3.12, 3.13), `.gitattributes` enforcing LF line endings on snapshots, `py.typed` marker, and relaxed `pyarrow>=16.0.0`.

### Changed
- `rpf-validate` now runs both schema validation and health screening by default (`--schema` and `--health` select a single phase; `--details` expands repeated findings).
- Eliminated duplicate file loads in the CLI, broke the circular import between `health.py` and `screen.py` via shared `topology.py`, and fixed `O(N^2)` bus-reference error formatting.
- Improved `NaN`/non-finite safety across `screen.py`, `health.py`, and `compare.py`, and guarded malformed `generators.params` entries from crashing screening.
- `rpf-health` now has its own dedicated CLI parser and `--health --golden` is rejected cleanly.
