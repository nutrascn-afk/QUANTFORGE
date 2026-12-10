from backend.macro import parse_fred_csv


def test_parse_fred_csv_uses_latest_valid_observations():
    raw = "observation_date,DFF\n2026-12-08,3.75\n2026-12-09,.\n2026-12-10,3.50\n"
    result = parse_fred_csv(raw, "DFF")
    assert result["value"] == 3.5
    assert result["observation_date"] == "2026-12-10"
    assert result["previous_value"] == 3.75
    assert result["change"] == -0.25
    assert result["unit"] == "%"
