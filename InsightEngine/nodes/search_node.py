"""
搜索节点实现
负责生成搜索查询和反思查询
"""

import json
import re
from typing import Dict, Any
from json.decoder import JSONDecodeError
from loguru import logger

from .base_node import BaseNode
from ..prompts import SYSTEM_PROMPT_FIRST_SEARCH, SYSTEM_PROMPT_REFLECTION
from ..utils.text_processing import (
    remove_reasoning_from_output,
    clean_json_tags,
    extract_clean_response,
    fix_incomplete_json
)


GENERIC_QUERY_MARKERS = (
    "最新研究进展综述",
    "相关主题研究",
    "研究概述",
    "研究综述",
    "主题研究",
    "深度研究补充信息",
    "相关研究",
    "最新进展",
    "最近全网热议事件",
    "全网热议事件",
    "general overview",
    "general research overview",
)


def _extract_short_topic_anchors(original_query: str) -> list[str]:
    text = original_query or ""
    anchors: list[str] = []

    def add_anchor(value: str):
        cleaned = re.sub(r"\s+", "", (value or "").strip(" “”\"'：:，,。；;、/\\()（）[]【】"))
        if 2 <= len(cleaned) <= 20 and cleaned not in anchors:
            anchors.append(cleaned)

    for quoted in re.findall(r"[“\"]([^”\"]{2,60})[”\"]", text):
        short = re.split(r"(?:最近|关于|的|和|与|及|内容|情况|话题|舆情|影响)", quoted, maxsplit=1)[0]
        add_anchor(short or quoted)

    boundary_match = re.search(r"主题边界[：:][\s\S]{0,40}?只分析([\s\S]{2,120}?)(?:等|语境|。|\n)", text)
    if boundary_match:
        for part in re.split(r"[、,，/\s]+", boundary_match.group(1)):
            add_anchor(part)

    compact_text = re.sub(r"\s+", "", text)
    if len(compact_text) <= 30:
        add_anchor(compact_text)

    return anchors


def _build_anchor_query(original_query: str, title: str = "") -> str:
    parts = []
    anchors = _extract_short_topic_anchors(original_query)
    for value in ((*anchors, title) if anchors else (original_query, title)):
        if isinstance(value, str):
            stripped = value.strip()
            if stripped and stripped not in parts:
                parts.append(stripped)
    return " ".join(parts) if parts else "相关主题研究"


def _looks_generic_query(candidate_query: str) -> bool:
    normalized = re.sub(r"\s+", "", (candidate_query or "")).lower()
    if not normalized:
        return True
    return any(
        re.sub(r"\s+", "", marker).lower() in normalized
        for marker in GENERIC_QUERY_MARKERS
    )


def _contains_original_anchor(candidate_query: str, original_query: str) -> bool:
    candidate_text = candidate_query or ""
    candidate_lower = candidate_text.lower()
    original_lower = (original_query or "").lower()

    if "苹果手机" in original_query or "iphone" in original_lower:
        return "iphone" in candidate_lower or "苹果手机" in candidate_text

    short_anchors = _extract_short_topic_anchors(original_query)
    if short_anchors:
        return any(anchor.lower() in candidate_lower for anchor in short_anchors)

    anchors = [
        token
        for token in re.findall(r"[A-Za-z0-9\u4e00-\u9fff]+", original_query or "")
        if len(token.strip()) >= 2
    ]
    if not anchors:
        return True
    return any(token.lower() in candidate_lower for token in anchors)


def _stabilize_topic_query(candidate_query: str, original_query: str, title: str = "") -> str:
    cleaned_candidate = (candidate_query or "").strip()
    if not cleaned_candidate:
        return _build_anchor_query(original_query, title)

    if _looks_generic_query(cleaned_candidate):
        return _build_anchor_query(original_query, title)

    if not _contains_original_anchor(cleaned_candidate, original_query):
        return _build_anchor_query(original_query, title)

    return cleaned_candidate


