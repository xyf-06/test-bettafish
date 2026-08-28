"""
专为 AI Agent 设计的本地舆情数据库查询工具集 (MediaCrawlerDB)

版本: 3.0
最后更新: 2025-08-23

此脚本将复杂的本地MySQL数据库查询功能封装成一系列目标明确、参数清晰的独立工具，
专为AI Agent调用而设计。Agent只需根据任务意图（如搜索热点、全局搜索话题、
按时间范围分析、获取评论）选择合适的工具，无需编写复杂的SQL语句。

V3.0 核心更新:
- 智能热度计算: `search_hot_content`不再需要`sort_by`参数，改为内部使用统一的加权热度算法，
  综合点赞、评论、分享、观看等数据计算热度分值，使结果更智能、更符合综合热度。
- 新增平台精搜工具: 新增 `search_topic_on_platform` 工具，作为特例，
  允许Agent在特定平台（B站、微博等七大平台）上对某一话题进行精确搜索，并支持时间筛选。
- 结构优化: 调整了数据结构与函数文档，以适应新功能。

主要工具:
- search_hot_content: 查找指定时间范围内的综合热度最高的内容。
- search_topic_globally: 在整个数据库中全局搜索与特定话题相关的所有内容和评论。
- search_topic_by_date: 在指定的历史日期范围内搜索与特定话题相关的内容。
- get_comments_for_topic: 专门提取公众对于某一特定话题的评论数据。
- search_topic_on_platform: 在指定的单个社交媒体平台上搜索特定话题。
"""

import os
import json
from loguru import logger
import asyncio
from typing import List, Dict, Any, Optional, Sequence, Tuple
try:
    from typing import Literal
except ImportError:
    from typing_extensions import Literal
from dataclasses import dataclass, field
from ..utils.db import dispose_async_engine, fetch_all
from ..utils.topic_filter import filter_topic_relevant_results_with_stats
from datetime import datetime, timedelta, date
from InsightEngine.utils.config import settings

# --- 1. 数据结构定义 ---

@dataclass
class QueryResult:
    """统一的数据库查询结果数据类"""
    platform: str
    content_type: str
    title_or_content: str
    author_nickname: Optional[str] = None
    url: Optional[str] = None
    publish_time: Optional[datetime] = None
    engagement: Dict[str, int] = field(default_factory=dict)
    source_keyword: Optional[str] = None
    hotness_score: float = 0.0
    source_table: str = ""
    title: str = ""
    content: str = ""
    source_id: str = ""
    evidence_id: str = ""
    evidence_ids: Tuple[str, ...] = field(default_factory=tuple)
    parent_source_id: str = ""
    parent_source_table: str = ""
    parent_subject_verified: bool = False

@dataclass
class DBResponse:
    """封装工具的完整返回结果"""
    tool_name: str
    parameters: Dict[str, Any]
    results: List[QueryResult] = field(default_factory=list)
    results_count: int = 0
    error_message: Optional[str] = None


# Explicit, trusted mappings for realtime parent/comment joins. User input may
# choose a platform, but can never influence table or column identifiers.
REALTIME_TABLES = {
    "wb": {
        "result_platform": "weibo",
        "parent": "weibo_note", "comment": "weibo_note_comment",
        "parent_id": "note_id", "comment_parent_id": "note_id",
        "body_fields": ("content",), "content_type": "note",
        "url": "note_url", "publish": "create_date_time",
        "comment_publish": "create_date_time",
    },
    "zhihu": {
        "result_platform": "zhihu",
        "parent": "zhihu_content", "comment": "zhihu_comment",
        "parent_id": "content_id", "comment_parent_id": "content_id",
        "body_fields": ("title", "desc", "content_text"),
        "content_type": "content", "url": "content_url", "publish": "created_time",
        "comment_publish": "publish_time",
    },
    "bili": {
        "result_platform": "bilibili",
        "parent": "bilibili_video", "comment": "bilibili_video_comment",
        "parent_id": "video_id", "comment_parent_id": "video_id",
        "body_fields": ("title", "desc"), "content_type": "video",
        "url": "video_url", "publish": "create_time", "comment_publish": "create_time",
    },
    "xhs": {
        "result_platform": "xhs",
        "parent": "xhs_note", "comment": "xhs_note_comment",
        "parent_id": "note_id", "comment_parent_id": "note_id",
        "body_fields": ("title", "desc", "tag_list"),
        "content_type": "note", "url": "note_url", "publish": "time",
        "comment_publish": "create_time",
    },
    "dy": {
        "result_platform": "douyin",
        "parent": "douyin_aweme", "comment": "douyin_aweme_comment",
        "parent_id": "aweme_id", "comment_parent_id": "aweme_id",
        "body_fields": ("title", "desc"), "content_type": "video",
        "url": "aweme_url", "publish": "create_time", "comment_publish": "create_time",
    },
    "kuaishou": {
        "result_platform": "kuaishou",
        "parent": "kuaishou_video", "comment": "kuaishou_video_comment",
        "parent_id": "video_id", "comment_parent_id": "video_id",
        "body_fields": ("title", "desc"), "content_type": "video",
        "url": "video_url", "publish": "create_time", "comment_publish": "create_time",
    },
    "tieba": {
        "result_platform": "tieba",
        "parent": "tieba_note", "comment": "tieba_comment",
        "parent_id": "note_id", "comment_parent_id": "note_id",
        "body_fields": ("title", "desc"), "content_type": "note",
        "url": "note_url", "publish": "publish_time", "comment_publish": "publish_time",
    },
}


TABLE_TEXT_FIELDS: Dict[str, Tuple[Optional[str], Tuple[str, ...]]] = {
    "bilibili_video": ("title", ("desc",)),
    "douyin_aweme": ("title", ("desc",)),
    "kuaishou_video": ("title", ("desc",)),
    "xhs_note": ("title", ("desc", "tag_list")),
    "zhihu_content": ("title", ("desc", "content_text")),
    "tieba_note": ("title", ("desc",)),
    "weibo_note": (None, ("content",)),
    "daily_news": ("title", ()),
    "bilibili_video_comment": (None, ("content",)),
    "douyin_aweme_comment": (None, ("content",)),
    "kuaishou_video_comment": (None, ("content",)),
    "weibo_note_comment": (None, ("content",)),
    "xhs_note_comment": (None, ("content",)),
    "zhihu_comment": (None, ("content",)),
    "tieba_comment": (None, ("content",)),
}

TABLE_SOURCE_ID_FIELDS: Dict[str, str] = {
    "bilibili_video": "video_id",
    "douyin_aweme": "aweme_id",
    "kuaishou_video": "video_id",
    "weibo_note": "note_id",
    "xhs_note": "note_id",
    "zhihu_content": "content_id",
    "tieba_note": "note_id",
    "daily_news": "news_id",
    "bilibili_video_comment": "comment_id",
    "douyin_aweme_comment": "comment_id",
    "kuaishou_video_comment": "comment_id",
    "weibo_note_comment": "comment_id",
    "xhs_note_comment": "comment_id",
    "zhihu_comment": "comment_id",
    "tieba_comment": "comment_id",
}

