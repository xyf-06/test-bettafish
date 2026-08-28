from __future__ import annotations

import hashlib
import re
from dataclasses import replace
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .models import EvidenceRecord


class EvidenceNormalizer:
    TRACKING_PARAMS = {"spm", "from", "share_source"}
    DISCUSSION_PLATFORMS = {"weibo", "douban", "bilibili", "zhihu", "xiaohongshu"}
    MARKETING_MARKERS = (
        "marketing",
        "sponsored",
        "preorder",
        "pre-order",
        "buy now",
        "purchase",
        "官方",
        "工作室",
        "新歌上线",
        "预售",
        "购买",
        "转发抽奖",
    )
    FAN_MARKERS = (
        "fan club",
        "stream this now",
        "support mission",
        "fanbase",
        "后援",
        "超话",
        "打榜",
        "应援",
        "粉丝",
    )

    def __init__(self, job_id: str):
        self.job_id = job_id

    def normalize_content(self, content: str) -> str:
        return re.sub(r"\s+", " ", content).strip()

    def canonicalize_url(self, url: str) -> str:
        parts = urlsplit(url.strip())
        filtered = []
        for key, value in parse_qsl(parts.query, keep_blank_values=True):
            lowered = key.lower()
            if lowered.startswith("utm_") or lowered in self.TRACKING_PARAMS:
                continue
            filtered.append((key, value))
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(filtered), ""))

    def platform_for_url(self, url: str) -> str:
        host = urlsplit(url).netloc.lower()
        if host.startswith("www."):
            host = host[4:]
        mappings = (
            ("weibo.com", "weibo"),
            ("douban.com", "douban"),
            ("bilibili.com", "bilibili"),
            ("zhihu.com", "zhihu"),
            ("xhslink.com", "xiaohongshu"),
            ("xiaohongshu.com", "xiaohongshu"),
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

    def classify_audience(self, row: dict, content: str) -> tuple[str, str]:
        source_type = str(row.get("source_type", "")).lower()
        if source_type == "official":
            return "not_applicable", str(row.get("author_type") or "official")
        if source_type == "media":
            return "not_applicable", str(row.get("author_type") or "media")
        if source_type != "public_discussion":
            return str(row.get("audience_class") or "unknown"), str(row.get("author_type") or "unknown")

        searchable = content.lower()
        has_fan_marker = self._has_marker(searchable, self.FAN_MARKERS)
        has_marketing_marker = self._has_marker(searchable, self.MARKETING_MARKERS)
        if has_fan_marker and has_marketing_marker:
            return "unknown", "unknown"
        if has_fan_marker:
            return "fan", "unknown"
        if has_marketing_marker:
            return "marketing", "marketing"

        platform = str(row.get("platform") or self.platform_for_url(str(row.get("url", ""))))
        if (
            platform in self.DISCUSSION_PLATFORMS
            and str(row.get("accessibility", "snippet_only")) == "full_text"
            and len(content) >= 10
        ):
            return "general_public", "natural_user"
        return "unknown", "unknown"

    def _has_marker(self, searchable: str, markers: tuple[str, ...]) -> bool:
        for marker in markers:
            candidate = marker.lower()
            if candidate.isascii() and any(char.isalnum() for char in candidate):
                if re.search(rf"(?<![a-z0-9]){re.escape(candidate)}(?![a-z0-9])", searchable):
                    return True
            elif candidate in searchable:
                return True
        return False

    def normalize_many(self, rows: list[dict]) -> list[EvidenceRecord]:
        seen_urls: set[tuple[str, str]] = set()
        seen_content: dict[str, int] = {}
        records: list[EvidenceRecord] = []
        for row in rows:
            raw_content = row.get("content")
            if raw_content is None:
                continue
            content = self.normalize_content(str(raw_content))
            if not content:
                continue
            canonical_url = self.canonicalize_url(str(row.get("url", "")))
            digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
            if (canonical_url, digest) in seen_urls or digest in seen_content:
                existing_index = seen_content.get(digest)
                if existing_index is not None:
                    existing = records[existing_index]
                    merged_metadata = dict(existing.metadata or {})
                    section_ids = list(merged_metadata.get("section_ids") or [])
                    for section_id in (
                        merged_metadata.get("section_id"),
                        (row.get("metadata") or {}).get("section_id"),
                    ):
                        if section_id and section_id not in section_ids:
                            section_ids.append(section_id)
                    if section_ids:
                        merged_metadata["section_ids"] = section_ids
                        records[existing_index] = replace(existing, metadata=merged_metadata)
                continue
            seen_urls.add((canonical_url, digest))
            seen_content[digest] = len(records)

            audience_class, author_type = self.classify_audience(row, content)
            evidence_digest = hashlib.sha256(
                f"{self.job_id}\n{canonical_url}\n{content}".encode("utf-8")
            ).hexdigest()[:12]
            records.append(
                EvidenceRecord(
                    evidence_id=f"ev_{evidence_digest}",
                    job_id=self.job_id,
                    source_type=str(row["source_type"]),
                    platform=str(row.get("platform") or self.platform_for_url(canonical_url)),
                    url=str(row.get("url", "")),
                    canonical_url=canonical_url,
                    title=str(row.get("title", "")),
                    published_at=row.get("published_at") or row.get("published_date"),
                    collected_at=str(row.get("collected_at") or datetime.now(timezone.utc).isoformat()),
                    content=content,
                    content_hash=f"sha256:{digest}",
                    relevance=row.get("relevance") if row.get("relevance") is not None else row.get("score"),
                    accessibility=str(row.get("accessibility", "snippet_only")),
                    author_type=author_type,
                    audience_class=audience_class,
                    metadata=dict(row.get("metadata") or {}),
                )
            )
        return records
