"""Google News RSS and specialized RSS implementation of the NewsSource interface."""

import calendar
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import html
import logging
import re
import time
from typing import Any, Optional
from urllib.parse import quote, urlparse

import feedparser
import requests

from sources.base import Article, NewsSource

logger = logging.getLogger(__name__)

_DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

_EDITIONS: tuple[tuple[str, str], ...] = (
    ("India", "https://news.google.com/rss/search?q={query}&hl=en-IN&gl=IN&ceid=IN:en"),
    ("Global", "https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en"),
)

_REQUEST_TIMEOUT_SECONDS = 15
_REQUEST_DELAY_SECONDS = 0.5
_MAX_GOOGLE_QUERY_WORDS = 32
_MAX_CONSECUTIVE_THROTTLES = 5
_THROTTLE_STATUS_CODES = {429, 503}
_HTML_TAG_RE = re.compile(r"<[^>]+>")

_JOB_URL_MARKERS = ("/jobs/", "/job/", "/green-jobs/", "/career", "/careers/")

# Direct domain expansions used alongside configured sector_filters to verify
# Google News headlines locally without letting unrelated full-text hits slip in.
_RENEWABLE_SIGNAL_TERMS = (
    "solar",
    "renewable",
    "renewable energy",
    "clean energy",
    "green energy",
    "green hydrogen",
    "energy storage",
    "battery storage",
    "bess",
    "photovoltaic",
    "pv",
    "wind power",
    "wind energy",
    "wind farm",
    "wind turbine",
    "offshore wind",
    "onshore wind",
    "rooftop solar",
    "floating solar",
    "hydropower",
    "geothermal",
)

_OPERATING_MODEL_ACRONYMS = ("PPP", "BOT", "BOOT", "HAM", "TOT", "PSU", "O&M")

_INFRA_MODEL_SUPPORT_TERMS = (
    "concession",
    "tender",
    "rfp",
    "rfq",
    "hybrid annuity",
    "public-private",
    "public private",
    "smart meter",
    "power plant",
    "substation",
    "grid",
    "transmission",
    "microgrid",
    "renewable",
    "solar",
    "storage",
    "energy",
    "electricity",
    "power project",
    "power purchase",
    "ppa",
    "cfd",
    "cfds",
    "tariff",
    "metro",
    "highway",
    "port",
    "water supply",
    "wastewater",
    "sewage",
    "stp",
)


def _count_query_words(query: str) -> int:
    """Count words in a Google News search query (excluding quote characters)."""
    return len(query.replace('"', "").split())


def _format_exclude_token(term: str) -> str:
    """Format a single exclude keyword using Google's minus operator."""
    cleaned = term.strip()
    if not cleaned:
        return ""
    if " " in cleaned and not (cleaned.startswith('"') and cleaned.endswith('"')):
        return f'-"{cleaned}"'
    return f"-{cleaned}"


def _build_query(
    keyword: str,
    sector_filter: str,
    modifier: str,
    exclude_keywords: list[str],
    lookback_hours: int,
    max_words: int = _MAX_GOOGLE_QUERY_WORDS,
) -> str:
    """Construct a compact Google News search query under Google's 32-word limit."""
    if lookback_hours >= 24 and lookback_hours % 24 == 0:
        when_clause = f"when:{lookback_hours // 24}d"
    else:
        when_clause = f"when:{max(1, lookback_hours)}h"

    core_parts = [f'"{keyword.strip()}"']
    if sector_filter.strip():
        core_parts.append(f"({sector_filter.strip()})")
    if modifier.strip():
        core_parts.append(f"({modifier.strip()})")

    accepted_excludes: list[str] = []
    for raw_term in exclude_keywords:
        token = _format_exclude_token(raw_term)
        if not token:
            continue
        candidate = " ".join([*core_parts, *accepted_excludes, token, when_clause])
        if _count_query_words(candidate) <= max_words:
            accepted_excludes.append(token)
        else:
            logger.debug(
                "Omitting exclude term '%s' to stay within %d-word Google query limit",
                raw_term,
                max_words,
            )

    query = " ".join([*core_parts, *accepted_excludes, when_clause])
    if _count_query_words(query) > max_words:
        logger.warning(
            "Query exceeds %d-word limit (%d words): %s",
            max_words,
            _count_query_words(query),
            query,
        )
    return query


