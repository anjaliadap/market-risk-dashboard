"""Synthetic inputs only. No uploaded workbook or licensed observation fixture."""

import copy
import hashlib
from datetime import datetime
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from src.excel_sync import validate_continuity
from src.providers.excel import ExcelWorkbookProvider
from src.providers.review_market_workbook import (
    REVIEW_MARKET_SECTIONS,
    ReviewMarketWorkbookProvider,
    load_review_market_mapping,
)


def synthetic_workbook(mutate=None):
    book = Workbook()
    margin = book.active
    margin.title = "Margin Debt"
    for cell, value in {
        "F4": "Relative to",
        "B5": "Margin Debt",
        "D5": "Peak",
        "E5": "Trough",
        "F5": "Prior Peak",
        "G5": "Prior Trough",
        "B6": 2000,
        "D6": 200,
        "E6": 80,
        "B13": "Current",
        "D13": 300,
        "N3": "Margin Debt/GDP",
        "O3": "Avg",
        "T3": "Margin Debt/Market Cap",
        "U3": "Avg",
    }.items():
        margin[cell] = value
    for row, when in [(4, datetime(2025, 3, 31)), (5, datetime(2025, 6, 30))]:
        margin[f"K{row}"] = when
        margin[f"N{row}"] = 0.02 + (row - 4) * 0.001
        margin[f"O{row}"] = 0.019
        margin[f"Q{row}"] = when
        margin[f"T{row}"] = 0.01 + (row - 4) * 0.001
        margin[f"U{row}"] = 0.009
        for column in ["N", "O", "T", "U"]:
            margin[f"{column}{row}"].number_format = "0.0%"
    margin["B5"].fill = PatternFill("solid", fgColor="FF4C0038")
    margin["B5"].font = Font(bold=True)

    bull = book.create_sheet("Bull vs Bear")
    for cell, value in {
        "I4": "Bull - Bear",
        "L4": "Current",
        "AA4": "Investors",
        "AB4": "Bear Decile",
        "AC4": "1M",
        "AD4": "3M",
        "AE4": "6M",
        "AF4": "12M",
        "AA5": "Bearish",
        "AB5": 1,
        "AC5": 0.0123,
        "AD5": 0.0345,
        "AE5": 0.0678,
        "AF5": 0.1234,
        "AA16": "Current ",
        "AB16": 3,
        "AA19": "Count",
        "AB19": "Decile",
        "AC19": "# Positive",
        "AD19": "% Positive",
        "AA20": 5,
        "AB20": 1,
        "AC20": 2,
        "AD20": 0.4,
    }.items():
        bull[cell] = value
    for row, when, spread in [(5, datetime(2025, 1, 31), -10.5), (6, datetime(2025, 2, 28), -7.5)]:
        bull[f"H{row}"] = when
        bull[f"I{row}"] = spread
        bull[f"L{row}"] = -7.5
        bull[f"L{row}"].number_format = "0"
    for column in ["AC", "AD", "AE", "AF"]:
        bull[f"{column}5"].number_format = "0.0%"
    bull["AD20"].number_format = "0%"

    btc = book.create_sheet("BTC")
    labels = {
        3: "MSTR BTC Holdings Market Value to Debt Coverage",
        4: "BTC Position",
        5: "BTC Price",
        6: "BTC Market Value",
        8: "Total Debt + Preferred",
        9: "Loan to Value",
        10: "BTC/Debt Coverage",
        12: "BTC Price for 1:1 Debt Coverage",
        13: "Downside vs Current Price",
        15: "Cost Basis",
        16: "Gain/Loss",
    }
    for row, label in labels.items():
        btc[f"B{row}"] = label
    for cell, value in {
        "D4": 1000,
        "D5": "=100+10",
        "D6": 0.12,
        "D8": 0.06,
        "D9": 0.5,
        "D10": 2,
        "D12": 60,
        "D13": -0.5,
        "D15": 80,
        "D16": 0.04,
    }.items():
        btc[cell] = value
        btc[cell].number_format = '"$"#,##0'
    btc["D4"].number_format = "#,##0"
    btc["D9"].number_format = btc["D13"].number_format = "0%"
    btc["D10"].number_format = "0.0\\x"
    btc["D12"].fill = PatternFill("solid", fgColor="FF7BCBB6")
    btc["D12"].font = Font(bold=True, color="FF455667")
    # Unrelated errors must neither gate these pages nor pollute their diagnostics.
    book.create_sheet("AAII Bull")["A1"] = "#N/A"
    book.create_sheet("Bear Market")["B7"] = "Different unrelated layout"
    if mutate:
        mutate(book)
    source, result = BytesIO(), BytesIO()
    book.save(source)
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with ZipFile(source) as original, ZipFile(result, "w") as target:
        for item in original.infolist():
            data = original.read(item.filename)
            if item.filename == "xl/worksheets/sheet3.xml":
                root = ET.fromstring(data)
                cell = root.find(".//s:c[@r='D5']", ns)
                if cell.find("s:f", ns) is not None:
                    cell.find("s:v", ns).text = "120"  # A saved cache, not formula execution.
                data = ET.tostring(root)
            target.writestr(item, data)
    return result.getvalue()


