import copy
import hashlib
import json
from datetime import datetime
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from openpyxl import Workbook

from src import excel_sync
from src.providers.excel import ExcelWorkbookProvider, normalize_date


@pytest.fixture
def mapping():
    return {
        "version": 1,
        "sections": {
            "Market Data": {
                "sheets": ["History", "Snapshot"],
                "notes": ["Manual benchmark"],
                "charts": [
                    {
                        "id": "prices",
                        "title": "Saved prices",
                        "series": [
                            {
                                "id": "price",
                                "name": "Price",
                                "sheet": "History",
                                "values": "B2:B3",
                                "date_sheet": "History",
                                "dates": "A2:A3",
                                "kind": "LineChart",
                                "secondary": False,
                                "unit": "General",
                                "expected_number_format": "General",
                                "value_type": "number",
                            }
                        ],
                    }
                ],
                "tables": [
                    {
                        "id": "benchmarks",
                        "title": "Benchmarks",
                        "sheet": "Snapshot",
                        "range": "A1:B2",
                        "date_cell": None,
                        "expected_headers": {"A1": "Benchmark"},
                    }
                ],
            }
        },
    }


def workbook_bytes(formula="=100+10", cached="110", value=120, unit="General"):
    book = Workbook()
    sheet = book.active
    sheet.title = "History"
    sheet.append(["Date", "Price"])
    sheet.append([datetime(2024, 1, 31), formula])
    sheet.append([datetime(2024, 2, 29), value])
    sheet["B3"].number_format = unit
    other = book.create_sheet("Snapshot")
    other.append(["Benchmark", "Value"])
    other.append(["Fixed", 90])
    stream = BytesIO()
    book.save(stream)
    out = BytesIO()
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with ZipFile(stream) as source, ZipFile(out, "w") as dest:
        for item in source.infolist():
            blob = source.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml" and cached is not None:
                root = ET.fromstring(blob)
                cell = root.find(".//m:c[@r='B2']", ns)
                cell.find("m:v", ns).text = str(cached)
                blob = ET.tostring(root)
            dest.writestr(item, blob)
    return out.getvalue()


def test_saved_caches_metadata_and_source_preserved(tmp_path, mapping):
    path = tmp_path / "master.xlsx"
    blob = workbook_bytes()
    path.write_bytes(blob)
    snapshot = ExcelWorkbookProvider(path, mapping).read()
    series = snapshot["sections"]["Market Data"]["charts"][0]["series"][0]
    assert [p["value"] for p in series["points"]] == [110, 120]
    assert series["points"][0]["formula"] == "=100+10"
    assert series["points"][0]["date"] == "2024-01-31"
    assert snapshot["sha256"] == hashlib.sha256(blob).hexdigest()
    assert path.read_bytes() == blob
    assert snapshot["sections"]["Market Data"]["tables"][0]["rows"][1][1]["value"] == 90
    assert "Unknown" in snapshot["refresh_attestation"]


def test_missing_formula_cache_never_evaluated(tmp_path, mapping):
    provider = ExcelWorkbookProvider(tmp_path / "not-written.xlsx", mapping)
    snapshot = provider.read_bytes(workbook_bytes(cached=None))
    assert snapshot["diagnostics"]["missing_formula_caches"] == 1
    points = snapshot["sections"]["Market Data"]["charts"][0]["series"][0]["points"]
    assert points[0]["value"] is None
    assert points[0]["formula"] == "=100+10"


@pytest.mark.parametrize(
    "bad", ["#N/A Review: BQL Compute Capacity blocked", "#DIV/0!", "not numeric", None]
)
def test_invalid_values_unavailable(tmp_path, mapping, bad):
    snapshot = ExcelWorkbookProvider(tmp_path / "x.xlsx", mapping).read_bytes(
        workbook_bytes(value=bad)
    )
    points = snapshot["sections"]["Market Data"]["charts"][0]["series"][0]["points"]
    assert points[-1]["value"] is None
    assert snapshot["issues"]


