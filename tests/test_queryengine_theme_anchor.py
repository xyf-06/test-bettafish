import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace


project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from QueryEngine.agent import DeepSearchAgent
from QueryEngine.nodes.search_node import (
    FirstSearchNode,
    ReflectionNode,
    _stabilize_topic_query,
)
from QueryEngine.state.state import State


class DummySearchResult:
    def __init__(self):
        self.title = "Apple iPhone 18 rumor roundup"
        self.url = "https://example.com/iphone18"
        self.content = "A sample search result about iPhone 18."
        self.score = 0.9
        self.raw_content = "A sample search result about iPhone 18."
        self.published_date = "2026-08-05"


class DummySearchResponse:
    def __init__(self, results):
        self.results = results


class RecordingSearchNode:
    def __init__(self, response):
        self.calls = []
        self.response = response

    def run(self, input_data, **kwargs):
        self.calls.append(dict(input_data))
        return self.response


class RecordingSummaryNode:
    def __init__(self):
        self.calls = []

    def mutate_state(self, input_data, state, paragraph_index, **kwargs):
        self.calls.append(dict(input_data))
        state.paragraphs[paragraph_index].research.latest_summary = (
            f"summary for {input_data.get('query')}"
        )
        return state


class RecordingFormattingNode:
    def __init__(self):
        self.calls = []

    def run(self, input_data, **kwargs):
        self.calls.append([dict(item) for item in input_data])
        return "# anchored report"


class TestThemeAnchorPropagation(unittest.TestCase):
    def test_original_query_is_forwarded_to_all_query_steps(self):
        agent = object.__new__(DeepSearchAgent)
        agent.state = State()
        agent.state.query = "Apple iPhone 18 大众预测情况"
        agent.state.add_paragraph(
            "iPhone 18 大众预测",
            "围绕 iPhone 18 的大众预期、发布时间、价格与设计变化。",
        )
        agent.config = SimpleNamespace(
            SEARCH_CONTENT_MAX_LENGTH=200,
            MAX_REFLECTIONS=1,
        )

        agent.first_search_node = RecordingSearchNode(
            {
                "search_query": "最新研究进展综述",
                "search_tool": "basic_search_news",
                "reasoning": "generic query drift",
            }
        )
        agent.first_summary_node = RecordingSummaryNode()
        agent.reflection_node = RecordingSearchNode(
            {
                "search_query": "相关主题研究",
                "search_tool": "basic_search_news",
                "reasoning": "generic query drift",
            }
        )
        agent.reflection_summary_node = RecordingSummaryNode()
        agent.execute_search_tool = lambda tool_name, query, **kwargs: DummySearchResponse(
            [DummySearchResult()]
        )
        agent._validate_date_format = lambda value: True

        agent._initial_search_and_summary(0)
        agent._reflection_loop(0)

        self.assertEqual(agent.first_search_node.calls[0].get("query"), agent.state.query)
        self.assertEqual(agent.first_summary_node.calls[0].get("query"), agent.state.query)
        self.assertEqual(agent.reflection_node.calls[0].get("query"), agent.state.query)
        self.assertEqual(
            agent.reflection_summary_node.calls[0].get("query"),
            agent.state.query,
        )

    def test_original_query_is_forwarded_to_final_formatting(self):
        agent = object.__new__(DeepSearchAgent)
        agent.state = State()
        agent.state.query = "Apple iPhone 18 大众预测情况"
        agent.state.report_title = "iPhone 18 report"
        agent.state.add_paragraph(
            "iPhone 18 大众预测",
            "围绕 iPhone 18 的大众预期、发布时间、价格与设计变化。",
        )
        agent.state.paragraphs[0].research.latest_summary = "iPhone 18 summary"
        agent.report_formatting_node = RecordingFormattingNode()

        final_report = agent._generate_final_report()

        self.assertEqual(final_report, "# anchored report")
        self.assertEqual(
            agent.report_formatting_node.calls[0][0].get("query"),
            agent.state.query,
        )

    def test_generic_first_search_query_keeps_original_anchor(self):
        llm = FakeLLMClient(
            json.dumps(
                {
                    "search_query": "最新研究进展综述",
                    "search_tool": "basic_search_news",
                    "reasoning": "generic query drift",
                },
                ensure_ascii=False,
            )
        )
        node = FirstSearchNode(llm)

        result = node.run(
            {
                "query": "Apple iPhone 18 大众预测情况",
                "title": "iPhone 18 大众预测",
                "content": "围绕 iPhone 18 的大众预期、发布时间、价格与设计变化。",
            }
        )

        self.assertIn("Apple iPhone 18 大众预测情况", result["search_query"])

    def test_generic_reflection_query_keeps_original_anchor(self):
        llm = FakeLLMClient(
            json.dumps(
                {
                    "search_query": "相关主题研究",
                    "search_tool": "basic_search_news",
                    "reasoning": "generic query drift",
                },
                ensure_ascii=False,
            )
        )
        node = ReflectionNode(llm)

        result = node.run(
            {
                "query": "Apple iPhone 18 大众预测情况",
                "title": "iPhone 18 大众预测",
                "content": "围绕 iPhone 18 的大众预期、发布时间、价格与设计变化。",
                "paragraph_latest_state": "现有总结中仍缺少产品代际和发布时间判断。",
            }
        )

        self.assertIn("Apple iPhone 18 大众预测情况", result["search_query"])

    def test_iphone_model_query_requires_model_anchor(self):
        result = _stabilize_topic_query(
            "苹果 A19芯片 台积电 N3P 2026年8月 量产 良率爬坡",
            "苹果 Apple iPhone 18 大众预测情况：截至 2026-08-05",
            "iPhone 18 芯片与性能预测",
        )

        self.assertIn("iPhone 18", result)


class FakeLLMClient:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def stream_invoke_to_string(self, system_prompt, message):
        self.calls.append((system_prompt, message))
        return self.response


if __name__ == "__main__":
    unittest.main()
