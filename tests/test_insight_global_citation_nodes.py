import json

from InsightEngine.nodes import summary_node as summary_module
from InsightEngine.nodes.summary_node import FirstSummaryNode, ReflectionSummaryNode
from InsightEngine.state import EvidenceCatalog
from InsightEngine.state.state import State


class RecordingLLM:
    def __init__(self, responses):
        self.responses = list(responses)
        self.messages = []

    def stream_invoke_to_string(self, system_prompt, message):
        self.messages.append(message)
        return self.responses.pop(0)


def make_state_and_pack():
    catalog = EvidenceCatalog()
    refs = []
    for index, content in (
        (1, "产品A新品反馈很好喝。"),
        (2, "产品B新品反馈一般。"),
        (3, "产品C新品反馈偏甜。"),
    ):
        registration = catalog.register(
            {
                "platform": "wb",
                "source_table": "weibo_note",
                "content_type": "post",
                "source_id": f"post-{index}",
                "url": f"https://example.test/{index}",
                "title": f"星巴克新品反馈 {index}",
                "content": content,
            }
        )
        refs.append(registration.evidence_key)
    state = State(query="星巴克新品反馈", evidence_catalog=catalog)
    paragraph_index = state.add_paragraph("新品反馈", "分析新品反馈")
    state.paragraphs[paragraph_index].research.evidence_refs = [refs[0], refs[2]]
    pack = catalog.resolve((refs[0], refs[2]))
    return state, paragraph_index, refs, pack


def test_first_summary_preserves_global_source_ids_and_evidence_keys(monkeypatch):
    monkeypatch.setattr(summary_module, "FORUM_READER_AVAILABLE", False)
    state, paragraph_index, refs, pack = make_state_and_pack()
    llm = RecordingLLM(
        [
            json.dumps(
                {
                    "paragraph_latest_state": (
                        "产品A新品反馈很好喝。[S1]\n产品C新品反馈偏甜。[S3]"
                    )
                },
                ensure_ascii=False,
            )
        ]
    )
    node = FirstSummaryNode(llm)
    input_data = {
        "title": "新品反馈",
        "content": "分析新品反馈",
        "search_query": "星巴克新品反馈",
        "search_results": "产品A和产品C反馈",
        "evidence_sources": pack.as_prompt_sources(),
        "_evidence_pack": pack,
        "facets": ["新品", "反馈"],
    }

    result = node.mutate_state(input_data, state, paragraph_index)

    prompt = llm.messages[0]
    assert '"source_id": "S1"' in prompt
    assert '"source_id": "S3"' in prompt
    assert '"source_id": "S2"' not in prompt
    assert result.paragraphs[paragraph_index].research.evidence_refs == [
        refs[0],
        refs[2],
    ]


def test_reflection_keeps_existing_global_ids_and_appends_new_catalog_id(monkeypatch):
    monkeypatch.setattr(summary_module, "FORUM_READER_AVAILABLE", False)
    state, paragraph_index, refs, _ = make_state_and_pack()
    state.paragraphs[paragraph_index].research.latest_summary = (
        "产品A新品反馈很好喝。[S1]"
    )
    state.paragraphs[paragraph_index].research.summary_status = "grounded"
    state.paragraphs[paragraph_index].research.evidence_refs = [refs[0], refs[2]]
    pack = state.evidence_catalog.resolve((refs[0], refs[2]))
    llm = RecordingLLM(
        [
            json.dumps(
                {
                    "updated_paragraph_latest_state": (
                        "产品A新品反馈很好喝。[S1]\n产品C新品反馈偏甜。[S3]"
                    )
                },
                ensure_ascii=False,
            )
        ]
    )
    node = ReflectionSummaryNode(llm)
    input_data = {
        "title": "新品反馈",
        "content": "分析新品反馈",
        "search_query": "星巴克新品反馈补充",
        "search_results": "产品C反馈",
        "paragraph_latest_state": "产品A新品反馈很好喝。[S1]",
        "evidence_sources": pack.as_prompt_sources(),
        "_evidence_pack": pack,
    }

    result = node.mutate_state(input_data, state, paragraph_index)

    assert '"source_id": "S3"' in llm.messages[0]
    assert result.paragraphs[paragraph_index].research.evidence_refs == [
        refs[0],
        refs[2],
    ]

