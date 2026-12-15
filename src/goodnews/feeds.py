"""RSS-Feeds abrufen, säubern, nach Alter filtern und deduplizieren."""
from __future__ import annotations

import calendar
import hashlib
import html
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import feedparser
import requests

log = logging.getLogger(__name__)
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


@dataclass
class NewsItem:
    id: str
    source: str
    trust: str
    title: str
    summary: str
    url: str
    published: datetime

    def for_prompt(self) -> dict:
        return {
            "id": self.id,
            "source": self.source,
            "trust": self.trust,
            "published": self.published.strftime("%Y-%m-%d"),
            "title": self.title,
            "summary": self.summary,
        }


_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def _clean(text: str, limit: int = 700) -> str:
    text = html.unescape(_TAG.sub(" ", text or ""))
    text = _WS.sub(" ", text).strip()
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "…"


def _published(entry) -> datetime | None:
    for key in ("published_parsed", "updated_parsed", "created_parsed"):
        value = entry.get(key)
        if value:
            return datetime.fromtimestamp(calendar.timegm(value), tz=timezone.utc)
    return None


def _norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", title.lower())[:60]


def fetch_feeds(feeds: list[dict], max_age_days: int, seen_urls: set[str]) -> list[NewsItem]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)
    items: list[NewsItem] = []
    seen_titles: set[str] = set()

    for feed in feeds:
        try:
            resp = requests.get(feed["url"], headers={"User-Agent": UA}, timeout=20)
            resp.raise_for_status()
            parsed = feedparser.parse(resp.content)
        except Exception as exc:  # ein kaputter Feed darf den Lauf nicht stoppen
            log.warning("Feed %s übersprungen: %s", feed["name"], exc)
            continue

        count = 0
        for entry in parsed.entries[: feed.get("max_entries", 40)]:
            url = (entry.get("link") or "").strip()
            pub = _published(entry)
            title = _clean(entry.get("title", ""), 200)
            if not url or not title or url in seen_urls or pub is None or pub < cutoff:
                continue
            key = _norm_title(title)
            if key in seen_titles:
                continue
            seen_titles.add(key)
            summary = _clean(entry.get("summary") or entry.get("description") or "")
            items.append(
                NewsItem(
                    id=hashlib.sha1(url.encode()).hexdigest()[:8],
                    source=feed["name"],
                    trust=feed.get("trust", "primary"),
                    title=title,
                    summary=summary,
                    url=url,
                    published=pub,
                )
            )
            count += 1
        log.info("Feed %-28s %3d neue Einträge", feed["name"], count)

    return _interleave(items)


def _interleave(items: list[NewsItem]) -> list[NewsItem]:
    """Abwechselnd aus jedem Feed nehmen (jeweils neueste zuerst).

    So füllt ein großer Feed wie ORF News nicht alle Plätze, wenn die Kandidaten
    später auf max_candidates gekürzt werden.
    """
    by_source: dict[str, list[NewsItem]] = {}
    for it in sorted(items, key=lambda i: i.published, reverse=True):
        by_source.setdefault(it.source, []).append(it)
    queues = list(by_source.values())
    result: list[NewsItem] = []
    while any(queues):
        for q in queues:
            if q:
                result.append(q.pop(0))
    return result
