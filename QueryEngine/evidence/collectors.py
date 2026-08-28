from __future__ import annotations

from typing import Any
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup


def _platform_from_url(url: str) -> str:
    host = urlsplit(url).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    mappings = (
        ("weibo.com", "weibo"),
        ("douban.com", "douban"),
        ("bilibili.com", "bilibili"),
        ("zhihu.com", "zhihu"),
        ("xhslink.com", "xiaohongshu"),
        ("y.qq.com", "qq_music"),
        ("music.163.com", "netease_music"),
        ("music.apple.com", "apple_music"),
        ("kugou.com", "kugou"),
        ("kuwo.cn", "kuwo"),
    )
    for domain, platform in mappings:
        if host == domain or host.endswith(f".{domain}"):
            return platform
    return "web"


class OfficialSourceCollector:
    def __init__(self, agency: Any, allowed_domains: list[str], timeout: int = 20, session: Any | None = None):
        self.agency = agency
        self.allowed_domains = [
            domain
            for domain in (self._normalize_domain(item) for item in allowed_domains)
            if domain
        ]
        self.timeout = timeout
        self.session = session or requests.Session()

    def collect(self, query: str, max_results: int = 5) -> list[dict]:
        if not self.allowed_domains:
            return []
        response = self.agency.search_sources(query, max_results=max_results, include_domains=self.allowed_domains)
        rows: list[dict] = []
        for item in response.results:
            if not self._is_allowed_url(item.url):
                continue
            content = getattr(item, "content", "") or ""
            accessibility = "snippet_only"
            try:
                fetched = self._fetch_allowed_url(item.url)
                if fetched is None:
                    continue
                fetched.raise_for_status()
                visible_text = self._visible_text(getattr(fetched, "text", ""))
                if visible_text:
                    content = visible_text
                    accessibility = "full_text"
            except Exception:
                accessibility = "snippet_only"
            rows.append(self._row(item, query, content, accessibility))
        return rows

    def _fetch_allowed_url(self, url: str) -> Any | None:
        if not self.allowed_domains:
            return None
        current_url = url
        for _ in range(3):
            fetched = self.session.get(
                current_url,
                timeout=self.timeout,
                headers={"User-Agent": "BettaFish evidence collector"},
                allow_redirects=False,
            )
            final_url = getattr(fetched, "url", current_url)
            if not self._is_allowed_url(final_url):
                return None

            redirect_url = self._redirect_url(final_url, fetched)
            if redirect_url is None:
                return fetched
            if not self._is_allowed_url(redirect_url):
                return None
            current_url = redirect_url
        return None

    def _redirect_url(self, current_url: str, response: Any) -> str | None:
        status_code = getattr(response, "status_code", 0)
        headers = getattr(response, "headers", {}) or {}
        location = headers.get("Location") if hasattr(headers, "get") else None
        if not location or status_code < 300 or status_code >= 400:
            return None
        return urljoin(current_url, str(location))

    def _normalize_domain(self, domain: str) -> str:
        value = str(domain).strip().lower()
        if "://" in value:
            value = urlsplit(value).netloc
        value = value.split("/", 1)[0]
        if value.startswith("www."):
            value = value[4:]
        return value

    def _is_allowed_url(self, url: str) -> bool:
        if not isinstance(url, str) or not url.strip():
            return False
        try:
            host = urlsplit(url.strip()).netloc.lower()
        except ValueError:
            return False
        if not host:
            return False
        if host.startswith("www."):
            host = host[4:]
        return any(host == domain or host.endswith(f".{domain}") for domain in self.allowed_domains)

    def _visible_text(self, html: str) -> str:
        soup = BeautifulSoup(html, "html.parser")
        container = soup.find("main") or soup.body or soup
        return container.get_text(" ", strip=True)

    def _row(self, item: Any, query: str, content: str, accessibility: str) -> dict:
        score = getattr(item, "score", None)
        return {
            "source_type": "official",
            "platform": _platform_from_url(item.url),
            "url": item.url,
            "title": getattr(item, "title", ""),
            "published_date": getattr(item, "published_date", None),
            "content": content,
            "relevance": score,
            "accessibility": accessibility,
            "author_type": "official",
            "audience_class": "not_applicable",
            "metadata": {"query": query, "collector": "official_source", "score": score},
        }


class WebSearchCollector:
    def __init__(self, agency: Any, discussion_domains: dict[str, Any] | None = None):
        self.agency = agency
        self.discussion_domains = discussion_domains or {}

    def collect_media(self, query: str, max_results: int = 20) -> list[dict]:
        response = self.agency.basic_search_news(query, max_results=max_results)
        return [self._row(item, query, "media", "web", "media") for item in response.results]

    def collect_public_discussion(self, query: str, per_platform: int = 10) -> list[dict]:
        rows: list[dict] = []
        for platform, domains in self._discussion_rules():
            response = self.agency.search_sources(query, max_results=per_platform, include_domains=domains)
            rows.extend(self._row(item, query, "public_discussion", platform, "unknown") for item in response.results)
        return rows

    def _discussion_rules(self) -> list[tuple[str, list[str]]]:
        rules: list[tuple[str, list[str]]] = []
        for key, value in self.discussion_domains.items():
            if isinstance(value, (list, tuple, set)):
                rules.append((str(key), [str(item) for item in value]))
            elif "." in str(key):
                rules.append((str(value), [str(key)]))
            else:
                rules.append((str(key), [str(value)]))
        return rules

    def _row(self, item: Any, query: str, source_type: str, platform: str, author_type: str) -> dict:
        score = getattr(item, "score", None)
        collector = "public_discussion" if source_type == "public_discussion" else "media"
        return {
            "source_type": source_type,
            "platform": platform,
            "url": getattr(item, "url", ""),
            "title": getattr(item, "title", ""),
            "published_date": getattr(item, "published_date", None),
            "content": getattr(item, "content", "") or "",
            "relevance": score,
            "accessibility": "snippet_only",
            "author_type": author_type,
            "audience_class": "unknown" if source_type == "public_discussion" else "not_applicable",
            "metadata": {"query": query, "collector": collector, "score": score},
        }
