"""Light research design system. Tokens come from Streamlit's native theme contract."""

import hashlib
import json
import tomllib
from dataclasses import dataclass, replace
from html import escape
from pathlib import Path

import pandas as pd
import streamlit as st
from pandas.io.formats.style import Styler

from src import provenance

CONFIG = tomllib.loads(
    (Path(__file__).resolve().parents[2] / ".streamlit/config.toml").read_text(encoding="utf-8")
)["theme"]
BACKGROUND = CONFIG["backgroundColor"]
SURFACE = CONFIG["secondaryBackgroundColor"]
TEXT = CONFIG["textColor"]
MUTED = CONFIG["grayTextColor"]
BORDER = CONFIG["borderColor"]
POSITIVE = CONFIG["greenTextColor"]
NEGATIVE = CONFIG["redTextColor"]
AMBER = CONFIG["yellowTextColor"]
POSITIVE_BG = CONFIG["greenBackgroundColor"]
NEGATIVE_BG = CONFIG["redBackgroundColor"]
WARNING_BG = CONFIG["yellowBackgroundColor"]
PALETTE = tuple(CONFIG["chartCategoricalColors"])


@dataclass(frozen=True)
class Theme:
    category: str
    accent: str
    soft: str
    palette: tuple[str, ...] = PALETTE
    sponsor: bool = False


# Sponsor formatting, taken from the PCM - Monthly Market & Risk Monitor workbook itself:
# chart series use plum / mint / slate with 2.25pt solid lines; tables have plum header
# rows with white bold text, centered values and Times New Roman. Applied to the pages below.
SPONSOR_PAGES = frozenset(
    {
        "Valuation",
        "P/E vs Forward Returns",
        "Cash Returns",
        "M&A & IPOs",
        "Banks",
        "Housing",
        "Energy",
        "Consumer",
    }
)
PLUM, MINT, SLATE = "#4C0038", "#7BCBB6", "#455667"
# Three workbook colors first; lighter/darker shades of the same family for 4+ series.
SPONSOR_PALETTE = (PLUM, MINT, SLATE, "#A0567F", "#3F8F7C", "#8E9DAC")
SPONSOR_FONT = '"Times New Roman", Times, serif'
# Workbook series keep the exact color Excel gives them (chart XML, Dec 2026 workbook).
SPONSOR_SERIES = {
    **dict.fromkeys(
        [
            "ncos",
            "affordability",
            "existing home sales",
            "existing home median price",
            "homeowners' equity",
            "purchase applications",
            "single-family starts",
            "us oil production",
            "oil rigs",
            "efficiency",
            "marcellus (bcfd)",
            "gas rigs",
            "hh debt service ratio",
            "consumer credit outstanding",
            "us personal savings rate",
            "dividends",
            "total %",
            "value ($bn)",
        ],
        PLUM,
    ),
    **dict.fromkeys(
        [
            "30yr mortgage",
            "existing home inventory",
            "refi applications",
            "single-family permits",
            "wti",
            "henry hub",
            "us gas marketed production (bcf)",
            "buybacks",
            "deal count",
        ],
        MINT,
    ),
    **dict.fromkeys(["months of supply", "haynesville (bcfd)", "total"], SLATE),
}


THEMES = {
    "Empirical": Theme("Empirical", CONFIG["orangeTextColor"], CONFIG["orangeBackgroundColor"]),
    "Market": Theme("Market", CONFIG["primaryColor"], "#F4EBF1"),
    "Macro": Theme("Macro", CONFIG["blueTextColor"], CONFIG["blueBackgroundColor"]),
    "AI": Theme("AI", CONFIG["violetTextColor"], CONFIG["violetBackgroundColor"]),
    "Operations": Theme(
        "Operations", CONFIG["sidebar"]["backgroundColor"], CONFIG["grayBackgroundColor"]
    ),
}


def theme_for(title, groups=None):
    if groups is None:
        groups = json.loads((Path(__file__).resolve().parents[2] / "config/pages.json").read_text())
    category = next((name for name, titles in groups.items() if title in titles), "Market")
    if title in {"Workbook Administration", "Data Sources & System Status"}:
        category = "Operations"
    if title in SPONSOR_PAGES:
        return replace(THEMES[category], palette=SPONSOR_PALETTE, sponsor=True)
    return THEMES[category]


