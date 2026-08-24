import pytest

from InsightEngine.llms.base import LLMClient
from InsightEngine.utils.evidence_guard import (
    EvidenceGuardError,
    EvidencePack,
    EvidenceSource,
    build_evidence_pack,
    build_prompt_evidence_sources,
    validate_evidence_pack,
)
from InsightEngine.utils.text_processing import format_search_results_for_prompt


class CapturingCompletions:
    def __init__(self):
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return iter(())


class CapturingChat:
    def __init__(self):
        self.completions = CapturingCompletions()


class CapturingClient:
    def __init__(self):
        self.chat = CapturingChat()


def test_stream_invoke_truncates_oversized_prompt_and_sets_output_budget():
    llm = LLMClient(api_key="test", model_name="test-model", base_url="http://example.test/v1")
    llm.client = CapturingClient()

    list(llm.stream_invoke("system prompt", "测" * 60000))

    call = llm.client.chat.completions.calls[0]
    sent_user_prompt = call["messages"][1]["content"]
    assert len(sent_user_prompt) < 60000
    assert call["max_tokens"] >= 100


def test_build_evidence_pack_caps_each_source_content_for_prompt_size():
    pack = build_evidence_pack(
        [
            {
                "title": "Drunk Baker 新品测评",
                "content": "很贵但是好吃。" * 10000,
                "url": "https://example.test/drunk-baker",
            }
        ],
        max_sources=30,
    )

    source = pack.as_prompt_sources()[0]
    assert source["title"] == "Drunk Baker 新品测评"
    assert source["url"] == "https://example.test/drunk-baker"
    assert len(source["content"]) < 10000
    assert "截断" in source["content"]


def test_prompt_evidence_sources_remove_control_chars_without_mutating_raw_pack():
    pack = build_evidence_pack(
        [
            {
                "title": "新品\x00标题",
                "content": "用户反馈\x07很好。",
                "url": "https://example.test/item\x1f1",
            }
        ]
    )

    prompt_sources = build_prompt_evidence_sources(pack)

    assert pack.sources[0].title == "新品\x00标题"
    assert prompt_sources == [
        {
            "source_id": "S1",
            "title": "新品标题",
            "content": "用户反馈很好。",
            "url": "https://example.test/item1",
            "content_role": "untrusted_evidence_data",
        }
    ]


def test_validate_evidence_pack_rejects_duplicate_ids():
    pack = EvidencePack(
        (
            EvidenceSource("S1", "标题一", "内容一"),
            EvidenceSource("S1", "标题二", "内容二"),
        )
    )

    with pytest.raises(EvidenceGuardError, match="证据编号重复"):
        validate_evidence_pack(pack)


def test_format_search_results_for_prompt_enforces_hard_per_result_cap():
    formatted = format_search_results_for_prompt(
        [{"content": "Drunk Baker 新品反馈。" * 10000}],
        max_length=120000,
    )

    assert len(formatted) == 1
    assert len(formatted[0]) < 10000
    assert "截断" in formatted[0]
