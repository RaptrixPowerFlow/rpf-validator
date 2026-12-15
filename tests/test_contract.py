from rpf_validator.contract import (
    LATEST_VERSION,
    SUPPORTED_VERSIONS,
    contract_for_stamp,
    load_contract,
    normalize_version,
    supported_versions,
    verify_contract_snapshots,
)


def test_default_contract_is_latest_version():
    contract = load_contract()
    assert LATEST_VERSION == "v0.14.7"
    assert contract["schema_version"] == LATEST_VERSION


def test_v0147_snapshot_pin_and_required_tables():
    contract = load_contract("v0.14.7")
    assert contract["supported_versions"] == ["v0.14.7", "0.14.7"]
    assert len(contract["canonical_tables"]) == 19
    assert contract["required_tables"][-1] == "dc_converters"
    assert len(contract["required_tables"]) == 19
    assert "hour_ahead_advisory" in contract["case_modes"]
    assert "hour_ahead_advisory" in contract["planning_case_modes"]


def test_registry_selects_v0147_only():
    current = load_contract("v0.14.7")
    assert current["snapshot"] == "v0.14.7"
    assert current["supported_versions"] == ["v0.14.7", "0.14.7"]
    assert current["known_envelope_presets"] == [
        "nerc_prc_029_2026",
        "pjm_att_d2_2026",
        "ercot_nogrr_282_2026",
        "wecc_llb_2026",
    ]
    names = [field["name"] for field in current["tables"]["computational_load_profiles"][0]["fields"]]
    assert names[-8:] == [
        "it_pe_fraction",
        "cooling_fraction",
        "cooling_trip_v_pu",
        "multi_sag_count",
        "multi_sag_window_s",
        "envelope_preset",
        "model_verified_utc",
        "qualified_change_pending",
    ]
    assert contract_for_stamp("v0.14.7")["snapshot"] == "v0.14.7"
    assert contract_for_stamp("0.14.7")["snapshot"] == "v0.14.7"
    assert contract_for_stamp("v0.14.6") is None
    assert contract_for_stamp("v0.14.5") is None
    assert contract_for_stamp("v0.14.4") is None


def test_auto_discovery_order_normalization_and_sha256():
    assert SUPPORTED_VERSIONS == ("v0.14.7",)
    assert normalize_version("0.14.7") == "v0.14.7"
    assert normalize_version("0.14.6") is None
    assert normalize_version("0.14.5") is None
    assert normalize_version("v0.9.0") is None
    assert verify_contract_snapshots() == []
    versions = supported_versions()
    assert [item["version"] for item in versions] == ["v0.14.7"]