def apply_theme(theme):
    # Only our own markup and narrowly scoped native component surfaces need CSS.
    css = (Path(__file__).parent / "institutional.css").read_text()
    variables = f":root {{ --research-accent: {theme.accent}; --research-soft: {theme.soft}; --research-text: {TEXT}; --research-muted: {MUTED}; --research-surface: {SURFACE}; --research-border: {BORDER}; }}"
    st.html(f"<style>{variables}{css}</style>")


def page_header(title, theme=None):
    theme = theme or theme_for(title)
    apply_theme(theme)
    st.markdown(
        f'<div class="research-eyebrow">MARKET &amp; RISK INTELLIGENCE '
        f'<span class="research-category">{escape(theme.category)} research</span></div>',
        unsafe_allow_html=True,
    )
    st.title(title)
    st.caption("Research workspace | Saved workbook and independent sources | Delayed data")


def signed_style(value):
    if pd.isna(value):
        return ""
    foreground, background = (
        (POSITIVE, POSITIVE_BG)
        if value > 0
        else (NEGATIVE, NEGATIVE_BG)
        if value < 0
        else (AMBER, WARNING_BG)
    )
    return f"color: {foreground}; background-color: {background}; font-weight: 600"


def status_style(value):
    text = str(value).lower()
    if any(word in text for word in ("failed", "error")):
        return f"color: {NEGATIVE}; background-color: {NEGATIVE_BG}"
    if any(word in text for word in ("unavailable", "stale", "delayed", "pending")):
        return f"color: {AMBER}; background-color: {WARNING_BG}"
    if "success" in text or "available" in text:
        return f"color: {POSITIVE}; background-color: {POSITIVE_BG}"
    return ""


def base_table_style(frame):
    styled = frame if isinstance(frame, Styler) else frame.style
    styled = styled.set_properties(**{"color": TEXT, "background-color": SURFACE})
    # Apply base styles first; semantic cell styles supplied later take precedence.
    styled = (
        styled.apply(
            lambda row: [f"background-color: {BACKGROUND if row.name % 2 else SURFACE}"] * len(row),
            axis=1,
        )
        if isinstance(styled.data.index, pd.RangeIndex)
        else styled
    )
    return styled.set_table_styles(
        [
            {
                "selector": "th",
                "props": [
                    ("background-color", CONFIG["dataframeHeaderBackgroundColor"]),
                    ("color", CONFIG["dataframeHeaderTextColor"]),
                ],
            },
            {"selector": "td", "props": [("font-variant-numeric", "tabular-nums")]},
        ]
    )


def financial_table(frame, theme=None, **kwargs):
    """Native grid header colors come from config; signed styles retain numeric signs."""
    if isinstance(frame, Styler):
        styled = frame
        data = frame.data
    else:
        data = frame
        numeric = list(data.select_dtypes(include="number").columns)
        signed = [
            c
            for c in numeric
            if c
            in {"YTD", "1M", "3M", "6M", "12M", "free_cash_flow", "from_high_pct", "from_low_pct"}
            or str(c).startswith("Distance to")
        ]
        styled = base_table_style(data).format({c: "{:,.2f}" for c in numeric}, na_rep="—")
        integers = [
            c
            for c in numeric
            if c in {"year", "n", "new_versions", "Charts", "Tables"} or "points" in str(c).lower()
        ]
        if integers:
            styled = styled.format({c: "{:,.0f}" for c in integers}, na_rep="—")
        if signed:
            styled = styled.format({c: "{:+,.2f}" for c in signed}, na_rep="—").map(
                signed_style, subset=signed
            )
        if numeric:
            styled = styled.set_properties(subset=numeric, **{"text-align": "right"})
        statuses = [c for c in data if str(c).lower() in {"status", "quality"}]
        if statuses:
            styled = styled.map(status_style, subset=statuses)
    column_config = {
        c: st.column_config.LinkColumn(str(c), display_text="View source")
        for c in data
        if str(c).lower() in {"source", "url", "endpoint"}
        and not data[c].dropna().empty
        and data[c].dropna().astype(str).str.startswith(("https://", "http://")).all()
    }
    column_config.update(kwargs.pop("column_config", {}))
    if theme is not None and theme.sponsor:
        links = [c for c in column_config if str(c).lower() in {"source", "url", "endpoint"}]
        sponsor_table(styled, links=links, alt=kwargs.get("alt"))
        return
    st.dataframe(
        styled,
        hide_index=kwargs.pop("hide_index", True),
        width=kwargs.pop("width", "stretch"),
        row_height=36,
        column_config=column_config,
        alt=kwargs.pop("alt", "Financial research table with source metadata"),
        **kwargs,
    )


