"""Realtime MindSpider prefetch adapter for InsightEngine.

This module never reads previous Insight reports or state files. It derives a
small query-anchored keyword set and passes those keywords directly to
MindSpider so the crawler does not fall back to old `daily_topics` rows.
"""

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from .query_contract import QueryContract


class RealtimePrefetchError(RuntimeError):
    """Raised when realtime prefetch is required but did not produce usable data."""


def _hidden_subprocess_kwargs() -> Dict[str, Any]:
    """Return subprocess options that prevent transient console windows on Windows."""
    if os.name != "nt":
        return {}

    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = 0
    return {
        "creationflags": subprocess.CREATE_NO_WINDOW,
        "startupinfo": startupinfo,
    }


def _dedupe(values: Iterable[str]) -> List[str]:
    result: List[str] = []
    for value in values:
        text = str(value).strip()
        if text and text not in result:
            result.append(text)
    return result


def _compact_spaces(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip(" ：:，,。.；;、")


def _extract_quoted_phrases(text: str) -> List[str]:
    phrases: List[str] = []
    for pattern in (r"“([^”]{2,80})”", r'"([^"]{2,80})"', r"'([^']{2,80})'"):
        phrases.extend(match.group(1).strip() for match in re.finditer(pattern, text))
    return _dedupe(phrases)


def _derive_topic_anchors(query: str) -> List[str]:
    """Extract short topic anchors from a natural-language research prompt."""
    anchors: List[str] = []
    text = _compact_spaces(query)

    for phrase in _extract_quoted_phrases(query):
        cleaned = _compact_spaces(
            re.sub(
                r"^(分析|研究|搜索|请分析|请研究|关于)",
                "",
                phrase,
            )
        )
        cleaned = re.sub(r"(最近新出产品的内容和大众反映情况|大众反映情况|舆情情况|情况)$", "", cleaned)
        cleaned = re.sub(r"(最近新出产品|最近新品|新出产品|内容)$", "", cleaned)
        cleaned = _compact_spaces(cleaned)
        if 2 <= len(cleaned) <= 30:
            anchors.append(cleaned)

    anchors.extend(re.findall(r"詹记(?:宫廷桃酥|桃酥|糕点|食品)?", query))
    anchors.extend(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]{2,12}(?:台风|手机|汽车|新品)", query))

    if not anchors:
        first_content_line = next(
            (
                _compact_spaces(line)
                for line in query.splitlines()
                if _compact_spaces(line)
                and not re.match(r"^(\d+[.、]|[-*]|执行流程|主题边界|报告要求|约束)", _compact_spaces(line))
            ),
            "",
        )
        if first_content_line:
            anchors.append(first_content_line[:30])

    return _dedupe(anchor for anchor in anchors if 2 <= len(anchor) <= 30)


def build_realtime_keywords(
    query: str,
    max_keywords: int = 10,
    *,
    facets: Iterable[str] = (),
    topic_aliases: Iterable[str] = (),
    query_contract: Optional[QueryContract] = None,
) -> List[str]:
    """Build explicit crawl keywords anchored to the topic and contract facets.

    When a contract supplies facets, use only those facet expansions.  The
    legacy generic expansions remain for callers that do not provide facets.
    """
    query = (query or "").strip()
    if query_contract is not None and not isinstance(query_contract, QueryContract):
        raise ValueError("query_contract must be a QueryContract")
    if not query and query_contract is None:
        return []

    contract = query_contract or QueryContract.from_query(query)
    topic = contract.topic or _compact_spaces(query)[:30]
    anchors = _dedupe([topic, *(topic_aliases or ()), *contract.topic_aliases])
    brand_anchors = [anchor for anchor in anchors if anchor.startswith("詹记")]

    normalized_facets = _dedupe(
        _compact_spaces(facet)
        for facet in (facets or contract.facets or ())
        if _compact_spaces(facet)
    )
    candidates = [topic]
    if normalized_facets:
        candidates.extend(anchors[1:4])
        facet_priority = ("新品", "上新", "评价", "反馈", "价格", "口味")
        prioritized_facets = _dedupe(
            [
                *(facet for facet in facet_priority if facet in normalized_facets),
                *normalized_facets,
            ]
        )
        candidates.extend(f"{topic} {facet}" for facet in prioritized_facets[:3])
        if len(anchors) > 1 and prioritized_facets:
            candidates.append(f"{anchors[1]} {prioritized_facets[0]}")
        candidates.extend(f"{topic} {facet}" for facet in prioritized_facets[3:])
        for alias in anchors[2:3]:
            candidates.extend(f"{alias} {facet}" for facet in prioritized_facets[:2])
    elif "台风" in topic:
        candidates.extend(
            [
                f"{topic} 预警",
                f"{topic} 防汛防台",
                f"{topic} 暴雨",
                f"{topic} 大风",
                f"{topic} 停运",
            ]
        )
    else:
        candidates.extend(
            [
                f"{topic} 最新",
                f"{topic} 舆情",
                f"{topic} 微博",
                f"{topic} 现场",
            ]
        )
    if brand_anchors and not normalized_facets:
        primary_brand = brand_anchors[0]
        candidates = [
            f"{primary_brand} 新品",
            f"{primary_brand} 上新",
            f"{primary_brand} 新口味",
            f"{primary_brand} 试吃",
            f"{primary_brand} 评价",
            f"{primary_brand} 价格",
            f"{primary_brand} 排队",
        ]
        for brand in brand_anchors[1:]:
            candidates.append(f"{brand} 新品")

    if "上海" in topic and "台风" in topic:
        candidates.append("上海 台风")

    # Explicit aliases are crawl anchors, so keep them ahead of generic
    # expansions even when the contract does not include facets.
    candidates = [topic, *anchors[1:4], *candidates]

    try:
        limit = int(max_keywords)
    except (TypeError, ValueError):
        limit = 10
    limit = max(1, limit)
    clean_candidates = [
        _compact_spaces(candidate)
        for candidate in candidates
        if "\n" not in str(candidate)
        and (query_contract is not None or len(_compact_spaces(candidate)) <= 30)
    ]
    return _dedupe(clean_candidates)[:limit]


def parse_platforms(platforms: Any) -> List[str]:
    if isinstance(platforms, str):
        raw = platforms.replace("，", ",").split(",")
    elif isinstance(platforms, (list, tuple, set)):
        raw = list(platforms)
    else:
        raw = []
    return _dedupe(raw)


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}


