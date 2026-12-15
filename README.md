<!--
rpf-validator — public conformance checks for the Raptrix Power Interchange
Copyright (c) 2026 Raptrix Power
-->

# rpf-validator

Check an `.rpf` file against the locked Raptrix Power Interchange contracts, screen for data corruption or unsolvable model conditions, and inspect what the file contains.

Three questions:

1. Does this file conform to its declared RPF schema version (currently **v0.14.6** and **v0.14.5**), and which other schema versions is it compatible with?
2. Is the model free of obvious topology, voltage, limit, and power-injection corruption?
3. What is in the file, including a stored solved power flow when it carries one?

The package is standalone. It reads Apache Arrow IPC with `pyarrow`. It does not run a power flow, and it does not need the commercial Raptrix solver or a Rust toolchain.

![License: MPL-2.0](https://img.shields.io/badge/License-MPL%202.0-brightgreen.svg)
MPL-2.0. Free to use, modify, and distribute.

Part of the open Raptrix suite. The authoritative wire contract stays in [raptrix-cim-rs](https://github.com/RaptrixPowerFlow/raptrix-cim-rs). This repository vendors pinned snapshots of that contract under `src/rpf_validator/contracts/` so converters and third parties can validate `.rpf` output on their own.

## Install

Python 3.12 or newer. The only runtime dependency is `pyarrow`.

Windows:

```bat
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\rpf-validate goldens\planning_tiny.rpf
```

macOS and Linux:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/rpf-validate goldens/planning_tiny.rpf
```

`".[dev]"` installs `pytest` and `ruff` with the package. Omit `.[dev]` if you only want the commands and library.

Activate the virtual environment and the commands are `rpf-validate`, `rpf-health`, and `rpf-inspect`.

## Validate

```bash
rpf-validate goldens/planning_tiny.rpf
rpf-validate --schema path/to/case.rpf
rpf-validate --health path/to/case.rpf
rpf-validate --details path/to/case.rpf
rpf-validate --json path/to/case.rpf
rpf-validate --as v0.14.6 path/to/v0145_case.rpf
rpf-validate --compat path/to/case.rpf
rpf-validate --fail-on-health error path/to/case.rpf
rpf-validate --html report.html --redact path/to/case.rpf
rpf-validate --versions
rpf-validate case1.rpf case2.rpf
```

The default runs both the contract check and the health report in a single file load. `--schema` skips health. `--health` skips the contract check. `--details` prints every finding. Without it, repeated findings collapse to one line with a count and worst value.

```text
PASS goldens/planning_tiny.rpf (v0.14.5; latest is v0.14.6)
schema: 0 errors, 0 warnings
health: 0 findings, 0 codes
topology: 1 island, largest 4, isolated 0
```

| Exit | Meaning |
| --- | --- |
| 0 | The file conforms, or `--health` finished (without `--fail-on-health` triggering). |
| 1 | A contract check failed, a golden comparison differed, or `--fail-on-health` triggered. |
| 2 | A path is missing, unreadable, or not an Arrow IPC file. |

Each schema error has a stable code such as `VERSION_UNSUPPORTED`, `MISSING_REQUIRED_TABLE`, `COLUMN_SCHEMA`, `CASE_MODE_SOLVED_TABLES`, `DYNAMICS_VOCABULARY`, `BUS_ID_REFERENCE`, `COMPUTATIONAL_LOAD_PROFILE_RANGE`, or `INVALID_ROW_COUNT`. `--json` emits structured output tagged with `"report_format_version": 1` for stable consumption by converters (`raptrix-psse-rs`, `raptrix-pslf-rs`) and CI pipelines.

A solved file adds one sentence before the schema summary. The numbers are the values stored in the file. They are not a judgment that the solution is physically correct.

```text
PASS goldens/solved_tiny.rpf (v0.14.5; latest is v0.14.6)
Solved power flow (actual_solved): 4 bus voltages 1 pu, angle 0 deg; 2 in-service generators totaling 60 MW / 6 Mvar. Solver synthetic-0.
schema: 0 errors, 0 warnings
health: 0 findings, 0 codes
topology: 1 island, largest 4, isolated 0
```

## Multi-version compatibility

`rpf-validator` keeps historical schema snapshots alongside the current version. A file stamped `v0.14.5` still passes against the `v0.14.5` contract while clearly indicating that a newer contract (`v0.14.6`) is available:

- `rpf-validate --versions` lists all vendored schema versions and their `raptrix-cim-rs` commit pins.
- `rpf-validate --as v0.14.6 case.rpf` checks whether an older file already conforms structurally to `v0.14.6`.
- `rpf-validate --compat case.rpf` evaluates the file against every vendored snapshot and lists compatible and incompatible versions.

A file stamped with an unsupported version fails with a stable error code:

```text
FAIL path/to/case.rpf
schema: 1 error, 0 warnings
  VERSION_UNSUPPORTED  version 'v0.14.4' is not supported; expected v0.14.6, 0.14.6, v0.14.5, 0.14.5
```

## Inspect

```bash
rpf-inspect goldens/solved_tiny.rpf
rpf-inspect --json path/to/case.rpf
```

The first lines name the case and, when present, the stored solution:

```text
solved_snapshot, 4 buses, 3 branches, 2 generators, fingerprint 33333333…
Solved power flow (actual_solved): 4 bus voltages 1 pu, angle 0 deg; 2 in-service generators totaling 60 MW / 6 Mvar. Solver synthetic-0.
```

The rest of the report lists the version stamp, case mode, solved-state presence, fingerprint, one logical row count per table, and feature flags. `rpf-inspect` describes the file even when validation would fail.

## Health report

Health is part of the default `rpf-validate` run. `rpf-health` runs the health report without the contract section.

Health findings carry a severity (`error`, `warning`, or `info`). By default, health findings do not fail the conformance exit code; pass `--fail-on-health [error|warning|any]` in converter CI to gate on solvability health.

What health checks:

- **Topology & structure**: island counts, isolated buses, `DUPLICATE_BUS_ID`, `NOMINAL_KV_NONPOSITIVE`, `BRANCH_SELF_LOOP`, `BRANCH_ZERO_IMPEDANCE`, `TRANSFORMER_3W_REPEATED_WINDING`, contingency references (`CONTINGENCY_MISSING_BRANCH`, `CONTINGENCY_MISSING_GENERATOR`, `CONTINGENCY_GENERATOR_UNMATCHABLE`), and switched-shunt steps (`SHUNT_EMPTY_STEPS`, `SHUNT_STEP_OUT_OF_RANGE`).
- **Stored voltages**: bus `v_mag_set` outside `[0.50, 1.50]` pu (`VOLTAGE_SET_OUT_OF_RANGE`), energized `PV`/`Slack` buses outside that band (`ENERGIZED_PV_VOLTAGE_OUT_OF_RANGE`), in-service generator `params.vs` outside that band (`GENERATOR_VS_OUT_OF_RANGE`), and stored `buses_solved.v_mag_pu` outside that band (`SOLVED_VOLTAGE_OUT_OF_RANGE`).
- **Controls & generator limits**: remote-control target isolated (`IREG_TARGET_ISOLATED`) or in another island (`IREG_TARGET_DIFFERENT_ISLAND`), energized PV bus with no in-service generator (`PV_WITHOUT_ONLINE_GENERATOR`), active power scheduled outside `[Pmin, Pmax]` (`GENERATOR_P_OUT_OF_LIMITS`), and inverted reactive limits `Qmin > Qmax` (`GENERATOR_Q_LIMITS_INVERTED`).
- **Stored-voltage series flows & residuals**: in-service lines and two-winding transformers whose from-end apparent power exceeds 5× `rate_a` (or 50 pu when `rate_a` is 0) raise `IMPLIED_BRANCH_FLOW`; stored-voltage P or Q residuals above 100 pu raise `BUS_INJECTION_MISMATCH`. The series model matches the Raptrix solver network model, including tap and transformer phase shift. (Three-winding transformers are included in the connectivity graph for island and energized-bus checks; series flow and injection screening evaluate `branches` and `transformers_2w`.)

```bash
rpf-health goldens/planning_tiny.rpf
rpf-health --details path/to/case.rpf
rpf-health --fail-on-health error path/to/case.rpf
```

```text
health: 0 findings, 0 codes
topology: 1 island, largest 4, isolated 0
```

A repeated note is one counted line, for example `SHUNT_STEP_OUT_OF_RANGE  4`. `--details` prints each row under that code. `--json` emits grouped findings with `severity`, `count`, optional `worst`, and adds `messages` only with `--details`.

The command summary does not list the inventory. `HealthReport.to_text()` still does. On a solved file that text repeats the stored-solution sentence and counts voltages outside the usual bands. Neither v0.14.5 nor v0.14.6 carries branch-flow columns, so the text notes that the stored-solution balance check is skipped rather than inventing a residual.

An in-service branch or transformer is one whose `status` is true or non-zero. If that column is missing, the element is treated as in service. A three-winding transformer ties its three winding buses together. A fictional star bus is not an island by itself.

## Offline HTML report & CEII-safe redaction

```bash
rpf-validate --compat --html report.html path/to/case.rpf
rpf-validate --html report.html --redact path/to/case.rpf
```

`--html` writes a self-contained single-file HTML report (inline CSS and inline SVG voltage distribution chart, zero CDN or network requests). Adding `--redact` strips file paths, case fingerprints, GIS flags, and row-level details so aggregate diagnostics can be shared safely without exposing CEII.

## Compare with a golden

```bash
rpf-validate --golden goldens/solved_tiny.rpf path/to/candidate.rpf
```

This runs the contract checks, then compares logical content: case mode, table names, row counts, the stored fingerprint, and column values by name. Column order inside a table does not have to match, and `NaN` values compare equal to `NaN`. A match prints `MATCH` and exits 0. A difference prints `DIFFER` and exits 1.

The fingerprint is compared as a stored string. The validator does not recompute it.

## Library

```python
from rpf_validator import (
    check,
    check_compatibility,
    compare,
    health_report,
    summarize,
    supported_versions,
    validate,
)

# Single-pass load: validation + health + summary (+ optional compat & HTML)
report = check("path/to/case.rpf", include_compat=True)
if not report.ok:
    for error in report.validation.errors:
        print(error.code, error.message)
print(report.compatibility.compatible_versions)
html_doc = report.to_html(redact=True)

# Individual calls (also accept bytes / memoryview / pyarrow.Buffer / BinaryIO)
val = validate("path/to/case.rpf", target_version="v0.14.6")
compat = check_compatibility("path/to/case.rpf")
summary = summarize("path/to/case.rpf")
print(health_report("path/to/case.rpf").to_text())
match = compare("path/to/candidate.rpf", "goldens/solved_tiny.rpf")
```

`validate`, `check`, and `load` raise `RpfReadError` when the source cannot be read. A readable file that fails the contract returns a report with `ok` false.

## Tests

From the repository root, with the dev install above:

```bash
python -m pytest
```

On Windows, if the virtual environment is not activated:

```bat
.venv\Scripts\python -m pytest
```

The suite is local. It does not use a network, a solver, or any file outside this repository. The checks cover the three synthetic goldens, snapshot SHA-256 integrity, multi-version compatibility, health and stored-voltage screening, HTML/redacted reporting, CLI exit codes, and negative mutations.

## What a pass means

A pass means the file matches the vendored reader contract for its stamp (or the requested `--as` target):

- The version stamp matches a vendored contract (`v0.14.6`, `0.14.6`, `v0.14.5`, or `0.14.5`).
- The 18 canonical tables are present, plus `dc_converters`, even when a table has zero rows.
- Known tables match a contract column layout or a documented read dialect. Tables are matched by name.
- Case mode, solved-state presence, and the solved tables agree. `hour_ahead_advisory` is accepted and treated as a planning mode.
- Dynamics parameters use `p1`..`pN`. `p0` is rejected. A named `WTTQA1` row must use `pwr1`..`pwr4` for its power breakpoints.
- Non-null bus references on branches, generators, loads, and transformers point at `buses`.

A pass does not mean the network solves, the voltages are credible, or the fingerprint was recomputed. Use the health report (and optionally `--fail-on-health`) to screen for corrupted voltages, controls, limits, or extreme residuals.

The full rule list and snapshot pins are in [docs/CONTRACT.md](docs/CONTRACT.md).

## Reference files

The files in `goldens/` are synthetic. They contain no utility model and no customer data.

| File | What it shows |
| --- | --- |
| `goldens/planning_tiny.rpf` | `flat_start_planning`. 4 buses, 3 branches, 2 generators. |
| `goldens/contingency_tiny.rpf` | The same network plus one contingency. |
| `goldens/solved_tiny.rpf` | `solved_snapshot` with bus voltages and generator output. |

`goldens/manifest.json` records the expected case mode, fingerprint, and row counts for each file.

## Related repositories

- [raptrix-cim-rs](https://github.com/RaptrixPowerFlow/raptrix-cim-rs) is the source of truth for the schema contract.
- [raptrix-psse-rs](https://github.com/RaptrixPowerFlow/raptrix-psse-rs) converts PSS/E into `.rpf`.
- [raptrix-pslf-rs](https://github.com/RaptrixPowerFlow/raptrix-pslf-rs) converts GE PSLF into `.rpf`.

For the commercial Raptrix Power products, see [raptrixpower.com](https://raptrixpower.com).

## License

Mozilla Public License 2.0. See [LICENSE](LICENSE).
