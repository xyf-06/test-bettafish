"""Capability-aware Insight report structure generation."""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from loguru import logger

from .base_node import StateMutationNode
from ..prompts import SYSTEM_PROMPT_REPORT_STRUCTURE
from ..section_plan import InsightSectionSpec, select_sections
from ..state.state import State
from ..utils.config import settings
from ..utils.query_contract import QueryContract
from ..utils.text_processing import clean_json_tags, remove_reasoning_from_output


_PROHIBITED_DECORATION_TERMS = (
    "官方",
    "官方产品",
    "完整配置",
    "官方配置",
    "官方发布日期",
    "发布日期",
    "发布",
    "发布时间",
    "推出",
    "首发时间",
    "首发日期",
    "首发",
    "官方价格",
    "售价",
    "定价",
    "上市市场",
    "上市地区",
    "上市时间",
    "产品参数",
    "产品配置",
    "规格参数",
    "权威新闻事实",
    "事实核查",
    "价格",
    "价位",
    "多少钱",
    "日期",
    "开卖",
    "发售",
    "上线",
    "上市",
    "配置",
    "参数",
    "规格",
    "市场",
    "地区",
)
_ALLOWED_DECORATION_TERMS = {
    "public_feedback": ("反馈", "评价", "口碑", "体验", "优点", "不足", "回购", "推荐", "满意"),
    "qualitative_sentiment": ("态度", "情感", "情绪", "正面", "负面", "中性", "好评", "差评"),
    "heat_trend": ("热度", "声量", "讨论", "互动", "趋势", "时间", "变化"),
    "platform_comparison": ("平台", "渠道", "差异", "对比", "微博", "抖音", "知乎", "小红书", "哔哩哔哩"),
    "controversy": ("争议", "分歧", "观点", "质疑", "支持", "反对", "不同"),
}


class ReportStructureNode(StateMutationNode):
    """Decorate a deterministic Insight section plan without changing its scope."""

    def __init__(
        self,
        llm_client,
        query: str,
        *,
        query_contract: Optional[QueryContract] = None,
        max_paragraphs: Optional[int] = None,
    ) -> None:
        super().__init__(llm_client, "ReportStructureNode")
        self.query = query
        self.query_contract = query_contract or QueryContract.from_query(query)
        limit = (
            max(1, int(max_paragraphs))
            if max_paragraphs is not None
            else max(1, int(settings.MAX_PARAGRAPHS))
        )
        self.section_plan = select_sections(self.query_contract, limit)

    def validate_input(self, input_data: Any) -> bool:
        return bool(isinstance(self.query, str) and self.query.strip() and self.section_plan)

    def run(self, input_data: Any = None, **kwargs) -> List[Dict[str, Any]]:
        if not self.validate_input(input_data):
            raise ValueError("Insight report structure requires a query and section plan")
        payload = {
            "original_query": self.query_contract.original_query,
            "topic": self.query_contract.topic,
            "facets": list(self.query_contract.facets),
            "authorized_sections": [item.to_dict() for item in self.section_plan],
        }
        try:
            response = self.llm_client.stream_invoke_to_string(
                SYSTEM_PROMPT_REPORT_STRUCTURE,
                json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            )
            return self.process_output(response)
        except Exception as exc:
            logger.warning("Insight 大纲润色失败，使用确定性章节计划: {}", exc)
            return self._generate_default_structure()

    def process_output(self, output: str) -> List[Dict[str, Any]]:
        try:
            cleaned = clean_json_tags(remove_reasoning_from_output(str(output or "")))
            decorations = json.loads(cleaned)
        except (TypeError, ValueError, json.JSONDecodeError):
            return self._generate_default_structure()
        if not isinstance(decorations, list):
            return self._generate_default_structure()

        by_id: Dict[str, Dict[str, Any]] = {}
        duplicate_ids = set()
        allowed_ids = {item.section_id for item in self.section_plan}
        for value in decorations:
            if not isinstance(value, dict):
                continue
            section_id = str(value.get("section_id") or "").strip()
            if section_id not in allowed_ids:
                continue
            if section_id in by_id:
                duplicate_ids.add(section_id)
                continue
            raw_title = value.get("title")
            questions = value.get("research_questions")
            if (
                not isinstance(raw_title, str)
                or not raw_title.strip()
                or not isinstance(questions, list)
                or not questions
                or not all(isinstance(item, str) and item.strip() for item in questions)
            ):
                continue
            title = raw_title.strip()
            cleaned_questions = tuple(item.strip() for item in questions[:3])
            decoration_text = " ".join((title, *cleaned_questions))
            if any(term in decoration_text for term in _PROHIBITED_DECORATION_TERMS):
                continue
            spec = next(item for item in self.section_plan if item.section_id == section_id)
            allowed_terms = _ALLOWED_DECORATION_TERMS[spec.section_kind]
            if not any(term in title for term in allowed_terms) or any(
                not any(term in question for term in allowed_terms)
                for question in cleaned_questions
            ):
                continue
            by_id[section_id] = {
                "title": title,
                "research_questions": cleaned_questions,
            }
        return [
            self._section_payload(
                item,
                None if item.section_id in duplicate_ids else by_id.get(item.section_id),
            )
            for item in self.section_plan
        ]

    def _section_payload(
        self,
        spec: InsightSectionSpec,
        decoration: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        title = decoration["title"] if decoration else spec.title
        questions = (
            decoration["research_questions"] if decoration else spec.research_questions
        )
        return {
            "section_id": spec.section_id,
            "section_kind": spec.section_kind,
            "priority": spec.priority,
            "title": title,
            "content": "\n".join(f"- {question}" for question in questions),
            "research_questions": tuple(questions),
            "required_dimensions": spec.required_dimensions,
            "optional_dimensions": spec.optional_dimensions,
        }

    def _generate_default_structure(self) -> List[Dict[str, Any]]:
        return [self._section_payload(item) for item in self.section_plan]

    def mutate_state(
        self,
        input_data: Any = None,
        state: Optional[State] = None,
        **kwargs,
    ) -> State:
        state = state or State()
        structure = self.run(input_data, **kwargs)
        state.query = self.query
        if not state.report_title:
            state.report_title = f"关于'{self.query}'的舆情证据报告"
        for item in structure:
            state.add_paragraph(
                title=item["title"],
                content=item["content"],
                section_id=item["section_id"],
                section_kind=item["section_kind"],
                priority=item["priority"],
                required_dimensions=tuple(item["required_dimensions"]),
                optional_dimensions=tuple(item["optional_dimensions"]),
                research_questions=tuple(item["research_questions"]),
            )
        return state
