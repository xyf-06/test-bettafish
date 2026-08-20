import asyncio
import importlib
import sys
from pathlib import Path


MEDIA_CRAWLER_ROOT = (
    Path(__file__).parents[1]
    / "MindSpider"
    / "DeepSentimentCrawling"
    / "MediaCrawler"
)


class FakeContent:
    def __init__(self):
        self.source_keyword = ""

    def model_dump(self):
        return {"content_id": "answer-1", "source_keyword": self.source_keyword}


class RecordingStore:
    def __init__(self):
        self.items = []

    async def store_content(self, item):
        self.items.append(dict(item))


def test_zhihu_content_store_records_fetch_and_modify_timestamps(monkeypatch):
    root = str(MEDIA_CRAWLER_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    module = importlib.import_module("store.zhihu")
    store = RecordingStore()
    monkeypatch.setattr(module.ZhihuStoreFactory, "create_store", lambda: store)
    monkeypatch.setattr(module.utils, "get_current_timestamp", lambda: 1234567890000)
    module.source_keyword_var.set("人工智能")

    asyncio.run(module.update_zhihu_content(FakeContent()))

    assert store.items == [
        {
            "content_id": "answer-1",
            "source_keyword": "人工智能",
            "add_ts": 1234567890000,
            "last_modify_ts": 1234567890000,
        }
    ]