def _parse_published(entry: dict) -> Optional[datetime]:
    """Parse an RSS entry's publication timestamp into a UTC-aware datetime."""
    published_parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if published_parsed:
        try:
            timestamp = calendar.timegm(published_parsed)
            return datetime.fromtimestamp(timestamp, tz=timezone.utc)
        except (TypeError, ValueError, OverflowError):
            pass

    raw_published = entry.get("published") or entry.get("updated")
    if raw_published:
        try:
            dt = parsedate_to_datetime(raw_published)
            if dt.tzinfo is None:
                return dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except (TypeError, ValueError):
            pass

    return None


def _extract_title_and_source(entry: dict, fallback_source: str = "Google News") -> tuple[str, str]:
    """Extract clean article title and publisher name from an RSS entry."""
    raw_title = html.unescape((entry.get("title") or "").strip())
    source_name = ""

    source_obj = entry.get("source")
    if isinstance(source_obj, dict):
        source_name = (source_obj.get("title") or "").strip()
    elif source_obj is not None:
        source_name = (getattr(source_obj, "title", "") or "").strip()

    if source_name:
        suffix = f" - {source_name}"
        if raw_title.endswith(suffix):
            raw_title = raw_title[: -len(suffix)].strip()
    elif fallback_source == "Google News" and " - " in raw_title:
        head, tail = raw_title.rsplit(" - ", 1)
        if head.strip() and tail.strip():
            raw_title = head.strip()
            source_name = tail.strip()

    return raw_title, source_name or fallback_source


def _clean_summary(entry: dict) -> str:
    """Extract plain text from an RSS entry's summary/description."""
    raw = entry.get("summary") or entry.get("description") or ""
    text = _HTML_TAG_RE.sub(" ", html.unescape(raw))
    return " ".join(text.split())


def _compile_term_pattern(term: str, allow_plural: bool = False) -> re.Pattern[str]:
    """Compile a boundary-aware regex; short all-caps terms require exact case and whitespace bounds."""
    cleaned = term.strip()
    if cleaned.isupper() and len(cleaned) <= 5:
        return re.compile(rf"(?:^|[\s(\[\"'/]){re.escape(cleaned)}(?:$|[\s)\]',.:;!?/])")

    suffix = "s?" if (allow_plural and cleaned.isalpha() and not cleaned.endswith("s")) else ""
    return re.compile(rf"(?:^|\W){re.escape(cleaned)}{suffix}(?:$|\W)", re.IGNORECASE)


def _matches_any(text: str, patterns: list[tuple[str, re.Pattern[str]]]) -> Optional[str]:
    """Return the first matching term string if any pattern matches the text."""
    for term, pattern in patterns:
        if pattern.search(text):
            return term
    return None


def _extract_sector_terms(sector_filters: list[str]) -> list[str]:
    """Extract individual terms and quoted phrases from boolean sector_filters clauses."""
    terms: list[str] = []
    seen: set[str] = set()
    for clause in sector_filters:
        for part in re.split(r"\s+OR\s+", clause):
            cleaned = part.strip().strip("()").strip('"').strip()
            if cleaned and cleaned.lower() not in seen:
                seen.add(cleaned.lower())
                terms.append(cleaned)
    return terms