# --- 2. 核心客户端与专用工具集 ---

class MediaCrawlerDB:
    """包含多种专用舆情数据库查询工具的客户端"""
    # 权重定义
    W_LIKE = 1.0
    W_COMMENT = 5.0
    W_SHARE = 10.0  # 分享/转发/收藏/投币等高价值互动
    W_VIEW = 0.1
    W_DANMAKU = 0.5

    def __init__(self):
        """
        初始化客户端。
        """
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    def _get_or_create_loop(self) -> asyncio.AbstractEventLoop:
        """Keep one event loop per crawler instance so resources can be closed cleanly."""
        if self._loop is None or self._loop.is_closed():
            self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        return self._loop
        
    def _execute_query(self, query: str, params: tuple = None) -> List[Dict[str, Any]]:
        try:
            loop = self._get_or_create_loop()
            return loop.run_until_complete(
                asyncio.wait_for(fetch_all(query, params), timeout=settings.SEARCH_TIMEOUT)
            )
        except asyncio.TimeoutError:
            logger.warning(f"数据库查询超时（>{settings.SEARCH_TIMEOUT}s），已跳过当前查询")
            return []
        
        except Exception as e:
            logger.exception(f"数据库查询时发生错误: {e}")
            return []

    def close(self):
        """Dispose async DB resources so the host process can exit promptly."""
        if self._loop is None or self._loop.is_closed():
            self._loop = None
            return

        try:
            asyncio.set_event_loop(self._loop)
            self._loop.run_until_complete(dispose_async_engine())
            self._loop.run_until_complete(self._loop.shutdown_asyncgens())
            if hasattr(self._loop, "shutdown_default_executor"):
                self._loop.run_until_complete(self._loop.shutdown_default_executor())
        except Exception as e:
            logger.exception(f"关闭数据库资源时发生错误: {e}")
        finally:
            asyncio.set_event_loop(None)
            self._loop.close()
            self._loop = None

    @staticmethod
    def _to_datetime(ts: Any) -> Optional[datetime]:
        if not ts: return None
        try:
            if isinstance(ts, datetime): return ts
            if isinstance(ts, date): return datetime.combine(ts, datetime.min.time())
            if isinstance(ts, (int, float)) or str(ts).isdigit():
                val = float(ts)
                return datetime.fromtimestamp(val / 1000 if val > 1_000_000_000_000 else val)
            if isinstance(ts, str):
                return datetime.fromisoformat(ts.split('+')[0].strip())
        except (ValueError, TypeError): return None

    _table_columns_cache = {}
    def _get_table_columns(self, table_name: str) -> List[str]:
        if table_name in self._table_columns_cache: return self._table_columns_cache[table_name]
        results = self._execute_query(f"SHOW COLUMNS FROM `{table_name}`")
        columns = [row['Field'] for row in results] if results else []
        self._table_columns_cache[table_name] = columns
        return columns

    def _extract_engagement(self, row: Dict[str, Any]) -> Dict[str, int]:
        """从数据行中提取并统一互动指标"""
        engagement = {}
        mapping = { 'likes': ['liked_count', 'like_count', 'voteup_count', 'comment_like_count'], 'comments': ['video_comment', 'comments_count', 'comment_count', 'total_replay_num', 'sub_comment_count'], 'shares': ['video_share_count', 'shared_count', 'share_count', 'total_forwards'], 'views': ['video_play_count', 'viewd_count'], 'favorites': ['video_favorite_count', 'collected_count'], 'coins': ['video_coin_count'], 'danmaku': ['video_danmaku'], }
        for key, potential_cols in mapping.items():
            for col in potential_cols:
                if col in row and row[col] is not None:
                    try: engagement[key] = int(row[col])
                    except (ValueError, TypeError): engagement[key] = 0
                    break
        return engagement

    @staticmethod
    def _clean_text(value: Any) -> str:
        return "" if value is None else str(value).strip()

    @classmethod
    def _extract_text_fields(
        cls,
        row: Dict[str, Any],
        title_field: Optional[str],
        content_fields: Sequence[str],
    ) -> Tuple[str, str, str]:
        title = cls._clean_text(row.get(title_field)) if title_field else ""
        body_parts: List[str] = []
        seen = set()
        for field_name in content_fields:
            value = cls._clean_text(row.get(field_name))
            if not value or value in seen:
                continue
            seen.add(value)
            body_parts.append(value)
        content = "\n".join(body_parts) or title
        return title, content, title or content

    @classmethod
    def _extract_table_text(
        cls,
        row: Dict[str, Any],
        table: str,
    ) -> Tuple[str, str, str]:
        title_field, content_fields = TABLE_TEXT_FIELDS.get(
            table,
            (None, ("content",)),
        )
        return cls._extract_text_fields(row, title_field, content_fields)

    @classmethod
    def _extract_source_id(cls, row: Dict[str, Any], table: str) -> str:
        """Return only the platform-native source ID configured for this table."""
        field_name = TABLE_SOURCE_ID_FIELDS.get(table)
        if not field_name:
            return ""
        return cls._clean_text(row.get(field_name))

    def _available_search_fields(
        self,
        table: str,
        candidates: Sequence[str],
    ) -> List[str]:
        columns = set(self._get_table_columns(table))
        if not columns:
            return list(candidates)
        return [field_name for field_name in candidates if field_name in columns]

    def search_hot_content(
        self,
        time_period: Literal['24h', 'week', 'year'] = 'week',
        limit: int = 50
    ) -> DBResponse:
        """
        【工具】查找热点内容: 获取最近一段时间内综合热度最高的内容。

        Args:
            time_period (Literal['24h', 'week', 'year']): 时间范围，默认为 'week'。
            limit (int): 返回结果的最大数量，默认为 50。

        Returns:
            DBResponse: 包含按综合热度排序后的内容列表。
        """
        params_for_log = {'time_period': time_period, 'limit': limit}
        logger.info(f"--- TOOL: 查找热点内容 (params: {params_for_log}) ---")
        
        now = datetime.now()
        start_time = now - timedelta(days={'24h': 1, 'week': 7}.get(time_period, 365))

        # 定义各平台的热度计算SQL片段
        hotness_formulas = {
            'bilibili_video': f"(COALESCE(CAST(liked_count AS UNSIGNED), 0) * {self.W_LIKE} + COALESCE(CAST(video_comment AS UNSIGNED), 0) * {self.W_COMMENT} + COALESCE(CAST(video_share_count AS UNSIGNED), 0) * {self.W_SHARE} + COALESCE(CAST(video_favorite_count AS UNSIGNED), 0) * {self.W_SHARE} + COALESCE(CAST(video_coin_count AS UNSIGNED), 0) * {self.W_SHARE} + COALESCE(CAST(video_danmaku AS UNSIGNED), 0) * {self.W_DANMAKU} + COALESCE(CAST(video_play_count AS DECIMAL(20,2)), 0) * {self.W_VIEW})",
            'douyin_aweme':   f"(COALESCE(CAST(liked_count AS UNSIGNED), 0) * {self.W_LIKE} + COALESCE(CAST(comment_count AS UNSIGNED), 0) * {self.W_COMMENT} + COALESCE(CAST(share_count AS UNSIGNED), 0) * {self.W_SHARE} + COALESCE(CAST(collected_count AS UNSIGNED), 0) * {self.W_SHARE})",
            'weibo_note':     f"(COALESCE(CAST(liked_count AS UNSIGNED), 0) * {self.W_LIKE} + COALESCE(CAST(comments_count AS UNSIGNED), 0) * {self.W_COMMENT} + COALESCE(CAST(shared_count AS UNSIGNED), 0) * {self.W_SHARE})",
            'xhs_note':       f"(COALESCE(CAST(liked_count AS UNSIGNED), 0) * {self.W_LIKE} + COALESCE(CAST(comment_count AS UNSIGNED), 0) * {self.W_COMMENT} + COALESCE(CAST(share_count AS UNSIGNED), 0) * {self.W_SHARE} + COALESCE(CAST(collected_count AS UNSIGNED), 0) * {self.W_SHARE})",
            'kuaishou_video': f"(COALESCE(CAST(liked_count AS UNSIGNED), 0) * {self.W_LIKE} + COALESCE(CAST(viewd_count AS DECIMAL(20,2)), 0) * {self.W_VIEW})",
            'zhihu_content':  f"(COALESCE(CAST(voteup_count AS UNSIGNED), 0) * {self.W_LIKE} + COALESCE(CAST(comment_count AS UNSIGNED), 0) * {self.W_COMMENT})",
        }
        hot_text_fields = {
            "bilibili_video": ("title", "desc", None),
            "douyin_aweme": ("title", "desc", None),
            "weibo_note": (None, "content", None),
            "xhs_note": ("title", "desc", "tag_list"),
            "kuaishou_video": ("title", "desc", None),
            "zhihu_content": ("title", "desc", "content_text"),
        }

        all_queries, params = [], []
        for table, formula in hotness_formulas.items():
            time_filter_sql, time_filter_param = "", None
            if table == 'weibo_note': time_filter_sql, time_filter_param = "`create_date_time` >= %s", start_time.strftime('%Y-%m-%d %H:%M:%S')
            elif table in ['kuaishou_video', 'xhs_note']: time_col = 'time' if table == 'xhs_note' else 'create_time'; time_filter_sql, time_filter_param = f"`{time_col}` >= %s", str(int(start_time.timestamp() * 1000))
            elif table == 'douyin_aweme': time_filter_sql, time_filter_param = "`create_time` >= %s", str(int(start_time.timestamp()))
            elif table == 'zhihu_content': time_filter_sql, time_filter_param = "CAST(`created_time` AS UNSIGNED) >= %s", str(int(start_time.timestamp()))
            else: time_filter_sql, time_filter_param = "`create_time` >= %s", str(int(start_time.timestamp()))

            content_type = 'note' if table in ['weibo_note', 'xhs_note'] else 'content' if table == 'zhihu_content' else 'video'
            query_template = (
                "SELECT '{platform}' AS p, '{type}' AS t, "
                "{title} AS title, {content_primary} AS content_primary, "
                "{content_secondary} AS content_secondary, {author} AS author, "
                "{url} AS url, {ts} AS ts, {formula} AS hotness_score, "
                "{source_keyword} AS source_keyword, {source_id} AS source_id, "
                "'{tbl}' AS tbl "
                "FROM `{tbl}` WHERE {time_filter}"
            )
            
            field_subs = {'platform': table.split('_')[0], 'type': content_type, 'author': 'nickname', 'url': 'video_url', 'ts': 'create_time', 'formula': formula, 'tbl': table, 'time_filter': time_filter_sql}
            if table == 'weibo_note': field_subs.update({'url': 'note_url', 'ts': 'create_date_time'})
            elif table == 'xhs_note': field_subs.update({'ts': 'time', 'url': 'note_url'})
            elif table == 'zhihu_content': field_subs.update({'author': 'user_nickname', 'url': 'content_url', 'ts': 'created_time'})
            elif table == 'douyin_aweme': field_subs.update({'url': 'aweme_url'})

            columns = set(self._get_table_columns(table))

            def text_projection(field_name: Optional[str]) -> str:
                if field_name is None:
                    return "NULL"
                if columns and field_name not in columns:
                    return "NULL"
                return f"`{field_name}`"

            title_field, primary_field, secondary_field = hot_text_fields[table]
            field_subs.update({
                "title": text_projection(title_field),
                "content_primary": text_projection(primary_field),
                "content_secondary": text_projection(secondary_field),
                "source_keyword": text_projection("source_keyword"),
                "source_id": text_projection(TABLE_SOURCE_ID_FIELDS[table]),
            })

            all_queries.append(query_template.format(**field_subs))
            params.append(time_filter_param)
        
        final_query = f"({' ) UNION ALL ( '.join(all_queries)}) ORDER BY hotness_score DESC LIMIT %s"
        raw_results = self._execute_query(final_query, tuple(params) + (limit,))

        formatted_results = []
        for row in raw_results:
            title, body, display_text = self._extract_text_fields(
                row,
                "title",
                ("content_primary", "content_secondary"),
            )
            formatted_results.append(QueryResult(
                platform=row["p"],
                content_type=row["t"],
                title_or_content=display_text,
                title=title,
                content=body,
                author_nickname=row.get("author"),
                url=row.get("url"),
                publish_time=self._to_datetime(row.get("ts")),
                engagement=self._extract_engagement(row),
                hotness_score=row.get("hotness_score", 0.0),
                source_keyword=row.get("source_keyword"),
                source_table=row["tbl"],
                source_id=self._clean_text(row.get("source_id")),
            ))
        return DBResponse("search_hot_content", params_for_log, results=formatted_results, results_count=len(formatted_results))    

    def _wrap_query_field_with_dialect(self, field: str) -> str:
        """根据数据库方言包装SQL查询"""
        if settings.DB_DIALECT == 'postgresql':
            return f'"{field}"'
        return f'`{field}`'

    def search_topic_globally(self, topic: str, limit_per_table: int = 100) -> DBResponse:
        """
        【工具】全局话题搜索: 在数据库中（内容、评论、标签、来源关键字）全面搜索指定话题。

        Args:
            topic (str): 要搜索的话题关键词。
            limit_per_table (int): 从每个相关表中返回的最大记录数，默认为 100。

        Returns:
            DBResponse: 包含所有匹配结果的聚合列表。
        """
        params_for_log = {'topic': topic, 'limit_per_table': limit_per_table}
        logger.info(f"--- TOOL: 全局话题搜索 (params: {params_for_log}) ---")
        
        search_term, all_results = f"%{topic}%", []
        search_configs = { 'bilibili_video': {'fields': ['title', 'desc', 'source_keyword'], 'type': 'video'}, 'bilibili_video_comment': {'fields': ['content'], 'type': 'comment'}, 'douyin_aweme': {'fields': ['title', 'desc', 'source_keyword'], 'type': 'video'}, 'douyin_aweme_comment': {'fields': ['content'], 'type': 'comment'}, 'kuaishou_video': {'fields': ['title', 'desc', 'source_keyword'], 'type': 'video'}, 'kuaishou_video_comment': {'fields': ['content'], 'type': 'comment'}, 'weibo_note': {'fields': ['content', 'source_keyword'], 'type': 'note'}, 'weibo_note_comment': {'fields': ['content'], 'type': 'comment'}, 'xhs_note': {'fields': ['title', 'desc', 'tag_list', 'source_keyword'], 'type': 'note'}, 'xhs_note_comment': {'fields': ['content'], 'type': 'comment'}, 'zhihu_content': {'fields': ['title', 'desc', 'content_text', 'source_keyword'], 'type': 'content'}, 'zhihu_comment': {'fields': ['content'], 'type': 'comment'}, 'tieba_note': {'fields': ['title', 'desc', 'source_keyword'], 'type': 'note'}, 'tieba_comment': {'fields': ['content'], 'type': 'comment'}, 'daily_news': {'fields': ['title'], 'type': 'news'}, }
        
        for table, config in search_configs.items():
            search_fields = self._available_search_fields(table, config['fields'])
            if not search_fields:
                logger.warning(f"Search skipped {table}: no configured topic fields are available")
                continue
            param_dict = {}
            where_clauses = []
            for idx, field in enumerate(search_fields):
                pname = f"term_{idx}"
                where_clauses.append(f'{self._wrap_query_field_with_dialect(field)} LIKE :{pname}')
                param_dict[pname] = search_term
            param_dict['limit'] = limit_per_table
            where_clause = " OR ".join(where_clauses)
            query = f'SELECT * FROM {self._wrap_query_field_with_dialect(table)} WHERE {where_clause} ORDER BY id DESC LIMIT :limit'
            raw_results = self._execute_query(query, param_dict)
            for row in raw_results:
                title, body, display_text = self._extract_table_text(row, table)
                time_key = row.get('create_time') or row.get('time') or row.get('created_time') or row.get('publish_time') or row.get('crawl_date')
                all_results.append(QueryResult(
                    platform=table.split('_')[0], content_type=config['type'],
                    title_or_content=display_text,
                    title=title,
                    content=body,
                    author_nickname=row.get('nickname') or row.get('user_nickname') or row.get('user_name'),
                    url=row.get('video_url') or row.get('note_url') or row.get('content_url') or row.get('url') or row.get('aweme_url'),
                    publish_time=self._to_datetime(time_key),
                    engagement=self._extract_engagement(row),
                    source_keyword=row.get('source_keyword'),
                    source_table=table,
                    source_id=self._extract_source_id(row, table),
                ))
        return DBResponse("search_topic_globally", params_for_log, results=all_results, results_count=len(all_results))

    def search_topic_by_date(self, topic: str, start_date: str, end_date: str, limit_per_table: int = 100) -> DBResponse:
        """
        【工具】按日期搜索话题: 在明确的历史时间段内，搜索与特定话题相关的内容。

        Args:
            topic (str): 要搜索的话题关键词。
            start_date (str): 开始日期，格式 'YYYY-MM-DD'。
            end_date (str): 结束日期，格式 'YYYY-MM-DD'。
            limit_per_table (int): 从每个相关表中返回的最大记录数，默认为 100。

        Returns:
            DBResponse: 包含在指定日期范围内找到的结果的聚合列表。
        """
        params_for_log = {'topic': topic, 'start_date': start_date, 'end_date': end_date, 'limit_per_table': limit_per_table}
        logger.info(f"--- TOOL: 按日期搜索话题 (params: {params_for_log}) ---")
        
        try:
            start_dt, end_dt = datetime.strptime(start_date, '%Y-%m-%d'), datetime.strptime(end_date, '%Y-%m-%d') + timedelta(days=1)
        except ValueError:
            return DBResponse("search_topic_by_date", params_for_log, error_message="日期格式错误，请使用 'YYYY-MM-DD' 格式。")
        
        search_term, all_results = f"%{topic}%", []
        search_configs = {
            'bilibili_video': {'fields': ['title', 'desc', 'source_keyword'], 'type': 'video', 'time_col': 'create_time', 'time_type': 'sec'}, 'douyin_aweme': {'fields': ['title', 'desc', 'source_keyword'], 'type': 'video', 'time_col': 'create_time', 'time_type': 'sec'},
            'kuaishou_video': {'fields': ['title', 'desc', 'source_keyword'], 'type': 'video', 'time_col': 'create_time', 'time_type': 'ms'}, 'weibo_note': {'fields': ['content', 'source_keyword'], 'type': 'note', 'time_col': 'create_date_time', 'time_type': 'str'},
            'xhs_note': {'fields': ['title', 'desc', 'tag_list', 'source_keyword'], 'type': 'note', 'time_col': 'time', 'time_type': 'ms'}, 'zhihu_content': {'fields': ['title', 'desc', 'content_text', 'source_keyword'], 'type': 'content', 'time_col': 'created_time', 'time_type': 'sec_str'},
            'tieba_note': {'fields': ['title', 'desc', 'source_keyword'], 'type': 'note', 'time_col': 'publish_time', 'time_type': 'str'}, 'daily_news': {'fields': ['title'], 'type': 'news', 'time_col': 'crawl_date', 'time_type': 'date_str'},
        }

        for table, config in search_configs.items():
            search_fields = self._available_search_fields(table, config['fields'])
            if not search_fields:
                logger.warning(f"Search skipped {table}: no configured topic fields are available")
                continue
            param_dict = {}
            topic_clauses = []
            for idx, field in enumerate(search_fields):
                pname = f"term_{idx}"
                topic_clauses.append(f'{self._wrap_query_field_with_dialect(field)} LIKE :{pname}')
                param_dict[pname] = search_term
            time_col = config.get('time_col')
            time_type = config.get('time_type')
            time_clauses = []
            if time_col:
                start_key = "start_time"
                end_key = "end_time"
                if time_type == 'sec':
                    param_dict[start_key] = int(start_dt.timestamp())
                    param_dict[end_key] = int(end_dt.timestamp())
                    time_expr = self._wrap_query_field_with_dialect(time_col)
                elif time_type == 'ms':
                    param_dict[start_key] = int(start_dt.timestamp() * 1000)
                    param_dict[end_key] = int(end_dt.timestamp() * 1000)
                    time_expr = self._wrap_query_field_with_dialect(time_col)
                elif time_type in ['str', 'date_str']:
                    param_dict[start_key] = start_dt.strftime('%Y-%m-%d')
                    param_dict[end_key] = end_dt.strftime('%Y-%m-%d')
                    time_expr = self._wrap_query_field_with_dialect(time_col)
                else:
                    param_dict[start_key] = str(int(start_dt.timestamp()))
                    param_dict[end_key] = str(int(end_dt.timestamp()))
                    if table == 'zhihu_content':
                        time_expr = f"CAST({self._wrap_query_field_with_dialect(time_col)} AS UNSIGNED)"
                    else:
                        time_expr = self._wrap_query_field_with_dialect(time_col)
                time_clauses.append(f"{time_expr} >= :{start_key}")
                time_clauses.append(f"{time_expr} < :{end_key}")
            param_dict['limit'] = limit_per_table
            where_clause = f"({' OR '.join(topic_clauses)})"
            if time_clauses:
                where_clause += f" AND {' AND '.join(time_clauses)}"
            query = f'SELECT * FROM {self._wrap_query_field_with_dialect(table)} WHERE {where_clause} ORDER BY id DESC LIMIT :limit'
            raw_results = self._execute_query(query, param_dict)
            for row in raw_results:
                title, body, display_text = self._extract_table_text(row, table)
                time_key = row.get('create_time') or row.get('time') or row.get('created_time') or row.get('publish_time') or row.get('crawl_date')
                all_results.append(QueryResult(
                    platform=table.split('_')[0], content_type=config['type'],
                    title_or_content=display_text,
                    title=title,
                    content=body,
                    author_nickname=row.get('nickname') or row.get('user_nickname') or row.get('user_name'),
                    url=row.get('video_url') or row.get('note_url') or row.get('content_url') or row.get('url') or row.get('aweme_url'),
                    publish_time=self._to_datetime(time_key),
                    engagement=self._extract_engagement(row),
                    source_keyword=row.get('source_keyword'),
                    source_table=table,
                    source_id=self._extract_source_id(row, table),
                ))
        return DBResponse("search_topic_by_date", params_for_log, results=all_results, results_count=len(all_results))

    @staticmethod
    def _parse_realtime_timestamp(value: Any) -> Optional[float]:
        """Parse an ISO crawl timestamp into epoch seconds."""
        if not value:
            return None
        if isinstance(value, datetime):
            return value.timestamp()
        try:
            parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
        return parsed.timestamp()

    @staticmethod
    def _normalize_realtime_keywords(keywords: Sequence[str]) -> List[str]:
        if isinstance(keywords, str):
            keywords = [keywords]
        return list(dict.fromkeys(
            str(keyword).strip() for keyword in (keywords or []) if str(keyword).strip()
        ))

    def search_topic_realtime(
        self,
        topic: str,
        crawl_started_at: str,
        crawl_finished_at: str,
        crawl_keywords: Sequence[str],
        platforms: Sequence[str],
        limit_per_table: int = 100,
        publication_start_date: Optional[str] = None,
        publication_end_date: Optional[str] = None,
        platform_windows: Optional[Dict[str, Dict[str, str]]] = None,
        topic_aliases: Sequence[str] = (),
    ) -> DBResponse:
        """Return evidence inserted/updated during one MindSpider run.

        Parent content is selected first. Comments are then constrained by the
        selected parent IDs, so comment text does not need to repeat the topic.
        """
        params_for_log = {
            "topic": topic,
            "topic_aliases": list(topic_aliases or ()),
            "crawl_started_at": crawl_started_at,
            "crawl_finished_at": crawl_finished_at,
            "crawl_keywords": list(crawl_keywords or []),
            "platforms": list(platforms or []),
            "limit_per_table": limit_per_table,
            "publication_start_date": publication_start_date,
            "publication_end_date": publication_end_date,
            "platform_windows": platform_windows or {},
            "raw_database_results": 0,
            "body_topic_matches": 0,
            "keyword_only_hit_dropped": 0,
            "parent_verified_comments": 0,
        }
        start_ts = self._parse_realtime_timestamp(crawl_started_at)
        end_ts = self._parse_realtime_timestamp(crawl_finished_at)
        keywords = self._normalize_realtime_keywords(crawl_keywords)
        subject_terms = self._normalize_realtime_keywords((topic, *topic_aliases))
        if start_ts is None or end_ts is None or end_ts < start_ts or not topic:
            return DBResponse("search_topic_realtime", params_for_log, error_message="invalid realtime query metadata")

        results: List[QueryResult] = []
        realtime_errors: List[str] = []
        parent_maps: Dict[str, Dict[str, Dict[str, Any]]] = {}
        selected_platforms = list(dict.fromkeys(str(platform).strip() for platform in (platforms or [])))
        for platform in selected_platforms:
            config = REALTIME_TABLES.get(platform)
            if not config:
                logger.warning(f"Realtime query skipped unknown platform: {platform}")
                continue
            if platform_windows and platform in platform_windows:
                platform_window = platform_windows[platform] or {}
                platform_start_ts = self._parse_realtime_timestamp(
                    platform_window.get("crawl_started_at")
                )
                platform_end_ts = self._parse_realtime_timestamp(
                    platform_window.get("crawl_finished_at")
                )
                if (
                    platform_start_ts is None
                    or platform_end_ts is None
                    or platform_end_ts < platform_start_ts
                ):
                    realtime_errors.append(f"{platform} invalid platform window")
                    continue
            else:
                platform_start_ts = start_ts
                platform_end_ts = end_ts
            parent_table = config["parent"]
            try:
                columns = set(self._get_table_columns(parent_table))
                realtime_fields = {"last_modify_ts", "source_keyword"} & columns
                if realtime_fields != {"last_modify_ts", "source_keyword"}:
                    logger.warning(
                        f"Realtime query skipped {parent_table}: both last_modify_ts and source_keyword are required"
                    )
                    continue
                body_fields = [
                    field for field in config["body_fields"] if field in columns
                ]
                if not body_fields:
                    logger.warning(f"Realtime query skipped {parent_table}: no body fields")
                    continue
                topic_params: Dict[str, Any] = {
                    "limit": max(1, int(limit_per_table))
                }
                topic_clauses: List[str] = []
                for term_index, subject_term in enumerate(subject_terms):
                    parameter = f"topic_{term_index}"
                    topic_params[parameter] = f"%{subject_term}%"
                    topic_clauses.extend(
                        f"`{field}` LIKE :{parameter}" for field in body_fields
                    )
                meta_clauses: List[str] = []
                if "last_modify_ts" in realtime_fields:
                    topic_params.update({
                        "window_start": int(platform_start_ts * 1000),
                        "window_end": int(platform_end_ts * 1000),
                    })
                    meta_clauses.append("(`last_modify_ts` >= :window_start AND `last_modify_ts` <= :window_end)")
                if "source_keyword" in realtime_fields and keywords:
                    keyword_names = []
                    for index, keyword in enumerate(keywords):
                        name = f"crawl_keyword_{index}"
                        keyword_names.append(f":{name}")
                        topic_params[name] = keyword
                    exact_keyword_clause = f"`source_keyword` IN ({', '.join(keyword_names)})"
                    meta_clauses.append(exact_keyword_clause)
                if not keywords:
                    logger.warning(f"Realtime query skipped {parent_table}: no crawl keywords")
                    continue
                if publication_start_date or publication_end_date:
                    publish_field = config["publish"]
                    if publish_field not in columns:
                        logger.warning(
                            f"Realtime query skipped {parent_table}: publication field {publish_field} is unavailable"
                        )
                        continue
                    try:
                        publication_start = (
                            datetime.strptime(str(publication_start_date), "%Y-%m-%d")
                            if publication_start_date
                            else None
                        )
                        publication_end = (
                            datetime.strptime(str(publication_end_date), "%Y-%m-%d")
                            + timedelta(days=1)
                            if publication_end_date
                            else None
                        )
                    except ValueError:
                        return DBResponse(
                            "search_topic_realtime",
                            params_for_log,
                            error_message="publication date format must be YYYY-MM-DD",
                        )
                    publication_type = {
                        "wb": "date",
                        "tieba": "date",
                        "zhihu": "sec",
                        "bili": "sec",
                        "xhs": "ms",
                        "dy": "sec",
                        "kuaishou": "ms",
                    }.get(platform, "date")

                    def serialize_publication(value: datetime) -> Any:
                        if publication_type == "sec":
                            return int(value.timestamp())
                        if publication_type == "ms":
                            return int(value.timestamp() * 1000)
                        return value.strftime("%Y-%m-%d")

                    if publication_start is not None:
                        topic_params["publication_start"] = serialize_publication(
                            publication_start
                        )
                        meta_clauses.append(
                            f"`{publish_field}` >= :publication_start"
                        )
                    if publication_end is not None:
                        topic_params["publication_end"] = serialize_publication(
                            publication_end
                        )
                        meta_clauses.append(f"`{publish_field}` < :publication_end")
                if not topic_clauses:
                    logger.warning(f"Realtime query skipped {parent_table}: no usable topic fields")
                    continue
                where_clause = f"({' AND '.join(meta_clauses)}) AND ({' OR '.join(topic_clauses)})"
                order_field = "last_modify_ts"
                query = (
                    f"SELECT * FROM `{parent_table}` WHERE {where_clause} "
                    f"ORDER BY `{order_field}` DESC, `id` DESC LIMIT :limit"
                )
                parents = self._execute_query(query, topic_params)
                params_for_log["raw_database_results"] += len(parents)
            except Exception as exc:
                logger.warning(f"Realtime parent query failed for {platform}: {exc}")
                realtime_errors.append(f"{platform} parent: {exc}")
                continue

            parent_by_id: Dict[str, Dict[str, Any]] = {}
            filter_contract = {
                "topic": topic,
                "topic_aliases": tuple(topic_aliases or ()),
                "original_query": topic,
            }
            for row in parents:
                publish_time = self._to_datetime(row.get(config["publish"]))
                if (publication_start_date or publication_end_date) and publish_time is None:
                    logger.warning(
                        f"Realtime query skipped parent without publication time: "
                        f"platform={platform}, table={parent_table}, id={row.get(config['parent_id'])}"
                    )
                    continue
                parent_id = row.get(config["parent_id"])
                if parent_id is None:
                    continue
                title, body, display_text = self._extract_table_text(row, parent_table)
                parent_result = QueryResult(
                    platform=config["result_platform"],
                    content_type=config["content_type"],
                    title_or_content=display_text,
                    title=title,
                    content=body,
                    author_nickname=row.get("nickname") or row.get("user_nickname") or row.get("user_name"),
                    url=row.get(config["url"]) or row.get("url"),
                    publish_time=publish_time,
                    engagement=self._extract_engagement(row),
                    source_keyword=row.get("source_keyword"),
                    source_table=parent_table,
                    source_id=self._extract_source_id(row, parent_table),
                )
                outcome = filter_topic_relevant_results_with_stats(
                    [parent_result],
                    filter_contract,
                    crawl_keywords=keywords,
                )
                params_for_log["body_topic_matches"] += outcome.body_topic_matches
                params_for_log["keyword_only_hit_dropped"] += (
                    outcome.keyword_only_hit_dropped
                )
                if not outcome.results:
                    continue
                parent_by_id[str(parent_id)] = row
                results.append(parent_result)
            if not parent_by_id:
                continue
            parent_maps[platform] = parent_by_id

            comment_table = config["comment"]
            try:
                comment_columns = set(self._get_table_columns(comment_table))
                if "last_modify_ts" not in comment_columns or config["comment_parent_id"] not in comment_columns:
                    continue
                comment_params: Dict[str, Any] = {
                    "window_start": int(platform_start_ts * 1000),
                    "window_end": int(platform_end_ts * 1000),
                }
                comment_filters = [
                    "`last_modify_ts` >= :window_start",
                    "`last_modify_ts` <= :window_end",
                ]
                if publication_start_date or publication_end_date:
                    comment_publish_field = config["comment_publish"]
                    if comment_publish_field not in comment_columns:
                        logger.warning(
                            f"Realtime comments skipped {comment_table}: publication field "
                            f"{comment_publish_field} is unavailable"
                        )
                        continue
                    if "publication_start" in topic_params:
                        comment_params["comment_publication_start"] = topic_params[
                            "publication_start"
                        ]
                        comment_filters.append(
                            f"`{comment_publish_field}` >= :comment_publication_start"
                        )
                    if "publication_end" in topic_params:
                        comment_params["comment_publication_end"] = topic_params[
                            "publication_end"
                        ]
                        comment_filters.append(
                            f"`{comment_publish_field}` < :comment_publication_end"
                        )
                parent_names = []
                for index, parent_id in enumerate(parent_by_id):
                    name = f"parent_id_{index}"
                    parent_names.append(f":{name}")
                    comment_params[name] = parent_id
                comment_query = (
                    f"SELECT * FROM `{comment_table}` WHERE {' AND '.join(comment_filters)} "
                    f"AND `{config['comment_parent_id']}` IN ({', '.join(parent_names)}) "
                    "ORDER BY `last_modify_ts` DESC, `id` DESC LIMIT :comment_limit"
                )
                comment_params["comment_limit"] = max(1, int(limit_per_table))
                comments = self._execute_query(comment_query, comment_params)
                params_for_log["raw_database_results"] += len(comments)
            except Exception as exc:
                logger.warning(f"Realtime comment query failed for {platform}: {exc}")
                realtime_errors.append(f"{platform} comments: {exc}")
                continue
            for row in comments:
                parent_id = str(row.get(config["comment_parent_id"]))
                parent = parent_by_id.get(parent_id)
                if parent is None:
                    continue
                comment_body = self._clean_text(row.get("content"))
                parent_source_id = self._extract_source_id(parent, parent_table)
                comment_result = QueryResult(
                    platform=config["result_platform"],
                    content_type="comment",
                    title_or_content=comment_body,
                    title="",
                    content=comment_body,
                    author_nickname=row.get("nickname") or row.get("user_nickname") or row.get("user_name"),
                    url=parent.get(config["url"]) or parent.get("url"),
                    publish_time=self._to_datetime(row.get(config["comment_publish"])),
                    engagement=self._extract_engagement(row),
                    source_keyword=parent.get("source_keyword") or "",
                    source_table=comment_table,
                    source_id=self._extract_source_id(row, comment_table),
                    parent_source_id=parent_source_id,
                    parent_source_table=parent_table,
                    parent_subject_verified=bool(parent_source_id),
                )
                if comment_result.parent_subject_verified:
                    results.append(comment_result)
                    params_for_log["parent_verified_comments"] += 1

        logger.info(
            f"Realtime query completed: platforms={selected_platforms}, parents={sum(1 for result in results if result.content_type != 'comment')}, comments={sum(1 for result in results if result.content_type == 'comment')}"
        )
        if realtime_errors:
            params_for_log["realtime_errors"] = realtime_errors
        logger.info(
            "Realtime evidence counts: raw_database_results={} "
            "body_topic_matches={} keyword_only_hit_dropped={} "
            "parent_verified_comments={}",
            params_for_log["raw_database_results"],
            params_for_log["body_topic_matches"],
            params_for_log["keyword_only_hit_dropped"],
            params_for_log["parent_verified_comments"],
        )
        return DBResponse("search_topic_realtime", params_for_log, results=results, results_count=len(results))
        
    def get_comments_for_topic(self, topic: str, limit: int = 500) -> DBResponse:
        """
        【工具】获取话题评论: 专门搜索并返回所有平台中与特定话题相关的公众评论数据。

        Args:
            topic (str): 要搜索的话题关键词。
            limit (int): 返回评论的总数量上限，默认为 500。

        Returns:
            DBResponse: 包含匹配的评论列表。
        """
        params_for_log = {'topic': topic, 'limit': limit}
        logger.info(f"--- TOOL: 获取话题评论 (params: {params_for_log}) ---")
        
        search_term = f"%{topic}%"
        comment_tables = ['bilibili_video_comment', 'douyin_aweme_comment', 'kuaishou_video_comment', 'weibo_note_comment', 'xhs_note_comment', 'zhihu_comment', 'tieba_comment']
        
        all_queries = []
        for table in comment_tables:
            cols = self._get_table_columns(table)
            author_col = 'user_nickname' if 'user_nickname' in cols else 'nickname'
            like_col = 'comment_like_count' if 'comment_like_count' in cols else 'like_count' if 'like_count' in cols else None
            time_col = 'publish_time' if 'publish_time' in cols else 'create_date_time' if 'create_date_time' in cols else 'create_time'
            like_select = f"`{like_col}` as likes" if like_col else "'0' as likes"
            source_id_field = TABLE_SOURCE_ID_FIELDS[table]
            source_id_select = (
                f"`{source_id_field}`" if source_id_field in cols else "NULL"
            )
            
            query = (f"SELECT '{table.split('_')[0]}' as platform, `content`, `{author_col}` as author, "
                     f"`{time_col}` as ts, {like_select}, {source_id_select} as source_id, "
                     f"'{table}' as source_table "
                     f"FROM `{table}` WHERE `content` LIKE %s")
            all_queries.append(query)

        final_query = f"({' ) UNION ALL ( '.join(all_queries)}) ORDER BY ts DESC LIMIT %s"
        params = (search_term,) * len(comment_tables) + (limit,)
        raw_results = self._execute_query(final_query, params)
        
        formatted = []
        for row in raw_results:
            comment_body = self._clean_text(row.get("content"))
            formatted.append(QueryResult(
                platform=row["platform"],
                content_type="comment",
                title_or_content=comment_body,
                author_nickname=row.get("author"),
                publish_time=self._to_datetime(row.get("ts")),
                engagement={
                    "likes": int(row["likes"])
                    if str(row.get("likes", "")).isdigit()
                    else 0
                },
                source_table=row["source_table"],
                source_id=self._clean_text(row.get("source_id")),
                title="",
                content=comment_body,
            ))
        return DBResponse("get_comments_for_topic", params_for_log, results=formatted, results_count=len(formatted))

    def search_topic_on_platform(
        self,
        platform: Literal['bilibili', 'weibo', 'douyin', 'kuaishou', 'xhs', 'zhihu', 'tieba'],
        topic: str,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: int = 20
    ) -> DBResponse:
        """
        【工具】平台定向搜索: (新增) 在指定的单个社交媒体平台上搜索特定话题。

        Args:
            platform (Literal['bilibili', ...]): 要搜索的平台，必须是七个支持的平台之一。
            topic (str): 要搜索的话题关键词。
            start_date (Optional[str]): 开始日期，格式 'YYYY-MM-DD'。默认为None。
            end_date (Optional[str]): 结束日期，格式 'YYYY-MM-DD'。默认为None。
            limit (int): 返回结果的最大数量，默认为 20。

        Returns:
            DBResponse: 包含在该平台找到的结果列表。
        """
        params_for_log = {'platform': platform, 'topic': topic, 'start_date': start_date, 'end_date': end_date, 'limit': limit}
        logger.info(f"--- TOOL: 平台定向搜索 (params: {params_for_log}) ---")

        all_configs = { 'bilibili': [{'table': 'bilibili_video', 'fields': ['title', 'desc', 'source_keyword'], 'type': 'video', 'time_col': 'create_time', 'time_type': 'sec'}, {'table': 'bilibili_video_comment', 'fields': ['content'], 'type': 'comment'}], 'douyin': [{'table': 'douyin_aweme', 'fields': ['title', 'desc', 'source_keyword'], 'type': 'video', 'time_col': 'create_time', 'time_type': 'sec'}, {'table': 'douyin_aweme_comment', 'fields': ['content'], 'type': 'comment'}], 'kuaishou': [{'table': 'kuaishou_video', 'fields': ['title', 'desc', 'source_keyword'], 'type': 'video', 'time_col': 'create_time', 'time_type': 'ms'}, {'table': 'kuaishou_video_comment', 'fields': ['content'], 'type': 'comment'}], 'weibo': [{'table': 'weibo_note', 'fields': ['content', 'source_keyword'], 'type': 'note', 'time_col': 'create_date_time', 'time_type': 'str'}, {'table': 'weibo_note_comment', 'fields': ['content'], 'type': 'comment'}], 'xhs': [{'table': 'xhs_note', 'fields': ['title', 'desc', 'tag_list', 'source_keyword'], 'type': 'note', 'time_col': 'time', 'time_type': 'ms'}, {'table': 'xhs_note_comment', 'fields': ['content'], 'type': 'comment'}], 'zhihu': [{'table': 'zhihu_content', 'fields': ['title', 'desc', 'content_text', 'source_keyword'], 'type': 'content', 'time_col': 'created_time', 'time_type': 'sec_str'}, {'table': 'zhihu_comment', 'fields': ['content'], 'type': 'comment'}], 'tieba': [{'table': 'tieba_note', 'fields': ['title', 'desc', 'source_keyword'], 'type': 'note', 'time_col': 'publish_time', 'time_type': 'str'}, {'table': 'tieba_comment', 'fields': ['content'], 'type': 'comment'}] }
        
        if platform not in all_configs:
            return DBResponse("search_topic_on_platform", params_for_log, error_message=f"不支持的平台: {platform}")

        search_term, all_results = f"%{topic}%", []
        platform_configs = all_configs[platform]

        time_clause, time_params_tuple = "", ()
        if start_date and end_date:
            try:
                start_dt, end_dt = datetime.strptime(start_date, '%Y-%m-%d'), datetime.strptime(end_date, '%Y-%m-%d') + timedelta(days=1)
            except ValueError:
                return DBResponse("search_topic_on_platform", params_for_log, error_message="日期格式错误，请使用 'YYYY-MM-DD' 格式。")
        else:
            start_dt, end_dt = None, None

        for config in platform_configs:
            table = config['table']
            search_fields = self._available_search_fields(table, config['fields'])
            if not search_fields:
                logger.warning(f"Search skipped {table}: no configured topic fields are available")
                continue
            topic_clause = " OR ".join([f"`{field}` LIKE %s" for field in search_fields])
            query = f"SELECT * FROM `{table}` WHERE {topic_clause}"
            params = [search_term] * len(search_fields)

            if start_dt and end_dt and 'time_col' in config:
                time_col, time_type = config['time_col'], config['time_type']
                if time_type == 'sec': t_params = (int(start_dt.timestamp()), int(end_dt.timestamp()))
                elif time_type == 'ms': t_params = (int(start_dt.timestamp() * 1000), int(end_dt.timestamp() * 1000))
                elif time_type in ['str', 'date_str']: t_params = (start_dt.strftime('%Y-%m-%d'), end_dt.strftime('%Y-%m-%d'))
                else: t_params = (str(int(start_dt.timestamp())), str(int(end_dt.timestamp())))
                
                t_clause = f"`{time_col}` >= %s AND `{time_col}` < %s"
                if table == 'zhihu_content': t_clause = f"CAST(`{time_col}` AS UNSIGNED) >= %s AND CAST(`{time_col}` AS UNSIGNED) < %s"
                
                query += f" AND ({t_clause})"
                params.extend(t_params)

            query += f" ORDER BY id DESC LIMIT %s"
            params.append(limit)

            raw_results = self._execute_query(query, tuple(params))
            for row in raw_results:
                title, body, display_text = self._extract_table_text(row, table)
                time_key = config.get('time_col') and row.get(config.get('time_col'))
                all_results.append(QueryResult(
                    platform=platform,
                    content_type=config['type'],
                    title_or_content=display_text,
                    author_nickname=(
                        row.get('nickname')
                        or row.get('user_nickname')
                        or row.get('user_name')
                    ),
                    url=(
                        row.get('video_url')
                        or row.get('note_url')
                        or row.get('content_url')
                        or row.get('url')
                        or row.get('aweme_url')
                    ),
                    publish_time=self._to_datetime(time_key),
                    engagement=self._extract_engagement(row),
                    source_keyword=row.get('source_keyword'),
                    source_table=table,
                    source_id=self._extract_source_id(row, table),
                    title=title,
                    content=body,
                ))
        
        return DBResponse("search_topic_on_platform", params_for_log, results=all_results, results_count=len(all_results))

