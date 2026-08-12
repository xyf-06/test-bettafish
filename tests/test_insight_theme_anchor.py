import json
import unittest
from types import SimpleNamespace

import InsightEngine.agent as agent_module
from InsightEngine.agent import DeepSearchAgent
from InsightEngine.nodes.search_node import FirstSearchNode, ReflectionNode
from InsightEngine.state.state import State
from InsightEngine.tools.search import DBResponse
from InsightEngine.utils.query_contract import QueryContract


class FakeLLMClient:
    def __init__(self, response):
        self.response = response

    def stream_invoke_to_string(self, *args, **kwargs):
        return self.response


class RecordingSearchNode:
    def __init__(self, response):
        self.calls = []
        self.response = response

    def run(self, input_data, **kwargs):
        self.calls.append(dict(input_data))
        return self.response


class RecordingSummaryNode:
    def mutate_state(self, input_data, state, paragraph_index, **kwargs):
        return state


class DummySearchResponse:
    results = []


class RecordingSearchAgency:
    def __init__(self):
        self.topics = []

    def search_topic_globally(self, topic, limit_per_table):
        self.topics.append(topic)
        return DBResponse(
            tool_name="search_topic_globally",
            parameters={"topic": topic, "limit_per_table": limit_per_table},
            results=[],
            results_count=0,
        )


class TestInsightThemeAnchor(unittest.TestCase):
    def test_query_contract_extracts_luckin_brand_topic_aliases_and_facets(self):
        prompt = (
            "按照这个流程，用Insight engine让他能自主调用一次mindspider这个爬虫模块，"
            "再从数据库中分析各平台数据，在这个功能下分析“瑞幸咖啡新品内容以及大众反馈情况”。"
            "报告要求：所有数字、趋势、结论和情感判断必须绑定 search_history 原始证据。"
        )

        contract = QueryContract.from_query(prompt)

        self.assertEqual(contract.topic, "瑞幸咖啡")
        self.assertIn("瑞幸", contract.topic_aliases)
        self.assertIn("luckin", contract.topic_aliases)
        self.assertIn("新品", contract.facets)
        self.assertIn("反馈", contract.facets)
        self.assertNotEqual(contract.topic, "瑞幸咖啡新品内容以及大众反馈情况")

    def test_query_contract_extracts_generic_brand_and_facets_without_known_rule(self):
        contract = QueryContract.from_query("分析“库迪咖啡新品反馈和价格评价情况”")

        self.assertEqual(contract.topic, "库迪咖啡")
        self.assertEqual(contract.topic_aliases, ())
        self.assertIn("新品", contract.facets)
        self.assertIn("反馈", contract.facets)
        self.assertIn("价格", contract.facets)
        self.assertIn("评价", contract.facets)

    def test_generic_first_search_query_keeps_original_anchor(self):
        node = FirstSearchNode(
            FakeLLMClient(
                json.dumps(
                    {
                        "search_query": "最近全网热议事件",
                        "search_tool": "search_topic_globally",
                        "reasoning": "generic query drift",
                    },
                    ensure_ascii=False,
                )
            )
        )

        result = node.run(
            {
                "query": "苹果手机",
                "title": "苹果手机舆情传播",
                "content": "分析苹果手机相关讨论。",
            }
        )

        self.assertIn("苹果手机", result["search_query"])

    def test_generic_reflection_query_keeps_original_anchor(self):
        node = ReflectionNode(
            FakeLLMClient(
                json.dumps(
                    {
                        "search_query": "深度研究补充信息",
                        "search_tool": "search_topic_globally",
                        "reasoning": "generic query drift",
                    },
                    ensure_ascii=False,
                )
            )
        )

        result = node.run(
            {
                "query": "苹果手机",
                "title": "苹果手机舆情传播",
                "content": "分析苹果手机相关讨论。",
                "paragraph_latest_state": "",
            }
        )

        self.assertIn("苹果手机", result["search_query"])

    def test_agent_forwards_original_query_to_search_nodes(self):
        agent = object.__new__(DeepSearchAgent)
        agent.state = State(query="苹果手机")
        agent.state.add_paragraph("苹果手机舆情", "分析苹果手机讨论。")
        agent.config = SimpleNamespace(
            MAX_REFLECTIONS=1,
            DEFAULT_SEARCH_TOPIC_GLOBALLY_LIMIT_PER_TABLE=1,
            DEFAULT_SEARCH_TOPIC_BY_DATE_LIMIT_PER_TABLE=1,
            DEFAULT_GET_COMMENTS_FOR_TOPIC_LIMIT=1,
            DEFAULT_SEARCH_TOPIC_ON_PLATFORM_LIMIT=1,
            DEFAULT_SEARCH_HOT_CONTENT_LIMIT=1,
            MAX_SEARCH_RESULTS_FOR_LLM=0,
            MAX_CONTENT_LENGTH=200,
        )
        agent.first_search_node = RecordingSearchNode(
            {
                "search_query": "最近全网热议事件",
                "search_tool": "search_topic_globally",
                "reasoning": "generic query drift",
            }
        )
        agent.reflection_node = RecordingSearchNode(
            {
                "search_query": "深度研究补充信息",
                "search_tool": "search_topic_globally",
                "reasoning": "generic query drift",
            }
        )
        agent.first_summary_node = RecordingSummaryNode()
        agent.reflection_summary_node = RecordingSummaryNode()
        agent.execute_search_tool = lambda *args, **kwargs: DummySearchResponse()

        agent._initial_search_and_summary(0)
        agent._reflection_loop(0)

        self.assertEqual(agent.first_search_node.calls[0]["query"], "苹果手机")
        self.assertEqual(agent.reflection_node.calls[0]["query"], "苹果手机")

    def test_execute_search_expands_facets_without_unanchored_drift_terms(self):
        agent = object.__new__(DeepSearchAgent)
        agent.state = State(query="苹果手机")
        agent.config = SimpleNamespace(
            DEFAULT_SEARCH_TOPIC_GLOBALLY_LIMIT_PER_TABLE=1,
        )
        agent.search_agency = RecordingSearchAgency()

        original_optimizer = agent_module.keyword_optimizer.optimize_keywords
        agent_module.keyword_optimizer.optimize_keywords = lambda **kwargs: SimpleNamespace(
            optimized_keywords=["吐槽", "性价比", "华为", "安卓"],
            reasoning="simulated broad drift keywords",
        )
        try:
            agent.execute_search_tool(
                "search_topic_globally",
                "苹果手机 用户口碑",
                topic_anchor="苹果手机",
                enable_sentiment=False,
            )
        finally:
            agent_module.keyword_optimizer.optimize_keywords = original_optimizer

        self.assertGreaterEqual(len(agent.search_agency.topics), 6)
        self.assertNotIn("吐槽", agent.search_agency.topics)
        self.assertNotIn("性价比", agent.search_agency.topics)
        self.assertNotIn("华为", agent.search_agency.topics)
        self.assertNotIn("安卓", agent.search_agency.topics)
        for topic in agent.search_agency.topics:
            self.assertTrue(
                any(anchor in topic for anchor in ("苹果手机", "iPhone", "17pm", "18pm")),
                topic,
            )


if __name__ == "__main__":
    unittest.main()
