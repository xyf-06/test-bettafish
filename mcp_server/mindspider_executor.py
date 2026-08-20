"""Structured, side-effect-free command construction for MindSpider."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import List, Mapping, Optional, Tuple

from .crawl_contracts import ALLOWED_PLATFORMS, MAX_KEYWORDS, MAX_NOTES_PER_PLATFORM
from .error_codes import INVALID_QUERY_CONTRACT, InvalidCrawlRequest


_LOGIN_TYPES = frozenset({"cookie", "qrcode", "phone"})
_SAVE_OPTIONS = frozenset({"db", "sqlite", "postgresql"})


def _invalid(message: str) -> InvalidCrawlRequest:
    return InvalidCrawlRequest(INVALID_QUERY_CONTRACT, message)


def derive_search_keywords(contract, explicit_keywords=()) -> Tuple[str, ...]:
    """Build bounded crawl terms without consulting the original task prompt."""

    anchors = _dedupe_terms((contract.topic, *contract.topic_aliases))
    if explicit_keywords:
        anchored = []
        folded_anchors = tuple(anchor.casefold() for anchor in anchors)
        for keyword in _dedupe_terms(explicit_keywords):
            folded_keyword = keyword.casefold()
            if any(anchor in folded_keyword for anchor in folded_anchors):
                anchored.append(keyword)
        return tuple(anchored[:MAX_KEYWORDS])

    candidates = [contract.topic]
    candidates.extend(
        f"{contract.topic} {facet}" for facet in contract.facets if str(facet).strip()
    )
    candidates.extend(contract.topic_aliases)
    return _dedupe_terms(candidates)[:MAX_KEYWORDS]


def _dedupe_terms(values) -> Tuple[str, ...]:
    result = []
    seen = set()
    for value in values:
        term = " ".join(str(value or "").split())
        key = term.casefold()
        if term and key not in seen:
            seen.add(key)
            result.append(term)
    return tuple(result)


@dataclass(frozen=True)
class MindSpiderCommand:
    python_executable: Path
    media_crawler_root: Path
    platform: str
    keywords: Tuple[str, ...]
    login_type: str
    save_data_option: str
    max_notes: int
    headless: bool
    get_comments: bool
    allow_interactive_login: bool = False
    get_media: bool = False
    cookie: Optional[str] = None
    database_environment: Optional[Mapping[str, str]] = None

    def argv(self) -> List[str]:
        platform = str(self.platform or "").strip()
        if platform not in ALLOWED_PLATFORMS:
            raise _invalid(f"Unsupported platform: {platform}")
        keywords = tuple(str(value).strip() for value in self.keywords if str(value).strip())
        if not keywords or len(keywords) > MAX_KEYWORDS:
            raise _invalid(f"keywords must contain between 1 and {MAX_KEYWORDS} items")
        if any("," in value or len(value) > 200 for value in keywords):
            raise _invalid("keywords must not contain commas or exceed 200 characters")
        login_type = str(self.login_type or "").strip().lower()
        if login_type not in _LOGIN_TYPES:
            raise _invalid(f"Unsupported login type: {login_type}")
        save_option = str(self.save_data_option or "").strip().lower()
        if save_option not in _SAVE_OPTIONS:
            raise _invalid(f"Unsupported save data option: {save_option}")
        max_notes = int(self.max_notes)
        if not 1 <= max_notes <= MAX_NOTES_PER_PLATFORM:
            raise _invalid(
                f"max_notes must be between 1 and {MAX_NOTES_PER_PLATFORM}"
            )
        command = [
            str(self.python_executable),
            "structured_entry.py",
            "--platform",
            platform,
            "--lt",
            login_type,
            "--type",
            "search",
            "--keywords",
            ",".join(keywords),
            "--save_data_option",
            save_option,
            "--max_notes",
            str(max_notes),
            "--headless",
            str(bool(self.headless)).lower(),
            "--get_comment",
            str(bool(self.get_comments)).lower(),
            "--get_media",
            str(bool(self.get_media)).lower(),
        ]
        if login_type == "cookie":
            if not self.cookie:
                raise _invalid("cookie login requires a non-empty cookie value")
            command.extend(("--cookies", self.cookie))
        return command

    def child_environment(self) -> dict:
        allowed = {
            "MINDSPIDER_DB_HOST",
            "MINDSPIDER_DB_USER",
            "MINDSPIDER_DB_PASSWORD",
            "MINDSPIDER_DB_NAME",
            "MINDSPIDER_DB_PORT",
        }
        result = {
            key: str(value)
            for key, value in (self.database_environment or {}).items()
            if key in allowed and value is not None
        }
        result["MINDSPIDER_ALLOW_INTERACTIVE_LOGIN"] = (
            "true" if self.allow_interactive_login else "false"
        )
        return result


def redact_command(argv: List[str]) -> str:
    redacted = []
    hide_next = False
    for value in argv:
        if hide_next:
            redacted.append("<redacted>")
            hide_next = False
            continue
        redacted.append(str(value))
        if value == "--cookies":
            hide_next = True
    return " ".join(redacted)
