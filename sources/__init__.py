"""News source registry and public exports."""

from sources.base import Article, NewsSource
from sources.google_news import GoogleNewsSource

SOURCE_REGISTRY: dict[str, type[NewsSource]] = {
    "google_news": GoogleNewsSource,
}


def get_source(name: str) -> NewsSource:
    """Instantiate a registered news source by its config key."""
    source_cls = SOURCE_REGISTRY.get(name)
    if source_cls is None:
        available = ", ".join(sorted(SOURCE_REGISTRY))
        raise ValueError(f"Unknown news source '{name}'. Available sources: {available}")
    return source_cls()


__all__ = ["Article", "NewsSource", "GoogleNewsSource", "SOURCE_REGISTRY", "get_source"]
