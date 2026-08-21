"""
报告格式化节点
负责将最终研究结果格式化为美观的Markdown报告
"""

import json
from typing import List, Dict, Any
from loguru import logger

from .base_node import BaseNode
from ..utils.topic_filter import filter_topic_relevant_sources
from ..utils.evidence_guard import (
    append_evidence_sources,
    build_evidence_pack,
    EvidenceGuardError,
    enforce_grounded_text,
)




class ReportFormattingNode(BaseNode):
    """格式化最终报告的节点"""
    
    def __init__(self, llm_client):
        """
        初始化报告格式化节点
        
        Args:
            llm_client: LLM客户端
        """
        super().__init__(llm_client, "ReportFormattingNode")
    
    def validate_input(self, input_data: Any) -> bool:
        """验证输入数据"""
        if isinstance(input_data, str):
            try:
                data = json.loads(input_data)
                return isinstance(data, list) and all(
                    isinstance(item, dict) and "title" in item and "paragraph_latest_state" in item
                    for item in data
                )
            except:
                return False
        elif isinstance(input_data, list):
            return all(
                isinstance(item, dict) and "title" in item and "paragraph_latest_state" in item
                for item in input_data
            )
        return False
    
    def _create_paragraph_summary(self, paragraph_data: Dict[str, str]) -> Dict[str, str]:
        """
        为段落创建摘要，限制内容长度
        
        Args:
            paragraph_data: 段落数据
            
        Returns:
            摘要后的段落数据
        """
        title = paragraph_data.get("title", "")
        content = paragraph_data.get("paragraph_latest_state", "")
        return {
            "title": title,
            "paragraph_latest_state": content,
            "evidence_sources": paragraph_data.get("evidence_sources", []),
        }
    
    def run(self, input_data: Any, **kwargs) -> str:
        """
        Deterministically format Markdown report after enforcing evidence grounding.
        
        Args:
            input_data: 包含所有段落信息的列表
            **kwargs: 额外参数
            
        Returns:
            格式化的Markdown报告
        """
        try:
            if not self.validate_input(input_data):
                raise ValueError("输入数据格式错误，需要包含title和paragraph_latest_state的列表")
            
            # 解析输入数据
            if isinstance(input_data, str):
                paragraphs_data = json.loads(input_data)
            else:
                paragraphs_data = input_data

            grounded_paragraphs = []
            for paragraph in paragraphs_data:
                evidence_sources = paragraph.get("evidence_sources") or []
                filter_contract = paragraph.get("topic_contract")
                if not isinstance(filter_contract, dict) or not filter_contract.get("topic"):
                    filter_contract = {
                        "topic": paragraph.get("topic_anchor") or paragraph.get("query") or "",
                        "topic_aliases": paragraph.get("topic_aliases") or [],
                        "facets": paragraph.get("facets") or [],
                        "original_query": paragraph.get("original_query") or "",
                    }
                topic_anchor = str(filter_contract.get("topic") or "").strip()
                if topic_anchor:
                    before_count = len(evidence_sources)
                    evidence_sources = filter_topic_relevant_sources(
                        evidence_sources,
                        filter_contract,
                    )
                    if before_count and not evidence_sources:
                        raise EvidenceGuardError(
                            "topic '{}' contract filtering removed all evidence "
                            "(before={}, after=0)".format(topic_anchor, before_count)
                        )
                paragraph_evidence = build_evidence_pack(evidence_sources)
                content = str(paragraph.get("paragraph_latest_state", "") or "")
                if not content.strip():
                    raise EvidenceGuardError(
                        "段落摘要为空，禁止生成只有证据索引的报告"
                    )
                content = enforce_grounded_text(content, paragraph_evidence)
                content = append_evidence_sources(content, paragraph_evidence)
                grounded_paragraphs.append({
                    "title": paragraph.get("title", ""),
                    "paragraph_latest_state": content,
                })
            return self.format_report_manually(grounded_paragraphs)
            
        except EvidenceGuardError:
            raise
        except Exception as e:
            logger.exception(f"报告格式化失败: {str(e)}")
            raise e
    
    def format_report_manually(self, paragraphs_data: List[Dict[str, str]], 
                             report_title: str = "深度研究报告") -> str:
        """
        手动格式化报告（备用方法）
        
        Args:
            paragraphs_data: 段落数据列表
            report_title: 报告标题
            
        Returns:
            格式化的Markdown报告
        """
        try:
            logger.info("使用手动格式化方法")
            
            # 构建报告
            report_lines = [
                f"# {report_title}",
                "",
                "---",
                ""
            ]
            
            # 添加各个段落
            for i, paragraph in enumerate(paragraphs_data, 1):
                title = paragraph.get("title", f"段落 {i}")
                content = paragraph.get("paragraph_latest_state", "")
                
                if content:
                    report_lines.extend([
                        f"## {title}",
                        "",
                        content,
                        "",
                        "---",
                        ""
                    ])
            
            return "\n".join(report_lines)
            
        except Exception as e:
            logger.exception(f"手动格式化失败: {str(e)}")
            raise
