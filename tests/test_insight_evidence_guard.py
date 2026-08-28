import unittest

from InsightEngine.agent import DeepSearchAgent
from InsightEngine.nodes.formatting_node import ReportFormattingNode
from InsightEngine.nodes.summary_node import FirstSummaryNode, ReflectionSummaryNode
from InsightEngine.state.state import Paragraph, Research, Search, State
from InsightEngine.utils.evidence_guard import (
    EvidenceGuardError,
    build_evidence_pack,
    enforce_grounded_text,
)


class ExplodingLLM:
    def stream_invoke_to_string(self, *args, **kwargs):
        raise AssertionError("final formatting must not call LLM")


class FixedLLM:
    def __init__(self, response):
        self.response = response

    def stream_invoke_to_string(self, *args, **kwargs):
        return self.response


class SequenceLLM:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def stream_invoke_to_string(self, system_prompt, user_prompt, **kwargs):
        self.calls.append({"system_prompt": system_prompt, "user_prompt": user_prompt})
        outcome = self.outcomes[len(self.calls) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class GuardFailingFormatter:
    def __init__(self):
        self.fallback_called = False

    def run(self, report_data):
        raise EvidenceGuardError("blocked")

    def format_report_manually(self, *args, **kwargs):
        self.fallback_called = True
        return "unsafe report"


class TestInsightEvidenceGuard(unittest.TestCase):
    @staticmethod
    def _first_summary_input():
        return {
            "title": "新品反馈",
            "content": "分析新品反馈",
            "search_query": "品牌 新品 反馈",
            "search_results": [],
            "evidence_sources": [
                {
                    "title": "新品反馈",
                    "content": "用户表示关注新品口味。",
                    "url": "https://example.test/new-product",
                }
            ],
        }

    def test_rejects_numeric_claim_not_found_in_raw_search_history(self):
        evidence_pack = build_evidence_pack([
            {
                "title": "AI监管讨论",
                "content": "开发者讨论开源模型备案流程，原始帖子没有任何统计比例。",
                "url": "https://example.test/ai-regulation",
            }
        ])

        with self.assertRaises(EvidenceGuardError) as ctx:
            enforce_grounded_text(
                "负面担忧情绪占据绝对主导（58.3%）[S1]",
                evidence_pack,
            )

        self.assertIn("58.3%", str(ctx.exception))

    def test_rejects_claim_line_without_evidence_citation(self):
        evidence_pack = build_evidence_pack([
            {
                "title": "AI监管讨论",
                "content": "开发者讨论开源模型备案流程。",
                "url": "https://example.test/ai-regulation",
            }
        ])

        with self.assertRaises(EvidenceGuardError) as ctx:
            enforce_grounded_text("开发者普遍担忧开源模型备案流程。", evidence_pack)

        self.assertIn("缺少证据引用", str(ctx.exception))

    def test_rejects_claim_with_citation_but_no_textual_support(self):
        evidence_pack = build_evidence_pack([
            {
                "title": "AI监管讨论",
                "content": "开发者讨论开源模型备案流程。",
                "url": "https://example.test/ai-regulation",
            }
        ])

        with self.assertRaises(EvidenceGuardError) as ctx:
            enforce_grounded_text("人工智能行业已经进入全面爆发期。[S1]", evidence_pack)

        self.assertIn("缺少原始证据文本支撑", str(ctx.exception))

    def test_accepts_claim_with_citation_and_numbers_present_in_raw_evidence(self):
        evidence_pack = build_evidence_pack([
            {
                "title": "AI监管讨论",
                "content": "共有 127 家企业参与讨论，其中负面反馈占 65%。",
                "url": "https://example.test/ai-regulation",
            }
        ])

        text = "共有 127 家企业参与讨论，负面反馈占 65%。[S1]"

        self.assertEqual(enforce_grounded_text(text, evidence_pack), text)

    def test_accepts_multiple_cited_claims_on_same_line_when_each_segment_is_supported(self):
        evidence_pack = build_evidence_pack([
            {
                "title": "苹果手机购买讨论",
                "content": "用户表示干了一个多月暑假工发了 1w，想把这当自己考研的奖励。",
            },
            {
                "title": "苹果市值话题",
                "content": "搜索结果中涉及苹果全球市值第一易主话题。",
            },
        ])

        text = "用户表示干了一个多月暑假工发了 1w，想把这当自己考研的奖励。[S1] 搜索结果中涉及苹果全球市值第一易主话题。[S2]"

        self.assertEqual(enforce_grounded_text(text, evidence_pack), text)

    def test_accepts_short_source_text_embedded_in_cited_claim_and_ignores_punctuation_tail(self):
        evidence_pack = build_evidence_pack([
            {
                "title": "苹果短反馈",
                "content": "苹果牛逼",
            },
        ])

        text = "另有 苹果牛逼 的简短反馈[S1]。"

        self.assertEqual(enforce_grounded_text(text, evidence_pack), text)

    def test_accepts_numeric_style_citation_as_source_id(self):
        evidence_pack = build_evidence_pack([
            {
                "title": "iPhone购买讨论",
                "content": "用户通过暑期工作获得1w收入后计划更换iPhone17 Pro Max。",
            },
        ])

        text = "用户通过暑期工作获得1w收入后计划更换iPhone17 Pro Max。[1]"

        self.assertEqual(enforce_grounded_text(text, evidence_pack), text)

    def test_final_formatter_is_deterministic_and_preserves_evidence_sources(self):
        formatter = ReportFormattingNode(ExplodingLLM())

        report = formatter.run([
            {
                "title": "监管讨论",
                "paragraph_latest_state": "共有 127 家企业参与讨论。[S1]",
                "evidence_sources": [
                    {
                        "title": "AI监管讨论",
                        "content": "共有 127 家企业参与讨论。",
                        "url": "https://example.test/ai-regulation",
                    }
                ],
            }
        ])

        self.assertIn("共有 127 家企业参与讨论。[S1]", report)
        self.assertIn("## 原始证据索引", report)
        self.assertIn("[S1] AI监管讨论", report)

    def test_final_formatter_rejects_ungrounded_paragraph_numbers(self):
        formatter = ReportFormattingNode(ExplodingLLM())

        with self.assertRaises(EvidenceGuardError):
            formatter.run([
                {
                    "title": "监管讨论",
                    "paragraph_latest_state": "负面反馈占 65%。[S1]",
                    "evidence_sources": [
                        {
                            "title": "AI监管讨论",
                            "content": "共有开发者参与讨论，但没有给出比例。",
                            "url": "https://example.test/ai-regulation",
                        }
                    ],
                }
            ])

    def test_first_summary_node_rejects_llm_ungrounded_numeric_claim(self):
        node = FirstSummaryNode(FixedLLM(
            '{"paragraph_latest_state": "负面担忧情绪占据绝对主导（58.3%）。[S1]"}'
        ))

        with self.assertRaises(EvidenceGuardError):
            node.run({
                "title": "监管讨论",
                "content": "分析人工智能监管讨论",
                "search_query": "人工智能 监管",
                "search_results": [],
                "evidence_sources": [
                    {
                        "title": "AI监管讨论",
                        "content": "开发者讨论开源模型备案流程。",
                        "url": "https://example.test/ai-regulation",
                    }
                ],
            })

    def test_first_summary_node_rejects_empty_evidence_without_calling_llm(self):
        node = FirstSummaryNode(ExplodingLLM())

        with self.assertRaises(EvidenceGuardError):
            node.run({
                "title": "苹果手机讨论",
                "content": "分析苹果手机相关讨论",
                "search_query": "苹果手机",
                "search_results": [],
                "evidence_sources": [],
            })

    def test_first_summary_returns_first_grounded_candidate_without_retry(self):
        llm = SequenceLLM(
            ['{"paragraph_latest_state":"用户表示关注新品口味。[S1]"}']
        )

        result = FirstSummaryNode(llm).run(self._first_summary_input())

        self.assertEqual(result, "用户表示关注新品口味。[S1]")
        self.assertEqual(len(llm.calls), 1)

    def test_first_summary_regenerates_with_latest_guard_feedback(self):
        llm = SequenceLLM(
            [
                '{"paragraph_latest_state":"用户表示关注新品口味。"}',
                '{"paragraph_latest_state":"用户表示关注新品口味。[S1]"}',
            ]
        )

        result = FirstSummaryNode(llm).run(self._first_summary_input())

        self.assertEqual(result, "用户表示关注新品口味。[S1]")
        self.assertEqual(len(llm.calls), 2)
        retry_prompt = llm.calls[1]["user_prompt"]
        self.assertIn('"attempt": 1', retry_prompt)
        self.assertIn("缺少证据引用", retry_prompt)
        self.assertIn("用户表示关注新品口味。", retry_prompt)
        self.assertIn("不得描述证据缺失", retry_prompt)
        self.assertIn("因此无法量化", retry_prompt)

    def test_first_summary_stops_when_guard_error_fingerprint_repeats(self):
        invalid = '{"paragraph_latest_state":"用户表示关注新品口味。"}'
        llm = SequenceLLM([invalid, invalid, invalid])

        with self.assertRaisesRegex(EvidenceGuardError, "缺少证据引用"):
            FirstSummaryNode(llm).run(self._first_summary_input())

        self.assertEqual(len(llm.calls), 2)

    def test_first_summary_uses_all_attempts_when_guard_error_changes(self):
        llm = SequenceLLM(
            [
                '{"paragraph_latest_state":"首轮无引文占位。"}',
                '{"paragraph_latest_state":"第二轮错误。[S99]"}',
                '{"paragraph_latest_state":"用户普遍否定新品定价。[S1]"}',
            ]
        )

        with self.assertRaisesRegex(EvidenceGuardError, "缺少原始证据文本支撑"):
            FirstSummaryNode(llm).run(self._first_summary_input())

        self.assertEqual(len(llm.calls), 3)
        self.assertNotIn("首轮无引文占位", llm.calls[2]["user_prompt"])
        self.assertIn("第二轮错误。[S99]", llm.calls[2]["user_prompt"])

    def test_first_summary_does_not_regenerate_transport_errors(self):
        llm = SequenceLLM([RuntimeError("transport failed")])

        with self.assertRaisesRegex(RuntimeError, "transport failed"):
            FirstSummaryNode(llm).run(self._first_summary_input())

        self.assertEqual(len(llm.calls), 1)

    def test_reflection_summary_node_rejects_empty_evidence_without_calling_llm(self):
        node = ReflectionSummaryNode(ExplodingLLM())

        with self.assertRaises(EvidenceGuardError):
            node.run({
                "title": "苹果手机讨论",
                "content": "分析苹果手机相关讨论",
                "search_query": "苹果手机",
                "search_results": [],
                "paragraph_latest_state": "旧内容也不能在没有新证据时保留。",
                "evidence_sources": [],
            })

    def test_first_summary_process_output_extracts_multiline_json_field(self):
        node = FirstSummaryNode(ExplodingLLM())

        output = '''{
  "paragraph_latest_state": "第一行有证据。[S1]
第二行继续有证据。[S1]"
}'''

        self.assertEqual(
            node.process_output(output),
            "第一行有证据。[S1]\n第二行继续有证据。[S1]",
        )

    def test_reflection_summary_process_output_extracts_multiline_json_field(self):
        node = ReflectionSummaryNode(ExplodingLLM())

        output = '''{
  "updated_paragraph_latest_state": "更新第一行有证据。[S1]
更新第二行继续有证据。[S1]"
}'''

        self.assertEqual(
            node.process_output(output),
            "更新第一行有证据。[S1]\n更新第二行继续有证据。[S1]",
        )

    def test_reflection_summary_falls_back_to_previous_grounded_summary_when_update_drifts(self):
        node = ReflectionSummaryNode(FixedLLM(
            '{"updated_paragraph_latest_state": "空箱重量建议 20 寸≤3kg、28 寸≤4.5kg[S1]"}'
        ))

        result = node.run({
            "title": "苹果手机讨论",
            "content": "分析苹果手机相关讨论",
            "search_query": "苹果手机",
            "search_results": [],
            "paragraph_latest_state": "用户表示关注苹果手机购买讨论。[S1]",
            "evidence_sources": [
                {
                    "title": "苹果手机购买讨论",
                    "content": "用户表示关注苹果手机购买讨论。",
                }
            ],
        })

        self.assertEqual(result, "用户表示关注苹果手机购买讨论。[S1]")

    def test_first_summary_mutate_state_degrades_after_evidence_guard_failure(self):
        node = FirstSummaryNode(FixedLLM(
            '{"paragraph_latest_state": "Only one source exists.[S1]"}'
        ))
        state = State(
            query="iphone",
            report_title="iphone report",
            paragraphs=[Paragraph(title="spread", content="analyze spread")],
        )

        node.mutate_state({
                "title": "spread",
                "content": "analyze spread",
                "search_query": "digital product complaints",
                "search_results": [],
                "evidence_sources": [
                    {
                        "title": "iPhone 17 Pro battery discussion",
                        "content": "iPhone 17 Pro battery discussion",
                    }
                ],
            }, state, 0)

        self.assertTrue(state.paragraphs[0].research.is_completed)
        self.assertEqual(
            state.paragraphs[0].research.latest_summary,
            "证据不足，未生成结论。",
        )
        self.assertEqual(
            state.paragraphs[0].research.failure_code,
            "MODEL_OUTPUT_UNGROUNDED",
        )

    def test_final_formatter_rejects_empty_summary_even_when_evidence_exists(self):
        formatter = ReportFormattingNode(ExplodingLLM())

        with self.assertRaises(EvidenceGuardError):
            formatter.run([
                {
                    "title": "监管讨论",
                    "paragraph_latest_state": "",
                    "evidence_sources": [
                        {
                            "title": "AI监管讨论",
                            "content": "开发者讨论开源模型备案流程。",
                            "url": "https://example.test/ai-regulation",
                        }
                    ],
                }
            ])

    def test_final_report_rejects_empty_paragraph_before_marking_state_complete(self):
        agent = object.__new__(DeepSearchAgent)
        agent.report_formatting_node = ReportFormattingNode(ExplodingLLM())
        agent.state = State(
            query="人工智能",
            report_title="人工智能报告",
            evidence_schema_version=1,
            evidence_catalog_mode="legacy",
            paragraphs=[
                Paragraph(
                    title="监管讨论",
                    research=Research(
                        latest_summary="",
                        search_history=[
                            Search(
                                title="AI监管讨论",
                                content="开发者讨论开源模型备案流程。",
                            )
                        ],
                    ),
                )
            ],
        )

        with self.assertRaises(EvidenceGuardError):
            agent._generate_final_report()

        self.assertFalse(agent.state.is_completed)
        self.assertEqual(agent.state.final_report, "")

    def test_research_cannot_be_marked_complete_with_empty_summary(self):
        research = Research(latest_summary="   ")

        with self.assertRaises(ValueError):
            research.mark_completed()

        self.assertFalse(research.is_completed)

    def test_state_cannot_be_marked_complete_with_empty_report(self):
        state = State(final_report="\n\t")

        with self.assertRaises(ValueError):
            state.mark_completed()

        self.assertFalse(state.is_completed)

    def test_agent_rejects_empty_summary_before_marking_paragraph_complete(self):
        agent = object.__new__(DeepSearchAgent)
        agent.state = State(
            paragraphs=[Paragraph(title="监管讨论", research=Research())]
        )
        agent._initial_search_and_summary = lambda _index: None
        agent._reflection_loop = lambda _index: None

        with self.assertRaises(EvidenceGuardError):
            agent._process_paragraphs()

        self.assertFalse(agent.state.paragraphs[0].research.is_completed)

    def test_agent_does_not_fallback_when_evidence_guard_blocks_report(self):
        formatter = GuardFailingFormatter()
        agent = object.__new__(DeepSearchAgent)
        agent.report_formatting_node = formatter
        agent.state = State(
            query="人工智能",
            report_title="人工智能报告",
            evidence_schema_version=1,
            evidence_catalog_mode="legacy",
            paragraphs=[
                Paragraph(
                    title="监管讨论",
                    research=Research(
                        latest_summary="无证结论。[S1]",
                        search_history=[Search(title="AI监管讨论", content="开发者讨论开源模型备案流程。")],
                    ),
                )
            ],
        )

        with self.assertRaises(EvidenceGuardError):
            agent._generate_final_report()

        self.assertFalse(formatter.fallback_called)

    def test_final_report_rejects_evidence_supported_only_by_search_anchor(self):
        agent = object.__new__(DeepSearchAgent)
        agent.report_formatting_node = ReportFormattingNode(ExplodingLLM())
        agent.state = State(
            query="上海台风",
            report_title="上海台风报告",
            evidence_schema_version=1,
            evidence_catalog_mode="legacy",
            paragraphs=[
                Paragraph(
                    title="积水情况",
                    research=Research(
                        latest_summary="上海多区出现严重积水[S1]",
                        summary_status="grounded",
                        evidence_refs=["S1"],
                        search_history=[
                            Search(
                                query="上海台风",
                                title="上海多区出现严重积水",
                                content="上海多区出现严重积水",
                            )
                        ],
                    ),
                )
            ],
        )

        with self.assertRaises(EvidenceGuardError):
            agent._generate_final_report()


if __name__ == "__main__":
    unittest.main()