class FirstSearchNode(BaseNode):
    """为段落生成首次搜索查询的节点"""
    
    def __init__(self, llm_client):
        """
        初始化首次搜索节点
        
        Args:
            llm_client: LLM客户端
        """
        super().__init__(llm_client, "FirstSearchNode")
    
    def validate_input(self, input_data: Any) -> bool:
        """验证输入数据"""
        if isinstance(input_data, str):
            try:
                data = json.loads(input_data)
                return "title" in data and "content" in data
            except JSONDecodeError:
                return False
        elif isinstance(input_data, dict):
            return "title" in input_data and "content" in input_data
        return False
    
    def run(self, input_data: Any, **kwargs) -> Dict[str, str]:
        """
        调用LLM生成搜索查询和理由
        
        Args:
            input_data: 包含title和content的字符串或字典
            **kwargs: 额外参数
            
        Returns:
            包含search_query和reasoning的字典
        """
        try:
            if not self.validate_input(input_data):
                raise ValueError("输入数据格式错误，需要包含title和content字段")
            
            # 准备输入数据
            if isinstance(input_data, str):
                data = json.loads(input_data)
            else:
                data = input_data.copy() if isinstance(input_data, dict) else input_data
            message = json.dumps(data, ensure_ascii=False)
            
            logger.info("正在生成首次搜索查询")
            
            # 调用LLM（流式，安全拼接UTF-8）
            response = self.llm_client.stream_invoke_to_string(SYSTEM_PROMPT_FIRST_SEARCH, message)
            
            # 处理响应
            processed_response = self.process_output(response, data)
            
            logger.info(f"生成搜索查询: {processed_response.get('search_query', 'N/A')}")
            return processed_response
            
        except Exception as e:
            logger.exception(f"生成首次搜索查询失败: {str(e)}")
            raise e
    
    def process_output(self, output: str, input_data: Any = None) -> Dict[str, str]:
        """
        处理LLM输出，提取搜索查询和推理
        
        Args:
            output: LLM原始输出
            
        Returns:
            包含search_query和reasoning的字典
        """
        try:
            original_query = ""
            paragraph_title = ""
            if isinstance(input_data, dict):
                original_query = input_data.get("query", "")
                paragraph_title = input_data.get("title", "")

            # 清理响应文本
            cleaned_output = remove_reasoning_from_output(output)
            cleaned_output = clean_json_tags(cleaned_output)
            
            # 记录清理后的输出用于调试
            logger.info(f"清理后的输出: {cleaned_output}")
            
            # 解析JSON
            try:
                result = json.loads(cleaned_output)
                logger.info("JSON解析成功")
            except JSONDecodeError as e:
                logger.error(f"JSON解析失败: {str(e)}")
                # 使用更强大的提取方法
                result = extract_clean_response(cleaned_output)
                if "error" in result:
                    logger.error("JSON解析失败，尝试修复...")
                    # 尝试修复JSON
                    fixed_json = fix_incomplete_json(cleaned_output)
                    if fixed_json:
                        try:
                            result = json.loads(fixed_json)
                            logger.info("JSON修复成功")
                        except JSONDecodeError:
                            logger.error("JSON修复失败")
                            # 返回默认查询
                            return self._get_default_search_query(original_query, paragraph_title)
                    else:
                        logger.error("无法修复JSON，使用默认查询")
                        return self._get_default_search_query(original_query, paragraph_title)
            
            # 验证和清理结果
            search_query = result.get("search_query", "")
            reasoning = result.get("reasoning", "")
            search_query = _stabilize_topic_query(search_query, original_query, paragraph_title)
            
            if not search_query:
                logger.warning("未找到搜索查询，使用默认查询")
                return self._get_default_search_query(original_query, paragraph_title)
            
            return {
                "search_query": search_query,
                "reasoning": reasoning
            }
            
        except Exception as e:
            self.log_error(f"处理输出失败: {str(e)}")
            # 返回默认查询
            return self._get_default_search_query(original_query, paragraph_title)
    
    def _get_default_search_query(self, original_query: str = "", title: str = "") -> Dict[str, str]:
        """
        获取默认搜索查询
        
        Returns:
            默认的搜索查询字典
        """
        return {
            "search_query": _build_anchor_query(original_query, title),
            "reasoning": "由于解析失败，使用默认搜索查询"
        }


