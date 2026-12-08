"""
Web Search Providers for Astra 2.0.

Provides multi-provider web search:
- DuckDuckGo (HTML & Instant Answer API, zero API key required by default)
- SearXNG (custom self-hosted instances via SEARXNG_URL)
- Tavily (high-accuracy LLM search via TAVILY_API_KEY)
- Composite fallback aggregation
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
import json
import logging
import os
import re
from typing import Any, Dict, List, Optional
import urllib.parse

import httpx

from astra.research.extractor import DEFAULT_USER_AGENT

logger = logging.getLogger("astra.research.providers")


@dataclass
class SearchResult:
    """Represents a discrete web search result with verified source URL."""
    title: str
    url: str
    snippet: str
    source: str = "duckduckgo"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class BaseSearchProvider(ABC):
    """Abstract base class for search engine adapters."""

    name: str = "base"

    @abstractmethod
    async def search(self, query: str, max_results: int = 5) -> List[SearchResult]:
        """Executes web search query and returns structured results."""
        pass


class DuckDuckGoSearchProvider(BaseSearchProvider):
    """
    DuckDuckGo search provider.
    Requires no API keys. Uses DuckDuckGo HTML & Instant Answer API.
    """

    name: str = "duckduckgo"

    HTML_SEARCH_URL = "https://html.duckduckgo.com/html/"
    API_SEARCH_URL = "https://api.duckduckgo.com/"

    def __init__(self, timeout: float = 8.0) -> None:
        self.timeout = timeout

    async def search(self, query: str, max_results: int = 5) -> List[SearchResult]:
        results: List[SearchResult] = []

        # 1. First attempt DuckDuckGo HTML endpoint
        try:
            results = await self._search_html(query, max_results)
            if results:
                return results[:max_results]
        except Exception as e:
            logger.debug("DuckDuckGo HTML search failed: %s; trying Instant Answer API", e)

        # 2. Fallback to DuckDuckGo Instant Answer API
        try:
            results = await self._search_instant_api(query, max_results)
            if results:
                return results[:max_results]
        except Exception as e:
            logger.debug("DuckDuckGo Instant Answer search failed: %s", e)

        return results[:max_results]

    async def _search_html(self, query: str, max_results: int) -> List[SearchResult]:
        headers = {
            "User-Agent": DEFAULT_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Content-Type": "application/x-www-form-urlencoded",
        }
        data = {"q": query, "b": ""}

        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
            resp = await client.post(self.HTML_SEARCH_URL, headers=headers, data=data)
            resp.raise_for_status()
            html = resp.text

        return self._parse_ddg_html(html, max_results)

    def _parse_ddg_html(self, html: str, max_results: int) -> List[SearchResult]:
        """Extracts titles, snippets, and decodes real URLs from DuckDuckGo HTML."""
        results: List[SearchResult] = []

        # Find all result blocks
        # Pattern matches result__title / result__a and snippet
        blocks = re.findall(
            r'<a class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>.*?'
            r'(?:<a class="result__snippet"[^>]*>(.*?)</a>|<div class="result__snippet"[^>]*>(.*?)</div>)',
            html,
            re.DOTALL,
        )

        for href, raw_title, snip1, snip2 in blocks:
            raw_snippet = snip1 or snip2 or ""

            # Clean HTML tags from title and snippet
            title = re.sub(r"<[^>]+>", "", raw_title).strip()
            snippet = re.sub(r"<[^>]+>", "", raw_snippet).strip()

            # Decode target URL from DuckDuckGo redirect wrapper (e.g. //duckduckgo.com/l/?uddg=https%3A%2F%2F...)
            target_url = self._decode_ddg_url(href)

            if target_url and title:
                results.append(
                    SearchResult(
                        title=title,
                        url=target_url,
                        snippet=snippet,
                        source="duckduckgo",
                    )
                )
                if len(results) >= max_results:
                    break

        return results

    def _decode_ddg_url(self, href: str) -> Optional[str]:
        """Extracts the actual destination URL from DDG redirect parameters."""
        if "uddg=" in href:
            match = re.search(r"uddg=([^&]+)", href)
            if match:
                decoded = urllib.parse.unquote(match.group(1))
                if decoded.startswith(("http://", "https://")):
                    return decoded
        elif href.startswith(("http://", "https://")):
            return href
        return None

    async def _search_instant_api(self, query: str, max_results: int) -> List[SearchResult]:
        params = {"q": query, "format": "json", "no_html": "1", "skip_disambig": "1"}
        headers = {"User-Agent": DEFAULT_USER_AGENT}

        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
            resp = await client.get(self.API_SEARCH_URL, headers=headers, params=params)
            resp.raise_for_status()
            data = resp.json()

        results: List[SearchResult] = []
        abstract_text = data.get("AbstractText", "")
        abstract_url = data.get("AbstractURL", "")
        heading = data.get("Heading", query)

        if abstract_text and abstract_url:
            results.append(
                SearchResult(
                    title=heading,
                    url=abstract_url,
                    snippet=abstract_text,
                    source="duckduckgo_instant",
                )
            )

        for topic in data.get("RelatedTopics", []):
            if isinstance(topic, dict) and "FirstURL" in topic and "Text" in topic:
                results.append(
                    SearchResult(
                        title=topic.get("Text", "")[:60] + "...",
                        url=topic["FirstURL"],
                        snippet=topic["Text"],
                        source="duckduckgo_instant",
                    )
                )
                if len(results) >= max_results:
                    break

        return results


class SearXNGSearchProvider(BaseSearchProvider):
    """SearXNG meta-search provider (requires SEARXNG_URL)."""

    name: str = "searxng"

    def __init__(self, base_url: Optional[str] = None, timeout: float = 8.0) -> None:
        self.base_url = (base_url or os.getenv("SEARXNG_URL", "")).rstrip("/")
        self.timeout = timeout

    @property
    def is_available(self) -> bool:
        return bool(self.base_url)

    async def search(self, query: str, max_results: int = 5) -> List[SearchResult]:
        if not self.is_available:
            return []

        search_url = f"{self.base_url}/search"
        params = {"q": query, "format": "json"}
        headers = {"User-Agent": DEFAULT_USER_AGENT}

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.get(search_url, headers=headers, params=params)
                resp.raise_for_status()
                data = resp.json()

            results: List[SearchResult] = []
            for item in data.get("results", [])[:max_results]:
                results.append(
                    SearchResult(
                        title=item.get("title", "Untitled"),
                        url=item.get("url", ""),
                        snippet=item.get("content", ""),
                        source="searxng",
                    )
                )
            return results
        except Exception as e:
            logger.debug("SearXNG search failed: %s", e)
            return []


class TavilySearchProvider(BaseSearchProvider):
    """Tavily search provider (requires TAVILY_API_KEY)."""

    name: str = "tavily"
    ENDPOINT = "https://api.tavily.com/search"

    def __init__(self, api_key: Optional[str] = None, timeout: float = 10.0) -> None:
        self.api_key = api_key or os.getenv("TAVILY_API_KEY")
        self.timeout = timeout

    @property
    def is_available(self) -> bool:
        return bool(self.api_key)

    async def search(self, query: str, max_results: int = 5) -> List[SearchResult]:
        if not self.is_available:
            return []

        payload = {
            "api_key": self.api_key,
            "query": query,
            "max_results": max_results,
            "include_raw_content": False,
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(self.ENDPOINT, json=payload)
                resp.raise_for_status()
                data = resp.json()

            results: List[SearchResult] = []
            for item in data.get("results", []):
                results.append(
                    SearchResult(
                        title=item.get("title", ""),
                        url=item.get("url", ""),
                        snippet=item.get("content", ""),
                        source="tavily",
                    )
                )
            return results
        except Exception as e:
            logger.debug("Tavily search failed: %s", e)
            return []


class CompositeSearchProvider(BaseSearchProvider):
    """
    Orchestrates search across multiple providers in priority order.
    Defaults to Tavily/SearXNG if keys are present, falling back to DuckDuckGo.
    """

    name: str = "composite"

    def __init__(
        self,
        providers: Optional[List[BaseSearchProvider]] = None,
    ) -> None:
        if providers:
            self.providers = providers
        else:
            self.providers = []
            # Check optional API-based providers first
            tavily = TavilySearchProvider()
            if tavily.is_available:
                self.providers.append(tavily)

            searxng = SearXNGSearchProvider()
            if searxng.is_available:
                self.providers.append(searxng)

            # DuckDuckGo as reliable zero-config default
            self.providers.append(DuckDuckGoSearchProvider())

    async def search(self, query: str, max_results: int = 5) -> List[SearchResult]:
        for provider in self.providers:
            try:
                results = await provider.search(query, max_results=max_results)
                if results:
                    return results
            except Exception as e:
                logger.debug("Search provider '%s' failed: %s; trying next", provider.name, e)
        return []
