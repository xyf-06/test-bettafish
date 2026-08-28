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
    assert parent.title == "小米汽车体验"
    assert parent.content == "车主正文中的具体体验"
    assert parent.title_or_content == "小米汽车体验"
    assert parent.publish_time is not None


def test_realtime_comment_keeps_body_without_manufacturing_title():
    columns = {
        "weibo_note": {
            "note_id", "content", "note_url", "create_date_time",
            "last_modify_ts", "source_keyword",
        },
        "weibo_note_comment": {
            "note_id", "content", "create_date_time", "last_modify_ts",
        },
    }
    db = object.__new__(MediaCrawlerDB)
    db._get_table_columns = lambda table: columns.get(table, set())

    def execute(query, params=None):
        if "FROM `weibo_note`" in query:
            return [{
                "id": 1,
                "note_id": "note-1",
                "content": "瑞幸发布七夕联名",
                "note_url": "https://weibo.com/1",
                "create_date_time": "2026-08-20 10:00:00",
                "last_modify_ts": 1787191200000,
                "source_keyword": "瑞幸",
            }]
        if "FROM `weibo_note_comment`" in query:
            return [{
                "id": 2,
                "note_id": "note-1",
                "content": "包装好看，甜度偏高",
                "create_date_time": "2026-08-20 10:10:00",
                "last_modify_ts": 1787191800000,
            }]
        return []

    db._execute_query = execute
    response = db.search_topic_realtime(
        topic="瑞幸",
        crawl_started_at="2026-08-20T09:59:00",
        crawl_finished_at="2026-08-20T10:20:00",
        crawl_keywords=["瑞幸"],
        platforms=["wb"],
    )

    comment = next(item for item in response.results if item.content_type == "comment")
    assert comment.title == ""
    assert comment.content == "包装好看，甜度偏高"
    assert comment.title_or_content == "包装好看，甜度偏高"


def test_search_history_roundtrip_retains_verified_parent_binding():
    research = Research()
    research.add_search_results(
        "iPhone17 反馈",
        [{
            "title": "",
            "content": "信号差",
            "url": "https://weibo.test/parent-1",
            "platform": "weibo",
            "source_table": "weibo_note_comment",
            "content_type": "comment",
            "source_id": "comment-1",
            "parent_source_id": "parent-1",
            "parent_source_table": "weibo_note",
            "parent_subject_verified": True,
        }],
    )

    restored = Research.from_dict(research.to_dict())
    item = restored.search_history[0]

    assert item.parent_source_id == "parent-1"
    assert item.parent_source_table == "weibo_note"
    assert item.parent_subject_verified is True