def _build_sector_verifier(sector_filters: list[str]):
    """Build a predicate verifying a Google News headline matches configured sectors/models."""
    if not sector_filters:
        return lambda _title: True

    configured_terms = _extract_sector_terms(sector_filters)
    renewable_terms = list(
        dict.fromkeys([*_RENEWABLE_SIGNAL_TERMS, *(t for t in configured_terms if t.lower() in {"solar", "renewable energy", "energy storage"})])
    )
    renewable_patterns = [(t, _compile_term_pattern(t)) for t in renewable_terms]

    model_terms = list(
        dict.fromkeys([*_OPERATING_MODEL_ACRONYMS, *(t for t in configured_terms if t.isupper() and len(t) <= 5)])
    )
    model_patterns = [(t, _compile_term_pattern(t)) for t in model_terms]

    gov_terms = [t for t in configured_terms if t.lower() in {"government", "govt"}] or ["government"]
    gov_patterns = [(t, _compile_term_pattern(t)) for t in ("government", "govt", *gov_terms)]
    infra_patterns = [(t, _compile_term_pattern(t)) for t in _INFRA_MODEL_SUPPORT_TERMS]

    # Also allow any custom user-added sector terms not covered above (except bare 'wind' weather noise).
    covered_lower = {
        *(t.lower() for t in renewable_terms),
        *(t.lower() for t in model_terms),
        "government",
        "govt",
        "wind",
    }
    custom_patterns = [
        (t, _compile_term_pattern(t))
        for t in configured_terms
        if t.lower() not in covered_lower
    ]
    wind_exact_pattern = _compile_term_pattern("wind")

    def _is_relevant(title: str) -> bool:
        if _matches_any(title, renewable_patterns):
            return True
        if _matches_any(title, model_patterns):
            return True
        if custom_patterns and _matches_any(title, custom_patterns):
            return True
        if wind_exact_pattern.search(title) and _matches_any(title, infra_patterns):
            return True
        if _matches_any(title, gov_patterns) and _matches_any(title, infra_patterns):
            return True
        return False

    return _is_relevant


def _is_job_listing(entry: dict, link: str) -> bool:
    """Detect career/job-board RSS entries that should not appear in O&M news alerts."""
    lower_link = link.lower()
    if any(marker in lower_link for marker in _JOB_URL_MARKERS):
        return True
    for tag in entry.get("tags") or []:
        term = str(tag.get("term", "")).strip().lower()
        if "job" in term or "career" in term:
            return True
    return False