def _decode_process_stream(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value or ""


def _parse_last_json_object(stdout: str) -> Optional[Dict[str, Any]]:
    for line in reversed([line.strip() for line in (stdout or "").splitlines() if line.strip()]):
        if not (line.startswith("{") and line.endswith("}")):
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def _extract_platform_window(parsed: Optional[Dict[str, Any]], platform: str) -> Optional[Dict[str, str]]:
    """Extract the child crawler's precise window for one platform."""
    if not isinstance(parsed, dict):
        return None
    crawl_results = parsed.get("crawl_results")
    if not isinstance(crawl_results, dict):
        return None

    candidates = []
    platform_summary = crawl_results.get("platform_summary")
    if isinstance(platform_summary, dict):
        candidates.append(platform_summary.get(platform))

    keyword_results = crawl_results.get("keyword_results")
    if isinstance(keyword_results, dict):
        for keyword_result in keyword_results.values():
            if isinstance(keyword_result, dict):
                candidates.append(keyword_result.get(platform))

    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        started_at = candidate.get("start_time") or candidate.get("crawl_started_at")
        finished_at = candidate.get("end_time") or candidate.get("crawl_finished_at")
        if started_at and finished_at:
            return {
                "crawl_started_at": str(started_at),
                "crawl_finished_at": str(finished_at),
            }
    return None


@dataclass
class MindSpiderPrefetchConfig:
    platforms: List[str]
    max_notes_per_platform: int
    login_type: str
    timeout_sec: int
    project_root: Path
    max_keywords: int = 10
    allow_interactive_login: bool = False


def run_mindspider_prefetch(
    query: str,
    config: MindSpiderPrefetchConfig,
    facets: Iterable[str] = (),
    topic_aliases: Iterable[str] = (),
    query_contract: Optional[QueryContract] = None,
) -> Dict[str, Any]:
    """Run MindSpider with explicit keywords and return operational metadata.

    Platforms are executed independently so a slow/hung platform does not
    prevent later platforms from being crawled.
    """
    started_at = datetime.now()
    keywords = build_realtime_keywords(
        query,
        max_keywords=config.max_keywords,
        facets=facets,
        topic_aliases=topic_aliases,
        query_contract=query_contract,
    )
    platforms = list(config.platforms or [])
    metadata: Dict[str, Any] = {
        "enabled": True,
        "query": query,
        "keywords": keywords,
        "platforms": platforms,
        "started_at": started_at.isoformat(timespec="milliseconds"),
        "fresh_start_date": started_at.date().isoformat(),
        "fresh_end_date": started_at.date().isoformat(),
        "success": False,
    }
    if not keywords:
        metadata["error"] = "empty query"
        metadata["finished_at"] = datetime.now().isoformat(timespec="milliseconds")
        return metadata

    if not platforms:
        metadata["error"] = "empty platforms"
        metadata["finished_at"] = datetime.now().isoformat(timespec="milliseconds")
        return metadata

    login_type = str(config.login_type or "").strip().lower()
    if login_type not in {"cookie", "qrcode", "phone"}:
        metadata["error"] = (
            "Realtime MindSpider prefetch login_type must be one of: cookie, qrcode, phone."
        )
        metadata["finished_at"] = datetime.now().isoformat(timespec="milliseconds")
        return metadata

    crawler_root = config.project_root / "MindSpider" / "DeepSentimentCrawling"
    script = crawler_root / "main.py"
    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUTF8", "1")
    timeout_sec = max(1, int(config.timeout_sec))

    platform_results: Dict[str, Dict[str, Any]] = {}
    platform_windows: Dict[str, Dict[str, str]] = {}
    successful_platforms: List[str] = []
    failed_platforms: List[str] = []
    stdout_parts: List[str] = []
    stderr_parts: List[str] = []
    aggregate_crawl_results: Dict[str, Any] = {
        "total_keywords": len(keywords),
        "total_platforms": len(platforms),
        "total_tasks": 0,
        "successful_tasks": 0,
        "failed_tasks": 0,
        "total_notes": 0,
        "total_comments": 0,
        "historical_hits": {
            "total_notes": 0,
            "total_comments": 0,
            "platform_summary": {},
        },
    }

    def _int_or_zero(value: Any) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0

    for platform in platforms:
        cmd = [
            sys.executable,
            str(script),
            "--keywords",
            *keywords,
            "--platforms",
            platform,
            "--max-notes",
            str(config.max_notes_per_platform),
            "--login-type",
            login_type,
        ]
        if config.allow_interactive_login or login_type in {"qrcode", "phone"}:
            cmd.append("--allow-interactive-login")

        try:
            proc = subprocess.run(
                cmd,
                cwd=str(crawler_root),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_sec,
                **_hidden_subprocess_kwargs(),
            )
        except subprocess.TimeoutExpired as exc:
            stdout = _decode_process_stream(exc.stdout if exc.stdout is not None else exc.output)
            stderr = _decode_process_stream(exc.stderr)
            platform_results[platform] = {
                "returncode": None,
                "timed_out": True,
                "timeout_sec": timeout_sec,
                "stdout_tail": stdout[-4000:],
                "stderr_tail": stderr[-4000:],
                "error": f"MindSpider realtime prefetch timed out after {timeout_sec} seconds",
                "success": False,
            }
            failed_platforms.append(platform)
            stdout_parts.append(stdout)
            stderr_parts.append(stderr)
            continue

        parsed = _parse_last_json_object(proc.stdout)
        platform_success = proc.returncode == 0
        if isinstance(parsed, dict):
            platform_success = platform_success and bool(parsed.get("success", True))
            crawl_results = parsed.get("crawl_results")
            if isinstance(crawl_results, dict):
                for key in (
                    "total_tasks",
                    "successful_tasks",
                    "failed_tasks",
                    "total_notes",
                    "total_comments",
                ):
                    value = crawl_results.get(key, 0)
                    if isinstance(value, (int, float)):
                        aggregate_crawl_results[key] += int(value)
                historical_hits = crawl_results.get("historical_hits")
                if isinstance(historical_hits, dict):
                    aggregate_historical = aggregate_crawl_results["historical_hits"]
                    aggregate_historical["total_notes"] += _int_or_zero(
                        historical_hits.get(
                            "total_notes",
                            historical_hits.get("notes_count", 0),
                        )
                    )
                    aggregate_historical["total_comments"] += _int_or_zero(
                        historical_hits.get(
                            "total_comments",
                            historical_hits.get("comments_count", 0),
                        )
                    )
                    platform_summary = historical_hits.get("platform_summary")
                    if isinstance(platform_summary, dict):
                        aggregate_historical["platform_summary"].update(platform_summary)

        platform_result = {
            "returncode": proc.returncode,
            "stdout_tail": proc.stdout[-4000:],
            "stderr_tail": proc.stderr[-4000:],
            "success": platform_success,
        }
        if parsed is not None:
            platform_result["crawler_result"] = parsed
        if platform_success:
            platform_window = _extract_platform_window(parsed, platform)
            if platform_window is None:
                platform_success = False
                platform_result["success"] = False
                platform_result["error"] = (
                    "MindSpider realtime prefetch returned no precise platform window"
                )
            else:
                platform_result["crawl_window"] = platform_window
                platform_windows[platform] = platform_window
        platform_results[platform] = platform_result
        if platform_success:
            successful_platforms.append(platform)
        else:
            failed_platforms.append(platform)
            if parsed and parsed.get("error"):
                platform_results[platform]["error"] = parsed.get("error")
        stdout_parts.append(proc.stdout)
        stderr_parts.append(proc.stderr)

    metadata.update(
        {
            "finished_at": datetime.now().isoformat(timespec="milliseconds"),
            "returncode": 0 if successful_platforms and not failed_platforms else (0 if successful_platforms else 1),
            "stdout_tail": "\n".join(stdout_parts)[-4000:],
            "stderr_tail": "\n".join(stderr_parts)[-4000:],
            "success": bool(successful_platforms),
            "successful_platforms": successful_platforms,
            "failed_platforms": failed_platforms,
            "platform_results": platform_results,
            "platform_windows": platform_windows,
            "crawler_result": {
                "date": started_at.date().isoformat(),
                "keywords": keywords,
                "platforms": platforms,
                "crawl_results": aggregate_crawl_results,
                "success": bool(successful_platforms),
            },
        }
    )
    if failed_platforms:
        metadata["partial_failure"] = bool(successful_platforms)
        if not successful_platforms:
            first_failure = platform_results.get(failed_platforms[0], {})
            metadata["timed_out"] = any(
                result.get("timed_out") for result in platform_results.values()
            )
            metadata["error"] = first_failure.get("error") or "All MindSpider platform prefetches failed"
    return metadata


def build_config_from_settings(
    settings: Any,
    *,
    platforms_override: Any = None,
) -> Optional[MindSpiderPrefetchConfig]:
    project_root = Path(__file__).resolve().parents[2]
    platforms = parse_platforms(platforms_override)
    if not platforms:
        platforms = parse_platforms(
            getattr(settings, "REALTIME_MINDS_SPIDER_PLATFORMS", "")
        )
    if not platforms:
        return None
    return MindSpiderPrefetchConfig(
        platforms=platforms,
        max_notes_per_platform=int(getattr(settings, "REALTIME_MINDS_MAX_NOTES_PER_PLATFORM", 10)),
        login_type=str(getattr(settings, "REALTIME_MINDS_LOGIN_TYPE", "cookie")),
        timeout_sec=int(getattr(settings, "REALTIME_MINDS_TIMEOUT_SEC", 900)),
        project_root=project_root,
        max_keywords=int(getattr(settings, "REALTIME_MINDS_MAX_KEYWORDS", 10)),
        allow_interactive_login=_as_bool(getattr(settings, "REALTIME_MINDS_ALLOW_INTERACTIVE_LOGIN", True)),
    )