# --- 3. 测试与使用示例 ---
def print_response_summary(response: DBResponse):
    """简化的打印函数，用于展示测试结果"""
    if response.error_message:
        logger.info(f"工具 '{response.tool_name}' 执行出错: {response.error_message}")
        return

    params_str = ", ".join(f"{k}='{v}'" for k, v in response.parameters.items())
    logger.info(f"查询: 工具='{response.tool_name}', 参数=[{params_str}]")
    logger.info(f"找到 {response.results_count} 条相关记录。")
    
    # 统一为一个消息输出
    output_lines = []
    output_lines.append("==== 查询结果预览（最多前5条） ====")
    if response.results and len(response.results) > 0:
        for idx, res in enumerate(response.results[:5], 1):
            content_preview = (res.title_or_content.replace('\n', ' ')[:70] + '...') if res.title_or_content and len(res.title_or_content) > 70 else (res.title_or_content or '')
            author_str = res.author_nickname or "N/A"
            publish_time_str = res.publish_time.strftime('%Y-%m-%d %H:%M') if res.publish_time else "N/A"
            hotness_str = f", hotness: {res.hotness_score:.2f}" if getattr(res, "hotness_score", 0) > 0 else ""
            engagement_dict = getattr(res, "engagement", {}) or {}
            engagement_str = ", ".join(f"{k}: {v}" for k, v in engagement_dict.items() if v)
            output_lines.append(
                f"{idx}. [{res.platform.upper()}/{res.content_type}] {content_preview}\n"
                f"   作者: {author_str} | 时间: {publish_time_str}"
                f"{hotness_str} | 源关键词: '{res.source_keyword or 'N/A'}'\n"
                f"   链接: {res.url or 'N/A'}\n"
                f"   互动数据: {{{engagement_str}}}"
            )
    else:
        output_lines.append("暂无相关内容。")
    output_lines.append("=" * 60)
    logger.info('\n'.join(output_lines))

