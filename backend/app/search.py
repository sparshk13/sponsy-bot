"""Tavily search client enforcing BUD-05 and SEC-18."""

import logging
import secrets
import time
from dataclasses import dataclass

import httpx

from app.config import settings

logger = logging.getLogger(__name__)


@dataclass
class SearchResult:
    url: str
    content: str
    title: str = ""


class TavilySearchClient:
    """Tavily search client with basic depth, 10s timeout, and bounded backoff (BUD-05, SEC-18)."""

    def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        if not settings.tavily_api_key:
            return []

        url = "https://api.tavily.com/search"
        payload = {
            "api_key": settings.tavily_api_key,
            "query": query,
            "search_depth": "basic",
            "max_results": max_results,
            "include_answer": False,
            "include_raw_content": False,
        }
        timeout = httpx.Timeout(10.0, connect=5.0)
        for attempt in range(3):
            try:
                with httpx.Client(timeout=timeout) as client:
                    resp = client.post(url, json=payload)
                    if resp.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                        delay = (2**attempt) + (secrets.randbelow(500) / 1000.0)
                        time.sleep(delay)
                        continue
                    resp.raise_for_status()
                    data = resp.json()
                    return [
                        SearchResult(
                            url=item.get("url", ""),
                            content=item.get("content", ""),
                            title=item.get("title", ""),
                        )
                        for item in data.get("results", [])
                    ]
            except httpx.HTTPError as exc:
                if attempt < 2:
                    delay = (2**attempt) + (secrets.randbelow(500) / 1000.0)
                    time.sleep(delay)
                    continue
                logger.warning("Tavily search failed after retries: %s", type(exc).__name__)
                raise
        return []


search_client = TavilySearchClient()
