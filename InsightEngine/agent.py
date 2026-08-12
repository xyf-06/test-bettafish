"""
Deep Search Agent主类
整合所有模块，实现完整的深度搜索流程
"""

import json
import os
import re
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
from .state import State
from .tools import MediaCrawlerDB, DBResponse, keyword_optimizer, multilingual_sentiment_analyzer
from .utils.config import settings, Settings
from .utils import format_search_results_for_prompt
from .utils.evidence_guard import EvidenceGuardError
from .utils.query_contract import QueryContract
from .utils.query_planner import build_anchored_query_plan
from .utils.topic_filter import filter_topic_relevant_results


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
        self.state = State()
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

    def _filter_search_response_by_topic(self, response: DBResponse, topic_contract: Any, generated_query: str) -> DBResponse:
        """Keep only evidence matching the original user topic before downstream use."""
        if not response or not getattr(response, "results", None):
            return response

        if isinstance(topic_contract, str):
            topic_anchor_for_log = topic_contract
            filter_contract = {"topic": topic_contract, "topic_aliases": (), "original_query": topic_contract}
        else:
            filter_contract = topic_contract
            topic_anchor_for_log = topic_contract.get("topic", "") if isinstance(topic_contract, dict) else getattr(topic_contract, "topic", "")

        original_count = len(response.results)
        filtered_results = filter_topic_relevant_results(
            response.results,
            filter_contract,
            generated_query=generated_query,
        )
        response.results = filtered_results
        response.results_count = len(filtered_results)
        if getattr(response, "parameters", None) is not None:
            response.parameters["topic_anchor"] = topic_anchor_for_log
            if isinstance(filter_contract, dict):
                response.parameters["topic_aliases"] = list(filter_contract.get("topic_aliases", ()))
                response.parameters["facets"] = list(filter_contract.get("facets", ()))
            response.parameters["topic_filtered_count"] = original_count - len(filtered_results)
        if original_count != len(filtered_results):
            logger.warning(
                f"  Topic filter: dropped {original_count - len(filtered_results)} "
                f"off-topic search results for anchor '{topic_anchor_for_log}'"
            )
        return response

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
        
        # 对于热点内容搜索，不需要关键词优化（因为不需要query参数）
        if tool_name == "search_hot_content":
            time_period = kwargs.get("time_period", "week")
            limit = kwargs.get("limit", 100)
            response = self.search_agency.search_hot_content(time_period=time_period, limit=limit)
            response = self._filter_search_response_by_topic(response, topic_contract, query)
            
            # 检查是否需要进行情感分析
            enable_sentiment = kwargs.get("enable_sentiment", True)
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
                **kwargs
            },
            results=unique_results,
            results_count=len(unique_results)
        )
        
        # 检查是否需要进行情感分析
        enable_sentiment = kwargs.get("enable_sentiment", True)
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
            # 使用URL或内容作为去重标识
            identifier = result.url if result.url else result.title_or_content[:100]
            if identifier not in seen:
                seen.add(identifier)
                unique_results.append(result)
        
        return unique_results
    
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
                    "content": result.title_or_content,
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
    
    def research(self, query: str, save_report: bool = True) -> str:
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
            self.query_contract = QueryContract.from_query(query)
            # Step 1: 生成报告结构
            self._emit_progress(5, "generating_report_structure")
            self._generate_report_structure(query)
            self._emit_progress(15, f"report_structure_ready_{len(self.state.paragraphs)}_paragraphs")
            
            # Step 2: 处理每个段落
            self._process_paragraphs()
            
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
            logger.exception(f"研究过程中发生错误: {str(e)}")
            raise e
    
    def _generate_report_structure(self, query: str):
        """生成报告结构"""
        logger.info(f"\n[步骤 1] 生成报告结构...")
        
        # 创建报告结构节点
        report_structure_node = ReportStructureNode(self.llm_client, query)
        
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
            
            # 初始搜索和总结
            self._initial_search_and_summary(i)
            
            # 反思循环
            self._reflection_loop(i)
            
            # 标记段落完成
            self.state.paragraphs[i].research.mark_completed()
            
            progress = (i + 1) / total_paragraphs * 100
            logger.info(f"段落处理完成 ({progress:.1f}%)")
    
    def _initial_search_and_summary(self, paragraph_index: int):
        """执行初始搜索和总结"""
        paragraph = self.state.paragraphs[paragraph_index]
        self._emit_progress(
            self._paragraph_progress(paragraph_index, 0.0),
            f"paragraph_{paragraph_index + 1}_initial_search_query"
        )
        
        # 准备搜索输入
        search_input = {
            "query": self.state.query,
            "title": paragraph.title,
            "content": paragraph.content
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
        
        # 处理需要日期的工具
        if search_tool in ["search_topic_by_date", "search_topic_on_platform"]:
            start_date = search_output.get("start_date")
            end_date = search_output.get("end_date")
            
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
            for result in search_response.results[:max_results]:
                search_results.append({
                    'title': result.title_or_content,
                    'url': result.url or "",
                    'content': result.title_or_content,
                    'score': result.hotness_score,
                    'raw_content': result.title_or_content,
                    'published_date': result.publish_time.isoformat() if result.publish_time else None,
                    'platform': result.platform,
                    'content_type': result.content_type,
                    'author': result.author_nickname,
                    'engagement': result.engagement
                })
        
        if search_results:
            _message = f"  - 找到 {len(search_results)} 个搜索结果"
            for j, result in enumerate(search_results, 1):
                date_info = f" (发布于: {result.get('published_date', 'N/A')})" if result.get('published_date') else ""
                _message += f"\n    {j}. {result['title'][:50]}...{date_info}"
            logger.info(_message)
        else:
            logger.info("  - 未找到搜索结果")
        
        # 更新状态中的搜索历史
        paragraph.research.add_search_results(search_query, search_results)
        
        # 生成初始总结
        logger.info("  - 生成初始总结...")
        self._emit_progress(
            self._paragraph_progress(paragraph_index, 0.45),
            f"paragraph_{paragraph_index + 1}_initial_summary"
        )
        summary_input = {
            "title": paragraph.title,
            "content": paragraph.content,
            "search_query": search_query,
            "search_results": format_search_results_for_prompt(
                search_results, self.config.MAX_CONTENT_LENGTH
            ),
            "evidence_sources": search_results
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
            reflection_input = {
                "query": self.state.query,
                "title": paragraph.title,
                "content": paragraph.content,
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
            self._emit_progress(
                self._paragraph_progress(paragraph_index, reflection_mid),
                f"paragraph_{paragraph_index + 1}_reflection_{reflection_i + 1}_search"
            )
            
            # 处理需要日期的工具
            if search_tool in ["search_topic_by_date", "search_topic_on_platform"]:
                start_date = reflection_output.get("start_date")
                end_date = reflection_output.get("end_date")
                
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
                for result in search_response.results[:max_results]:
                    search_results.append({
                        'title': result.title_or_content,
                        'url': result.url or "",
                        'content': result.title_or_content,
                        'score': result.hotness_score,
                        'raw_content': result.title_or_content,
                        'published_date': result.publish_time.isoformat() if result.publish_time else None,
                        'platform': result.platform,
                        'content_type': result.content_type,
                        'author': result.author_nickname,
                        'engagement': result.engagement
                    })
            
            if search_results:
                _message = f"    找到 {len(search_results)} 个反思搜索结果"
                for j, result in enumerate(search_results, 1):
                    date_info = f" (发布于: {result.get('published_date', 'N/A')})" if result.get('published_date') else ""
                    _message += f"\n      {j}. {result['title'][:50]}...{date_info}"
                logger.info(_message)
            else:
                logger.info("    未找到反思搜索结果")
            
            # 更新搜索历史
            paragraph.research.add_search_results(search_query, search_results)
            
            # 生成反思总结
            reflection_summary_input = {
                "title": paragraph.title,
                "content": paragraph.content,
                "search_query": search_query,
                "search_results": format_search_results_for_prompt(
                    search_results, self.config.MAX_CONTENT_LENGTH
                ),
                "paragraph_latest_state": paragraph.research.latest_summary,
                "evidence_sources": [search.to_dict() for search in paragraph.research.search_history]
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
            
            report_data.append({
                "title": paragraph.title,
                "paragraph_latest_state": content,
                "evidence_sources": [search.to_dict() for search in paragraph.research.search_history],
                "topic_anchor": self._topic_anchor(),
                "topic_aliases": list(self._topic_aliases()),
                "facets": list(self._topic_facets()),
            })
        
        # 格式化报告
        try:
            final_report = self.report_formatting_node.run(report_data)
        except EvidenceGuardError:
            logger.exception("最终报告存在未绑定 search_history 原始证据的内容，已禁止写入")
            raise
        except Exception as e:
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
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(report_content)

        self.last_report_path = os.path.relpath(filepath, os.getcwd()).replace("\\", "/")
         
        logger.info(f"报告已保存到: {filepath}")
        self._emit_progress(98, "report_saved", phase="finalizing", report_path=self.last_report_path)
        
        # 保存状态（如果配置允许）
        if self.config.SAVE_INTERMEDIATE_STATES:
            state_filename = f"state_{query_safe}_{timestamp}.json"
            state_filepath = os.path.join(self.config.OUTPUT_DIR, state_filename)
            self.state.save_to_file(state_filepath)
            logger.info(f"状态已保存到: {state_filepath}")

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
