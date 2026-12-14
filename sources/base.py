"""Abstract base classes and data models for news and tender sources."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional


@dataclass
class Article:
    """Standardized representation of a fetched news article or tender update."""

    title: str
    link: str
    source: str
    published: Optional[datetime]
    matched_keyword: str


class NewsSource(ABC):
    """Abstract base class that all news/tender source implementations must inherit."""

    @abstractmethod
    def fetch(
        self,
        keywords: list[str],
        query_modifiers: list[str],
        lookback_hours: int,
        max_results: int,
        sector_filters: Optional[list[str]] = None,
        exclude_keywords: Optional[list[str]] = None,
        rss_feeds: Optional[list[Any]] = None,
    ) -> list[Article]:
        """Fetch articles matching the given keywords, sector filters, and modifiers.

        Args:
            keywords: Primary search phrases (e.g., "O&M contract").
            query_modifiers: Additional qualifier clauses combined with each keyword.
            lookback_hours: Maximum age of articles to return, in hours.
            max_results: Maximum number of articles to collect per query/feed.
            sector_filters: Optional sector/model clauses required in search queries.
            exclude_keywords: Optional noise terms to exclude from results.
            rss_feeds: Optional list of direct RSS feed URLs or config objects.

        Returns:
            A list of standardized Article objects.
        """
        raise NotImplementedError