def cell(snapshot, section, table_id, coordinate):
    return next(
        cell
        for table in snapshot["sections"][section]["tables"]
        if table["id"] == table_id
        for row in table["rows"]
        for cell in row
        if cell["cell"] == coordinate
    )


def test_default_scope_is_shared_three_section_mapping_without_auxiliary():
    mapping = load_review_market_mapping()
    assert tuple(mapping["sections"]) == REVIEW_MARKET_SECTIONS
    bull = mapping["sections"]["Bull vs Bear"]
    assert bull["sheets"] == ["Bull vs Bear"]
    assert [chart["id"] for chart in bull["charts"]] == ["bull_vs_bear_0"]
    assert all(
        series["extend"]
        for section in mapping["sections"].values()
        for chart in section["charts"]
        for series in chart["series"]
    )
    assert [series["color"] for series in bull["charts"][0]["series"]] == ["#4C0038", "#7BCBB6"]


def test_scoped_read_keeps_saved_values_and_does_not_touch_source(tmp_path):
    path = tmp_path / "synthetic.xlsx"
    data = synthetic_workbook()
    path.write_bytes(data)
    result = ReviewMarketWorkbookProvider(path).read()
    assert path.read_bytes() == data
    assert result["sha256"] == hashlib.sha256(data).hexdigest()
    assert result["profile"] == "review_market"
    assert set(result["sections"]) == set(REVIEW_MARKET_SECTIONS)
    assert result["rejected_sections"] == {}
    assert result["diagnostics"]["error_values"] == 0
    assert cell(result, "BTC", "btc_coverage", "D5")["value"] == 120
    assert cell(result, "BTC", "btc_coverage", "D10")["format"] == "0.0\\x"


def test_table_fills_and_bold_are_source_metadata_not_risk_flags(tmp_path):
    result = ReviewMarketWorkbookProvider(tmp_path / "x.xlsx").read_bytes(synthetic_workbook())
    header = cell(result, "Margin Debt", "margin_benchmarks", "B5")
    threshold = cell(result, "BTC", "btc_coverage", "D12")
    assert header["fill_color"] == "FF4C0038" and header["font_bold"] is True
    assert threshold["fill_color"] == "FF7BCBB6" and threshold["font_bold"] is True
    assert threshold["font_color"] == "FF455667"


def test_configured_and_scoped_reads_share_exact_section_payloads(tmp_path):
    data = synthetic_workbook()
    mapping = load_review_market_mapping()
    configured = ExcelWorkbookProvider(tmp_path / "x.xlsx", mapping).read_bytes(data)
    uploaded = ReviewMarketWorkbookProvider(tmp_path / "x.xlsx").read_bytes(data)
    assert configured["sections"] == uploaded["sections"]
    assert configured["mapping_sha256"] == uploaded["mapping_sha256"]


