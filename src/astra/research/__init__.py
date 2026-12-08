"""
Astra 2.0 Web Research Package.
"""

from astra.research.extractor import CleanArticleExtractor, extract_text_from_html, fetch_webpage
from astra.research.providers import (
    BaseSearchProvider,
    CompositeSearchProvider,
    DuckDuckGoSearchProvider,
    SearchResult,
    SearXNGSearchProvider,
    TavilySearchProvider,
)
from astra.research.service import WebResearchService

__all__ = [
    "CleanArticleExtractor",
    "extract_text_from_html",
    "fetch_webpage",
    "BaseSearchProvider",
    "CompositeSearchProvider",
    "DuckDuckGoSearchProvider",
    "SearXNGSearchProvider",
    "TavilySearchProvider",
    "SearchResult",
    "WebResearchService",
]