class GoogleNewsSource(NewsSource):
    """Fetches O&M updates from Google News RSS (India & Global) and specialized RSS feeds."""

    def __init__(self, request_delay: float = _REQUEST_DELAY_SECONDS) -> None:
        self._request_delay = request_delay
        self._session = requests.Session()
        self._session.headers.update(
            {
                "User-Agent": _DEFAULT_USER_AGENT,
                "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
            }
        )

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
        """Fetch matching articles from Google News editions and optional direct RSS feeds."""
        clean_keywords = [kw.strip() for kw in keywords if kw.strip()]
        modifiers = query_modifiers if query_modifiers else [""]
        sectors = [sf.strip() for sf in (sector_filters or []) if sf.strip()] or [""]
        excludes = [ex.strip() for ex in (exclude_keywords or []) if ex.strip()]
        exclude_patterns = [(term, _compile_term_pattern(term, allow_plural=True)) for term in excludes]
        is_sector_relevant = _build_sector_verifier([sf for sf in sectors if sf])

        cutoff = datetime.now(timezone.utc) - timedelta(hours=lookback_hours)
        articles: list[Article] = []
        request_count = 0
        consecutive_throttles = 0
        stop_google_news = False

        for keyword in clean_keywords:
            if stop_google_news:
                break
            for sector_filter in sectors:
                if stop_google_news:
                    break
                for modifier in modifiers:
                    if stop_google_news:
                        break
                    raw_query = _build_query(
                        keyword=keyword,
                        sector_filter=sector_filter,
                        modifier=modifier,
                        exclude_keywords=excludes,
                        lookback_hours=lookback_hours,
                    )
                    encoded_query = quote(raw_query, safe="")

                    for edition_name, url_template in _EDITIONS:
                        if request_count > 0 and self._request_delay > 0:
                            time.sleep(self._request_delay)
                        request_count += 1

                        url = url_template.format(query=encoded_query)
                        feed, throttled = self._fetch_feed(
                            url, f"Google News ({edition_name})", raw_query
                        )
                        if throttled:
                            consecutive_throttles += 1
                            if consecutive_throttles >= _MAX_CONSECUTIVE_THROTTLES:
                                logger.warning(
                                    "Google News rate-limiting detected (%d consecutive 429/503 responses); "
                                    "skipping remaining Google News queries.",
                                    consecutive_throttles,
                                )
                                stop_google_news = True
                                break
                            continue

                        consecutive_throttles = 0
                        if feed is None:
                            continue

                        for entry in feed.entries[:max_results]:
                            published = _parse_published(entry)
                            if published is not None and published < cutoff:
                                continue

                            title, source_name = _extract_title_and_source(entry)
                            link = (entry.get("link") or "").strip()
                            if not title or not link:
                                continue

                            if exclude_patterns and _matches_any(title, exclude_patterns):
                                continue
                            if not is_sector_relevant(title):
                                continue

                            articles.append(
                                Article(
                                    title=title,
                                    link=link,
                                    source=source_name,
                                    published=published,
                                    matched_keyword=keyword,
                                )
                            )

        if rss_feeds:
            rss_articles = self._fetch_specialized_feeds(
                rss_feeds=rss_feeds,
                keywords=clean_keywords,
                exclude_patterns=exclude_patterns,
                cutoff=cutoff,
                max_results=max_results,
                start_delay=request_count > 0,
            )
            articles.extend(rss_articles)

        return articles

    def _fetch_specialized_feeds(
        self,
        rss_feeds: list[Any],
        keywords: list[str],
        exclude_patterns: list[tuple[str, re.Pattern[str]]],
        cutoff: datetime,
        max_results: int,
        start_delay: bool,
    ) -> list[Article]:
        """Fetch direct renewable/energy RSS feeds and filter entries by configured keywords."""
        keyword_patterns = [(kw, _compile_term_pattern(kw)) for kw in keywords]
        collected: list[Article] = []

        for idx, feed_item in enumerate(rss_feeds):
            if isinstance(feed_item, dict):
                feed_url = str(feed_item.get("url", "")).strip()
                configured_name = str(feed_item.get("name", "")).strip()
            else:
                feed_url = str(feed_item).strip()
                configured_name = ""

            if not feed_url:
                continue

            if (start_delay or idx > 0) and self._request_delay > 0:
                time.sleep(self._request_delay)

            feed_label = configured_name or urlparse(feed_url).netloc or feed_url
            feed, _ = self._fetch_feed(feed_url, f"RSS ({feed_label})", feed_url)
            if feed is None:
                continue

            feed_title = (
                configured_name
                or (feed.feed.get("title") or "").strip()
                or urlparse(feed_url).netloc
                or "RSS Feed"
            )

            matched_count = 0
            for entry in feed.entries:
                if matched_count >= max_results:
                    break

                published = _parse_published(entry)
                if published is not None and published < cutoff:
                    continue

                title, source_name = _extract_title_and_source(entry, fallback_source=feed_title)
                link = (entry.get("link") or "").strip()
                if not title or not link or _is_job_listing(entry, link):
                    continue

                searchable_text = f"{title} {_clean_summary(entry)}".strip()
                if exclude_patterns and _matches_any(searchable_text, exclude_patterns):
                    continue

                matched_kw = _matches_any(searchable_text, keyword_patterns)
                if not matched_kw:
                    continue

                collected.append(
                    Article(
                        title=title,
                        link=link,
                        source=source_name,
                        published=published,
                        matched_keyword=matched_kw,
                    )
                )
                matched_count += 1

        return collected

    def _fetch_feed(
        self, url: str, source_label: str, context: str
    ) -> tuple[Optional[feedparser.FeedParserDict], bool]:
        """Request and parse an RSS feed URL. Returns (feed, was_throttled)."""
        for attempt in range(2):
            try:
                response = self._session.get(url, timeout=_REQUEST_TIMEOUT_SECONDS)
                if response.status_code == 429 and attempt == 0:
                    logger.debug("Rate limited (429) on %s; retrying after 2s", source_label)
                    time.sleep(2.0)
                    continue
                if response.status_code in _THROTTLE_STATUS_CODES:
                    logger.warning(
                        "HTTP %d throttle from %s for '%s'",
                        response.status_code,
                        source_label,
                        context,
                    )
                    return None, True
                response.raise_for_status()
                break
            except requests.Timeout:
                logger.warning("Timed out fetching %s for: %s", source_label, context)
                return None, False
            except requests.RequestException as exc:
                logger.warning("HTTP error fetching %s for '%s': %s", source_label, context, exc)
                return None, False
        else:
            return None, True

        feed = feedparser.parse(response.content)
        if getattr(feed, "bozo", False) and not feed.entries:
            logger.warning(
                "Malformed RSS feed from %s for '%s': %s",
                source_label,
                context,
                getattr(feed, "bozo_exception", "unknown parse error"),
            )
            return None, False

        return feed, False