def test_forward_returns_and_uncompleted_current_horizons_preserved(tmp_path):
    result = ReviewMarketWorkbookProvider(tmp_path / "x.xlsx").read_bytes(synthetic_workbook())
    for coordinate, value in [
        ("AC5", 0.0123),
        ("AD5", 0.0345),
        ("AE5", 0.0678),
        ("AF5", 0.1234),
        ("AB16", 3),
    ]:
        assert cell(result, "Bull vs Bear", "sentiment_deciles", coordinate)["value"] == value
    for column in ["AC", "AD", "AE", "AF"]:
        assert cell(result, "Bull vs Bear", "sentiment_deciles", f"{column}16")["value"] is None
    # Use the workbook denominator, including unavailable/uncompleted outcomes.
    assert cell(result, "Bull vs Bear", "sentiment_win_rate", "AA20")["value"] == 5
    assert cell(result, "Bull vs Bear", "sentiment_win_rate", "AC20")["value"] == 2
    assert cell(result, "Bull vs Bear", "sentiment_win_rate", "AD20")["value"] == 0.4


def test_appended_history_beyond_legacy_chart_end_is_available(tmp_path):
    def append(book):
        sheet = book["Margin Debt"]
        sheet["K110"] = datetime(2025, 9, 30)
        sheet["N110"], sheet["O110"] = 0.025, 0.02
        sheet["N110"].number_format = sheet["O110"].number_format = "0.0%"

    result = ReviewMarketWorkbookProvider(tmp_path / "x.xlsx").read_bytes(
        synthetic_workbook(append)
    )
    chart = result["sections"]["Margin Debt"]["charts"][0]
    assert chart["series"][0]["points"][-1]["date"] == "2025-09-30"
    assert chart["series"][0]["points"][-1]["value"] == 0.025


def test_changed_target_layout_rejects_only_that_section(tmp_path):
    def changed(book):
        book["Bull vs Bear"]["AB4"] = "Unexpected changed column"

    result = ReviewMarketWorkbookProvider(tmp_path / "x.xlsx").read_bytes(
        synthetic_workbook(changed)
    )
    assert set(result["sections"]) == {"Margin Debt", "BTC"}
    assert "Layout changed" in result["rejected_sections"]["Bull vs Bear"]


def test_missing_btc_value_is_null_and_continuity_rejects_lost_saved_value(tmp_path):
    provider = ReviewMarketWorkbookProvider(tmp_path / "x.xlsx")
    previous = provider.read_bytes(synthetic_workbook())

    def failed_price(book):
        book["BTC"]["D5"] = "#N/A"

    current = provider.read_bytes(synthetic_workbook(failed_price))
    assert cell(current, "BTC", "btc_coverage", "D5")["value"] is None
    assert any(issue["sheet"] == "BTC" and issue["cell"] == "D5" for issue in current["issues"])
    with pytest.raises(ValueError, match="Lost valid table value"):
        validate_continuity(previous, current)


def test_rolling_current_replacement_keeps_real_history_required(tmp_path):
    provider = ReviewMarketWorkbookProvider(tmp_path / "x.xlsx")
    previous = provider.read_bytes(synthetic_workbook())
    current = copy.deepcopy(previous)
    for series in current["sections"]["Bull vs Bear"]["charts"][0]["series"]:
        series["points"][-1].update(date="2025-03-20", rolling_current=True)
    validate_continuity(previous, current)

    lost_history = copy.deepcopy(current)
    lost_history["sections"]["Bull vs Bear"]["charts"][0]["series"][0]["points"].pop(0)
    with pytest.raises(ValueError, match="Lost valid saved value.*2025-01-31"):
        validate_continuity(previous, lost_history)

    lost_current = copy.deepcopy(current)
    lost_current["sections"]["Bull vs Bear"]["charts"][0]["series"][0]["points"][-1]["value"] = None
    with pytest.raises(ValueError, match="Lost valid saved value.*2025-02-28"):
        validate_continuity(previous, lost_current)


def test_no_scope_mutation_between_instances(tmp_path):
    mapping = load_review_market_mapping()
    original = copy.deepcopy(mapping)
    provider = ReviewMarketWorkbookProvider(tmp_path / "x.xlsx", mapping)
    provider.read_bytes(synthetic_workbook())
    assert mapping == original
