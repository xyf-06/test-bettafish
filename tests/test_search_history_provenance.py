from InsightEngine.state.state import Research
from InsightEngine.tools.search import MediaCrawlerDB


def test_search_history_retains_publication_and_author_provenance():
    research = Research()

    research.add_search_results(
        "小米汽车",
        [
            {
                "title": "小米汽车体验",
                "content": "正文中的用户体验原文",
                "url": "https://www.zhihu.com/answer/1",
                "published_date": "2026-08-13T20:29:27",
                "author": "用户甲",
                "platform": "zhihu",
                "source_table": "zhihu_content",
                "content_type": "content",
            }
        ],
    )

    evidence = research.search_history[0].to_dict()

    assert evidence["content"] == "正文中的用户体验原文"
    assert evidence["published_date"] == "2026-08-13T20:29:27"
    assert evidence["author"] == "用户甲"


def test_search_history_retains_comment_publication_date():
    research = Research()

    research.add_search_results(
        "小米汽车",
        [
            {
                "title": "用户评论",
                "content": "评论原文",
                "url": "https://www.zhihu.com/answer/1",
                "published_date": "2026-08-01T08:19:08",
                "platform": "zhihu",
                "source_table": "zhihu_comment",
                "content_type": "comment",
            }
        ],
    )

    assert research.search_history[0].published_date == "2026-08-01T08:19:08"


def test_realtime_zhihu_parent_keeps_title_and_body_for_evidence():
    columns = {
        "zhihu_content": {
            "content_id",
            "title",
            "content_text",
            "content_url",
            "created_time",
            "last_modify_ts",
            "source_keyword",
        },
        "zhihu_comment": {"content_id", "content", "publish_time", "last_modify_ts"},
    }
    db = object.__new__(MediaCrawlerDB)
    db._get_table_columns = lambda table: columns.get(table, set())

    def execute(query, params=None):
        if "zhihu_content" in query:
            return [
                {
                    "id": 1,
                    "content_id": "answer-1",
                    "title": "小米汽车体验",
                    "content_text": "车主正文中的具体体验",
                    "content_url": "https://www.zhihu.com/answer/1",
                    "created_time": 1780000000,
                    "last_modify_ts": 1786935000000,
                    "source_keyword": "小米汽车",
                }
            ]
        return []

    db._execute_query = execute
    response = db.search_topic_realtime(
        topic="小米汽车",
        crawl_started_at="2026-08-17T10:00:00",
        crawl_finished_at="2026-08-17T11:00:00",
        crawl_keywords=["小米汽车"],
        platforms=["zhihu"],
        publication_start_date="2025-08-17",
        publication_end_date="2026-08-17",
    )

    parent = next(item for item in response.results if item.content_type == "content")
    assert "小米汽车体验" in parent.title_or_content
    assert "车主正文中的具体体验" in parent.title_or_content
    assert parent.publish_time is not None
