"""Regression checks for the Tableau D2E8DA72 workbook-load failures."""
import xml.etree.ElementTree as ET

import pytest
import pandas as pd

from civiclens.tableau import worksheet_xml
from civiclens import tableau


@pytest.mark.parametrize("filters", [[], [("preset_id", "P2_BOROUGH")]])
def test_worksheet_obeys_base_schema_and_preserves_filters(filters):
    xml = worksheet_xml(
        "Compatibility sheet", "federated.sample",
        [("preset_id", "string", "dimension", "nominal", "none")],
        "", "", "Text", "", filters, "Title", "Caption",
    )
    # worksheet_xml is a fragment; its user namespace lives on the workbook.
    root = ET.fromstring(
        '<workbook xmlns:user="http://www.tableausoftware.com/xml/user">'
        + xml + "</workbook>"
    )
    sheet = root.find("worksheet")
    # The reported base schema permits layout-options/repository-location then
    # table, but does not permit a bare simple-id worksheet child.
    assert [child.tag for child in sheet] == ["layout-options", "table"]
    view = sheet.find("table/view")
    slices = view.find("slices")
    if filters:
        assert slices is not None
        assert [c.text for c in slices] == [
            "[federated.sample].[none:preset_id:nk]"
        ]
        assert len(view.findall("filter")) == 1
        assert view.find("filter/groupfilter").get("member") == '"P2_BOROUGH"'
    else:
        # Optional slices cannot be present with zero columns (column+).
        assert slices is None
        assert not view.findall("filter")


def test_dashboard_zones_have_worksheet_windows_and_named_viewpoints(monkeypatch):
    # This load failure concerns window references, independently of CSV data.
    monkeypatch.setattr(tableau, "datasource_xml", lambda *args, **kwargs: "")
    root = ET.fromstring(tableau.build_twb())
    sheets = {s.get("name") for s in root.findall("worksheets/worksheet")}
    windows = {
        w.get("name"): w for w in root.findall("windows/window")
        if w.get("class") == "worksheet"
    }
    for dashboard in root.findall("dashboards/dashboard"):
        referenced = {
            z.get("name") for z in dashboard.findall(".//zone") if z.get("name")
        }
        window = next(
            w for w in root.findall("windows/window")
            if w.get("class") == "dashboard" and w.get("name") == dashboard.get("name")
        )
        viewpoints = {v.get("name") for v in window.findall("viewpoints/viewpoint")}
        assert referenced <= sheets
        assert referenced <= windows.keys()
        assert viewpoints == referenced
        for name in referenced:
            assert windows[name].find("viewpoint") is not None


def test_extract_connection_is_enabled_and_matches_source(tmp_path, monkeypatch):
    from tableauhyperapi import Connection, HyperProcess, Telemetry

    pd.DataFrame({
        "label": ["NY", None, "Queens"],
        "count": [1, 2, 3],
        "rate": [0.25, None, 2.5],
        "suppressed": [True, False, True],
    }).to_csv(tmp_path / "sample.csv", index=False)
    monkeypatch.setattr(tableau, "DATA", tmp_path)
    monkeypatch.setattr(tableau, "EXTRACTS", tmp_path / "extracts")
    monkeypatch.setattr(tableau, "SOURCE_CSVS", ("sample.csv",))

    result = tableau.write_extracts()["sample.csv"]
    assert result["rows"] == 3 and result["columns"] == 4
    assert result["cell_multiset_parity"]
    ds = ET.fromstring(tableau.datasource_xml("sample.csv"))
    extract = ds.find("extract")
    assert extract.get("enabled") == "true"
    connection = extract.find("connection")
    assert connection.get("class") == "hyper"
    assert connection.get("dbname") == result["path"]
    assert connection.find("relation").get("table") == "[Extract].[Extract]"
    with HyperProcess(Telemetry.DO_NOT_SEND_USAGE_DATA_TO_TABLEAU,
                      parameters={"log_config": ""}) as hyper:
        with Connection(hyper.endpoint, result["path"]) as conn:
            actual = conn.execute_list_query(
                'SELECT * FROM "Extract"."Extract" ORDER BY "count"'
            )
    assert actual == [
        ["NY", 1, 0.25, True], [None, 2, None, False], ["Queens", 3, 2.5, True],
    ]