if __name__ == "__main__":
    
    try:
        db_agent_tools = MediaCrawlerDB()
        logger.info("数据库工具初始化成功，开始执行测试场景...\n")
        
        # 场景1: (新) 查找过去一周综合热度最高的内容 (不再需要sort_by)
        response1 = db_agent_tools.search_hot_content(time_period='week', limit=5)
        print_response_summary(response1)

        # 场景2: 查找过去24小时内综合热度最高的内容
        response2 = db_agent_tools.search_hot_content(time_period='24h', limit=5)
        print_response_summary(response2)

        # 场景3: 全局搜索"罗永浩"
        response3 = db_agent_tools.search_topic_globally(topic="罗永浩", limit_per_table=2)
        print_response_summary(response3)

        # 场景4: (新增) 在B站上精确搜索"论文"
        response4 = db_agent_tools.search_topic_on_platform(platform='bilibili', topic="论文", limit=5)
        print_response_summary(response4)

        # 场景5: (新增) 在微博上精确搜索 "许凯" 在特定一天内的内容
        response5 = db_agent_tools.search_topic_on_platform(platform='weibo', topic="许凯", start_date='2025-08-22', end_date='2025-08-22', limit=5)
        print_response_summary(response5)

    except ValueError as e:
        logger.exception(f"初始化失败: {e}")
        logger.exception("请确保相关的数据库环境变量已正确设置, 或在代码中直接提供连接信息。")
    except Exception as e:
        logger.exception(f"测试过程中发生未知错误: {e}")
