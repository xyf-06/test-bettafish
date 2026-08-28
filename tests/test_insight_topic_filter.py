import unittest

from InsightEngine.nodes.formatting_node import ReportFormattingNode
from InsightEngine.tools.search import QueryResult
from InsightEngine.utils import topic_filter
from InsightEngine.utils.topic_filter import filter_topic_relevant_results


class ExplodingLLM:
    def stream_invoke_to_string(self, *args, **kwargs):
        raise AssertionError("topic-filtered final formatting must not call LLM")


class TestInsightTopicFilter(unittest.TestCase):
    def test_verified_parent_comment_survives_prefilter_without_subject_text(self):
        comment = QueryResult(
            platform="weibo",
            content_type="comment",
            title_or_content="信号差",
            content="信号差",
            source_keyword="iPhone17",
            source_table="weibo_note_comment",
            source_id="comment-1",
            parent_source_id="post-1",
            parent_source_table="weibo_note",
            parent_subject_verified=True,
        )
        contract = {
            "topic": "iPhone17",
            "topic_aliases": ["iPhone 17", "iPhone-17"],
            "original_query": "分析iPhone17的大众反馈情况",
        }

        outcome = topic_filter.filter_topic_relevant_results_with_stats(
            [comment], contract, crawl_keywords=("iPhone17",)
        )

        self.assertEqual(outcome.results, (comment,))
        self.assertEqual(outcome.body_topic_matches, 0)
        self.assertEqual(outcome.keyword_only_hit_dropped, 0)

    def test_source_keyword_alone_is_reported_and_rejected(self):
        contract = {
            "topic": "iPhone17",
            "topic_aliases": ["iPhone 17", "iPhone-17", "苹果iPhone17"],
            "original_query": "分析iPhone17的大众反馈情况",
        }
        keyword_only = QueryResult(
            platform="weibo",
            content_type="note",
            title_or_content="爵士乐收藏",
            content="适合学习的背景音乐",
            source_keyword="iPhone17",
        )

        outcome = topic_filter.filter_topic_relevant_results_with_stats(
            [keyword_only], contract, crawl_keywords=("iPhone17",)
        )

        self.assertEqual(outcome.results, ())
        self.assertEqual(outcome.body_topic_matches, 0)
        self.assertEqual(outcome.keyword_only_hit_dropped, 1)

    def test_body_alias_requires_current_crawl_provenance_in_realtime_mode(self):
        contract = {
            "topic": "iPhone17",
            "topic_aliases": ["iPhone 17", "iPhone-17"],
            "original_query": "分析iPhone17用户评价",
        }
        accepted = QueryResult(
            platform="weibo",
            content_type="note",
            title_or_content="iPhone-17 信号实测",
            content="iPhone-17 信号实测",
            source_keyword="iPhone17 反馈",
        )
        stale = QueryResult(
            platform="weibo",
            content_type="note",
            title_or_content="iPhone 17 续航实测",
            content="iPhone 17 续航实测",
            source_keyword="旧任务关键词",
        )

        outcome = topic_filter.filter_topic_relevant_results_with_stats(
            [accepted, stale], contract, crawl_keywords=("iPhone17 反馈",)
        )

        self.assertEqual(outcome.results, (accepted,))
        self.assertEqual(outcome.body_topic_matches, 2)
        self.assertEqual(outcome.provenance_mismatch_dropped, 1)

    def test_structured_iphone_model_matching_rejects_other_model_variants(self):
        contract = {
            "topic": "iPhone17",
            "topic_aliases": ["iPhone 17", "iPhone-17", "苹果 iPhone 17"],
            "original_query": "分析iPhone17的大众反馈情况",
        }
        results = [
            QueryResult("wb", "note", "iPhone17 信号体验"),
            QueryResult("wb", "note", "iPhone 17 续航体验"),
            QueryResult("wb", "note", "iPhone-17 价格评价"),
            QueryResult("wb", "note", "iPhone170 配件"),
            QueryResult("wb", "note", "iPhone18 体验"),
            QueryResult("wb", "note", "iPhone17 Pro 体验"),
        ]

        filtered = filter_topic_relevant_results(results, contract)

        self.assertEqual(filtered, results[:3])

    def test_filters_off_topic_evidence_for_iphone_topic(self):
        results = [
            QueryResult(platform="weibo", content_type="note", title_or_content="iPhone17 Pro Max 换机讨论，苹果手机续航和价格争议"),
            QueryResult(platform="bilibili", content_type="video", title_or_content="【万字解析】2026年什么行李箱值得买？20寸登机箱推荐"),
            QueryResult(platform="xhs", content_type="note", title_or_content="淘淘氧棉卫生巾使用体验和优惠"),
            QueryResult(platform="weibo", content_type="comment", title_or_content="空调开关坏了，遥控器没反应"),
        ]

        filtered = filter_topic_relevant_results(results, "苹果手机")

        self.assertEqual([item.title_or_content for item in filtered], [
            "iPhone17 Pro Max 换机讨论，苹果手机续航和价格争议"
        ])

    def test_uses_original_topic_anchor_not_generated_search_query_noise(self):
        results = [
            QueryResult(platform="weibo", content_type="note", title_or_content="iPhone18 Pro Max 价格讨论"),
            QueryResult(platform="bilibili", content_type="video", title_or_content="2026年什么行李箱值得买，登机箱尺寸建议"),
        ]

        filtered = filter_topic_relevant_results(
            results,
            "苹果手机",
            generated_query="苹果手机 行李箱 空调 热门消费讨论",
        )

        self.assertEqual(len(filtered), 1)
        self.assertIn("iPhone18", filtered[0].title_or_content)

    def test_rejects_non_apple_phone_that_only_mentions_18_pro(self):
        results = [
            QueryResult(
                platform="weibo",
                content_type="note",
                title_or_content="REDMI K100 Pro series before Xiaomi 18 Pro uses a new screen",
            ),
            QueryResult(
                platform="weibo",
                content_type="note",
                title_or_content="iPhone18 Pro Max price discussion",
            ),
        ]

        filtered = filter_topic_relevant_results(results, "iphone")

        self.assertEqual([item.title_or_content for item in filtered], [
            "iPhone18 Pro Max price discussion"
        ])

    def test_rejects_iphone_as_loose_analogy_or_noise(self):
        results = [
            QueryResult(
                platform="weibo",
                content_type="note",
                title_or_content="Tesla robots could become as ubiquitous as iPhone and push market cap higher",
            ),
            QueryResult(
                platform="weibo",
                content_type="note",
                title_or_content="iPhoneiuvcajhshzavhzvshxxbgxgvsiwwiwowuapwuwtwpqtq",
            ),
            QueryResult(
                platform="weibo",
                content_type="note",
                title_or_content="如果不打游戏的话，大家觉得iPhone 17 Pro能不能用8年？",
            ),
        ]

        filtered = filter_topic_relevant_results(results, "iphone")

        self.assertEqual([item.title_or_content for item in filtered], [
            "如果不打游戏的话，大家觉得iPhone 17 Pro能不能用8年？"
        ])

    def test_final_report_filters_off_topic_evidence_sources(self):
        formatter = ReportFormattingNode(ExplodingLLM())

        report = formatter.run([
            {
                "title": "\u82f9\u679c\u624b\u673a\u8ba8\u8bba",
                "topic_anchor": "\u82f9\u679c\u624b\u673a",
                "paragraph_latest_state": "iPhone17 Pro Max \u6362\u673a\u8ba8\u8bba\u96c6\u4e2d\u5728\u7eed\u822a\u548c\u4ef7\u683c\u3002[S1]",
                "evidence_sources": [
                    {
                        "title": "iPhone17 Pro Max \u6362\u673a\u8ba8\u8bba",
                        "content": "iPhone17 Pro Max \u6362\u673a\u8ba8\u8bba\u96c6\u4e2d\u5728\u7eed\u822a\u548c\u4ef7\u683c\u3002",
                    },
                    {
                        "title": "2026\u5e74\u4ec0\u4e48\u884c\u674e\u7bb1\u503c\u5f97\u4e70",
                        "content": "20\u5bf8\u767b\u673a\u7bb1\u63a8\u8350\u3002",
                    },
                ],
            }
        ])

        self.assertIn("iPhone17 Pro Max", report)
        self.assertNotIn("\u884c\u674e\u7bb1", report)

    def test_final_report_reuses_full_topic_contract_for_alias_evidence(self):
        formatter = ReportFormattingNode(ExplodingLLM())

        report = formatter.run([
            {
                "title": "\u5c0f\u7c73\u6c7d\u8f66\u7528\u6237\u53cd\u9988",
                "paragraph_latest_state": "\u5c0f\u7c73SU7\u7528\u6237\u53cd\u9988\u96c6\u4e2d\u5728\u8f85\u52a9\u9a7e\u9a76\u4f53\u9a8c\u3002[S1]",
                "topic_contract": {
                    "topic": "\u5c0f\u7c73\u6c7d\u8f66",
                    "topic_aliases": ["\u5c0f\u7c73SU7", "SU7", "YU7"],
                    "facets": ["\u53cd\u9988"],
                    "original_query": "\u7814\u7a76\u4e3b\u9898\u4ec5\u9650\u5c0f\u7c73\u6c7d\u8f66\uff0c\u8986\u76d6 SU7\u3001YU7 \u7684\u7528\u6237\u53cd\u9988",
                },
                "evidence_sources": [
                    {
                        "title": "\u5c0f\u7c73SU7\u7528\u6237\u53cd\u9988",
                        "content": "\u5c0f\u7c73SU7\u7528\u6237\u53cd\u9988\u96c6\u4e2d\u5728\u8f85\u52a9\u9a7e\u9a76\u4f53\u9a8c\u3002",
                        "source_keyword": "\u5c0f\u7c73SU7 \u53cd\u9988",
                    },
                    {
                        "title": "\u65e0\u5173\u7684\u884c\u674e\u7bb1\u8bc4\u6d4b",
                        "content": "20\u5bf8\u767b\u673a\u7bb1\u63a8\u8350\u3002",
                    },
                ],
            }
        ])

        self.assertIn("\u5c0f\u7c73SU7\u7528\u6237\u53cd\u9988", report)
        self.assertNotIn("\u884c\u674e\u7bb1", report)

    def test_final_report_reports_contract_filter_drop_counts(self):
        formatter = ReportFormattingNode(ExplodingLLM())

        with self.assertRaisesRegex(ValueError, "topic '\u5c0f\u7c73\u6c7d\u8f66'.*1.*0"):
            formatter.run([
                {
                    "title": "\u5c0f\u7c73\u6c7d\u8f66\u7528\u6237\u53cd\u9988",
                    "paragraph_latest_state": "\u5c0f\u7c73\u6c7d\u8f66\u7528\u6237\u53cd\u9988\u3002[S1]",
                    "topic_contract": {
                        "topic": "\u5c0f\u7c73\u6c7d\u8f66",
                        "topic_aliases": [],
                        "facets": [],
                        "original_query": "\u7814\u7a76\u4e3b\u9898\u4ec5\u9650\u5c0f\u7c73\u6c7d\u8f66",
                    },
                    "topic_anchor": "\u5c0f\u7c73\u6c7d\u8f66",
                    "evidence_sources": [
                        {
                            "title": "\u5c0f\u7c73SU7\u7528\u6237\u53cd\u9988",
                            "content": "\u5c0f\u7c73SU7\u7528\u6237\u53cd\u9988\u3002",
                        }
                    ],
                }
            ])

    def test_topic_filter_uses_structured_body_when_display_text_lacks_topic(self):
        result = QueryResult(
            platform="xhs",
            content_type="note",
            title_or_content="七夕饮品体验",
            title="七夕饮品体验",
            content="瑞幸新品甜度偏高，但包装受到好评",
        )

        filtered = filter_topic_relevant_results([result], "瑞幸")

        self.assertEqual(filtered, [result])


if __name__ == "__main__":
    unittest.main()
