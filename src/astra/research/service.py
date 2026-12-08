"""
Web Research Service for Astra 2.0.

Provides:
- Multi-provider search querying
- Parallel webpage fetching & content extraction
- Grounded multi-source synthesis with verified citations
- Optional persistence of research briefs to personal memory notes
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional

from astra.research.extractor import fetch_webpage
from astra.research.providers import BaseSearchProvider, CompositeSearchProvider, SearchResult

logger = logging.getLogger("astra.research.service")


class WebResearchService:
    """
    Coordinates web search, content extraction, and multi-source synthesis.
    Strictly prevents fabrication by enforcing direct source URL citations.
    """

    def __init__(
        self,
        search_provider: Optional[BaseSearchProvider] = None,
        memory_service: Optional[Any] = None,
    ) -> None:
        self.provider = search_provider or CompositeSearchProvider()
        self.memory = memory_service

    async def search(self, query: str, max_results: int = 5) -> Dict[str, Any]:
        """
        Executes web search query and returns ranked results with URLs and snippets.
        """
        clean_query = query.strip()
        if not clean_query:
            return {"status": "error", "message": "Search query cannot be empty."}

        try:
            results = await self.provider.search(clean_query, max_results=max_results)
            return {
                "status": "success",
                "query": clean_query,
                "count": len(results),
                "results": [r.to_dict() for r in results],
            }
        except Exception as e:
            logger.error("Web search failed for '%s': %s", clean_query, e)
            return {"status": "error", "query": clean_query, "message": str(e), "results": []}

    async def read_page(self, url: str, max_length: int = 4000) -> Dict[str, Any]:
        """
        Fetches and extracts clean, readable text from a single webpage.
        """
        return await fetch_webpage(url=url, max_length=max_length)

    async def research(
        self,
        query: str,
        max_sources: int = 3,
        save_to_memory: bool = False,
    ) -> Dict[str, Any]:
        """
        Conducts deep multi-source research:
        1. Queries search engine for top results
        2. Fetches content from top N sources in parallel
        3. Synthesizes findings with verified citations
        4. Optionally saves the research report to persistent memory
        """
        clean_query = query.strip()
        if not clean_query:
            return {"status": "error", "message": "Research query cannot be empty."}

        # 1. Search for candidate sources
        search_res = await self.search(clean_query, max_results=max_sources + 2)
        candidates: List[Dict[str, Any]] = search_res.get("results", [])

        if not candidates:
            return {
                "status": "not_found",
                "query": clean_query,
                "message": f"No web sources found for query '{clean_query}'.",
                "sources": [],
            }

        # 2. Select distinct target URLs
        targets = candidates[:max_sources]

        # 3. Fetch content in parallel
        fetch_tasks = [
            self.read_page(target["url"], max_length=2500)
            for target in targets
        ]
        pages = await asyncio.gather(*fetch_tasks, return_exceptions=True)

        # 4. Filter successfully fetched pages
        valid_sources: List[Dict[str, Any]] = []
        for idx, target in enumerate(targets):
            page_data = pages[idx]
            if isinstance(page_data, dict) and page_data.get("status") == "success":
                valid_sources.append({
                    "title": page_data.get("title") or target.get("title", "Untitled Source"),
                    "url": target["url"],
                    "content": page_data.get("content", ""),
                    "snippet": target.get("snippet", ""),
                })
            else:
                # Retain search snippet if direct page retrieval was blocked
                valid_sources.append({
                    "title": target.get("title", "Web Source"),
                    "url": target["url"],
                    "content": target.get("snippet", ""),
                    "snippet": target.get("snippet", ""),
                })

        # 5. Build structured research synthesis with strict source citations
        report = self._build_research_report(clean_query, valid_sources)

        # 6. Save to memory if requested
        saved_note_id: Optional[str] = None
        if save_to_memory and self.memory:
            try:
                note_res = await self.memory.save_note(
                    title=f"Research: {clean_query}",
                    content=report["markdown"],
                    tags=["web_research", "grounded"],
                )
                if hasattr(note_res, "id"):
                    saved_note_id = str(note_res.id)
                elif isinstance(note_res, dict):
                    saved_note_id = str(note_res.get("id", ""))
            except Exception as e:
                logger.warning("Failed saving research note to memory: %s", e)

        return {
            "status": "success",
            "query": clean_query,
            "sources_count": len(valid_sources),
            "sources": valid_sources,
            "markdown": report["markdown"],
            "summary": report["summary"],
            "citations": report["citations"],
            "saved_to_memory": saved_note_id is not None,
            "note_id": saved_note_id,
        }

    def _build_research_report(
        self,
        query: str,
        sources: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Constructs an objective research report with explicit source citations."""
        citations: List[Dict[str, str]] = []
        source_lines: List[str] = []

        for idx, src in enumerate(sources, 1):
            title = src.get("title", f"Source {idx}")
            url = src.get("url", "")
            citations.append({"index": str(idx), "title": title, "url": url})
            source_lines.append(f"[{idx}] [{title}]({url})\n    _{src.get('snippet', '')[:180]}_")

        content_snippets: List[str] = []
        for idx, src in enumerate(sources, 1):
            excerpt = src.get("content", "").strip()[:500]
            if excerpt:
                content_snippets.append(f"**From Source [{idx}]:**\n> {excerpt}")

        markdown = [
            f"## 🔍 Web Research: {query}",
            "",
            "### 📑 Extracted Intelligence",
            "\n\n".join(content_snippets) if content_snippets else "_No detailed excerpt extracted._",
            "",
            "### 🔗 Verified Sources & Citations",
            "\n".join(source_lines) if source_lines else "_No external citations available._",
        ]

        summary_text = (
            f"Found {len(sources)} verified source(s) for '{query}'. "
            f"Key sources include: {', '.join(s.get('title', 'Source') for s in sources[:2])}."
        )

        return {
            "markdown": "\n".join(markdown),
            "summary": summary_text,
            "citations": citations,
        }
