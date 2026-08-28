"""
Deep Search Agent状态管理
定义所有状态数据结构和操作方法
"""

from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional
import json
from datetime import datetime

from ..section_plan import INSIGHT_SECTION_KINDS

from .evidence_catalog import (
    EVIDENCE_CATALOG_SCHEMA_VERSION,
    EvidenceCatalog,
    EvidenceCatalogError,
)


DEGRADED_SUMMARY = "证据不足，未生成结论。"


@dataclass
class Search:
    """单个搜索结果的状态"""
    query: str = ""                    # 搜索查询
    url: str = ""                      # 搜索结果的链接
    title: str = ""                    # 搜索结果标题
    content: str = ""                  # 搜索返回的内容
    source_keyword: str = ""           # 触发该证据进入 search_history 的锚定搜索词
    platform: str = ""                 # 证据来源平台
    source_table: str = ""             # 证据来源数据表
    content_type: str = ""             # 证据内容类型
    source_id: str = ""                # 平台原始内容 ID
    evidence_key: str = ""             # 报告内稳定证据身份
    citation_id: str = ""               # 报告内展示编号 Sx
    evidence_ids: List[str] = field(default_factory=list)  # 上游永久证据 ID
    parent_source_id: str = ""          # 已验证父内容的平台原始 ID
    parent_source_table: str = ""       # 已验证父内容的数据表
    parent_subject_verified: bool = False  # 父内容正文已通过主体验证
    matched_facets: List[str] = field(default_factory=list)  # 证据准入语义标签
    score: Optional[float] = None      # 相关度评分
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())
    published_date: Optional[str] = None  # 原始内容公开发布时间
    author: str = ""                    # 原始内容作者
    engagement: Dict[str, int] = field(default_factory=dict)  # 原始互动数据
    
    def to_dict(self) -> Dict[str, Any]:
        """转换为字典格式"""
        return {
            "query": self.query,
            "url": self.url,
            "title": self.title,
            "content": self.content,
            "source_keyword": self.source_keyword or self.query,
            "platform": self.platform,
            "source_table": self.source_table,
            "content_type": self.content_type,
            "source_id": self.source_id,
            "evidence_key": self.evidence_key,
            "citation_id": self.citation_id,
            "evidence_ids": list(self.evidence_ids),
            "parent_source_id": self.parent_source_id,
            "parent_source_table": self.parent_source_table,
            "parent_subject_verified": self.parent_subject_verified is True,
            "matched_facets": list(self.matched_facets),
            "score": self.score,
            "timestamp": self.timestamp,
            "published_date": self.published_date,
            "author": self.author,
            "engagement": self.engagement,
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Search":
        """从字典创建Search对象"""
        return cls(
            query=data.get("query", ""),
            url=data.get("url", ""),
            title=data.get("title", ""),
            content=data.get("content", ""),
            source_keyword=data.get("source_keyword") or data.get("query", ""),
            platform=data.get("platform", ""),
            source_table=data.get("source_table", ""),
            content_type=data.get("content_type", ""),
            source_id=data.get("source_id", ""),
            evidence_key=data.get("evidence_key", ""),
            citation_id=data.get("citation_id", ""),
            evidence_ids=list(data.get("evidence_ids", [])),
            parent_source_id=data.get("parent_source_id", ""),
            parent_source_table=data.get("parent_source_table", ""),
            parent_subject_verified=data.get("parent_subject_verified") is True,
            matched_facets=list(data.get("matched_facets", [])),
            score=data.get("score"),
            timestamp=data.get("timestamp", datetime.now().isoformat()),
            published_date=data.get("published_date"),
            author=data.get("author", ""),
            engagement=data.get("engagement") or {},
        )


@dataclass
class Research:
    """段落研究过程的状态"""
    search_history: List[Search] = field(default_factory=list)     # 搜索记录列表
    latest_summary: str = ""                                       # 当前段落的最新总结
    reflection_iteration: int = 0                                  # 反思迭代次数
    is_completed: bool = False                                     # 是否完成研究
    summary_status: str = "pending"                                # pending/grounded/evidence_insufficient
    evidence_refs: List[str] = field(default_factory=list)         # 当前段落实际引用
    failure_code: str = ""                                         # 稳定失败码
    failure_stage: str = ""
    task_action: str = ""
    attempts_used: int = 0
    reason_codes: List[str] = field(default_factory=list)
    evidence_completeness: Dict[str, Any] = field(default_factory=dict)

    def add_search(self, search: Search):
        """添加搜索记录"""
        if search.evidence_key and any(
            existing.evidence_key == search.evidence_key
            for existing in self.search_history
        ):
            return
        self.search_history.append(search)
    
    def add_search_results(self, query: str, results: List[Dict[str, Any]]):
        """批量添加搜索结果"""
        for result in results:
            search = Search(
                query=query,
                url=result.get("url", ""),
                title=result.get("title", ""),
                content=result.get("content", ""),
                source_keyword=result.get("source_keyword") or query,
                platform=result.get("platform", ""),
                source_table=result.get("source_table", ""),
                content_type=result.get("content_type", ""),
                source_id=result.get("source_id", ""),
                evidence_key=result.get("evidence_key", ""),
                citation_id=result.get("citation_id", ""),
                evidence_ids=list(result.get("evidence_ids", [])),
                parent_source_id=result.get("parent_source_id", ""),
                parent_source_table=result.get("parent_source_table", ""),
                parent_subject_verified=(
                    result.get("parent_subject_verified") is True
                ),
                matched_facets=list(result.get("matched_facets", [])),
                score=result.get("score"),
                published_date=result.get("published_date"),
                author=result.get("author", ""),
                engagement=result.get("engagement") or {},
            )
            self.add_search(search)

    def add_evidence_ref(self, evidence_key: str) -> None:
        """Add one report-scoped evidence key without changing first-use order."""
        if (
            not isinstance(evidence_key, str)
            or len(evidence_key) != 64
            or any(character not in "0123456789abcdef" for character in evidence_key)
        ):
            raise EvidenceCatalogError(
                "INVALID_EVIDENCE_IDENTITY", "evidence_ref 必须是 64 位 evidence_key"
            )
        if evidence_key not in self.evidence_refs:
            self.evidence_refs.append(evidence_key)
    
    def get_search_count(self) -> int:
        """获取搜索次数"""
        return len(self.search_history)
    
    def increment_reflection(self):
        """增加反思次数"""
        self.reflection_iteration += 1
    
    def mark_completed(self):
        """标记为完成"""
        if not isinstance(self.latest_summary, str) or not self.latest_summary.strip():
            raise ValueError("研究摘要为空，不能标记段落完成")
        if self.summary_status not in {"grounded", "evidence_insufficient"}:
            raise ValueError("研究摘要状态无效，不能标记段落完成")
        if self.summary_status == "evidence_insufficient" and self.latest_summary != DEGRADED_SUMMARY:
            raise ValueError("证据不足段落必须使用固定降级文本")
        self.is_completed = True
    
    def to_dict(self) -> Dict[str, Any]:
        """转换为字典格式"""
        return {
            "search_history": [search.to_dict() for search in self.search_history],
            "latest_summary": self.latest_summary,
            "reflection_iteration": self.reflection_iteration,
            "is_completed": self.is_completed,
            "summary_status": self.summary_status,
            "evidence_refs": list(self.evidence_refs),
            "failure_code": self.failure_code,
            "failure_stage": self.failure_stage,
            "task_action": self.task_action,
            "attempts_used": self.attempts_used,
            "reason_codes": list(self.reason_codes),
            "evidence_completeness": dict(self.evidence_completeness),
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Research":
        """从字典创建Research对象"""
        search_history = [Search.from_dict(search_data) for search_data in data.get("search_history", [])]
        latest_summary = data.get("latest_summary", "")
        summary_status = data.get("summary_status")
        if not summary_status:
            summary_status = "grounded" if str(latest_summary).strip() else "pending"
        return cls(
            search_history=search_history,
            latest_summary=latest_summary,
            reflection_iteration=data.get("reflection_iteration", 0),
            is_completed=data.get("is_completed", False),
            summary_status=summary_status,
            evidence_refs=list(data.get("evidence_refs", [])),
            failure_code=data.get("failure_code", ""),
            failure_stage=data.get("failure_stage", ""),
            task_action=data.get("task_action", ""),
            attempts_used=int(data.get("attempts_used", 0) or 0),
            reason_codes=list(data.get("reason_codes", [])),
            evidence_completeness=dict(data.get("evidence_completeness") or {}),
        )


@dataclass
class Paragraph:
    """报告中单个段落的状态"""
    title: str = ""                                                # 段落标题
    content: str = ""                                              # 段落的预期内容（初始规划）
    research: Research = field(default_factory=Research)          # 研究进度
    order: int = 0                                                 # 段落顺序
    section_id: str = ""
    section_kind: str = "legacy"
    priority: int = 0
    required_dimensions: tuple[str, ...] = field(default_factory=tuple)
    optional_dimensions: tuple[str, ...] = field(default_factory=tuple)
    research_questions: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not isinstance(self.section_id, str):
            raise ValueError("section_id must be a string")
        if self.section_kind != "legacy" and self.section_kind not in INSIGHT_SECTION_KINDS:
            raise ValueError("unsupported Insight section_kind")
        if type(self.priority) is not int:
            raise ValueError("section priority must be an integer")
        self.required_dimensions = _section_strings(
            self.required_dimensions, "required_dimensions"
        )
        self.optional_dimensions = _section_strings(
            self.optional_dimensions, "optional_dimensions"
        )
        self.research_questions = _section_strings(
            self.research_questions, "research_questions"
        )
        if self.section_kind != "legacy" and (
            not self.section_id
            or not self.required_dimensions
            or not self.research_questions
        ):
            raise ValueError("planned Insight sections require a complete contract")
    
    def is_completed(self) -> bool:
        """检查段落是否完成"""
        return self.research.is_completed and bool(self.research.latest_summary)
    
    def get_final_content(self) -> str:
        """获取最终内容"""
        return self.research.latest_summary or self.content
    
    def to_dict(self) -> Dict[str, Any]:
        """转换为字典格式"""
        return {
            "title": self.title,
            "content": self.content,
            "research": self.research.to_dict(),
            "order": self.order,
            "section_id": self.section_id,
            "section_kind": self.section_kind,
            "priority": self.priority,
            "required_dimensions": list(self.required_dimensions),
            "optional_dimensions": list(self.optional_dimensions),
            "research_questions": list(self.research_questions),
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Paragraph":
        """从字典创建Paragraph对象"""
        research_data = data.get("research", {})
        research = Research.from_dict(research_data) if research_data else Research()
        
        return cls(
            title=data.get("title", ""),
            content=data.get("content", ""),
            research=research,
            order=data.get("order", 0),
            section_id=data.get("section_id", ""),
            section_kind=data.get("section_kind", "legacy"),
            priority=data.get("priority", 0),
            required_dimensions=data.get("required_dimensions", ()),
            optional_dimensions=data.get("optional_dimensions", ()),
            research_questions=data.get("research_questions", ()),
        )


def _section_strings(value: Any, field_name: str) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)):
        raise ValueError(f"{field_name} must be a sequence of strings")
    try:
        values = tuple(value)
    except TypeError as exc:
        raise ValueError(f"{field_name} must be a sequence of strings") from exc
    if not all(isinstance(item, str) and item.strip() for item in values):
        raise ValueError(f"{field_name} must contain non-empty strings")
    return values


@dataclass
class State:
    """整个报告的状态"""
    query: str = ""                                                # 原始查询
    report_title: str = ""                                         # 报告标题
    paragraphs: List[Paragraph] = field(default_factory=list)     # 段落列表
    final_report: str = ""                                         # 最终报告内容
    is_completed: bool = False                                     # 是否完成
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now().isoformat())
    realtime_prefetch: Dict[str, Any] = field(default_factory=dict)
    job_id: str = ""
    crawl_id: str = ""
    contract_id: str = ""
    evidence_ids: List[str] = field(default_factory=list)
    evidence_schema_version: int = EVIDENCE_CATALOG_SCHEMA_VERSION
    evidence_catalog_mode: str = "global"
    evidence_catalog: EvidenceCatalog = field(default_factory=EvidenceCatalog)

    def __post_init__(self) -> None:
        if self.evidence_catalog_mode not in {"global", "legacy"}:
            raise EvidenceCatalogError(
                "EVIDENCE_CATALOG_MODE_MISMATCH", "证据目录模式无效"
            )
        if self.evidence_catalog_mode == "global":
            if self.evidence_schema_version != EVIDENCE_CATALOG_SCHEMA_VERSION:
                raise EvidenceCatalogError(
                    "EVIDENCE_CATALOG_CORRUPT", "global State schema 版本无效"
                )
            if not isinstance(self.evidence_catalog, EvidenceCatalog):
                raise EvidenceCatalogError(
                    "EVIDENCE_CATALOG_CORRUPT", "global State 缺少 EvidenceCatalog"
                )
            projected_ids = list(self.evidence_catalog.evidence_ids)
            if self.evidence_ids and self.evidence_ids != projected_ids:
                raise EvidenceCatalogError(
                    "EVIDENCE_CATALOG_CORRUPT", "State.evidence_ids 与目录投影不一致"
                )
            self.evidence_ids = projected_ids
        else:
            if self.evidence_schema_version != 1:
                raise EvidenceCatalogError(
                    "EVIDENCE_CATALOG_CORRUPT", "legacy State schema 版本无效"
                )
            if not isinstance(self.evidence_catalog, EvidenceCatalog) or self.evidence_catalog.entries:
                raise EvidenceCatalogError(
                    "EVIDENCE_CATALOG_CORRUPT", "legacy State 不能携带全局目录"
                )
    
    def add_paragraph(
        self,
        title: str,
        content: str,
        *,
        section_id: str = "",
        section_kind: str = "legacy",
        priority: int = 0,
        required_dimensions: tuple[str, ...] = (),
        optional_dimensions: tuple[str, ...] = (),
        research_questions: tuple[str, ...] = (),
    ) -> int:
        """
        添加段落
        
        Args:
            title: 段落标题
            content: 段落内容
            
        Returns:
            段落索引
        """
        order = len(self.paragraphs)
        paragraph = Paragraph(
            title=title,
            content=content,
            order=order,
            section_id=section_id,
            section_kind=section_kind,
            priority=priority,
            required_dimensions=required_dimensions,
            optional_dimensions=optional_dimensions,
            research_questions=research_questions,
        )
        self.paragraphs.append(paragraph)
        self.update_timestamp()
        return order
    
    def get_paragraph(self, index: int) -> Optional[Paragraph]:
        """获取指定索引的段落"""
        if 0 <= index < len(self.paragraphs):
            return self.paragraphs[index]
        return None
    
    def get_completed_paragraphs_count(self) -> int:
        """获取已完成段落数量"""
        return sum(1 for p in self.paragraphs if p.is_completed())
    
    def get_total_paragraphs_count(self) -> int:
        """获取总段落数量"""
        return len(self.paragraphs)
    
    def is_all_paragraphs_completed(self) -> bool:
        """检查是否所有段落都完成"""
        return all(p.is_completed() for p in self.paragraphs) if self.paragraphs else False
    
    def mark_completed(self):
        """标记整个报告为完成"""
        if not isinstance(self.final_report, str) or not self.final_report.strip():
            raise ValueError("最终报告为空，不能标记任务完成")
        self.is_completed = True
        self.update_timestamp()
    
    def update_timestamp(self):
        """更新时间戳"""
        self.updated_at = datetime.now().isoformat()
    
    def get_progress_summary(self) -> Dict[str, Any]:
        """获取进度摘要"""
        completed = self.get_completed_paragraphs_count()
        total = self.get_total_paragraphs_count()
        
        return {
            "total_paragraphs": total,
            "completed_paragraphs": completed,
            "progress_percentage": (completed / total * 100) if total > 0 else 0,
            "is_completed": self.is_completed,
            "created_at": self.created_at,
            "updated_at": self.updated_at
        }
    
    def to_dict(self) -> Dict[str, Any]:
        """转换为字典格式"""
        if self.evidence_catalog_mode == "global":
            self.evidence_ids = list(self.evidence_catalog.evidence_ids)
        return {
            "query": self.query,
            "report_title": self.report_title,
            "paragraphs": [p.to_dict() for p in self.paragraphs],
            "final_report": self.final_report,
            "is_completed": self.is_completed,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "realtime_prefetch": self.realtime_prefetch,
            "job_id": self.job_id,
            "crawl_id": self.crawl_id,
            "contract_id": self.contract_id,
            "evidence_ids": list(self.evidence_ids),
            "evidence_schema_version": self.evidence_schema_version,
            "evidence_catalog_mode": self.evidence_catalog_mode,
            "evidence_catalog": self.evidence_catalog.to_dict(),
        }
    
    def to_json(self, indent: int = 2) -> str:
        """转换为JSON字符串"""
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False)
    
    @classmethod
    def from_dict(
        cls,
        data: Dict[str, Any],
        *,
        expected_evidence_catalog_mode: Optional[str] = None,
    ) -> "State":
        """从字典创建State对象"""
        paragraphs = [Paragraph.from_dict(p_data) for p_data in data.get("paragraphs", [])]
        has_catalog_schema = any(
            key in data
            for key in (
                "evidence_schema_version",
                "evidence_catalog_mode",
                "evidence_catalog",
            )
        )
        if has_catalog_schema and not all(
            key in data
            for key in (
                "evidence_schema_version",
                "evidence_catalog_mode",
                "evidence_catalog",
            )
        ):
            raise EvidenceCatalogError(
                "EVIDENCE_CATALOG_CORRUPT", "State 证据目录字段不完整"
            )
        if has_catalog_schema:
            mode = data.get("evidence_catalog_mode")
            schema_version = data.get("evidence_schema_version")
            catalog = EvidenceCatalog.from_dict(data.get("evidence_catalog"))
            if mode == "global" and schema_version == 2:
                schema_version = EVIDENCE_CATALOG_SCHEMA_VERSION
        else:
            mode = "legacy"
            schema_version = 1
            catalog = EvidenceCatalog()
        if expected_evidence_catalog_mode and mode != expected_evidence_catalog_mode:
            raise EvidenceCatalogError(
                "EVIDENCE_CATALOG_MODE_MISMATCH", "State 证据目录模式与请求不一致"
            )
        
        return cls(
            query=data.get("query", ""),
            report_title=data.get("report_title", ""),
            paragraphs=paragraphs,
            final_report=data.get("final_report", ""),
            is_completed=data.get("is_completed", False),
            created_at=data.get("created_at", datetime.now().isoformat()),
            updated_at=data.get("updated_at", datetime.now().isoformat()),
            realtime_prefetch=data.get("realtime_prefetch", {}),
            job_id=data.get("job_id", ""),
            crawl_id=data.get("crawl_id", ""),
            contract_id=data.get("contract_id", ""),
            evidence_ids=list(data.get("evidence_ids", [])),
            evidence_schema_version=schema_version,
            evidence_catalog_mode=mode,
            evidence_catalog=catalog,
        )
    
    @classmethod
    def from_json(
        cls,
        json_str: str,
        *,
        expected_evidence_catalog_mode: Optional[str] = None,
    ) -> "State":
        """从JSON字符串创建State对象"""
        data = json.loads(json_str)
        return cls.from_dict(
            data, expected_evidence_catalog_mode=expected_evidence_catalog_mode
        )
    
    def save_to_file(self, filepath: str):
        """保存状态到文件"""
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(self.to_json())
    
    @classmethod
    def load_from_file(
        cls,
        filepath: str,
        *,
        expected_evidence_catalog_mode: Optional[str] = None,
    ) -> "State":
        """从文件加载状态"""
        with open(filepath, 'r', encoding='utf-8') as f:
            json_str = f.read()
        return cls.from_json(
            json_str, expected_evidence_catalog_mode=expected_evidence_catalog_mode
        )
