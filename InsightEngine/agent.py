"""
Deep Search Agent主类
整合所有模块，实现完整的深度搜索流程
"""

import json
import os
import re
from dataclasses import replace
from datetime import datetime
from typing import Optional, Dict, Any, List, Union
from loguru import logger

from .llms import LLMClient
from .nodes import (
    ReportStructureNode,
    FirstSearchNode, 
    ReflectionNode,
    FirstSummaryNode,
    ReflectionSummaryNode,
    ReportFormattingNode
)
from .state import DEGRADED_SUMMARY, State
from .tools import MediaCrawlerDB, DBResponse, keyword_optimizer, multilingual_sentiment_analyzer
from .utils.config import settings, Settings
from .utils import (
    EvidenceAdmissionPolicy,
    evaluate_evidence_completeness,
    format_search_results_for_prompt,
)
from .utils.evidence_guard import EvidenceGuardError
from .utils.research_errors import (
    AllParagraphsInsufficientError,
    CatalogIntegrityError,
    EvidenceInsufficientError,
    ModelOutputUngroundedError,
    ResearchError,
    RuntimeResearchError,
)
from .utils.mindspider_prefetch import RealtimePrefetchError, build_config_from_settings, run_mindspider_prefetch
from .utils.query_contract import QueryContract
from .utils.query_planner import build_anchored_query_plan
from .utils.topic_filter import (
    filter_topic_relevant_results,
    filter_topic_relevant_results_with_stats,
)