def sponsor_table(styled, *, links=(), alt=None):
    """Static, full-length table in the sponsor's Excel style: no inner scrolling, all
    columns centered, plum header with white bold text. Cell-level semantic colors stay."""
    styled = styled.hide(axis="index")
    if links:
        styled = styled.format(
            lambda url: (
                f'<a href="{escape(str(url))}" target="_blank" rel="noopener">View source</a>'
                if str(url).startswith(("https://", "http://"))
                else escape(str(url))
            ),
            subset=list(links),
        )
    styled = styled.set_table_styles(
        [
            {
                "selector": "",
                "props": [
                    ("width", "100%"),
                    ("border-collapse", "collapse"),
                    ("font-family", SPONSOR_FONT),
                    ("font-size", "14px"),
                    ("font-variant-numeric", "tabular-nums"),
                ],
            },
            {
                "selector": "th",
                "props": [
                    ("background-color", PLUM),
                    ("color", "#FFFFFF"),
                    ("font-weight", "700"),
                    ("text-align", "center !important"),
                    ("padding", "7px 10px"),
                    ("border", f"1px solid {PLUM}"),
                ],
            },
            {
                "selector": "td",
                "props": [
                    ("text-align", "center !important"),
                    ("padding", "6px 10px"),
                    ("border-bottom", f"1px solid {BORDER}"),
                ],
            },
        ],
        overwrite=True,
    )
    label = f' aria-label="{escape(alt)}"' if alt else ""
    st.html(f'<div class="sponsor-table" role="region"{label}>{styled.to_html()}</div>')


def sponsor_color(name, used):
    """Exact workbook color for a known series; otherwise the next unused palette color."""
    key = " ".join(str(name or "").lower().split())
    color = SPONSOR_SERIES.get(key)
    if color is None or color in used:
        color = next((c for c in SPONSOR_PALETTE if c not in used), SPONSOR_PALETTE[0])
    return color


def series_color(name):
    """Identity-based colors stay the same across sections, unlike trace-index colors."""
    text = str(name).strip().lower().replace("_", " ")
    known = {
        "revenue": PALETTE[0],
        "capex + r&d": PALETTE[1],
        "capex": PALETTE[1],
        "operating cash flow": PALETTE[2],
        "free cash flow": PALETTE[3],
        "combined": PALETTE[4],
        "amzn": PALETTE[0],
        "googl": PALETTE[1],
        "meta": PALETTE[2],
        "s&p 500 p/e": PALETTE[0],
        "operating margin": PALETTE[1],
        "roe": PALETTE[1],
        "avg": PALETTE[1],
        "lt avg.": PALETTE[1],
        "ratio": PALETTE[0],
    }
    return known.get(
        text, PALETTE[int.from_bytes(hashlib.sha256(text.encode()).digest()[:2]) % len(PALETTE)]
    )


def style_figure(figure, theme=None):
    """Explicit foregrounds avoid Streamlit/Plotly theme mixing. Keep existing axis units."""
    figure.update_layout(
        template="plotly_white",
        paper_bgcolor=SURFACE,
        plot_bgcolor=SURFACE,
        font={"family": "Arial, sans-serif", "size": 13, "color": TEXT},
        title={
            "font": {"size": 16, "color": TEXT},
            "x": 0.02,
            "xanchor": "left",
            "y": 0.98,
            "yanchor": "top",
            "automargin": False,
        },
        hoverlabel={"bgcolor": SURFACE, "font": {"color": TEXT, "size": 13}, "bordercolor": BORDER},
        legend={
            "font": {"color": TEXT, "size": 12},
            "title_font": {"color": TEXT},
            "bgcolor": SURFACE,
            "orientation": "h",
            "y": -0.22,
            "x": 0,
        },
        colorway=list(PALETTE),
        margin={"l": 50, "r": 50, "t": 70, "b": 95},
        height=420,
        hovermode="x unified",
    )
    if theme is not None and theme.sponsor:
        return sponsor_figure(figure)
    dashes = ["solid", "dash", "dot", "dashdot", "longdash", "longdashdot"]
    for index, trace in enumerate(figure.data):
        color = series_color(trace.name or index)
        if trace.type == "scatter":
            trace.update(
                line={"color": color, "width": 2, "dash": dashes[index % len(dashes)]},
                marker={"color": color},
                hoverlabel={"bgcolor": SURFACE, "font_color": TEXT},
            )
        elif trace.type == "bar":
            trace.update(
                marker={"color": color, "line": {"color": color, "width": 1}},
                hoverlabel={"bgcolor": SURFACE, "font_color": TEXT},
            )
    figure.update_xaxes(
        color=TEXT,
        tickfont={"color": TEXT},
        title_font={"color": TEXT},
        showgrid=False,
        showline=True,
        linecolor=BORDER,
        zeroline=False,
        automargin=True,
    )
    figure.update_yaxes(
        color=TEXT,
        tickfont={"color": TEXT},
        title_font={"color": TEXT},
        gridcolor=BORDER,
        zerolinecolor=BORDER,
        automargin=True,
    )
    for shape in figure.layout.shapes or []:
        if shape.type == "line":
            shape.line.color = NEGATIVE
    return figure


