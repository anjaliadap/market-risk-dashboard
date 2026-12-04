import plotly.graph_objects as go
import pytest

from dashboard.excel_views import derive_cells, format_cell, table_frame
from dashboard.styles.theme import (
    MINT,
    PLUM,
    SLATE,
    SPONSOR_PAGES,
    SPONSOR_PALETTE,
    sponsor_color,
    style_figure,
    theme_for,
)

OWNED = {
    "Valuation",
    "P/E vs Forward Returns",
    "Cash Returns",
    "M&A & IPOs",
    "Banks",
    "Housing",
    "Energy",
    "Consumer",
}


def test_sponsor_style_is_limited_to_owned_pages():
    assert SPONSOR_PAGES == OWNED
    for title in OWNED:
        assert theme_for(title).sponsor
        assert theme_for(title).palette == SPONSOR_PALETTE
    for title in ("Recession", "Market Data", "Demand", "Bear Market"):
        assert not theme_for(title).sponsor


def test_workbook_series_keep_their_excel_colors():
    # Existing Home Sales chart: bar slate, sales plum, inventory mint, as saved in Excel.
    figure = go.Figure(
        [
            go.Bar(x=list(range(50)), y=[1] * 50, name="Months of Supply"),
            go.Scatter(x=list(range(50)), y=[2] * 50, name="Existing Home Sales"),
            go.Scatter(x=list(range(50)), y=[3] * 50, name="Existing Home Inventory"),
        ]
    )
    style_figure(figure, theme_for("Housing"))
    bar, sales, inventory = figure.data
    assert bar.marker.color == SLATE and bar.opacity < 1  # dense bars lightened under lines
    assert sales.line.color == PLUM and inventory.line.color == MINT
    assert {sales.line.dash, inventory.line.dash} == {"solid"}


def test_unknown_series_get_distinct_palette_colors_in_order():
    used = []
    colors = []
    for name in ("Delinquency A", "Delinquency B", "Delinquency C", "Delinquency D"):
        color = sponsor_color(name, used)
        used.append(color)
        colors.append(color)
    assert colors == list(SPONSOR_PALETTE[:4])
    # A known name whose color is taken falls through to the next free color.
    assert sponsor_color("NCOs", [PLUM]) == MINT


def test_linear_fit_follows_its_series():
    figure = go.Figure(
        [
            go.Scatter(x=[1, 2], y=[1, 2], name="NTM Return", mode="markers"),
            go.Scatter(x=[1, 2], y=[1, 2], name="Linear fit · R² 0.1", mode="lines"),
        ]
    )
    style_figure(figure, theme_for("P/E vs Forward Returns"))
    assert figure.data[1].line.color == figure.data[0].marker.color == PLUM
    assert figure.data[1].line.dash == "dot"


@pytest.mark.parametrize(
    "value,fmt,expected",
    [
        (16.129, "0.0\\x", "16.1x"),
        (-8.12, "0.0\\x", "-8.1x"),
        (1527.46, '"$"#,##0', "$1,527"),
        (-5709.7, '"$"#,##0', "-$5,710"),
        (17.134, '"$"#,##0.00', "$17.13"),
        (0.0494, "0.00%", "4.94%"),
    ],
)
def test_exact_excel_number_formats(value, fmt, expected):
    assert format_cell({"value": value, "format": fmt}, exact=True) == expected


def valuation_table():
    def cell(ref, value, fmt="0.00%"):
        return {"cell": ref, "value": value, "format": fmt, "formula": None, "font_color": None}

    return {
        "display_columns": [["B", "Metric"], ["C", "2000 peak"], ["F", "Current"], ["H", "vs"]],
        "skip_rows": [2],
        "header_rows": [3],
        "derived_differences": {"H4": ["F4", "C4"], "H5": ["F5", "C5"]},
        "rows": [
            [cell("B2", None), cell("C2", "Peak"), cell("F2", "Current"), cell("H2", "Current vs")],
            [
                cell("B3", "Metrics"),
                cell("C3", "2000-03-24"),
                cell("F3", "2026-11-23"),
                cell("H3", "2000 Peak"),
            ],
            [cell("B4", "10Y"), cell("C4", 0.062), cell("F4", 0.0494), cell("H4", None)],
            [cell("B5", "TIPS"), cell("C5", 0.0409), cell("F5", None), cell("H5", None)],
            [
                cell("B6", "P/E"),
                cell("C6", 27.6, "0.0\\x"),
                cell("F6", 19.5, "0.0\\x"),
                cell("H6", -8.1, "0.0\\x"),
            ],
        ],
    }


def test_derived_cells_fill_blanks_only_when_inputs_exist():
    rows = derive_cells(valuation_table())
    h4 = rows[2][3]
    assert h4["derived"] and h4["value"] == pytest.approx(0.0494 - 0.062)
    assert rows[3][3]["value"] is None  # F5 blank: no value invented
    assert "derived" not in rows[4][3] and rows[4][3]["value"] == -8.1  # saved value kept


def test_valuation_frame_skips_repeat_header_and_styles_header_row():
    styled = table_frame(valuation_table(), exact_formats=True)
    frame = styled.data
    assert list(frame["Metric"]) == ["Metrics", "10Y", "TIPS", "P/E"]  # row 2 skipped
    assert list(frame.iloc[1]) == ["10Y", "6.20%", "4.94%", "-1.26%"]
    assert list(frame.iloc[3]) == ["P/E", "27.6x", "19.5x", "-8.1x"]
    styles = styled._compute().ctx
    assert ("background-color", PLUM) in styles[(0, 0)]  # date row styled like Excel's header
    assert ("font-style", "italic") in styles[(1, 3)]