def test_unit_and_layout_validation(tmp_path, mapping):
    provider = ExcelWorkbookProvider(tmp_path / "x.xlsx", mapping)
    with pytest.raises(ValueError, match="Unit/number format"):
        provider.read_bytes(workbook_bytes(unit="0%"))
    wrong = copy.deepcopy(mapping)
    wrong["sections"]["Market Data"]["tables"][0]["expected_headers"]["A1"] = "Wrong header"
    with pytest.raises(ValueError, match="Layout changed"):
        ExcelWorkbookProvider(tmp_path / "x.xlsx", wrong).read_bytes(workbook_bytes())
    wrong = copy.deepcopy(mapping)
    wrong["sections"]["Market Data"]["sheets"].append("Missing")
    with pytest.raises(ValueError, match="Missing mapped"):
        ExcelWorkbookProvider(tmp_path / "x.xlsx", wrong).read_bytes(workbook_bytes())


def test_range_and_date_validation(tmp_path, mapping):
    wrong = copy.deepcopy(mapping)
    wrong["sections"]["Market Data"]["charts"][0]["series"][0]["dates"] = "A2:A2"
    with pytest.raises(ValueError, match="range length mismatch"):
        ExcelWorkbookProvider(tmp_path / "x.xlsx", wrong).read_bytes(workbook_bytes())
    with pytest.raises(ValueError, match="observation date"):
        normalize_date(None, datetime(1899, 12, 30))
    assert normalize_date(45292, datetime(1899, 12, 30)) == "2024-01-01"


def test_atomic_import_failure_retains_snapshot(tmp_path, mapping):
    path = tmp_path / "master.xlsx"
    path.write_bytes(workbook_bytes())
    assert excel_sync.import_workbook(path, mapping) == "success"
    first = excel_sync.latest_import(True)
    assert excel_sync.import_workbook(path, mapping) == "unchanged"
    path.write_bytes(workbook_bytes(cached=None))
    assert excel_sync.import_workbook(path, mapping) == "failed"
    assert "Lost valid" in excel_sync.latest_import()["error"]
    assert excel_sync.latest_import(True)["id"] == first["id"]
    path.write_bytes(b"incomplete zip save")
    assert excel_sync.import_workbook(path, mapping) == "failed"
    assert excel_sync.latest_import(True)["id"] == first["id"]
    path.write_bytes(workbook_bytes(value=140))
    assert excel_sync.import_workbook(path, mapping) == "success"
    assert excel_sync.latest_import(True)["id"] > first["id"]


def test_snapshot_persists_missing_as_null(tmp_path, mapping):
    path = tmp_path / "master.xlsx"
    path.write_bytes(workbook_bytes(cached=None))
    assert excel_sync.import_workbook(path, mapping) == "success"
    snapshot = excel_sync.latest_import(True)["snapshot"]
    assert "NaN" not in json.dumps(snapshot, allow_nan=False)


def test_poll_waits_and_hash_detects_same_stat_changes(tmp_path, monkeypatch):
    from src.settings import settings

    path = tmp_path / "master.xlsx"
    path.write_bytes(b"first")
    monkeypatch.setattr(settings, "excel_workbook_path", str(path))
    monkeypatch.setattr(settings, "excel_settle_seconds", 5)
    monkeypatch.setattr(excel_sync, "_candidate", None)
    monkeypatch.setattr(excel_sync, "_future", None)
    monkeypatch.setattr(excel_sync, "_attempted", None)
    monkeypatch.setattr(excel_sync, "_force_requested", False)
    now = [0.0]
    monkeypatch.setattr(excel_sync.time, "monotonic", lambda: now[0])
    submitted = []

    class Pool:
        def submit(self, function, path, **kwargs):
            submitted.append(path.read_bytes())

    monkeypatch.setattr(excel_sync, "_pool", Pool())
    assert "waiting" in excel_sync.poll_workbook(force=True).lower()
    now[0] = 4
    excel_sync.poll_workbook()
    assert not submitted
    now[0] = 6
    excel_sync.poll_workbook()
    assert submitted == [b"first"]
    import os

    stat = path.stat()
    path.write_bytes(b"other")
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    excel_sync.poll_workbook()
    assert submitted[-1] == b"other"


def test_dashboard_uses_snapshot_and_updates(tmp_path, mapping, monkeypatch):
    from streamlit.testing.v1 import AppTest

    import dashboard.excel_views as views

    path = tmp_path / "master.xlsx"
    path.write_bytes(workbook_bytes())
    monkeypatch.setattr(views, "load_mapping", lambda: mapping)
    assert excel_sync.import_workbook(path, mapping) == "success"
    app = AppTest.from_string(
        "from dashboard.excel_views import render_section\nrender_section('Market Data')"
    ).run()
    assert not app.exception
    assert len(app.get("plotly_chart")) == 1
    original = app.get("plotly_chart")[0].proto.spec
    path.write_bytes(workbook_bytes(value=150))
    assert excel_sync.import_workbook(path, mapping) == "success"
    app.run()
    assert not app.exception
    assert app.get("plotly_chart")[0].proto.spec != original


