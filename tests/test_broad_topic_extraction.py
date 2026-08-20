import asyncio
import importlib
import sys
from pathlib import Path
from types import SimpleNamespace


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MINDSPIIDER_ROOT = PROJECT_ROOT / "MindSpider"


def _import_broad_module(module_name):
    current_config = sys.modules.get("config")
    if current_config is not None:
        current_config_path = Path(getattr(current_config, "__file__", ""))
        if current_config_path.name != "config.py" or current_config_path.parent != MINDSPIIDER_ROOT:
            sys.modules.pop("config", None)

    mindspider_root = str(MINDSPIIDER_ROOT)
    if mindspider_root in sys.path:
        sys.path.remove(mindspider_root)
    sys.path.insert(0, mindspider_root)
    return importlib.import_module(module_name)


class _FakeChatCompletions:
    def __init__(self, content):
        self.content = content

    def create(self, **kwargs):
        message = SimpleNamespace(content=self.content)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


class _FakeClient:
    def __init__(self, content):
        self.chat = SimpleNamespace(completions=_FakeChatCompletions(content))


def test_empty_model_content_uses_simple_keyword_fallback():
    topic_module = _import_broad_module("BroadTopicExtraction.topic_extractor")
    extractor = object.__new__(topic_module.TopicExtractor)
    extractor.client = _FakeClient(None)
    extractor.model = "test-model"

    keywords, summary = extractor.extract_keywords_and_summary(
        [{"title": "小米汽车 新品 发布", "source_platform": "测试源"}],
        max_keywords=5,
    )

    assert keywords == ["小米汽车", "新品", "发布"]
    assert "1 条热点新闻" in summary


def test_daily_extraction_does_not_save_empty_keywords():
    main_module = _import_broad_module("BroadTopicExtraction.main")
    extractor = object.__new__(main_module.BroadTopicExtraction)
    saved_topics = []

    class NewsCollector:
        async def collect_and_save_news(self, sources=None):
            return {
                "success": True,
                "total_news": 1,
                "successful_sources": 1,
                "total_sources": 1,
                "news_list": [{"title": "测试新闻", "source_platform": "测试源"}],
            }

    class TopicExtractor:
        def extract_keywords_and_summary(self, news_list, max_keywords=100):
            return [], "分析结果处理失败，请稍后重试。"

    class DatabaseManager:
        def save_daily_topics(self, *args, **kwargs):
            saved_topics.append((args, kwargs))
            return True

    extractor.news_collector = NewsCollector()
    extractor.topic_extractor = TopicExtractor()
    extractor.db_manager = DatabaseManager()

    result = asyncio.run(extractor.run_daily_extraction(max_keywords=5))

    assert result["success"] is False
    assert result["database_save"]["success"] is False
    assert "没有提取到有效关键词" in result["error"]
    assert saved_topics == []