class DeepSearchAgent:
    """Deep Search Agent主类"""
    
    def __init__(self, config: Optional[Settings] = None):
        """
        初始化Deep Search Agent
        
        Args:
            config: 可选配置对象（不填则用全局settings）
        """
        self.config = config or settings
        
        # 初始化LLM客户端
        self.llm_client = self._initialize_llm()
        
        
        # 初始化搜索工具集
        self.search_agency = MediaCrawlerDB()
        
        # 初始化情感分析器
        self.sentiment_analyzer = multilingual_sentiment_analyzer
        
        # 初始化节点
        self._initialize_nodes()
        
        # 状态
        self.state = self._new_state()
        self.query_contract: Optional[QueryContract] = None
        self._closed = False
        self.last_report_path: Optional[str] = None
        
        # 确保输出目录存在
        os.makedirs(self.config.OUTPUT_DIR, exist_ok=True)
        
        logger.info(f"Insight Agent已初始化")
        logger.info(f"使用LLM: {self.llm_client.get_model_info()}")
        logger.info(f"搜索工具集: MediaCrawlerDB (支持5种本地数据库查询工具)")
        logger.info(f"情感分析: WeiboMultilingualSentiment (支持22种语言的情感分析)")
    
    def _initialize_llm(self) -> LLMClient:
        """初始化LLM客户端"""
        return LLMClient(
            api_key=self.config.INSIGHT_ENGINE_API_KEY,
            model_name=self.config.INSIGHT_ENGINE_MODEL_NAME,
            base_url=self.config.INSIGHT_ENGINE_BASE_URL,
        )
    
    def _initialize_nodes(self):
        """初始化处理节点"""
        self.first_search_node = FirstSearchNode(self.llm_client)
        self.reflection_node = ReflectionNode(self.llm_client)
        self.first_summary_node = FirstSummaryNode(self.llm_client)
        self.reflection_summary_node = ReflectionSummaryNode(self.llm_client)
        self.report_formatting_node = ReportFormattingNode(self.llm_client)

    def _new_state(self, **kwargs) -> State:
        mode = str(
            getattr(self.config, "INSIGHT_EVIDENCE_CATALOG_MODE", "global")
            or "global"
        ).strip().lower()
        if mode == "legacy":
            return State(
                evidence_schema_version=1,
                evidence_catalog_mode="legacy",
                **kwargs,
            )
        if mode != "global":
            raise ValueError("INSIGHT_EVIDENCE_CATALOG_MODE must be global or legacy")
        return State(**kwargs)

    def _emit_progress(
        self,
        progress: int,
        status_detail: str,
        phase: str = "researching",
        report_path: Optional[str] = None,
    ):
        """Emit structured progress markers for the MCP wrapper."""
        progress_payload = {
            "_bettafish_progress": {
                "phase": phase,
                "status_detail": status_detail,
                "progress": max(0, min(int(progress), 99)),
            }
        }
        if report_path:
            progress_payload["_bettafish_progress"]["report_path"] = report_path
        progress_json = json.dumps(progress_payload, ensure_ascii=False)
        progress_file = os.getenv("BETTAFISH_PROGRESS_FILE")
        if progress_file:
            try:
                with open(progress_file, "w", encoding="utf-8") as f:
                    f.write(json.dumps(progress_payload["_bettafish_progress"], ensure_ascii=False))
            except OSError:
                pass
        print(progress_json, flush=True)

    def _paragraph_progress(self, paragraph_index: int, stage_ratio: float) -> int:
        """Map per-paragraph work into the front-half progress window."""
        total = max(1, len(self.state.paragraphs))
        normalized = max(0.0, min(float(stage_ratio), 1.0))
        return int(15 + (((paragraph_index + normalized) / total) * 70))
    
    def _validate_date_format(self, date_str: str) -> bool:
        """
        验证日期格式是否为YYYY-MM-DD
        
        Args:
            date_str: 日期字符串
            
        Returns:
            是否为有效格式
        """
        if not date_str:
            return False
        
        # 检查格式
        pattern = r'^\d{4}-\d{2}-\d{2}$'
        if not re.match(pattern, date_str):
            return False
        
        # 检查日期是否有效
        try:
            datetime.strptime(date_str, '%Y-%m-%d')
            return True
        except ValueError:
            return False


    def _query_contract(self) -> QueryContract:
        contract = getattr(self, "query_contract", None)
        query = getattr(getattr(self, "state", None), "query", "")
        if contract is not None and (contract.topic or not query):
            return contract
        contract = QueryContract.from_query(query)
        self.query_contract = contract
        return contract

    def _topic_anchor(self) -> str:
        return self._query_contract().topic

    def _topic_aliases(self) -> tuple[str, ...]:
        return tuple(self._query_contract().topic_aliases or ())

    def _topic_facets(self) -> tuple[str, ...]:
        return tuple(self._query_contract().facets or ())

    def _topic_contract_for_filter(
        self,
        topic_anchor: str = "",
        topic_aliases: tuple[str, ...] = (),
        facets: tuple[str, ...] = (),
    ) -> Dict[str, Any]:
        contract = self._query_contract()
        return {
            "topic": topic_anchor or contract.topic,
            "topic_aliases": tuple(topic_aliases or contract.topic_aliases or ()),
            "facets": tuple(facets or contract.facets or ()),
            "original_query": contract.original_query,
        }

    def _filter_search_response_by_topic(
        self,
        response: DBResponse,
        topic_contract: Any,
        generated_query: str,
    ) -> DBResponse:
        """Keep only body-grounded evidence from the active crawl."""
        if not response or not getattr(response, "results", None):
            return response

        if isinstance(topic_contract, str):
            topic_anchor_for_log = topic_contract
            filter_contract = {
                "topic": topic_contract,
                "topic_aliases": (),
                "original_query": topic_contract,
            }
        else:
            filter_contract = topic_contract
            topic_anchor_for_log = (
                topic_contract.get("topic", "")
                if isinstance(topic_contract, dict)
                else getattr(topic_contract, "topic", "")
            )

        original_count = len(response.results)
        parameters = getattr(response, "parameters", None)
        realtime = response.tool_name == "search_topic_realtime"
        crawl_keywords = (
            tuple(parameters.get("crawl_keywords", ()) or ())
            if realtime and parameters is not None
            else ()
        )
        outcome = filter_topic_relevant_results_with_stats(
            response.results,
            filter_contract,
            generated_query=generated_query,
            crawl_keywords=crawl_keywords,
        )
        response.results = list(outcome.results)
        response.results_count = len(response.results)
        if parameters is not None:
            parameters["topic_anchor"] = topic_anchor_for_log
            if isinstance(filter_contract, dict):
                parameters["topic_aliases"] = list(
                    filter_contract.get("topic_aliases", ())
                )
                parameters["facets"] = list(filter_contract.get("facets", ()))
            parameters["topic_filtered_count"] = original_count - len(
                response.results
            )
            parameters.setdefault(
                "body_topic_matches", outcome.body_topic_matches
            )
            parameters["keyword_only_hit_dropped"] = int(
                parameters.get("keyword_only_hit_dropped", 0) or 0
            ) + outcome.keyword_only_hit_dropped
            parameters["provenance_mismatch_dropped"] = int(
                parameters.get("provenance_mismatch_dropped", 0) or 0
            ) + outcome.provenance_mismatch_dropped
        if original_count != len(response.results):
            logger.warning(
                "Topic filter counts: dropped={} keyword_only_hit_dropped={} "
                "provenance_mismatch_dropped={}",
                original_count - len(response.results),
                outcome.keyword_only_hit_dropped,
                outcome.provenance_mismatch_dropped,
            )
        return response

    def _automatic_sentiment_enabled(self, kwargs: Dict[str, Any]) -> bool:
        """Return whether search tools should run automatic sentiment analysis."""
        if "enable_sentiment" in kwargs:
            return bool(kwargs["enable_sentiment"])
        return bool(getattr(self.config, "ENABLE_SENTIMENT_ANALYSIS", True))

    def execute_search_tool(self, tool_name: str, query: str, **kwargs) -> DBResponse:
        """
        执行指定的数据库查询工具（集成关键词优化中间件和情感分析）
        
        Args:
            tool_name: 工具名称，可选值：
                - "search_hot_content": 查找热点内容
                - "search_topic_globally": 全局话题搜索
                - "search_topic_by_date": 按日期搜索话题
                - "get_comments_for_topic": 获取话题评论
                - "search_topic_on_platform": 平台定向搜索
                - "analyze_sentiment": 对查询结果进行情感分析
            query: 搜索关键词/话题
            **kwargs: 额外参数（如start_date, end_date, platform, limit, enable_sentiment等）
                     enable_sentiment: 是否自动对搜索结果进行情感分析（默认True）
            
        Returns:
            DBResponse对象（可能包含情感分析结果）
        """
        logger.info(f"  → 执行数据库查询工具: {tool_name}")
        contract = self._query_contract()
        topic_anchor = kwargs.get("topic_anchor") or contract.topic or query
        topic_aliases = tuple(kwargs.get("topic_aliases") or contract.topic_aliases or ())
        facets = tuple(kwargs.get("facets") or contract.facets or ())
        topic_contract = self._topic_contract_for_filter(topic_anchor, topic_aliases, facets)

        if tool_name == "search_topic_realtime":
            limit_per_table = self.config.DEFAULT_SEARCH_TOPIC_GLOBALLY_LIMIT_PER_TABLE
            realtime_kwargs = {
                key: kwargs.get(key)
                for key in (
                    "crawl_started_at",
                    "crawl_finished_at",
                    "crawl_keywords",
                    "platforms",
                    "publication_start_date",
                    "publication_end_date",
                    "platform_windows",
                )
            }
            required_realtime_keys = (
                "crawl_started_at",
                "crawl_finished_at",
                "crawl_keywords",
                "platforms",
            )
            if any(
                realtime_kwargs[key] in (None, "", [])
                for key in required_realtime_keys
            ):
                return DBResponse(
                    "search_topic_realtime",
                    {**kwargs, "topic_anchor": topic_anchor},
                    error_message="search_topic_realtime requires complete crawl metadata",
                )
            realtime_kwargs = {
                key: value
                for key, value in realtime_kwargs.items()
                if value is not None
            }
            response = self.search_agency.search_topic_realtime(
                topic=topic_anchor,
                topic_aliases=topic_aliases,
                limit_per_table=limit_per_table,
                **realtime_kwargs,
            )
            response = self._filter_search_response_by_topic(response, topic_contract, query)
            if self._automatic_sentiment_enabled(kwargs) and response.results:
                sentiment_analysis = self._perform_sentiment_analysis(response.results)
                if sentiment_analysis:
                    response.parameters["sentiment_analysis"] = sentiment_analysis
            return response
        
        # 对于热点内容搜索，不需要关键词优化（因为不需要query参数）
        if tool_name == "search_hot_content":
            time_period = kwargs.get("time_period", "week")
            limit = kwargs.get("limit", 100)
            response = self.search_agency.search_hot_content(time_period=time_period, limit=limit)
            response = self._filter_search_response_by_topic(response, topic_contract, query)
            
            # 检查是否需要进行情感分析
            enable_sentiment = self._automatic_sentiment_enabled(kwargs)
            if enable_sentiment and response.results and len(response.results) > 0:
                logger.info(f"  🎭 开始对热点内容进行情感分析...")
                sentiment_analysis = self._perform_sentiment_analysis(response.results)
                if sentiment_analysis:
                    # 将情感分析结果添加到响应的parameters中
                    response.parameters["sentiment_analysis"] = sentiment_analysis
                    logger.info(f"  ✅ 情感分析完成")
            
            return response
        
        # 独立情感分析工具
        if tool_name == "analyze_sentiment":
            texts = kwargs.get("texts", query)  # 可以通过texts参数传递，或使用query
            sentiment_result = self.analyze_sentiment_only(texts)
            
            # 构建DBResponse格式的响应
            return DBResponse(
                tool_name="analyze_sentiment",
                parameters={
                    "texts": texts if isinstance(texts, list) else [texts],
                    **kwargs
                },
                results=[],  # 情感分析不返回搜索结果
                results_count=0,
                metadata=sentiment_result
            )
        
        # 对于需要搜索词的工具，使用关键词优化中间件
        optimized_response = keyword_optimizer.optimize_keywords(
            original_query=query,
            context=f"使用{tool_name}工具进行查询"
        )
        
        logger.info(f"  🔍 原始查询: '{query}'")
        logger.info(f"  ✨ 优化后关键词: {optimized_response.optimized_keywords}")
        planned_keywords = build_anchored_query_plan(
            query,
            topic_anchor,
            optimized_response.optimized_keywords,
            topic_aliases=topic_aliases,
            facets=facets,
            max_queries=getattr(self.config, "MAX_ANCHORED_SEARCH_QUERIES", 12),
        )
        logger.info(f"  🧭 锚定执行查询: {planned_keywords}")
        
        # 使用优化后的关键词进行多次查询并整合结果
        all_results = []
        total_count = 0
        
        for keyword in planned_keywords:
            logger.info(f"    查询关键词: '{keyword}'")
            
            try:
                if tool_name == "search_topic_globally":
                    # 使用配置文件中的默认值，忽略agent提供的limit_per_table参数
                    limit_per_table = self.config.DEFAULT_SEARCH_TOPIC_GLOBALLY_LIMIT_PER_TABLE
                    response = self.search_agency.search_topic_globally(topic=keyword, limit_per_table=limit_per_table)
                elif tool_name == "search_topic_by_date":
                    start_date = kwargs.get("start_date")
                    end_date = kwargs.get("end_date")
                    # 使用配置文件中的默认值，忽略agent提供的limit_per_table参数
                    limit_per_table = self.config.DEFAULT_SEARCH_TOPIC_BY_DATE_LIMIT_PER_TABLE
                    if not start_date or not end_date:
                        raise ValueError("search_topic_by_date工具需要start_date和end_date参数")
                    response = self.search_agency.search_topic_by_date(topic=keyword, start_date=start_date, end_date=end_date, limit_per_table=limit_per_table)
                elif tool_name == "get_comments_for_topic":
                    # 使用配置文件中的默认值，按关键词数量分配，但保证最小值
                    limit = self.config.DEFAULT_GET_COMMENTS_FOR_TOPIC_LIMIT // len(optimized_response.optimized_keywords)
                    limit = max(limit, 50)
                    response = self.search_agency.get_comments_for_topic(topic=keyword, limit=limit)
                elif tool_name == "search_topic_on_platform":
                    platform = kwargs.get("platform")
                    start_date = kwargs.get("start_date")
                    end_date = kwargs.get("end_date")
                    # 使用配置文件中的默认值，按关键词数量分配，但保证最小值
                    limit = self.config.DEFAULT_SEARCH_TOPIC_ON_PLATFORM_LIMIT // len(optimized_response.optimized_keywords)
                    limit = max(limit, 30)
                    if not platform:
                        raise ValueError("search_topic_on_platform工具需要platform参数")
                    response = self.search_agency.search_topic_on_platform(platform=platform, topic=keyword, start_date=start_date, end_date=end_date, limit=limit)
                else:
                    logger.info(f"    未知的搜索工具: {tool_name}，使用默认全局搜索")
                    response = self.search_agency.search_topic_globally(topic=keyword, limit_per_table=self.config.DEFAULT_SEARCH_TOPIC_GLOBALLY_LIMIT_PER_TABLE)
                
                # 收集结果
                if response.results:
                    logger.info(f"     找到 {len(response.results)} 条结果")
                    all_results.extend(response.results)
                    total_count += len(response.results)
                else:
                    logger.info(f"     未找到结果")
                    
            except Exception as e:
                logger.error(f"      查询'{keyword}'时出错: {str(e)}")
                continue

        realtime_global_fallback_used = False
        if (
            tool_name == "search_topic_by_date"
            and kwargs.get("realtime_fallback_global")
            and not all_results
        ):
            logger.warning("  实时日期窗口未找到证据，使用同一批锚定关键词进行全局兜底检索")
            global_limit = getattr(
                self.config,
                "DEFAULT_SEARCH_TOPIC_GLOBALLY_LIMIT_PER_TABLE",
                self.config.DEFAULT_SEARCH_TOPIC_BY_DATE_LIMIT_PER_TABLE,
            )
            for keyword in planned_keywords:
                logger.info(f"    兜底查询关键词: '{keyword}'")
                try:
                    response = self.search_agency.search_topic_globally(
                        topic=keyword,
                        limit_per_table=global_limit,
                    )
                    if response.results:
                        logger.info(f"     兜底找到 {len(response.results)} 条结果")
                        all_results.extend(response.results)
                        total_count += len(response.results)
                    else:
                        logger.info("     兜底未找到结果")
                except Exception as e:
                    logger.error(f"      兜底查询'{keyword}'时出错: {str(e)}")
                    continue
            realtime_global_fallback_used = bool(all_results)
        
        # 去重和整合结果
        unique_results = self._deduplicate_results(all_results)
        pre_filter_count = len(unique_results)
        unique_results = filter_topic_relevant_results(unique_results, topic_contract, generated_query=query)
        filtered_count = pre_filter_count - len(unique_results)
        if filtered_count:
            logger.warning(f"  Topic filter: dropped {filtered_count} off-topic search results for anchor '{topic_anchor}'")
        logger.info(f"  总计找到 {total_count} 条结果，去重后 {len(unique_results)} 条")
        
        # 构建整合后的响应
        integrated_response = DBResponse(
            tool_name=f"{tool_name}_optimized",
            parameters={
                "original_query": query,
                "optimized_keywords": planned_keywords,
                "raw_optimized_keywords": optimized_response.optimized_keywords,
                "optimization_reasoning": optimized_response.reasoning,
                "topic_anchor": topic_anchor,
                "topic_aliases": list(topic_aliases),
                "facets": list(facets),
                "topic_filtered_count": filtered_count,
                "realtime_global_fallback_used": realtime_global_fallback_used,
                **kwargs
            },
            results=unique_results,
            results_count=len(unique_results)
        )
        
        # 检查是否需要进行情感分析
        enable_sentiment = self._automatic_sentiment_enabled(kwargs)
        if enable_sentiment and unique_results and len(unique_results) > 0:
            logger.info(f"  🎭 开始对搜索结果进行情感分析...")
            sentiment_analysis = self._perform_sentiment_analysis(unique_results)
            if sentiment_analysis:
                # 将情感分析结果添加到响应的parameters中
                integrated_response.parameters["sentiment_analysis"] = sentiment_analysis
                logger.info(f"  ✅ 情感分析完成")
        
        return integrated_response
    
    def _deduplicate_results(self, results: List) -> List:
        """
        去重搜索结果
        """
        seen = set()
        unique_results = []
        
        for result in results:
            evidence_ids = tuple(getattr(result, "evidence_ids", ()) or ())
            evidence_id = getattr(result, "evidence_id", "") or (
                evidence_ids[0] if evidence_ids else ""
            )
            source_id = str(getattr(result, "source_id", "") or "").strip()
            if evidence_id:
                identifier = ("evidence_id", str(evidence_id))
            elif source_id:
                identifier = (
                    "source",
                    str(getattr(result, "platform", "") or ""),
                    str(getattr(result, "source_table", "") or ""),
                    str(getattr(result, "content_type", "") or ""),
                    source_id,
                )
            elif str(getattr(result, "content_type", "") or "") == "comment":
                identifier = ("comment_content", result.title_or_content[:100])
            elif result.url:
                identifier = ("url", result.url)
            else:
                identifier = ("content", result.title_or_content[:100])
            if identifier not in seen:
                seen.add(identifier)
                unique_results.append(result)
        
        return unique_results

    @staticmethod
    def _search_result_to_evidence(result, search_query: str) -> Dict[str, Any]:
        display_text = result.title_or_content or ""
        return {
            "title": result.title or display_text,
            "url": result.url or "",
            "content": result.content or display_text,
            "score": result.hotness_score,
            "published_date": (
                result.publish_time.isoformat() if result.publish_time else None
            ),
            "platform": result.platform,
            "source_table": result.source_table,
            "source_keyword": result.source_keyword or search_query,
            "content_type": result.content_type,
            "source_id": getattr(result, "source_id", "") or "",
            "evidence_id": getattr(result, "evidence_id", "") or "",
            "evidence_ids": list(getattr(result, "evidence_ids", ()) or ()),
            "parent_source_id": getattr(result, "parent_source_id", "") or "",
            "parent_source_table": (
                getattr(result, "parent_source_table", "") or ""
            ),
            "parent_subject_verified": (
                getattr(result, "parent_subject_verified", False) is True
            ),
            "author": result.author_nickname,
            "engagement": result.engagement,
        }

    def _register_evidence_results(
        self,
        paragraph_index: int,
        search_query: str,
        search_results: List[Dict[str, Any]],
        *,
        enforce_admission: bool = True,
    ) -> List[Dict[str, Any]]:
        """Admit and register evidence before it mutates paragraph state."""
        paragraph = self.state.paragraphs[paragraph_index]
        rows = list(search_results or [])
        if self.state.evidence_catalog_mode == "legacy":
            paragraph.research.add_search_results(search_query, rows)
            return rows

        contract = self._query_contract()
        policy = EvidenceAdmissionPolicy(contract)
        admission_rejected_subject = 0
        admission_rejected_facet = 0
        history_before = len(paragraph.research.search_history)
        accepted = []
        for raw in rows:
            decision = policy.evaluate(raw)
            if enforce_admission:
                if not decision.accepted:
                    admission_rejected_subject += int(
                        "SUBJECT_MISSING" in decision.reason_codes
                    )
                    admission_rejected_facet += int(
                        "FACET_MISSING" in decision.reason_codes
                    )
                    continue
            labeled = dict(raw)
            labeled["matched_facets"] = list(decision.matched_facets)
            registration = self.state.evidence_catalog.register(labeled)
            entry = next(
                item
                for item in self.state.evidence_catalog.entries
                if item.evidence_key == registration.evidence_key
            )
            enriched = dict(labeled)
            enriched.update(
                {
                    "source_id": entry.source_id,
                    "evidence_key": entry.evidence_key,
                    "citation_id": entry.citation_id,
                    "evidence_ids": list(entry.evidence_ids),
                    "matched_facets": list(entry.matched_facets),
                }
            )
            paragraph.research.add_evidence_ref(entry.evidence_key)
            paragraph.research.add_search_results(search_query, [enriched])
            accepted.append(enriched)
        self.state.evidence_ids = list(self.state.evidence_catalog.evidence_ids)
        accepted_search_history = (
            len(paragraph.research.search_history) - history_before
        )
        logger.info(
            "证据准入计数: paragraph={} admission_rejected_subject={} "
            "admission_rejected_facet={} accepted_search_history={}",
            paragraph_index,
            admission_rejected_subject,
            admission_rejected_facet,
            accepted_search_history,
        )
        return accepted

    def _ensure_paragraph_evidence_completeness(self, paragraph_index: int):
        """Evaluate coverage, run one bounded targeted retrieval, then fail closed."""
        if self.state.evidence_catalog_mode != "global":
            return None

        paragraph = self.state.paragraphs[paragraph_index]
        contract = self._query_contract()

        def evaluate():
            return evaluate_evidence_completeness(
                [item.to_dict() for item in paragraph.research.search_history],
                contract=contract,
                section_title=paragraph.title,
                section_content=paragraph.content,
                section_kind=paragraph.section_kind,
                required_dimensions=paragraph.required_dimensions,
                optional_dimensions=paragraph.optional_dimensions,
            )

        completeness = evaluate()
        attempts_used = 0
        if completeness.targeted_query_facets:
            attempts_used = 1
            targeted_results = self._retrieve_completeness_evidence(
                paragraph_index,
                completeness,
            )
            self._register_evidence_results(
                paragraph_index,
                " ".join((contract.topic, *completeness.targeted_query_facets)),
                targeted_results,
            )
            completeness = evaluate()

        if completeness.missing_mandatory_dimensions:
            paragraph.research.evidence_completeness = completeness.as_prompt_payload()
            raise EvidenceInsufficientError(
                "段落必需证据覆盖不足: {}".format(
                    ",".join(completeness.missing_mandatory_dimensions)
                ),
                attempts_used=attempts_used,
                reason_codes=completeness.reason_codes,
            )
        paragraph.research.evidence_completeness = completeness.as_prompt_payload()
        return completeness

    def _retrieve_completeness_evidence(self, paragraph_index: int, completeness):
        """Execute one deterministic query for the evaluator's missing facets."""
        contract = self._query_contract()
        targeted_query = " ".join((contract.topic, *completeness.targeted_query_facets))
        search_kwargs = {
            "topic_anchor": contract.topic,
            "topic_aliases": tuple(contract.topic_aliases),
            "facets": tuple(completeness.targeted_query_facets),
        }
        realtime_context = self._realtime_query_context()
        if realtime_context:
            search_tool = "search_topic_realtime"
            search_kwargs.update(realtime_context)
        else:
            date_range = dict(contract.date_range)
            start_date = date_range.get("start_date") or date_range.get("start")
            end_date = date_range.get("end_date") or date_range.get("end")
            if start_date and end_date:
                search_tool = "search_topic_by_date"
                search_kwargs.update({"start_date": start_date, "end_date": end_date})
            else:
                search_tool = "search_topic_globally"

        response = self.execute_search_tool(search_tool, targeted_query, **search_kwargs)
        if not response or not response.results:
            return []
        max_results = len(response.results)
        if self.config.MAX_SEARCH_RESULTS_FOR_LLM > 0:
            max_results = min(max_results, self.config.MAX_SEARCH_RESULTS_FOR_LLM)
        return [
            self._search_result_to_evidence(result, targeted_query)
            for result in self._select_platform_balanced_results(
                response.results,
                max_results,
            )
        ]
    
    def _perform_sentiment_analysis(self, results: List) -> Optional[Dict[str, Any]]:
        """
        对搜索结果执行情感分析
        
        Args:
            results: 搜索结果列表
            
        Returns:
            情感分析结果字典，如果失败则返回None
        """
        try:
            # 初始化情感分析器（如果尚未初始化且未被禁用）
            if not self.sentiment_analyzer.is_initialized and not self.sentiment_analyzer.is_disabled:
                logger.info("    初始化情感分析模型...")
                if not self.sentiment_analyzer.initialize():
                    logger.info("     情感分析模型初始化失败，将直接透传原始文本")
            elif self.sentiment_analyzer.is_disabled:
                logger.info("     情感分析功能已禁用，直接透传原始文本")

            # 将查询结果转换为字典格式
            results_dict = []
            for result in results:
                result_dict = {
                    "content": result.content or result.title_or_content,
                    "platform": result.platform,
                    "author": result.author_nickname,
                    "url": result.url,
                    "publish_time": str(result.publish_time) if result.publish_time else None
                }
                results_dict.append(result_dict)
            
            # 执行情感分析
            sentiment_analysis = self.sentiment_analyzer.analyze_query_results(
                query_results=results_dict,
                text_field="content",
                min_confidence=0.5
            )
            
            return sentiment_analysis.get("sentiment_analysis")
            
        except Exception as e:
            logger.exception(f"    ❌ 情感分析过程中发生错误: {str(e)}")
            return None
    
    def analyze_sentiment_only(self, texts: Union[str, List[str]]) -> Dict[str, Any]:
        """
        独立的情感分析工具
        
        Args:
            texts: 单个文本或文本列表
            
        Returns:
            情感分析结果
        """
        logger.info(f"  → 执行独立情感分析")
        
        try:
            # 初始化情感分析器（如果尚未初始化且未被禁用）
            if not self.sentiment_analyzer.is_initialized and not self.sentiment_analyzer.is_disabled:
                logger.info("    初始化情感分析模型...")
                if not self.sentiment_analyzer.initialize():
                    logger.info("     情感分析模型初始化失败，将直接透传原始文本")
            elif self.sentiment_analyzer.is_disabled:
                logger.warning("     情感分析功能已禁用，直接透传原始文本")
            
            # 执行分析
            if isinstance(texts, str):
                result = self.sentiment_analyzer.analyze_single_text(texts)
                result_dict = result.__dict__
                response = {
                    "success": result.success and result.analysis_performed,
                    "total_analyzed": 1 if result.analysis_performed and result.success else 0,
                    "results": [result_dict]
                }
                if not result.analysis_performed:
                    response["success"] = False
                    response["warning"] = result.error_message or "情感分析功能不可用，已直接返回原始文本"
                return response
            else:
                texts_list = list(texts)
                batch_result = self.sentiment_analyzer.analyze_batch(texts_list, show_progress=True)
                response = {
                    "success": batch_result.analysis_performed and batch_result.success_count > 0,
                    "total_analyzed": batch_result.total_processed if batch_result.analysis_performed else 0,
                    "success_count": batch_result.success_count,
                    "failed_count": batch_result.failed_count,
                    "average_confidence": batch_result.average_confidence if batch_result.analysis_performed else 0.0,
                    "results": [result.__dict__ for result in batch_result.results]
                }
                if not batch_result.analysis_performed:
                    warning = next(
                        (r.error_message for r in batch_result.results if r.error_message),
                        "情感分析功能不可用，已直接返回原始文本"
                    )
                    response["success"] = False
                    response["warning"] = warning
                return response
                
        except Exception as e:
            logger.exception(f"    ❌ 情感分析过程中发生错误: {str(e)}")
            return {
                "success": False,
                "error": str(e),
                "results": []
            }
    
    def _initialize_research_contract(
        self,
        query: str,
        query_contract: Optional[QueryContract] = None,
    ) -> QueryContract:
        """Set the immutable contract once at the start of a research run."""
        if query_contract is not None and not isinstance(query_contract, QueryContract):
            raise ValueError("query_contract must be a QueryContract")
        if (
            query_contract is not None
            and str(query or "").strip() != query_contract.original_query.strip()
        ):
            raise ValueError("query must match query_contract.original_query")
        contract = query_contract or QueryContract.from_query(query)
        self.query_contract = contract
        self.state = self._new_state(query=contract.original_query)
        return contract

    def research(
        self,
        query: str,
        save_report: bool = True,
        *,
        query_contract: Optional[QueryContract] = None,
    ) -> str:
        """
        执行深度研究
        
        Args:
            query: 研究查询
            save_report: 是否保存报告到文件
            
        Returns:
            最终报告内容
        """
        logger.info(f"\n{'='*60}")
        logger.info(f"开始深度研究: {query}")
        logger.info(f"{'='*60}")
        self._emit_progress(2, "starting_research")
        
        try:
            self._initialize_research_contract(query, query_contract)

            if getattr(self.config, "ENABLE_REALTIME_MINDS", False):
                self._emit_progress(3, "mindspider_realtime_prefetch", phase="prefetching")
                # Crawlers receive only the deterministic topic anchor, never the
                # full report instruction that may contain process prose.
                self.state.realtime_prefetch = self._run_realtime_prefetch(self.query_contract)
                logger.info(f"MindSpider实时采集元数据: {self.state.realtime_prefetch}")
                self._realtime_query_context()

            # Step 1: 生成报告结构
            self._emit_progress(5, "generating_report_structure")
            self._generate_report_structure(self.query_contract.original_query)
            self._emit_progress(15, f"report_structure_ready_{len(self.state.paragraphs)}_paragraphs")
            
            # Step 2: 处理每个段落
            self._process_paragraphs()
            self._abort_realtime_report_without_evidence()
            
            # Step 3: 生成最终报告
            self._emit_progress(90, "generating_final_report", phase="finalizing")
            final_report = self._generate_final_report()
            
            # Step 4: 保存报告
            if save_report:
                self._save_report(final_report)
                self._emit_progress(98, "report_saved", phase="finalizing")

            logger.info("深度研究完成！")
            
            return final_report
            
        except Exception as e:
            classified_error = e if isinstance(e, ResearchError) else RuntimeResearchError(
                str(e),
                failure_stage="research_runtime",
            )
            error_code = classified_error.error_code
            failure_stage = classified_error.failure_stage
            severity = "critical" if error_code in {"CATALOG_INTEGRITY", "POLICY_INVALID"} else "error"
            failure_logger = logger.bind(
                event="research_task_failed",
                error_code=error_code,
                severity=severity,
                failure_stage=failure_stage,
                task_action="fail_task",
                job_id=getattr(self.state, "job_id", ""),
                crawl_id=getattr(self.state, "crawl_id", ""),
            )
            if severity == "critical":
                failure_logger.exception(f"研究过程中发生致命错误: {str(classified_error)}")
            else:
                failure_logger.exception(f"研究过程中发生错误: {str(classified_error)}")
            if classified_error is e:
                raise
            raise classified_error from e

    def research_from_crawl_evidence(
        self,
        *,
        contract: QueryContract,
        job_id: str,
        crawl_id: str,
        contract_id: str,
        evidence_records: List[Dict[str, Any]],
        save_report: bool = True,
    ) -> str:
        """Build a report only from accepted evidence owned by one crawl contract."""
        from mcp_server.error_codes import (
            CONTRACT_MISMATCH,
            EVIDENCE_LINK_FAILED,
            NO_RELEVANT_EVIDENCE,
            StructuredCrawlError,
        )

        if (
            not str(job_id).strip()
            or not str(crawl_id).strip()
            or not isinstance(contract, QueryContract)
            or contract.contract_id != str(contract_id)
        ):
            raise StructuredCrawlError(CONTRACT_MISMATCH, "QueryContract identity mismatch")
        records = list(evidence_records or [])
        if not records:
            raise StructuredCrawlError(
                NO_RELEVANT_EVIDENCE,
                f"No accepted evidence belongs to {crawl_id}",
            )

        evidence_ids = []
        search_history = []
        for record in records:
            if (
                str(record.get("crawl_id") or "") != str(crawl_id)
                or str(record.get("contract_id") or "") != contract.contract_id
                or str(record.get("platform") or "") not in set(contract.platforms)
            ):
                raise StructuredCrawlError(
                    CONTRACT_MISMATCH,
                    f"Evidence ownership mismatch for {crawl_id}",
                )
            if not record.get("accepted"):
                raise StructuredCrawlError(
                    EVIDENCE_LINK_FAILED,
                    f"Rejected evidence cannot enter Insight for {crawl_id}",
                )
            evidence_id = str(record.get("evidence_id") or "").strip()
            source_id = str(record.get("source_id") or "").strip()
            source_url = str(record.get("source_url") or "").strip()
            if not evidence_id or not source_id or not source_url or evidence_id in evidence_ids:
                raise StructuredCrawlError(
                    EVIDENCE_LINK_FAILED,
                    f"Evidence ID/source ID/source URL is invalid for {crawl_id}",
                )
            title = str(record.get("title") or source_id).strip()
            content = " ".join(str(record.get("content") or title).split())
            search_history.append(
                {
                    "query": str(record.get("source_keyword") or contract.topic),
                    "url": source_url,
                    "title": title,
                    "content": content,
                    "source_keyword": str(record.get("source_keyword") or contract.topic),
                    "platform": str(record.get("platform") or ""),
                    "source_table": str(record.get("source_table") or ""),
                    "content_type": str(record.get("content_type") or "content"),
                    "source_id": source_id,
                    "evidence_id": evidence_id,
                    "evidence_ids": [evidence_id],
                    "parent_source_id": str(
                        record.get("parent_source_id") or ""
                    ),
                    "parent_source_table": str(
                        record.get("parent_source_table") or ""
                    ),
                    "parent_subject_verified": (
                        record.get("parent_subject_verified") is True
                    ),
                    "score": record.get("relevance_score"),
                }
            )
            evidence_ids.append(evidence_id)

        self.query_contract = contract
        state_kwargs = dict(
            query=contract.original_query,
            report_title=f"{contract.topic}结构化实时舆情证据报告",
            job_id=str(job_id),
            crawl_id=str(crawl_id),
            contract_id=contract.contract_id,
        )
        if getattr(self.config, "INSIGHT_EVIDENCE_CATALOG_MODE", "global") == "legacy":
            state_kwargs["evidence_ids"] = evidence_ids
        self.state = self._new_state(**state_kwargs)
        paragraph_index = self.state.add_paragraph("本次抓取证据", contract.topic)
        paragraph = self.state.paragraphs[paragraph_index]
        accepted_history = self._register_evidence_results(
            paragraph_index,
            contract.topic,
            search_history,
            enforce_admission=False,
        )
        summary_lines = [
            f"{item['content']}[{item.get('citation_id') or f'S{index}'}]"
            for index, item in enumerate(accepted_history, 1)
        ]
        paragraph.research.latest_summary = "\n".join(summary_lines)
        paragraph.research.summary_status = "grounded"
        paragraph.research.mark_completed()
        final_report = self._generate_final_report()
        if save_report:
            self._save_report(final_report)
        return final_report

    def _run_realtime_prefetch(self, contract: QueryContract) -> Dict[str, Any]:
        if not isinstance(contract, QueryContract):
            raise ValueError("realtime prefetch requires a QueryContract")
        prefetch_config = build_config_from_settings(
            self.config,
            platforms_override=contract.platforms,
        )
        if prefetch_config is None:
            return {
                "enabled": True,
                "query": contract.topic,
                "success": False,
                "error": "REALTIME_MINDS_SPIDER_PLATFORMS is empty",
            }
        if contract.platforms:
            prefetch_config = replace(
                prefetch_config,
                platforms=list(contract.platforms),
            )
        return run_mindspider_prefetch(
            contract.topic,
            prefetch_config,
            facets=contract.facets,
            topic_aliases=contract.topic_aliases,
            query_contract=contract,
        )

    def _result_platform_key(self, result: Any) -> str:
        platform = str(getattr(result, "platform", "") or "").strip()
        if platform:
            return platform
        source_table = str(getattr(result, "source_table", "") or "").strip()
        if source_table:
            return source_table.split("_", 1)[0]
        url = str(getattr(result, "url", "") or "").strip()
        if "://" in url:
            parts = url.split("/")
            if len(parts) > 2:
                return parts[2]
        return url or "unknown"

    def _select_platform_balanced_results(self, results: List[Any], max_results: int) -> List[Any]:
        if max_results <= 0 or len(results) <= max_results:
            return list(results)

        buckets: Dict[str, List[Any]] = {}
        order: List[str] = []
        for result in results:
            key = self._result_platform_key(result)
            if key not in buckets:
                buckets[key] = []
                order.append(key)
            buckets[key].append(result)

        selected: List[Any] = []
        indexes = {key: 0 for key in order}
        while len(selected) < max_results:
            added = False
            for key in order:
                index = indexes[key]
                if index >= len(buckets[key]):
                    continue
                selected.append(buckets[key][index])
                indexes[key] += 1
                added = True
                if len(selected) >= max_results:
                    break
            if not added:
                break
        return selected

    def _fresh_date_range(self) -> Optional[Dict[str, str]]:
        metadata = getattr(self.state, "realtime_prefetch", {}) or {}
        if not metadata.get("enabled"):
            return None
        start_date = metadata.get("fresh_start_date")
        end_date = metadata.get("fresh_end_date")
        if not start_date or not end_date:
            return None
        return {"start_date": start_date, "end_date": end_date}

    def _contract_publication_date_range(self) -> Optional[Dict[str, str]]:
        contract = self._query_contract()
        values = dict(contract.date_range or ())
        start = values.get("publication_start_date") or values.get("start_date") or values.get("start")
        end = values.get("publication_end_date") or values.get("end_date") or values.get("end")
        result: Dict[str, str] = {}
        for value, output_key in (
            (start, "publication_start_date"),
            (end, "publication_end_date"),
        ):
            if value is None:
                continue
            if not isinstance(value, str) or not self._validate_date_format(value):
                raise ValueError(f"{output_key} must use YYYY-MM-DD format")
            result[output_key] = value
        return result or None

    def _realtime_query_context(self) -> Optional[Dict[str, Any]]:
        metadata = getattr(self.state, "realtime_prefetch", {}) or {}
        if not metadata.get("enabled"):
            return None
        if metadata.get("success") is not True:
            raise RealtimePrefetchError(
                metadata.get("error") or "MindSpider realtime prefetch failed"
            )
        successful_platforms = metadata.get("successful_platforms")
        platforms = successful_platforms if successful_platforms is not None else metadata.get("platforms")
        context = {
            "crawl_started_at": metadata.get("started_at"),
            "crawl_finished_at": metadata.get("finished_at"),
            "crawl_keywords": metadata.get("keywords"),
            "platforms": platforms,
        }
        if not all(
            (
                context["crawl_started_at"],
                context["crawl_finished_at"],
                context["crawl_keywords"],
                context["platforms"],
            )
        ):
            raise RealtimePrefetchError(
                "MindSpider realtime prefetch returned incomplete provenance metadata"
            )
        publication_range = self._contract_publication_date_range()
        if publication_range:
            context.update(publication_range)
        if metadata.get("platform_windows"):
            context["platform_windows"] = metadata["platform_windows"]
        return context

    def _abort_realtime_report_without_evidence(self) -> None:
        """Stop realtime Insight reports before formatting when no DB evidence was found."""
        if not getattr(self.config, "ENABLE_REALTIME_MINDS", False):
            return

        try:
            self._realtime_query_context()
        except RealtimePrefetchError as exc:
            message = f"实时采集证据边界无效，禁止生成或保存报告：{exc}"
            logger.warning(message)
            self._emit_progress(89, "invalid_realtime_evidence_context", phase="failed")
            raise CatalogIntegrityError(
                message,
                failure_stage="realtime_evidence_boundary",
            ) from exc

        search_history_count = sum(
            len(getattr(paragraph.research, "search_history", []) or [])
            for paragraph in self.state.paragraphs
        )
        if search_history_count > 0:
            return

        prefetch = getattr(self.state, "realtime_prefetch", {}) or {}
        crawler_result = prefetch.get("crawler_result") or {}
        crawl_results = crawler_result.get("crawl_results") or {}
        total_notes = crawl_results.get("total_notes", 0)
        total_comments = crawl_results.get("total_comments", 0)
        historical_hits = crawl_results.get("historical_hits") or {}
        historical_total_notes = historical_hits.get(
            "total_notes",
            historical_hits.get("notes_count", 0),
        )
        historical_total_comments = historical_hits.get(
            "total_comments",
            historical_hits.get("comments_count", 0),
        )
        message = (
            "实时采集后数据库检索没有 search_history 原始证据，禁止生成或保存报告；"
            f"MindSpider total_notes={total_notes}, total_comments={total_comments}; "
            f"historical_hits total_notes={historical_total_notes}, "
            f"total_comments={historical_total_comments}"
        )
        logger.warning(message)
        self._emit_progress(89, "no_search_history_evidence", phase="failed")
        raise AllParagraphsInsufficientError(message)
    
    def _generate_report_structure(self, query: str):
        """生成报告结构"""
        logger.info(f"\n[步骤 1] 生成报告结构...")
        
        # 创建报告结构节点
        report_structure_node = ReportStructureNode(
            self.llm_client,
            query,
            query_contract=self._query_contract(),
            max_paragraphs=max(1, int(self.config.MAX_PARAGRAPHS)),
        )
        
        # 生成结构并更新状态
        self.state = report_structure_node.mutate_state(state=self.state)
        
        _message = f"报告结构已生成，共 {len(self.state.paragraphs)} 个段落:"
        for i, paragraph in enumerate(self.state.paragraphs, 1):
            _message += f"\n  {i}. {paragraph.title}"
            logger.info(_message)
    
    def _process_paragraphs(self):
        """处理所有段落"""
        total_paragraphs = len(self.state.paragraphs)
        
        for i in range(total_paragraphs):
            logger.info(f"\n[步骤 2.{i+1}] 处理段落: {self.state.paragraphs[i].title}")
            logger.info("-" * 50)
            
            try:
                # 初始搜索和总结
                self._initial_search_and_summary(i)

                # 证据不足段落已经写入固定降级文本，不再调用反思 LLM。
                if self.state.paragraphs[i].research.summary_status != "evidence_insufficient":
                    self._reflection_loop(i)
            except (EvidenceInsufficientError, ModelOutputUngroundedError) as error:
                self._degrade_paragraph(i, error)
                logger.warning(
                    "段落处理降级后继续后续段落: paragraph={} code={}",
                    i,
                    error.error_code,
                )
            
            summary = self.state.paragraphs[i].research.latest_summary
            if not isinstance(summary, str) or not summary.strip():
                raise CatalogIntegrityError(
                    f"段落 {i} 摘要为空，研究任务不能标记为完成",
                    failure_stage="paragraph_orchestration",
                )

            # 标记段落完成
            self.state.paragraphs[i].research.mark_completed()
            
            progress = (i + 1) / total_paragraphs * 100
            logger.info(f"段落处理完成 ({progress:.1f}%)")

    def _degrade_paragraph(self, paragraph_index: int, error) -> None:
        """Store only the fixed fallback for a paragraph-level degradable error."""
        paragraph = self.state.paragraphs[paragraph_index]
        research = paragraph.research
        research.latest_summary = DEGRADED_SUMMARY
        research.summary_status = "evidence_insufficient"
        research.evidence_refs = []
        research.failure_code = error.error_code
        research.failure_stage = error.failure_stage
        research.task_action = error.task_action
        research.attempts_used = error.attempts_used
        research.reason_codes = list(error.reason_codes)
        research.is_completed = True
        self.state.update_timestamp()
    
    def _initial_search_and_summary(self, paragraph_index: int):
        """执行初始搜索和总结"""
        paragraph = self.state.paragraphs[paragraph_index]
        self._emit_progress(
            self._paragraph_progress(paragraph_index, 0.0),
            f"paragraph_{paragraph_index + 1}_initial_search_query"
        )
        
        # 准备搜索输入
        contract = self._query_contract()
        search_input = {
            "query": contract.topic,
            "original_query": contract.original_query,
            "topic_aliases": list(contract.topic_aliases),
            "facets": list(contract.facets),
            "title": paragraph.title,
            "content": paragraph.content,
            "section_kind": paragraph.section_kind,
            "research_questions": list(paragraph.research_questions),
        }
        
        # 生成搜索查询和工具选择
        logger.info("  - 生成搜索查询...")
        search_output = self.first_search_node.run(search_input)
        search_query = search_output["search_query"]
        search_tool = search_output.get("search_tool", "search_topic_globally")  # 默认工具
        reasoning = search_output["reasoning"]
        
        logger.info(f"  - 搜索查询: {search_query}")
        logger.info(f"  - 选择的工具: {search_tool}")
        logger.info(f"  - 推理: {reasoning}")
        
        # 执行搜索
        logger.info("  - 执行数据库查询...")
        self._emit_progress(
            self._paragraph_progress(paragraph_index, 0.2),
            f"paragraph_{paragraph_index + 1}_initial_search_running"
        )
        
        # 处理特殊参数
        search_kwargs = {}
        search_kwargs["topic_anchor"] = self._topic_anchor()
        search_kwargs["topic_aliases"] = self._topic_aliases()
        search_kwargs["facets"] = self._topic_facets()
        realtime_context = self._realtime_query_context()
        fresh_range = self._fresh_date_range()
        if realtime_context:
            logger.info("  - 实时采集已启用：使用本次抓取元数据搜索")
            search_tool = "search_topic_realtime"
            search_kwargs.update(realtime_context)
        
        # 处理需要日期的工具
        if search_tool in ["search_topic_by_date", "search_topic_on_platform"]:
            start_date = search_kwargs.get("start_date") or search_output.get("start_date")
            end_date = search_kwargs.get("end_date") or search_output.get("end_date")
            
            if start_date and end_date:
                # 验证日期格式
                if self._validate_date_format(start_date) and self._validate_date_format(end_date):
                    search_kwargs["start_date"] = start_date
                    search_kwargs["end_date"] = end_date
                    logger.info(f"  - 时间范围: {start_date} 到 {end_date}")
                else:
                    logger.info(f"    日期格式错误（应为YYYY-MM-DD），改用全局搜索")
                    logger.info(f"      提供的日期: start_date={start_date}, end_date={end_date}")
                    search_tool = "search_topic_globally"
            elif search_tool == "search_topic_by_date":
                logger.info(f"    search_topic_by_date工具缺少时间参数，改用全局搜索")
                search_tool = "search_topic_globally"
        
        # 处理需要平台参数的工具
        if search_tool == "search_topic_on_platform":
            platform = search_output.get("platform")
            if platform:
                search_kwargs["platform"] = platform
                if fresh_range:
                    search_kwargs.setdefault("start_date", fresh_range["start_date"])
                    search_kwargs.setdefault("end_date", fresh_range["end_date"])
                logger.info(f"  - 指定平台: {platform}")
            else:
                logger.warning(f"    search_topic_on_platform工具缺少平台参数，改用全局搜索")
                search_tool = "search_topic_globally"
        
        # 处理限制参数，使用配置文件中的默认值而不是agent提供的参数
        if search_tool == "search_hot_content":
            time_period = search_output.get("time_period", "week")
            limit = self.config.DEFAULT_SEARCH_HOT_CONTENT_LIMIT
            search_kwargs["time_period"] = time_period
            search_kwargs["limit"] = limit
        elif search_tool in ["search_topic_globally", "search_topic_by_date"]:
            if search_tool == "search_topic_globally":
                limit_per_table = self.config.DEFAULT_SEARCH_TOPIC_GLOBALLY_LIMIT_PER_TABLE
            else:  # search_topic_by_date
                limit_per_table = self.config.DEFAULT_SEARCH_TOPIC_BY_DATE_LIMIT_PER_TABLE
            search_kwargs["limit_per_table"] = limit_per_table
        elif search_tool in ["get_comments_for_topic", "search_topic_on_platform"]:
            if search_tool == "get_comments_for_topic":
                limit = self.config.DEFAULT_GET_COMMENTS_FOR_TOPIC_LIMIT
            else:  # search_topic_on_platform
                limit = self.config.DEFAULT_SEARCH_TOPIC_ON_PLATFORM_LIMIT
            search_kwargs["limit"] = limit
        
        search_response = self.execute_search_tool(search_tool, search_query, **search_kwargs)
        
        # 转换为兼容格式
        search_results = []
        if search_response and search_response.results:
            # 使用配置文件控制传递给LLM的结果数量，0表示不限制
            if self.config.MAX_SEARCH_RESULTS_FOR_LLM > 0:
                max_results = min(len(search_response.results), self.config.MAX_SEARCH_RESULTS_FOR_LLM)
            else:
                max_results = len(search_response.results)  # 不限制，传递所有结果
            for result in self._select_platform_balanced_results(search_response.results, max_results):
                search_results.append(
                    self._search_result_to_evidence(result, search_query)
                )
        
        search_results = self._register_evidence_results(
            paragraph_index, search_query, search_results
        )

        completeness = None
        if self.state.evidence_catalog_mode == "global":
            completeness = self._ensure_paragraph_evidence_completeness(
                paragraph_index
            )
            search_results = [
                item.to_dict() for item in paragraph.research.search_history
            ]

        if search_results:
            _message = f"  - 找到 {len(search_results)} 个搜索结果"
            for j, result in enumerate(search_results, 1):
                date_info = f" (发布于: {result.get('published_date', 'N/A')})" if result.get('published_date') else ""
                _message += f"\n    {j}. {result['title'][:50]}...{date_info}"
            logger.info(_message)
        else:
            logger.info("  - 未找到搜索结果")
        
        # 生成初始总结
        logger.info("  - 生成初始总结...")
        self._emit_progress(
            self._paragraph_progress(paragraph_index, 0.45),
            f"paragraph_{paragraph_index + 1}_initial_summary"
        )
        if self.state.evidence_catalog_mode == "global":
            paragraph_pack = self.state.evidence_catalog.resolve(
                paragraph.research.evidence_refs
            )
            prompt_evidence_sources = paragraph_pack.as_prompt_sources()
        else:
            paragraph_pack = None
            prompt_evidence_sources = search_results
        summary_input = {
            "title": paragraph.title,
            "content": paragraph.content,
            "search_query": search_query,
            "search_results": format_search_results_for_prompt(
                search_results, self.config.MAX_CONTENT_LENGTH
            ),
            "evidence_sources": prompt_evidence_sources,
            "readiness_sources": search_results,
            "_evidence_pack": paragraph_pack,
            "topic": contract.topic,
            "facets": list(contract.facets),
            "section_kind": paragraph.section_kind,
            "required_dimensions": list(paragraph.required_dimensions),
            "optional_dimensions": list(paragraph.optional_dimensions),
            "evidence_completeness": (
                completeness.as_prompt_payload() if completeness else None
            ),
        }
        
        # 更新状态
        self.state = self.first_summary_node.mutate_state(
            summary_input, self.state, paragraph_index
        )
        
        logger.info("  - 初始总结完成")
        self._emit_progress(
            self._paragraph_progress(paragraph_index, 0.6),
            f"paragraph_{paragraph_index + 1}_initial_summary_done"
        )
    
    def _reflection_loop(self, paragraph_index: int):
        """执行反思循环"""
        paragraph = self.state.paragraphs[paragraph_index]
        total_reflections = max(1, self.config.MAX_REFLECTIONS)
        
        for reflection_i in range(self.config.MAX_REFLECTIONS):
            logger.info(f"  - 反思 {reflection_i + 1}/{self.config.MAX_REFLECTIONS}...")
            reflection_start = 0.6 + ((reflection_i / total_reflections) * 0.35)
            reflection_mid = 0.6 + (((reflection_i + 0.5) / total_reflections) * 0.35)
            reflection_end = 0.6 + (((reflection_i + 1.0) / total_reflections) * 0.35)
            self._emit_progress(
                self._paragraph_progress(paragraph_index, reflection_start),
                f"paragraph_{paragraph_index + 1}_reflection_{reflection_i + 1}_query"
            )
            
            # 准备反思输入
            contract = self._query_contract()
            reflection_input = {
                "query": contract.topic,
                "original_query": contract.original_query,
                "topic_aliases": list(contract.topic_aliases),
                "facets": list(contract.facets),
                "title": paragraph.title,
                "content": paragraph.content,
                "section_kind": paragraph.section_kind,
                "research_questions": list(paragraph.research_questions),
                "paragraph_latest_state": paragraph.research.latest_summary
            }
            
            # 生成反思搜索查询
            reflection_output = self.reflection_node.run(reflection_input)
            search_query = reflection_output["search_query"]
            search_tool = reflection_output.get("search_tool", "search_topic_globally")  # 默认工具
            reasoning = reflection_output["reasoning"]
            
            logger.info(f"    反思查询: {search_query}")
            logger.info(f"    选择的工具: {search_tool}")
            logger.info(f"    反思推理: {reasoning}")
            
            # 执行反思搜索
            # 处理特殊参数
            search_kwargs = {}
            search_kwargs["topic_anchor"] = self._topic_anchor()
            search_kwargs["topic_aliases"] = self._topic_aliases()
            search_kwargs["facets"] = self._topic_facets()
            realtime_context = self._realtime_query_context()
            fresh_range = self._fresh_date_range()
            if realtime_context:
                logger.info("    实时采集已启用：使用本次抓取元数据搜索")
                search_tool = "search_topic_realtime"
                search_kwargs.update(realtime_context)
            self._emit_progress(
                self._paragraph_progress(paragraph_index, reflection_mid),
                f"paragraph_{paragraph_index + 1}_reflection_{reflection_i + 1}_search"
            )
            
            # 处理需要日期的工具
            if search_tool in ["search_topic_by_date", "search_topic_on_platform"]:
                start_date = search_kwargs.get("start_date") or reflection_output.get("start_date")
                end_date = search_kwargs.get("end_date") or reflection_output.get("end_date")
                
                if start_date and end_date:
                    # 验证日期格式
                    if self._validate_date_format(start_date) and self._validate_date_format(end_date):
                        search_kwargs["start_date"] = start_date
                        search_kwargs["end_date"] = end_date
                        logger.info(f"    时间范围: {start_date} 到 {end_date}")
                    else:
                        logger.info(f"      日期格式错误（应为YYYY-MM-DD），改用全局搜索")
                        logger.info(f"        提供的日期: start_date={start_date}, end_date={end_date}")
                        search_tool = "search_topic_globally"
                elif search_tool == "search_topic_by_date":
                    logger.warning(f"      search_topic_by_date工具缺少时间参数，改用全局搜索")
                    search_tool = "search_topic_globally"
            
            # 处理需要平台参数的工具
            if search_tool == "search_topic_on_platform":
                platform = reflection_output.get("platform")
                if platform:
                    search_kwargs["platform"] = platform
                    if fresh_range:
                        search_kwargs.setdefault("start_date", fresh_range["start_date"])
                        search_kwargs.setdefault("end_date", fresh_range["end_date"])
                    logger.info(f"    指定平台: {platform}")
                else:
                    logger.warning(f"      search_topic_on_platform工具缺少平台参数，改用全局搜索")
                    search_tool = "search_topic_globally"
            
            # 处理限制参数
            if search_tool == "search_hot_content":
                time_period = reflection_output.get("time_period", "week")
                # 使用配置文件中的默认值，不允许agent控制limit参数
                limit = self.config.DEFAULT_SEARCH_HOT_CONTENT_LIMIT
                search_kwargs["time_period"] = time_period
                search_kwargs["limit"] = limit
            elif search_tool in ["search_topic_globally", "search_topic_by_date"]:
                # 使用配置文件中的默认值，不允许agent控制limit_per_table参数
                if search_tool == "search_topic_globally":
                    limit_per_table = self.config.DEFAULT_SEARCH_TOPIC_GLOBALLY_LIMIT_PER_TABLE
                else:  # search_topic_by_date
                    limit_per_table = self.config.DEFAULT_SEARCH_TOPIC_BY_DATE_LIMIT_PER_TABLE
                search_kwargs["limit_per_table"] = limit_per_table
            elif search_tool in ["get_comments_for_topic", "search_topic_on_platform"]:
                # 使用配置文件中的默认值，不允许agent控制limit参数
                if search_tool == "get_comments_for_topic":
                    limit = self.config.DEFAULT_GET_COMMENTS_FOR_TOPIC_LIMIT
                else:  # search_topic_on_platform
                    limit = self.config.DEFAULT_SEARCH_TOPIC_ON_PLATFORM_LIMIT
                search_kwargs["limit"] = limit
            
            search_response = self.execute_search_tool(search_tool, search_query, **search_kwargs)
            
            # 转换为兼容格式
            search_results = []
            if search_response and search_response.results:
                # 使用配置文件控制传递给LLM的结果数量，0表示不限制
                if self.config.MAX_SEARCH_RESULTS_FOR_LLM > 0:
                    max_results = min(len(search_response.results), self.config.MAX_SEARCH_RESULTS_FOR_LLM)
                else:
                    max_results = len(search_response.results)  # 不限制，传递所有结果
                for result in self._select_platform_balanced_results(search_response.results, max_results):
                    search_results.append(
                        self._search_result_to_evidence(result, search_query)
                    )
            
            search_results = self._register_evidence_results(
                paragraph_index, search_query, search_results
            )

            if search_results:
                _message = f"    找到 {len(search_results)} 个反思搜索结果"
                for j, result in enumerate(search_results, 1):
                    date_info = f" (发布于: {result.get('published_date', 'N/A')})" if result.get('published_date') else ""
                    _message += f"\n      {j}. {result['title'][:50]}...{date_info}"
                logger.info(_message)
            else:
                logger.info("    未找到反思搜索结果")
            
            # 生成反思总结
            if self.state.evidence_catalog_mode == "global":
                paragraph_pack = self.state.evidence_catalog.resolve(
                    paragraph.research.evidence_refs
                )
                prompt_evidence_sources = paragraph_pack.as_prompt_sources()
            else:
                paragraph_pack = None
                prompt_evidence_sources = [
                    search.to_dict() for search in paragraph.research.search_history
                ]
            reflection_summary_input = {
                "title": paragraph.title,
                "content": paragraph.content,
                "search_query": search_query,
                "search_results": format_search_results_for_prompt(
                    search_results, self.config.MAX_CONTENT_LENGTH
                ),
                "paragraph_latest_state": paragraph.research.latest_summary,
                "evidence_sources": prompt_evidence_sources,
                "_evidence_pack": paragraph_pack,
                "facets": list(self._topic_facets()),
                "section_kind": paragraph.section_kind,
                "required_dimensions": list(paragraph.required_dimensions),
                "optional_dimensions": list(paragraph.optional_dimensions),
                "evidence_completeness": dict(
                    paragraph.research.evidence_completeness
                ),
            }
            
            # 更新状态
            self.state = self.reflection_summary_node.mutate_state(
                reflection_summary_input, self.state, paragraph_index
            )
            
            logger.info(f"    反思 {reflection_i + 1} 完成")
            self._emit_progress(
                self._paragraph_progress(paragraph_index, reflection_end),
                f"paragraph_{paragraph_index + 1}_reflection_{reflection_i + 1}_done"
            )
    
    def _generate_final_report(self) -> str:
        """生成最终报告"""
        logger.info(f"\n[步骤 3] 生成最终报告...")
        
        # 准备报告数据
        report_data = []
        for paragraph in self.state.paragraphs:
            content = paragraph.research.latest_summary
            if not isinstance(content, str) or not content.strip():
                raise CatalogIntegrityError(
                    f"段落 {paragraph.title or '(未命名)'} 摘要为空，禁止生成最终报告",
                    failure_stage="final_evidence_audit",
                )
            
            report_data.append({
                "title": paragraph.title,
                "section_id": paragraph.section_id,
                "section_kind": paragraph.section_kind,
                "required_dimensions": list(paragraph.required_dimensions),
                "optional_dimensions": list(paragraph.optional_dimensions),
                "paragraph_latest_state": content,
                "summary_status": paragraph.research.summary_status or "grounded",
                "evidence_refs": list(paragraph.research.evidence_refs),
                "failure_code": paragraph.research.failure_code,
                "failure_stage": paragraph.research.failure_stage,
                "task_action": paragraph.research.task_action,
                "attempts_used": paragraph.research.attempts_used,
                "reason_codes": list(paragraph.research.reason_codes),
                "evidence_completeness": dict(
                    paragraph.research.evidence_completeness
                ),
                "evidence_sources": [search.to_dict() for search in paragraph.research.search_history],
                "topic_anchor": self._topic_anchor(),
                "topic_aliases": list(self._topic_aliases()),
                "facets": list(self._topic_facets()),
                "topic_contract": self._query_contract().to_filter_payload(),
            })
        
        # 格式化报告
        try:
            if self.state.evidence_catalog_mode == "global":
                final_report = self.report_formatting_node.run(
                    report_data,
                    evidence_catalog=self.state.evidence_catalog,
                    evidence_catalog_mode="global",
                )
            else:
                final_report = self.report_formatting_node.run(report_data)
        except EvidenceGuardError:
            logger.exception("最终报告存在未绑定 search_history 原始证据的内容，已禁止写入")
            raise
        except Exception as e:
            if self.state.evidence_catalog_mode == "global":
                logger.exception(f"global 报告格式化失败，禁止绕过证据目录: {str(e)}")
                raise CatalogIntegrityError(
                    "global 报告格式化失败，禁止使用未校验备用输出",
                    failure_stage="final_evidence_audit",
                ) from e
            logger.exception(f"报告格式化失败，使用备用方法: {str(e)}")
            final_report = self.report_formatting_node.format_report_manually(
                report_data, self.state.report_title
            )
        
        # 更新状态
        self.state.final_report = final_report
        self.state.mark_completed()
        
        logger.info("最终报告生成完成")
        return final_report
    
    def _save_report(self, report_content: str):
        """保存报告到文件"""
        # 生成文件名
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        query_safe = "".join(c for c in self.state.query if c.isalnum() or c in (' ', '-', '_')).rstrip()
        query_safe = query_safe.replace(' ', '_')[:30]
        
        filename = f"deep_search_report_{query_safe}_{timestamp}.md"
        filepath = os.path.join(self.config.OUTPUT_DIR, filename)
        
        # 保存报告
        with open(filepath, 'wb') as f:
            f.write(report_content.encode('utf-8'))

        self.last_report_path = os.path.relpath(filepath, os.getcwd()).replace("\\", "/")
         
        logger.info(f"报告已保存到: {filepath}")
        self._emit_progress(98, "report_saved", phase="finalizing", report_path=self.last_report_path)
        
        # 保存状态（如果配置允许）
        state_filepath = None
        if self.config.SAVE_INTERMEDIATE_STATES:
            state_filename = f"state_{query_safe}_{timestamp}.json"
            state_filepath = os.path.join(self.config.OUTPUT_DIR, state_filename)
            self.state.save_to_file(state_filepath)
            logger.info(f"状态已保存到: {state_filepath}")

        return {
            "report_path": self.last_report_path,
            "state_path": (
                os.path.relpath(state_filepath, os.getcwd()).replace("\\", "/")
                if state_filepath
                else None
            ),
        }

    def close(self):
        """Best-effort cleanup so the hosting process can exit promptly."""
        if self._closed:
            return

        self._closed = True

        close_llm = getattr(self.llm_client, "close", None)
        if callable(close_llm):
            try:
                close_llm()
            except Exception as e:
                logger.exception(f"关闭LLM客户端时发生错误: {e}")

        close_search = getattr(self.search_agency, "close", None)
        if callable(close_search):
            try:
                close_search()
            except Exception as e:
                logger.exception(f"关闭搜索工具时发生错误: {e}")
    
    def get_progress_summary(self) -> Dict[str, Any]:
        """获取进度摘要"""
        return self.state.get_progress_summary()
    
    def load_state(self, filepath: str):
        """从文件加载状态"""
        self.state = State.load_from_file(filepath)
        logger.info(f"状态已从 {filepath} 加载")
    
    def save_state(self, filepath: str):
        """保存状态到文件"""
        self.state.save_to_file(filepath)
        logger.info(f"状态已保存到 {filepath}")


def create_agent(config_file: Optional[str] = None) -> DeepSearchAgent:
    """
    创建Deep Search Agent实例的便捷函数
    
    Args:
        config_file: 配置文件路径
        
    Returns:
        DeepSearchAgent实例
    """
    config = Settings() # 以空配置初始化，而从从环境变量初始化
    return DeepSearchAgent(config)