def test_admin_page_without_workbook():
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_string(
        "from dashboard.excel_views import render_administration\nrender_administration()"
    ).run()
    assert not app.exception
    assert app.button[0].label == "Reimport Workbook"
    assert app.button[0].disabled


def test_sponsor_mapping_contracts():
    from openpyxl.utils.cell import range_boundaries

    from src.providers.excel import load_mapping

    mapping = load_mapping()
    ids = []
    for section in mapping["sections"].values():
        for chart in section["charts"]:
            for spec in chart["series"]:
                x1, y1, x2, y2 = range_boundaries(spec["values"])
                a1, b1, a2, b2 = range_boundaries(spec["dates"])
                assert (x2 - x1 + 1) * (y2 - y1 + 1) == (a2 - a1 + 1) * (b2 - b1 + 1)
                assert spec["unit"] and spec["value_type"] == "number"
                ids.append(spec["id"])
    assert len(ids) == len(set(ids))
    housing = mapping["sections"]["Housing"]["charts"][0]["series"][1]
    assert housing["dates"] == "AC24:AC344"  # Own monthly dates, not quarterly affordability dates.


def test_selected_calculation_comparison():
    from src.analytics.excel_comparison import compare_calculations

    values = {
        ("BTC", "D4"): 100,
        ("BTC", "D5"): 20000,
        ("BTC", "D6"): 2,
        ("BTC", "D8"): 1,
        ("BTC", "D9"): 0.5,
        ("BTC", "D10"): 2,
    }
    checks = compare_calculations(lambda sheet, cell: values.get((sheet, cell)))
    assert all(c["status"] == "match" for c in checks[:3])
    values[("BTC", "D6")] = 20
    checks = compare_calculations(lambda sheet, cell: values.get((sheet, cell)))
    assert checks[0]["status"] == "mismatch"


def test_reported_quarter_marker_may_move_without_data_loss():
    old = {
        "sections": {
            "Demand": {
                "tables": [],
                "charts": [
                    {
                        "series": [
                            {
                                "id": "marker",
                                "role": "reported_marker",
                                "points": [{"date": "2024-03-31", "value": 1}],
                            }
                        ]
                    }
                ],
            }
        }
    }
    new = copy.deepcopy(old)
    new["sections"]["Demand"]["charts"][0]["series"][0]["points"] = [
        {"date": "2024-03-31", "value": None},
        {"date": "2024-06-30", "value": 1},
    ]
    excel_sync.validate_continuity(old, new)


def test_source_change_during_validation_is_not_published(tmp_path, mapping, monkeypatch):
    path = tmp_path / "master.xlsx"
    path.write_bytes(workbook_bytes())
    assert excel_sync.import_workbook(path, mapping) == "success"
    valid = excel_sync.latest_import(True)["id"]
    original = ExcelWorkbookProvider.read

    def change_after_read(provider):
        snapshot = original(provider)
        path.write_bytes(workbook_bytes(value=175))
        return snapshot

    monkeypatch.setattr(ExcelWorkbookProvider, "read", change_after_read)
    assert excel_sync.import_workbook(path, mapping, force=True) == "failed"
    assert "changed during validation" in excel_sync.latest_import()["error"]
    assert excel_sync.latest_import(True)["id"] == valid


def with_second_section(mapping, header):
    """Add a table-only section whose layout check passes or fails depending on ``header``."""
    out = copy.deepcopy(mapping)
    out["sections"]["Benchmarks"] = {
        "sheets": ["Snapshot"],
        "notes": [],
        "charts": [],
        "tables": [
            {
                "id": "second",
                "title": "Second",
                "sheet": "Snapshot",
                "range": "A1:B2",
                "date_cell": None,
                "expected_headers": {"A1": header},
            }
        ],
    }
    return out


