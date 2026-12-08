"""
Webpage Content Extractor for Astra 2.0.

Provides pure Python HTML parsing, advertisement and boilerplate stripping,
and readable text extraction without binary C-extension dependencies.
"""

from __future__ import annotations

import asyncio
from html import unescape
from html.parser import HTMLParser
import logging
import re
from typing import Any, Dict, Optional, Tuple
import urllib.parse

import httpx

logger = logging.getLogger("astra.research.extractor")

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36 (Astra AI Assistant)"
)


class CleanArticleExtractor(HTMLParser):
    """
    Standard library HTMLParser that strips scripts, styles, navigations,
    footers, and boilerplate, returning clean readable text and page title.
    """

    SKIP_TAGS = {
        "script", "style", "nav", "header", "footer", "aside",
        "noscript", "svg", "iframe", "form", "button", "select"
    }

    BLOCK_TAGS = {
        "p", "h1", "h2", "h3", "h4", "h5", "h6",
        "li", "div", "br", "tr", "section", "article"
    }

    def __init__(self) -> None:
        super().__init__()
        self.current_skip = 0
        self.pieces: list[str] = []
        self.title_pieces: list[str] = []
        self.in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if t == "title":
            self.in_title = True
        elif t in self.SKIP_TAGS:
            self.current_skip += 1
        elif t in self.BLOCK_TAGS:
            self.pieces.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "title":
            self.in_title = False
        elif t in self.SKIP_TAGS and self.current_skip > 0:
            self.current_skip -= 1
        elif t in self.BLOCK_TAGS:
            self.pieces.append("\n")

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title_pieces.append(data)
        elif self.current_skip == 0:
            self.pieces.append(data)

    def extract(self) -> Tuple[str, str]:
        """Returns (page_title, clean_body_text)."""
        raw_title = " ".join("".join(self.title_pieces).split())
        title = unescape(raw_title)

        raw_body = "".join(self.pieces)
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw_body.splitlines()]
        clean_lines = [unescape(line) for line in lines if line]
        body = "\n".join(clean_lines)
        body = re.sub(r"\n{3,}", "\n\n", body)

        return title, body.strip()


def extract_text_from_html(html_content: str) -> Tuple[str, str]:
    """Helper to extract title and text from raw HTML string."""
    parser = CleanArticleExtractor()
    try:
        parser.feed(html_content)
        return parser.extract()
    except Exception as e:
        logger.debug("HTML extraction parse error: %s", e)
        # Fallback regex strip
        text = re.sub(r"<[^>]+>", " ", html_content)
        return "", re.sub(r"\s+", " ", text).strip()


async def fetch_webpage(
    url: str,
    timeout: float = 10.0,
    max_length: int = 5000,
    headers: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """
    Asynchronously fetches a URL and extracts clean readable text.
    Enforces timeout, redirects, and content truncation.
    """
    clean_url = url.strip()
    if not clean_url.startswith(("http://", "https://")):
        clean_url = f"https://{clean_url}"

    req_headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept": "text/html,application/xhtml+xml"}
    if headers:
        req_headers.update(headers)

    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            resp = await client.get(clean_url, headers=req_headers)
            resp.raise_for_status()

            content_type = resp.headers.get("content-type", "").lower()
            if "text" not in content_type and "html" not in content_type and "json" not in content_type:
                return {
                    "status": "skipped",
                    "url": clean_url,
                    "title": "",
                    "content": f"Non-text content type: {content_type}",
                }

            html = resp.text
            title, text = extract_text_from_html(html)

            # Truncate content to max_length to protect LLM context windows
            truncated = text[:max_length]
            if len(text) > max_length:
                truncated += f"\n... [Truncated {len(text) - max_length} characters]"

            return {
                "status": "success",
                "url": str(resp.url),
                "title": title or clean_url,
                "content": truncated,
                "raw_length": len(text),
            }

    except httpx.HTTPStatusError as e:
        logger.debug("HTTP status error fetching %s: %s", clean_url, e)
        return {"status": "error", "url": clean_url, "message": f"HTTP {e.response.status_code}: {e.response.reason_phrase}"}
    except Exception as e:
        logger.debug("Error fetching webpage %s: %s", clean_url, e)
        return {"status": "error", "url": clean_url, "message": str(e)}
