"""
Unit Tests for Web Research Module, Actuator & Reasoning Integration in Astra 2.0 (Phase 7).
"""

import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

from astra.actuators.research import ResearchActuator
from astra.brain.reasoning import ReasoningEngine
from astra.research.extractor import CleanArticleExtractor, extract_text_from_html, fetch_webpage
from astra.research.providers import DuckDuckGoSearchProvider, SearchResult
from astra.research.service import WebResearchService


class TestContentExtractor(unittest.TestCase):
    def test_clean_article_extractor(self):
        sample_html = """
        <!DOCTYPE html>
        <html>
        <head>
            <title>CachyOS Linux Features & Performance</title>
            <script>console.log('analytics');</script>
            <style>body { font-family: sans-serif; }</style>
        </head>
        <body>
            <nav><a href="/">Home</a> <a href="/docs">Docs</a></nav>
            <header><h1>Header Navigation</h1></header>
            <main>
                <h1>An Optimized Arch Distribution</h1>
                <p>CachyOS provides kernel optimizations including BORE and sched-ext schedulers.</p>
                <p>It also provides custom x86-64-v3 and v4 CPU microarchitecture packages.</p>
            </main>
            <aside>Related Links and ads</aside>
            <footer>Copyright 2026 CachyOS Team</footer>
        </body>
        </html>
        """
        title, text = extract_text_from_html(sample_html)
        self.assertEqual(title, "CachyOS Linux Features & Performance")
        self.assertIn("An Optimized Arch Distribution", text)
        self.assertIn("BORE and sched-ext", text)
        self.assertIn("x86-64-v3 and v4", text)

        # Confirm boilerplate was stripped
        self.assertNotIn("analytics", text)
        self.assertNotIn("font-family", text)
        self.assertNotIn("Header Navigation", text)
        self.assertNotIn("Related Links", text)
        self.assertNotIn("Copyright 2026", text)


class TestFetchWebpage(unittest.IsolatedAsyncioTestCase):
    async def test_fetch_webpage_success(self):
        fake_html = "<html><head><title>Test Page</title></head><body><p>Hello world content.</p></body></html>"
        mock_resp = MagicMock()
        mock_resp.text = fake_html
        mock_resp.url = "https://example.com/test"
        mock_resp.headers = {"content-type": "text/html; charset=utf-8"}
        mock_resp.raise_for_status = MagicMock()

        with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get:
            mock_get.return_value = mock_resp
            res = await fetch_webpage("https://example.com/test", max_length=100)

            self.assertEqual(res["status"], "success")
            self.assertEqual(res["title"], "Test Page")
            self.assertEqual(res["content"], "Hello world content.")

    async def test_fetch_webpage_truncation(self):
        long_content = "Word " * 200
        fake_html = f"<html><head><title>Long Page</title></head><body><p>{long_content}</p></body></html>"
        mock_resp = MagicMock()
        mock_resp.text = fake_html
        mock_resp.url = "https://example.com/long"
        mock_resp.headers = {"content-type": "text/html"}
        mock_resp.raise_for_status = MagicMock()

        with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get:
            mock_get.return_value = mock_resp
            res = await fetch_webpage("https://example.com/long", max_length=50)

            self.assertEqual(res["status"], "success")
            self.assertIn("[Truncated", res["content"])
            self.assertLessEqual(len(res["content"]), 120)

    async def test_fetch_webpage_error_handling(self):
        with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get:
            mock_get.side_effect = httpx.ConnectError("Connection refused")
            res = await fetch_webpage("https://invalid.example.com")

            self.assertEqual(res["status"], "error")
            self.assertIn("Connection refused", res["message"])


class TestDuckDuckGoProvider(unittest.TestCase):
    def test_parse_ddg_html_results(self):
        sample_ddg_html = """
        <div class="result results_links results_links_deep web-result ">
            <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwiki.cachyos.org%2Ffeatures&rut=123"><b>CachyOS</b> Features Guide</a>
            <a class="result__snippet" href="...">CachyOS is a Linux distribution based on Arch Linux with optimized packages.</a>
        </div>
        <div class="result results_links results_links_deep web-result ">
            <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fgithub.com%2Fcachyos&rut=456">CachyOS GitHub Org</a>
            <div class="result__snippet">Official repositories for CachyOS kernels, tools, and installer.</div>
        </div>
        """
        provider = DuckDuckGoSearchProvider()
        results = provider._parse_ddg_html(sample_ddg_html, max_results=5)

        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].title, "CachyOS Features Guide")
        self.assertEqual(results[0].url, "https://wiki.cachyos.org/features")
        self.assertIn("optimized packages", results[0].snippet)

        self.assertEqual(results[1].title, "CachyOS GitHub Org")
        self.assertEqual(results[1].url, "https://github.com/cachyos")
        self.assertIn("Official repositories", results[1].snippet)