def test_rejected_section_does_not_block_the_rest(tmp_path, mapping):
    partial = with_second_section(mapping, "Renamed header")
    snapshot = ExcelWorkbookProvider(tmp_path / "x.xlsx", partial).read_bytes(workbook_bytes())
    assert list(snapshot["sections"]) == ["Market Data"]
    assert snapshot["rejected_sections"] == {"Benchmarks": "Layout changed: Snapshot!A1"}
    # A rejected section is dropped whole: none of its cells, issues or dates leak through.
    assert all(
        issue["sheet"] != "Snapshot" or issue["cell"] != "A1" for issue in snapshot["issues"]
    )


def test_every_section_rejected_still_fails(tmp_path, mapping):
    wrong = copy.deepcopy(mapping)
    wrong["sections"]["Market Data"]["tables"][0]["expected_headers"]["A1"] = "Wrong header"
    with pytest.raises(ValueError, match="No mapped section passed validation"):
        ExcelWorkbookProvider(tmp_path / "x.xlsx", wrong).read_bytes(workbook_bytes())


def test_partial_import_publishes_valid_sections(tmp_path, mapping):
    path = tmp_path / "master.xlsx"
    path.write_bytes(workbook_bytes())
    partial = with_second_section(mapping, "Renamed header")
    assert excel_sync.import_workbook(path, partial) == "partial"
    saved = excel_sync.latest_import(True)
    assert saved["status"] == "partial"
    assert "Benchmarks: Layout changed" in saved["error"]
    assert excel_sync.section_state("Market Data")["state"] == "imported"
    rejected = excel_sync.section_state("Benchmarks")
    assert rejected["state"] == "rejected"
    assert rejected["reason"] == "Layout changed: Snapshot!A1"
    assert excel_sync.section_state("Never mapped")["state"] == "missing"


def test_rejected_section_keeps_last_valid_data(tmp_path, mapping):
    path = tmp_path / "master.xlsx"
    path.write_bytes(workbook_bytes())
    assert excel_sync.import_workbook(path, with_second_section(mapping, "Benchmark")) == "success"
    first = excel_sync.latest_import(True)
    old = first["snapshot"]["sections"]["Benchmarks"]

    broken = with_second_section(mapping, "Renamed header")
    path.write_bytes(workbook_bytes(value=130))
    assert excel_sync.import_workbook(path, broken) == "partial"
    second = excel_sync.latest_import(True)["snapshot"]
    assert second["sections"]["Benchmarks"] == old  # carried forward, unchanged
    state = excel_sync.section_state("Benchmarks")
    assert state["state"] == "retained"
    assert state["imported_at"] == first["time"]
    assert "Layout changed" in state["reason"]
    # Market Data itself updated from the new save.
    points = second["sections"]["Market Data"]["charts"][0]["series"][0]["points"]
    assert points[-1]["value"] == 130

    # Still broken next month: the data stays dated to the original import, not the latest one.
    path.write_bytes(workbook_bytes(value=140))
    assert excel_sync.import_workbook(path, broken) == "partial"
    assert excel_sync.section_state("Benchmarks")["imported_at"] == first["time"]

    # Fixed: imported fresh again and no longer marked out of date.
    path.write_bytes(workbook_bytes(value=150))
    assert excel_sync.import_workbook(path, with_second_section(mapping, "Benchmark")) == "success"
    assert excel_sync.section_state("Benchmarks")["state"] == "imported"


def test_section_losing_saved_values_is_retained_not_published(tmp_path, mapping):
    path = tmp_path / "master.xlsx"
    two = with_second_section(mapping, "Benchmark")
    path.write_bytes(workbook_bytes())
    assert excel_sync.import_workbook(path, two) == "success"
    path.write_bytes(workbook_bytes(cached=None, value=130))  # Market Data loses a saved value
    assert excel_sync.import_workbook(path, two) == "partial"
    state = excel_sync.section_state("Market Data")
    assert state["state"] == "retained"
    assert "Lost valid saved value" in state["reason"]
    points = excel_sync.latest_import(True)["snapshot"]["sections"]["Market Data"]["charts"][0][
        "series"
    ][0]["points"]
    assert [p["value"] for p in points] == [110, 120]  # the earlier valid data, untouched


