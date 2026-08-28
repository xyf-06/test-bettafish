"""
报告格式化节点
负责将最终研究结果格式化为美观的Markdown报告
"""

import json
import re
from typing import List, Dict, Any
from loguru import logger

from .base_node import BaseNode
from ..state.evidence_catalog import EvidenceCatalog
from ..utils.topic_filter import filter_topic_relevant_sources
from ..utils.evidence_completeness import validated_scope_limitations
from ..utils.evidence_guard import (
    append_evidence_sources,
    build_evidence_pack,
    EvidenceGuardError,
    enforce_grounded_text,
    extract_citation_ids,
)
from ..utils.research_errors import (
    AllParagraphsInsufficientError,
    CatalogIntegrityError,
    PARAGRAPH_DEGRADABLE_ERROR_CODES,
)


def _index_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()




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

            catalog_mode = kwargs.get("evidence_catalog_mode", "legacy")
            evidence_catalog = kwargs.get("evidence_catalog")
            if catalog_mode not in {"global", "legacy"}:
                raise CatalogIntegrityError(
                    "evidence_catalog_mode 无效",
                    failure_stage="final_evidence_audit",
                )
            if catalog_mode == "global" and not isinstance(
                evidence_catalog, EvidenceCatalog
            ):
                raise CatalogIntegrityError(
                    "global 模式缺少有效 EvidenceCatalog",
                    failure_stage="final_evidence_audit",
                )

            grounded_paragraphs = []
            publishable_count = 0
            referenced_citation_ids = set()
            for paragraph in paragraphs_data:
                summary_status = paragraph.get("summary_status") or "grounded"
                content = str(paragraph.get("paragraph_latest_state", "") or "")
                actual_citation_ids = extract_citation_ids(content)
                if "evidence_refs" in paragraph:
                    declared_evidence_refs = paragraph.get("evidence_refs")
                    if not isinstance(declared_evidence_refs, list):
                        raise CatalogIntegrityError(
                            "evidence_refs 必须是证据编号列表",
                            failure_stage="final_evidence_audit",
                        )
                    if (
                        catalog_mode == "legacy"
                        and declared_evidence_refs != actual_citation_ids
                    ):
                        raise CatalogIntegrityError(
                            "evidence_refs 与段落正文引用不一致",
                            failure_stage="final_evidence_audit",
                        )
                if summary_status == "evidence_insufficient":
                    if content != "证据不足，未生成结论。":
                        raise CatalogIntegrityError(
                            "证据不足段落必须使用固定降级文本",
                            failure_stage="final_evidence_audit",
                        )
                    if paragraph.get("failure_code") not in PARAGRAPH_DEGRADABLE_ERROR_CODES:
                        raise CatalogIntegrityError(
                            "证据不足段落的 failure_code 不是允许的可降级错误码",
                            failure_stage="final_evidence_audit",
                        )
                    grounded_paragraphs.append({
                        "title": paragraph.get("title", ""),
                        "paragraph_latest_state": content,
                    })
                    continue
                if summary_status != "grounded":
                    raise CatalogIntegrityError(
                        "段落摘要状态未完成，禁止生成最终报告",
                        failure_stage="final_evidence_audit",
                    )
                publishable_count += 1
                if catalog_mode == "global":
                    if "evidence_refs" not in paragraph:
                        raise CatalogIntegrityError(
                            "global 模式段落缺少 evidence_key 引用",
                            failure_stage="final_evidence_audit",
                        )
                    paragraph_evidence = evidence_catalog.resolve(
                        declared_evidence_refs
                    )
                    allowed_citation_ids = set(paragraph_evidence.by_id())
                    unknown_citation_ids = set(actual_citation_ids).difference(
                        allowed_citation_ids
                    )
                    if unknown_citation_ids:
                        raise CatalogIntegrityError(
                            "段落正文引用了未归属本段落的全局证据编号: {}".format(
                                ", ".join(
                                    sorted(
                                        unknown_citation_ids,
                                        key=lambda value: int(value[1:]),
                                    )
                                )
                            ),
                            failure_stage="final_evidence_audit",
                        )
                    if not content.strip():
                        raise CatalogIntegrityError(
                            "段落摘要为空，禁止生成只有证据索引的报告",
                            failure_stage="final_evidence_audit",
                        )
                    content = enforce_grounded_text(content, paragraph_evidence)
                    try:
                        scope_limitations = validated_scope_limitations(
                            paragraph.get("evidence_completeness")
                        )
                    except ValueError as exc:
                        raise CatalogIntegrityError(
                            "段落 evidence_completeness 不符合固定政策",
                            failure_stage="final_evidence_audit",
                        ) from exc
                    if scope_limitations:
                        content = "\n".join([
                            content.rstrip(),
                            "",
                            "**证据范围限制**",
                            "",
                            *(f"- {item}" for item in scope_limitations),
                        ])
                    referenced_citation_ids.update(actual_citation_ids)
                    grounded_paragraphs.append({
                        "title": paragraph.get("title", ""),
                        "paragraph_latest_state": content,
                    })
                    continue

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
                        raise CatalogIntegrityError(
                            "topic '{}' contract filtering removed all evidence "
                            "(before={}, after=0)".format(topic_anchor, before_count),
                            failure_stage="final_evidence_audit",
                        )
                paragraph_evidence = build_evidence_pack(evidence_sources)
                if not content.strip():
                    raise CatalogIntegrityError(
                        "段落摘要为空，禁止生成只有证据索引的报告",
                        failure_stage="final_evidence_audit",
                    )
                content = enforce_grounded_text(content, paragraph_evidence)
                content = append_evidence_sources(content, paragraph_evidence)
                grounded_paragraphs.append({
                    "title": paragraph.get("title", ""),
                    "paragraph_latest_state": content,
                })
            if publishable_count == 0:
                raise AllParagraphsInsufficientError(
                    "所有段落均为证据不足，禁止生成空壳报告"
                )
            report = self.format_report_manually(grounded_paragraphs)
            if catalog_mode == "global":
                return self._append_global_evidence_index(
                    report,
                    evidence_catalog,
                    referenced_citation_ids,
                )
            return report
            
        except EvidenceGuardError:
            raise
        except Exception as e:
            logger.exception(f"报告格式化失败: {str(e)}")
            raise e

    @staticmethod
    def _append_global_evidence_index(
        report: str,
        evidence_catalog: EvidenceCatalog,
        citation_ids,
    ) -> str:
        ordered_ids = sorted(set(citation_ids), key=lambda value: int(value[1:]))
        if not ordered_ids:
            raise CatalogIntegrityError(
                "最终报告没有实际引用任何全局证据，禁止生成空证据索引",
                failure_stage="final_evidence_audit",
            )

        lines = [report.rstrip(), "", "## 原始证据索引", ""]
        for citation_id in ordered_ids:
            entry = evidence_catalog.entry_for_citation(citation_id)
            evidence_ids = ", ".join(entry.evidence_ids) or "(无)"
            lines.extend([
                "- [{}] platform={}; source_table={}; content_type={}; "
                "source_id={}; evidence_ids={}".format(
                    entry.citation_id,
                    _index_text(entry.platform) or "(无)",
                    _index_text(entry.source_table) or "(无)",
                    _index_text(entry.content_type) or "(无)",
                    _index_text(entry.source_id) or "(无)",
                    _index_text(evidence_ids),
                ),
                "  - title: {}".format(_index_text(entry.title) or "(无标题)"),
                "  - url: {}".format(_index_text(entry.url) or "(无)"),
            ])
        return "\n".join(lines) + "\n"
    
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