def sponsor_figure(figure):
    """Workbook colors per series, solid 2.25pt lines, Times New Roman, no dash cycling."""
    figure.update_layout(
        colorway=list(SPONSOR_PALETTE),
        font={"family": SPONSOR_FONT, "size": 13, "color": TEXT},
        title={"font": {"family": SPONSOR_FONT, "size": 17, "color": TEXT}},
        legend={"font": {"family": SPONSOR_FONT, "size": 13}},
    )
    # Dense bars under a line (rigs vs price, months of supply vs sales) hide the line:
    # keep the workbook colors but lighten the bars so every series stays readable.
    mixed = {"bar", "scatter"} <= {trace.type for trace in figure.data}
    dense = any(trace.type == "bar" and len(trace.x or ()) > 40 for trace in figure.data)
    used, previous = [], PLUM
    for trace in figure.data:
        if trace.type not in {"scatter", "bar"}:
            continue
        if str(trace.name or "").startswith("Linear fit"):
            trace.update(line={"color": previous, "width": 2, "dash": "dot"})
            continue
        color = sponsor_color(trace.name, used)
        used.append(color)
        previous = color
        if trace.type == "scatter":
            trace.update(
                line={"color": color, "width": 3, "dash": "solid"},
                marker={"color": color, "size": 7},
                hoverlabel={"bgcolor": SURFACE, "font_color": TEXT},
            )
        else:
            trace.update(
                marker={"color": color, "line": {"color": color, "width": 0}},
                opacity=0.45 if mixed and dense else 1,
                hoverlabel={"bgcolor": SURFACE, "font_color": TEXT},
            )
    figure.update_xaxes(
        color=TEXT, tickfont={"color": TEXT}, showgrid=False, showline=True, linecolor=BORDER
    )
    figure.update_yaxes(color=TEXT, tickfont={"color": TEXT}, gridcolor=BORDER)
    for shape in figure.layout.shapes or []:
        if shape.type == "line":
            shape.line.color = NEGATIVE
    return figure


def chart_source_text(figure):
    """'Source: …' for a chart, built from the sources carried by its traces.

    Lines without a recorded source are derived inside the dashboard (for example a ratio or a
    moving average); they are attributed to the inputs this page read, never to a guessed provider.
    """
    traces = list(figure.data)
    if not traces:
        return None
    labelled = [provenance.sources_of(t) for t in traces]
    known = provenance.merge(*labelled)
    unlabelled = sum(not group for group in labelled)
    page = provenance.describe(provenance.page_sources())
    if known and not unlabelled:
        return "Source: " + provenance.describe(known)
    if known:
        tail = f"; other lines calculated from this page's inputs ({page})" if page else ""
        return "Source: " + provenance.describe(known) + tail
    if page:
        return "Source: calculated from this page's inputs: " + page
    return None


def research_chart(figure, theme=None, **kwargs):
    caption = kwargs.pop("source", None) or chart_source_text(figure)
    st.plotly_chart(
        style_figure(figure, theme),
        width=kwargs.pop("width", "stretch"),
        theme=None,
        alt=kwargs.pop("alt", figure.layout.title.text or "Financial research chart"),
        config={
            "displaylogo": False,
            "scrollZoom": False,
            "responsive": True,
            "toImageButtonOptions": {"scale": 2},
        },
        **kwargs,
    )
    if caption:
        st.caption(caption)
