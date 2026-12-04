"""Saved workbook views for the three reviewed market pages.

This profile shares the configured-workbook mapping and extraction rules. It reads
only the requested sections, so unrelated or auxiliary tabs cannot reject an upload
or add their errors to these pages. It never refreshes a data feed or evaluates Excel.
"""

from copy import deepcopy

from src.providers.excel import ExcelWorkbookProvider, load_mapping

REVIEW_MARKET_SECTIONS = ("Margin Debt", "Bull vs Bear", "BTC")


def load_review_market_mapping():
    mapping = load_mapping()
    return {
        **mapping,
        "sections": {
            title: deepcopy(mapping["sections"][title]) for title in REVIEW_MARKET_SECTIONS
        },
    }


class ReviewMarketWorkbookProvider(ExcelWorkbookProvider):
    def __init__(self, path, mapping=None):
        super().__init__(path, mapping if mapping is not None else load_review_market_mapping())

    def _extract(self, formulas, cached, blob, modified_at):
        result = super()._extract(formulas, cached, blob, modified_at)
        result["profile"] = "review_market"
        return result