class TestWebResearchService(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.mock_provider = MagicMock()
        self.mock_memory = MagicMock()
        self.mock_memory.save_note = AsyncMock(return_value={"status": "success", "id": "note_123"})
        self.service = WebResearchService(search_provider=self.mock_provider, memory_service=self.mock_memory)

    async def test_search_delegation(self):
        self.mock_provider.search = AsyncMock(
            return_value=[
                SearchResult(title="Pytest Docs", url="https://docs.pytest.org", snippet="Pytest framework", source="test"),
            ]
        )
        res = await self.service.search("pytest")
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["count"], 1)
        self.assertEqual(res["results"][0]["url"], "https://docs.pytest.org")

    async def test_research_flow_with_citations(self):
        self.mock_provider.search = AsyncMock(
            return_value=[
                SearchResult(title="Python 3.14 Features", url="https://docs.python.org/3.14", snippet="What's new in 3.14", source="ddg"),
                SearchResult(title="PEP 703 Free Threading", url="https://peps.python.org/pep-0703", snippet="GIL removal", source="ddg"),
            ]
        )

        with patch("astra.research.service.fetch_webpage", new_callable=AsyncMock) as mock_fetch:
            mock_fetch.side_effect = [
                {"status": "success", "title": "Python 3.14 What's New", "content": "Template strings and interpreter speedups.", "url": "https://docs.python.org/3.14"},
                {"status": "success", "title": "PEP 703 Free Threading", "content": "Making the global interpreter lock optional.", "url": "https://peps.python.org/pep-0703"},
            ]

            res = await self.service.research("Python 3.14 free threading", max_sources=2, save_to_memory=True)

            self.assertEqual(res["status"], "success")
            self.assertEqual(res["sources_count"], 2)
            self.assertEqual(len(res["citations"]), 2)

            # Check citations
            self.assertEqual(res["citations"][0]["url"], "https://docs.python.org/3.14")
            self.assertEqual(res["citations"][1]["url"], "https://peps.python.org/pep-0703")

            # Check markdown
            md = res["markdown"]
            self.assertIn("Python 3.14", md)
            self.assertIn("https://docs.python.org/3.14", md)
            self.assertIn("PEP 703", md)

            # Check memory note save
            self.assertTrue(res["saved_to_memory"])
            self.mock_memory.save_note.assert_called_once()


class TestResearchActuator(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.mock_service = MagicMock(spec=WebResearchService)
        self.mock_service.research = AsyncMock(return_value={"status": "success", "sources_count": 2})
        self.mock_service.search = AsyncMock(return_value={"status": "success", "count": 3})
        self.mock_service.read_page = AsyncMock(return_value={"status": "success", "title": "Test Title"})

        self.actuator = ResearchActuator(service=self.mock_service)

    async def test_actuator_actions(self):
        # research
        res1 = await self.actuator.execute("research", {"query": "Hyprland Wayland", "max_sources": 3})
        self.assertEqual(res1["status"], "success")
        self.mock_service.research.assert_called_with(query="Hyprland Wayland", max_sources=3, save_to_memory=False)

        # search
        res2 = await self.actuator.execute("search", {"query": "Linux Pipewire", "limit": 5})
        self.assertEqual(res2["status"], "success")
        self.mock_service.search.assert_called_with(query="Linux Pipewire", max_results=5)

        # read_page
        res3 = await self.actuator.execute("read_page", {"url": "https://wiki.archlinux.org"})
        self.assertEqual(res3["status"], "success")
        self.mock_service.read_page.assert_called_with(url="https://wiki.archlinux.org", max_length=4000)


class TestReasoningResearchSelection(unittest.TestCase):
    def setUp(self):
        self.engine = ReasoningEngine(llm_provider=MagicMock(), security_gateway=MagicMock())

    def test_research_tool_selection_queries(self):
        queries = [
            "search the web for CachyOS benchmarks",
            "web search latest kernel releases",
            "research Python asyncio best practices",
            "look up online what is sched-ext",
            "read article https://news.ycombinator.com",
            "fetch url https://github.com",
        ]
        for q in queries:
            tools = self.engine.select_tools_for_turn(q)
            self.assertIsNotNone(tools, f"Expected tool selection for: {q}")
            tool_names = [t["function"]["name"] for t in tools]
            self.assertIn("web_research", tool_names, f"Expected 'web_research' for '{q}'")


if __name__ == "__main__":
    unittest.main()
