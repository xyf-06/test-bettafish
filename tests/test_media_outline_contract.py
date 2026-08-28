import json
import typing

try:
    typing.Literal
except AttributeError:  # Python 3.7 compatibility for the repository's legacy runtime
    from typing_extensions import Literal

    typing.Literal = Literal

from MediaEngine.nodes.report_structure_node import ReportStructureNode
from MediaEngine.prompts import output_schema_report_structure


def test_report_structure_accepts_sections_envelope_from_llm():
    node = ReportStructureNode(llm_client=None, query="肯德基新品反馈")
    output = json.dumps(
        {
            "sections": [
                {"title": "新品概述", "content": "梳理新品信息"},
                {"title": "用户反馈", "content": "分析用户评价"},
            ]
        },
        ensure_ascii=False,
    )

    assert node.process_output(output) == [
        {"title": "新品概述", "content": "梳理新品信息"},
        {"title": "用户反馈", "content": "分析用户评价"},
    ]


def test_report_structure_keeps_legacy_array_compatibility():
    node = ReportStructureNode(llm_client=None, query="肯德基新品反馈")
    output = json.dumps(
        [{"title": "用户反馈", "content": "分析用户评价"}],
        ensure_ascii=False,
    )

    assert node.process_output(output) == [
        {"title": "用户反馈", "content": "分析用户评价"}
    ]


def test_report_structure_schema_declares_sections_envelope():
    assert output_schema_report_structure == {
        "type": "object",
        "properties": {
            "sections": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "content": {"type": "string"},
                    },
                    "required": ["title", "content"],
                },
            }
        },
        "required": ["sections"],
    }
