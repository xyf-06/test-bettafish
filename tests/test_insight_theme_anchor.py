import json
import unittest
from types import SimpleNamespace

import InsightEngine.agent as agent_module
from InsightEngine.agent import DeepSearchAgent
from InsightEngine.nodes.search_node import FirstSearchNode, ReflectionNode
from InsightEngine.state.state import State
from InsightEngine.tools.search import DBResponse
from InsightEngine.utils.query_contract import QueryContract
from InsightEngine.utils.query_planner import build_anchored_query_plan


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

    def test_query_contract_keeps_multi_topic_aliases(self):
        contract = QueryContract.from_query("分析巴威台风和白海豚台风的影响")

        self.assertEqual(contract.topic, "巴威台风和白海豚台风")
        self.assertIn("巴威台风", contract.topic_aliases)
        self.assertIn("白海豚台风", contract.topic_aliases)

    def test_brand_contract_keeps_luckin_topic_and_facets_out_of_prompt_text(self):
        contract = QueryContract.from_query("瑞幸咖啡新品内容以及大众反馈情况")

        self.assertEqual(contract.topic, "瑞幸咖啡")
        self.assertIn("瑞幸", contract.topic_aliases)
        self.assertIn("新品", contract.facets)
        self.assertIn("反馈", contract.facets)

        planned = build_anchored_query_plan(
            "瑞幸咖啡新品大众反馈 舆情热度背景与传播路径追踪",
            contract.topic,
            optimized_keywords=["瑞幸咖啡 新品 大众反馈", "瑞幸咖啡 新品 大众反馈 瑞幸咖啡"],
            topic_aliases=contract.topic_aliases,
            facets=contract.facets,
        )

        self.assertIn("瑞幸咖啡", planned)
        self.assertIn("瑞幸咖啡 新品", planned)
        self.assertNotIn("瑞幸咖啡新品大众反馈 舆情热度背景与传播路径追踪", planned)
        self.assertFalse(any(query.count("瑞幸咖啡") > 1 for query in planned))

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

    def test_first_search_accepts_short_brand_anchor_from_long_instruction_prompt(self):
        prompt = """分析“詹记最近新出产品的内容和大众反映情况”。

流程：先调用一次 MindSpider 实时爬虫，把詹记相关内容抓取并入库；再从数据库中分析各平台数据；不要读取历史报告。

主题边界：只分析詹记、詹记桃酥、詹记宫廷桃酥、詹记糕点、詹记食品等品牌/门店/产品语境，重点关注新品、上新、新口味、试吃、评价、反馈、价格、口味、包装、排队和购买体验。
"""
        node = FirstSearchNode(
            FakeLLMClient(
                json.dumps(
                    {
                        "search_query": "詹记 新出的 桃酥 好不好吃 绿豆糕",
                        "search_tool": "search_topic_by_date",
                        "reasoning": "brand anchored query",
                    },
                    ensure_ascii=False,
                )
            )
        )

        result = node.run(
            {
                "query": prompt,
                "title": "事件背景与新品上市脉络分析",
                "content": "统计詹记新品与用户反馈。",
            }
        )

        self.assertEqual(result["search_query"], "詹记 新出的 桃酥 好不好吃 绿豆糕")
        self.assertNotIn("流程：", result["search_query"])
        self.assertLessEqual(len(result["search_query"]), 40)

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

    def test_execute_search_uses_clean_contract_topic_not_full_instruction_prompt(self):
        long_prompt = """分析“詹记最近新出产品的内容和大众反映情况”。

流程：先调用一次 MindSpider 实时爬虫，把詹记相关内容抓取并入库；再从数据库中分析各平台数据；不要读取历史报告。

主题边界：只分析詹记、詹记桃酥、詹记宫廷桃酥、詹记糕点、詹记食品等品牌/门店/产品语境，重点关注新品、上新、新口味、试吃、评价、反馈、价格、口味、包装、排队和购买体验。

报告要求：所有数字、趋势、结论、情感判断必须绑定数据库 search_history 原始证据；证据不足时明确写“证据不足”，禁止编造。
"""
        agent = object.__new__(DeepSearchAgent)
        agent.state = State(query=long_prompt)
        agent.config = SimpleNamespace(
            DEFAULT_SEARCH_TOPIC_GLOBALLY_LIMIT_PER_TABLE=1,
            MAX_ANCHORED_SEARCH_QUERIES=12,
        )
        agent.search_agency = RecordingSearchAgency()

        original_optimizer = agent_module.keyword_optimizer.optimize_keywords
        agent_module.keyword_optimizer.optimize_keywords = lambda **kwargs: SimpleNamespace(
            optimized_keywords=["詹记新品", "詹记桃酥", "排队"],
            reasoning="simulated brand keywords",
        )
        try:
            agent.execute_search_tool(
                "search_topic_globally",
                "詹记 新品 怎么样",
                enable_sentiment=False,
            )
        finally:
            agent_module.keyword_optimizer.optimize_keywords = original_optimizer

        self.assertGreater(len(agent.search_agency.topics), 0)
        joined_topics = "\n".join(agent.search_agency.topics)
        self.assertIn("詹记", joined_topics)
        self.assertNotIn("流程：", joined_topics)
        self.assertNotIn("报告要求：", joined_topics)
        self.assertNotIn("search_history", joined_topics)
        for topic in agent.search_agency.topics:
            self.assertLessEqual(len(topic), 40, topic)


if __name__ == "__main__":
    unittest.main()
