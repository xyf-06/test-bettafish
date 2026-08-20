from datetime import datetime

from InsightEngine.tools.search import MediaCrawlerDB


def _db(columns_by_table, execute_impl):
    db = object.__new__(MediaCrawlerDB)
    db._get_table_columns = lambda table: columns_by_table.get(table, set())
    captured = []

    def execute(query, params=None):
        captured.append((query, params))
        return execute_impl(query, params)

    db._execute_query = execute
    db._captured = captured
    return db


def test_strict_publication_window_discards_xhs_parent_without_publish_time():
    columns = {
        "xhs_note": {
            "note_id",
            "title",
            "desc",
            "source_keyword",
            "note_url",
            "time",
            "last_modify_ts",
        },
        "xhs_note_comment": {
            "note_id",
            "content",
            "create_time",
            "last_modify_ts",
        },
    }

    def execute_impl(query, params):
        if "`xhs_note`" in query:
            return [
                {
                    "id": 1,
                    "note_id": "note-1",
                    "title": "星巴克新品",
                    "desc": "缺少父内容发布时间，不能作为严格窗口证据",
                    "source_keyword": "星巴克",
                    "note_url": "https://www.xiaohongshu.com/explore/note-1",
                    "time": None,
                    "last_modify_ts": int(datetime(2026, 8, 18, 1).timestamp() * 1000),
                }
            ]
        if "`xhs_note_comment`" in query:
            return [
                {
                    "id": 11,
                    "note_id": "note-1",
                    "content": "只有评论不能替代父内容发布时间",
                    "create_time": int(datetime(2026, 8, 12).timestamp() * 1000),
                    "last_modify_ts": int(datetime(2026, 8, 18, 1, 1).timestamp() * 1000),
                }
            ]
        return []

    db = _db(columns, execute_impl)

    response = db.search_topic_realtime(
        topic="星巴克",
        crawl_started_at="2026-08-18T00:00:00",
        crawl_finished_at="2026-08-18T02:00:00",
        crawl_keywords=["星巴克"],
        platforms=["xhs"],
        publication_start_date="2026-08-11",
        publication_end_date="2026-08-18",
        limit_per_table=10,
    )

    assert response.results == []
    assert len(db._captured) == 1