def test_import_records_the_source_of_each_series(tmp_path, mapping):
    from src.provenance import providers

    snapshot = ExcelWorkbookProvider(tmp_path / "x.xlsx", mapping).read_bytes(workbook_bytes())
    series = snapshot["sections"]["Market Data"]["charts"][0]["series"][0]
    # B2 is "=100+10" (a workbook calculation) and B3 a typed value (manual input).
    assert set(providers(series["sources"])) == {
        "PCM - Monthly Market & Risk Monitor (calculated)",
        "PCM - Monthly Market & Risk Monitor (manual input)",
    }
    table = snapshot["sections"]["Market Data"]["tables"][0]
    assert providers(table["sources"]) == ["PCM - Monthly Market & Risk Monitor (manual input)"]


def test_snapshot_schema_change_reimports_unchanged_workbook(tmp_path, mapping):
    from sqlalchemy import update
    from sqlalchemy.orm import Session

    from src.database import store

    path = tmp_path / "master.xlsx"
    path.write_bytes(workbook_bytes())
    assert excel_sync.import_workbook(path, mapping) == "success"
    assert excel_sync.import_workbook(path, mapping) == "unchanged"
    saved = excel_sync.latest_import(True)
    old = {**saved["snapshot"], "schema": 1}  # a snapshot written before data sources existed
    with Session(store.engine) as session, session.begin():
        session.execute(
            update(store.WorkbookImport)
            .where(store.WorkbookImport.id == saved["id"])
            .values(payload=json.dumps(old))
        )
    excel_sync._decode_snapshot.cache_clear()
    assert excel_sync.import_workbook(path, mapping) == "success"


def _series_section(points, table_cells=()):
    return {
        "charts": [
            {"series": [{"id": "s", "points": [{"date": d, "value": v} for d, v in points]}]}
        ],
        "tables": [{"id": "t", "rows": [[{"cell": c, "value": v} for c, v in table_cells]]}],
    }


def test_continuity_allows_rolled_windows_and_warm_up_but_not_lost_values():
    check = excel_sync.section_continuity_error
    old = _series_section([("2019-09-30", 1.0), ("2019-12-31", 2.0), ("2020-03-31", 3.0)])
    # Window rolled forward a quarter: the oldest date is gone and a new one appears.
    rolled = _series_section([("2019-12-31", 2.0), ("2020-03-31", 3.0), ("2020-06-30", 4.0)])
    assert check("X", old, rolled) is None
    # Re-dated 'current' row: 2020-03-31 became 2020-04-15.
    redated = _series_section([("2019-09-30", 1.0), ("2019-12-31", 2.0), ("2020-04-15", 3.1)])
    assert check("X", old, redated) is None
    # TTM warm-up after the window moved: leading blanks before the first new value.
    warm = _series_section([("2019-12-31", None), ("2020-03-31", 3.0), ("2020-06-30", 4.0)])
    assert check("X", old, warm) is None
    # The same leading blank without a move is an error in the oldest cell, a loss.
    first = _series_section([("2019-09-30", None), ("2019-12-31", 2.0), ("2020-03-31", 3.0)])
    assert "Lost valid saved value" in check("X", old, first)
    # A Bloomberg error inside the history is a loss, and so is a fully wiped series.
    hole = _series_section([("2019-09-30", 1.0), ("2019-12-31", None), ("2020-03-31", 3.0)])
    assert "Lost valid saved value" in check("X", old, hole)
    wiped = _series_section([("2019-09-30", None), ("2019-12-31", None), ("2020-03-31", None)])
    assert "Lost valid saved value" in check("X", old, wiped)


def test_continuity_allows_dropping_only_charts_that_held_no_data():
    check = excel_sync.section_continuity_error
    gone = {"charts": [], "tables": []}
    # The sponsor deleted a chart whose cells were already blank: nothing lost.
    assert check("X", _series_section([("2020-03-31", None)]), gone) is None
    assert check("X", _series_section([]), gone) is None
    # Dropping a chart that had data is still a loss.
    assert check("X", _series_section([("2020-03-31", 1.0)]), gone) == (
        "Missing previously imported metric: s"
    )


def test_continuity_tables_compare_only_cells_still_mapped():
    check = excel_sync.section_continuity_error
    old = _series_section([], [("F42", -0.01), ("AC4", "Sector")])
    remapped = _series_section([], [("F42", -0.02)])  # AC4 header no longer in the range
    assert check("X", old, remapped) is None
    error = _series_section([], [("F42", None), ("AC4", "Sector")])
    assert check("X", old, error) == "Lost valid table value: X F42"