class ReflectionNode(BaseNode):
    """反思段落并生成新搜索查询的节点"""
    
    def __init__(self, llm_client):
        """
        初始化反思节点
        
        Args:
            llm_client: LLM客户端
        """
        super().__init__(llm_client, "ReflectionNode")
    
    def validate_input(self, input_data: Any) -> bool:
        """验证输入数据"""
        if isinstance(input_data, str):
            try:
                data = json.loads(input_data)
                required_fields = ["title", "content", "paragraph_latest_state"]
                return all(field in data for field in required_fields)
            except JSONDecodeError:
                return False
        elif isinstance(input_data, dict):
            required_fields = ["title", "content", "paragraph_latest_state"]
            return all(field in input_data for field in required_fields)
        return False
    
    def run(self, input_data: Any, **kwargs) -> Dict[str, str]:
        """
        调用LLM反思并生成搜索查询
        
        Args:
            input_data: 包含title、content和paragraph_latest_state的字符串或字典
            **kwargs: 额外参数
            
        Returns:
            包含search_query和reasoning的字典
        """
        try:
            if not self.validate_input(input_data):
                raise ValueError("输入数据格式错误，需要包含title、content和paragraph_latest_state字段")
            
            # 准备输入数据
            if isinstance(input_data, str):
                data = json.loads(input_data)
            else:
                data = input_data.copy() if isinstance(input_data, dict) else input_data
            message = json.dumps(data, ensure_ascii=False)
            
            logger.info("正在进行反思并生成新搜索查询")
            
            # 调用LLM（流式，安全拼接UTF-8）
            response = self.llm_client.stream_invoke_to_string(SYSTEM_PROMPT_REFLECTION, message)
            
            # 处理响应
            processed_response = self.process_output(response, data)
            
            logger.info(f"反思生成搜索查询: {processed_response.get('search_query', 'N/A')}")
            return processed_response
            
        except Exception as e:
            logger.exception(f"反思生成搜索查询失败: {str(e)}")
            raise e
    
    def process_output(self, output: str, input_data: Any = None) -> Dict[str, str]:
        """
        处理LLM输出，提取搜索查询和推理
        
        Args:
            output: LLM原始输出
            
        Returns:
            包含search_query和reasoning的字典
        """
        try:
            original_query = ""
            paragraph_title = ""
            if isinstance(input_data, dict):
                original_query = input_data.get("query", "")
                paragraph_title = input_data.get("title", "")

            # 清理响应文本
            cleaned_output = remove_reasoning_from_output(output)
            cleaned_output = clean_json_tags(cleaned_output)
            
            # 记录清理后的输出用于调试
            logger.info(f"清理后的输出: {cleaned_output}")
            
            # 解析JSON
            try:
                result = json.loads(cleaned_output)
                logger.info("JSON解析成功")
            except JSONDecodeError as e:
                logger.error(f"JSON解析失败: {str(e)}")
                # 使用更强大的提取方法
                result = extract_clean_response(cleaned_output)
                if "error" in result:
                    logger.error("JSON解析失败，尝试修复...")
                    # 尝试修复JSON
                    fixed_json = fix_incomplete_json(cleaned_output)
                    if fixed_json:
                        try:
                            result = json.loads(fixed_json)
                            logger.info("JSON修复成功")
                        except JSONDecodeError:
                            logger.error("JSON修复失败")
                            # 返回默认查询
                            return self._get_default_reflection_query(original_query, paragraph_title)
                    else:
                        logger.error("无法修复JSON，使用默认查询")
                        return self._get_default_reflection_query(original_query, paragraph_title)
            
            # 验证和清理结果
            search_query = result.get("search_query", "")
            reasoning = result.get("reasoning", "")
            search_query = _stabilize_topic_query(search_query, original_query, paragraph_title)
            
            if not search_query:
                logger.warning("未找到搜索查询，使用默认查询")
                return self._get_default_reflection_query(original_query, paragraph_title)
            
            return {
                "search_query": search_query,
                "reasoning": reasoning
            }
            
        except Exception as e:
            logger.exception(f"处理输出失败: {str(e)}")
            # 返回默认查询
            return self._get_default_reflection_query(original_query, paragraph_title)
    
    def _get_default_reflection_query(self, original_query: str = "", title: str = "") -> Dict[str, str]:
        """
        获取默认反思搜索查询
        
        Returns:
            默认的反思搜索查询字典
        """
        return {
            "search_query": _build_anchor_query(original_query, title),
            "reasoning": "由于解析失败，使用默认反思搜索查询"
        }
