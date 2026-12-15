import math
from pathlib import Path

import pyarrow as pa

from rpf_validator import compare, validate
from tests.helpers import replace_table_field, rewrite, swap_bus_name_and_type

ROOT = Path(__file__).resolve().parents[1]
GOLDENS = ROOT / "goldens"


def test_golden_matches_itself():
    path = GOLDENS / "planning_tiny.rpf"
    report = compare(path, path)
    assert report.ok, report.to_text()


def test_column_order_does_not_affect_compare(tmp_path):
    source = GOLDENS / "planning_tiny.rpf"
    swapped = tmp_path / "swapped.rpf"
    rewrite(source, swapped, swap_bus_name_and_type)
    schema_report = validate(swapped)
    assert any(item.code == "COLUMN_SCHEMA" for item in schema_report.errors)
    report = compare(swapped, source)
    assert report.ok, report.to_text()


def test_row_count_mismatch(tmp_path):
    from tests.helpers import inflate_bus_rows

    dest = tmp_path / "rows.rpf"
    rewrite(GOLDENS / "planning_tiny.rpf", dest, inflate_bus_rows)
    report = compare(dest, GOLDENS / "planning_tiny.rpf")
    assert not report.ok
    assert any("buses" in item and "rows" in item for item in report.mismatches)


def test_nan_values_match_themselves(tmp_path):
    def inject_nan(schema, batch):
        table_index = schema.get_field_index("buses")
        struct = batch.column(table_index)
        values = struct.field(struct.type.get_field_index("v_mag_set")).to_pylist()
        values[0] = math.nan
        return replace_table_field(schema, batch, "buses", "v_mag_set", pa.array(values, type=pa.float64()))

    dest = tmp_path / "nan.rpf"
    rewrite(GOLDENS / "planning_tiny.rpf", dest, inject_nan)
    report = compare(dest, dest)
    assert report.ok, report.to_text()
