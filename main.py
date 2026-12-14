"""Orchestrator for fetching O&M news/tenders, deduplicating, and sending the daily digest."""

import argparse
from datetime import datetime, timezone
import inspect
import json
import logging
from pathlib import Path
import re
import sys

from dotenv import load_dotenv

from emailer import build_email_html, build_subject, get_ist_now, send_email
from sources import get_source
from sources.base import Article, NewsSource

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

_PREVIEW_FILENAME = "preview.html"


def _normalize_title(title: str) -> str:
    """Normalize a headline by lowercasing and stripping punctuation and extra whitespace."""
    cleaned = re.sub(r"[^\w\s]", " ", title.lower())
    return " ".join(cleaned.split())


def _normalize_url(url: str) -> str:
    """Normalize a URL for duplicate detection."""
    return url.strip().rstrip("/")


def deduplicate_and_sort(articles: list[Article]) -> list[Article]:
    """Sort articles by most recent first and deduplicate by normalized title and URL."""
    epoch_utc = datetime.min.replace(tzinfo=timezone.utc)
    sorted_articles = sorted(
        articles,
        key=lambda item: item.published or epoch_utc,
        reverse=True,
    )

    seen_titles: set[str] = set()
    seen_urls: set[str] = set()
    unique_articles: list[Article] = []

    for article in sorted_articles:
        norm_title = _normalize_title(article.title)
        norm_url = _normalize_url(article.link)

        if not norm_title or not norm_url:
            continue
        if norm_title in seen_titles or norm_url in seen_urls:
            continue

        seen_titles.add(norm_title)
        seen_urls.add(norm_url)
        unique_articles.append(article)

    return unique_articles


def load_config(config_path: Path) -> dict:
    """Load and validate configuration from JSON file."""
    if not config_path.exists():
        logger.error("Configuration file not found: %s", config_path)
        sys.exit(1)

    with config_path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _fetch_from_source(source: NewsSource, config: dict) -> list[Article]:
    """Invoke source.fetch while passing optional filter/feed config arguments if supported."""
    base_kwargs = {
        "keywords": config.get("keywords", []),
        "query_modifiers": config.get("query_modifiers", [""]),
        "lookback_hours": int(config.get("lookback_hours", 24)),
        "max_results": int(config.get("max_results_per_query", 10)),
    }
    optional_kwargs = {
        "sector_filters": config.get("sector_filters", []),
        "exclude_keywords": config.get("exclude_keywords", []),
        "rss_feeds": config.get("rss_feeds", []),
    }

    sig = inspect.signature(source.fetch)
    accepts_var_kw = any(
        param.kind == inspect.Parameter.VAR_KEYWORD for param in sig.parameters.values()
    )
    for key, value in optional_kwargs.items():
        if accepts_var_kw or key in sig.parameters:
            base_kwargs[key] = value

    return source.fetch(**base_kwargs)


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description="Monitor O&M news and tenders and send a daily email digest."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch articles, deduplicate, and write preview.html without sending an email.",
    )
    parser.add_argument(
        "--config",
        default="config.json",
        help="Path to JSON configuration file (default: config.json).",
    )
    return parser.parse_args()


def main() -> None:
    """Run the O&M and tender alert pipeline."""
    load_dotenv()
    args = parse_args()
    config = load_config(Path(args.config))

    enabled_sources: list[str] = config.get("enabled_sources", ["google_news"])

    raw_articles: list[Article] = []
    for source_name in enabled_sources:
        try:
            source = get_source(source_name)
        except ValueError as exc:
            logger.error("%s", exc)
            sys.exit(1)

        logger.info("Fetching articles from source: %s", source_name)
        fetched = _fetch_from_source(source, config)
        logger.info("Collected %d raw articles from %s", len(fetched), source_name)
        raw_articles.extend(fetched)

    articles = deduplicate_and_sort(raw_articles)
    logger.info(
        "Deduplicated %d raw articles down to %d unique articles",
        len(raw_articles),
        len(articles),
    )

    now_ist = get_ist_now()
    subject_prefix = config.get("email_subject_prefix", "Daily O&M & Tender Updates")
    subject = build_subject(subject_prefix, reference_time=now_ist)
    html_body = build_email_html(articles, subject_prefix, reference_time=now_ist)

    if args.dry_run:
        preview_path = Path(_PREVIEW_FILENAME)
        preview_path.write_text(html_body, encoding="utf-8")
        print("\n=== Dry Run Summary ===")
        print(f"Subject        : {subject}")
        print(f"Sources        : {', '.join(enabled_sources)}")
        print(f"Raw fetched    : {len(raw_articles)}")
        print(f"Unique articles: {len(articles)}")
        print(f"Preview saved  : {preview_path.resolve()}")
        if articles:
            print("\nTop headlines:")
            for idx, item in enumerate(articles[:10], start=1):
                print(f"  {idx}. [{item.matched_keyword}] {item.title} ({item.source})")
        return

    send_email(
        recipient_emails=config.get("recipient_emails", []),
        sender_email=config.get("sender_email", "O&M Alerts <onboarding@resend.dev>"),
        subject=subject,
        html_body=html_body,
    )


if __name__ == "__main__":
    main()
