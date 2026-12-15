"""Read an .rpf Arrow IPC file or in-memory buffer into logical tables."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

import pyarrow as pa

from rpf_validator.report import Finding

ROW_COUNT = "INVALID_ROW_COUNT"

RpfSource = str | Path | bytes | bytearray | memoryview | pa.Buffer | BinaryIO


class RpfReadError(Exception):
    """The source is not a readable Arrow IPC file with at least one root batch."""


@dataclass
class LogicalTable:
    name: str
    is_struct: bool
    physical_rows: int
    logical_rows: int | None
    array: pa.StructArray | None


@dataclass
class LoadedFile:
    path: str
    metadata: dict[str, str]
    root_names: list[str]
    tables: dict[str, LogicalTable]
    findings: list[Finding] = field(default_factory=list)

    def has_table(self, name: str) -> bool:
        return name in self.root_names


def _decode_metadata(schema: pa.Schema) -> dict[str, str]:
    raw = schema.metadata or {}
    decoded: dict[str, str] = {}
    for key, value in raw.items():
        key_text = key.decode("utf-8", "replace") if isinstance(key, (bytes, bytearray)) else str(key)
        if isinstance(value, (bytes, bytearray)):
            decoded[key_text] = value.decode("utf-8", "replace")
        else:
            decoded[key_text] = str(value)
    return decoded


def _parse_row_count(
    name: str, physical_rows: int, metadata: dict[str, str]
) -> tuple[int | None, Finding | None]:
    """Logical length is ``rpf.rows.<table>`` when that key parses.

    A missing key falls back to the struct length and is a warning.
    A present key that is not an integer, or that exceeds the struct length,
    is ``INVALID_ROW_COUNT`` and the table is left unusable.
    """

    key = f"rpf.rows.{name}"
    if key not in metadata:
        return physical_rows, Finding(
            message=f"{key} is absent; using struct length {physical_rows}",
        )
    raw = metadata[key].strip()
    if raw == "" or not raw.isdecimal():
        return None, Finding(
            code=ROW_COUNT,
            message=f"{key}={metadata[key]!r} is not an integer",
        )
    value = int(raw)
    if value > physical_rows:
        return None, Finding(
            code=ROW_COUNT,
            message=f"{key}={value} exceeds struct length {physical_rows}",
        )
    return value, None


def _open_ipc(source: RpfSource, name: str | None) -> tuple[pa.ipc.RecordBatchFileReader, str]:
    if isinstance(source, (str, Path)):
        path = Path(source)
        label = name or str(path)
        try:
            return pa.ipc.open_file(path), label
        except (OSError, pa.ArrowInvalid, pa.ArrowException) as exc:
            raise RpfReadError(f"cannot read Arrow IPC file {label}: {exc}") from exc

    label = name or getattr(source, "name", None) or "<memory>"
    if isinstance(source, (bytes, bytearray, memoryview)):
        buf: pa.Buffer | BinaryIO = pa.BufferReader(source)
    elif isinstance(source, pa.Buffer):
        buf = pa.BufferReader(source)
    else:
        buf = source
    try:
        return pa.ipc.open_file(buf), str(label)
    except (OSError, TypeError, ValueError, pa.ArrowInvalid, pa.ArrowException) as exc:
        raise RpfReadError(f"cannot read Arrow IPC source {label}: {exc}") from exc


def load(source: RpfSource, *, name: str | None = None) -> LoadedFile:
    """Load an ``.rpf`` file path, bytes buffer, Arrow buffer, or binary stream."""

    reader, label = _open_ipc(source, name)

    if reader.num_record_batches == 0:
        raise RpfReadError(f"{label} contains zero root record batches")

    schema = reader.schema
    metadata = _decode_metadata(schema)
    root_names: list[str] = []
    columns: dict[str, list[pa.Array]] = {}
    for batch_index in range(reader.num_record_batches):
        batch = reader.get_batch(batch_index)
        seen: set[str] = set()
        for index, col_name in enumerate(schema.names):
            if col_name in seen:
                continue
            seen.add(col_name)
            if col_name not in columns:
                root_names.append(col_name)
                columns[col_name] = []
            columns[col_name].append(batch.column(index))

    tables: dict[str, LogicalTable] = {}
    findings: list[Finding] = []
    for table_name in root_names:
        pieces = columns[table_name]
        try:
            combined = pieces[0] if len(pieces) == 1 else pa.concat_arrays(pieces)
        except pa.ArrowException as exc:
            raise RpfReadError(
                f"cannot combine root column {table_name!r} in {label}: {exc}"
            ) from exc
        if isinstance(combined, pa.ChunkedArray):
            combined = combined.combine_chunks()
        physical = len(combined)
        is_struct = pa.types.is_struct(combined.type)
        if not is_struct:
            tables[table_name] = LogicalTable(table_name, False, physical, None, None)
            continue
        logical, finding = _parse_row_count(table_name, physical, metadata)
        if finding is not None:
            findings.append(finding)
        array = combined.slice(0, logical) if logical is not None else None
        tables[table_name] = LogicalTable(table_name, True, physical, logical, array)

    return LoadedFile(label, metadata, root_names, tables, findings)
