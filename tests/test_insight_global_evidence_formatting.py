import pytest

from InsightEngine.nodes.formatting_node import ReportFormattingNode
from InsightEngine.state import EvidenceCatalog, EvidenceCatalogError
from InsightEngine.utils.research_errors import CatalogIntegrityError


class ExplodingLLM:
    def stream_invoke_to_string(self, *args, **kwargs):
        raise AssertionError("deterministic formatting must not call LLM")


def catalog_fixture():
    catalog = EvidenceCatalog()
    refs = []
    for index, content in (
        (1, "星巴克UBE新品很好喝。"),
        (2, "星巴克UBE新品偏甜。"),
    ):
        registration = catalog.register(
            {
                "evidence_ids": [f"ev-{index}", f"ev-{index}-other-crawl"],
                "platform": "wb",
                "source_table": "weibo_note",
                "content_type": "post",
                "source_id": f"post-{index}",
                "url": f"https://example.test/{index}",
                "title": f"星巴克UBE新品反馈 {index}",
                "content": content,
            }
        )
        refs.append(registration.evidence_key)
    return catalog, refs


def test_shared_source_uses_one_global_index_entry():
    catalog, refs = catalog_fixture()
    formatter = ReportFormattingNode(ExplodingLLM())
    paragraphs = [
        {
            "title": "新品事实",
            "paragraph_latest_state": "星巴克UBE新品很好喝。[S1]",
            "summary_status": "grounded",
            "evidence_refs": [refs[0]],
        },
        {
            "title": "用户反馈",
            "paragraph_latest_state": (
                "星巴克UBE新品很好喝。[S1]\n星巴克UBE新品偏甜。[S2]"
            ),
            "summary_status": "grounded",
            "evidence_refs": refs,
        },
    ]

    report = formatter.run(
        paragraphs,
        evidence_catalog=catalog,
        evidence_catalog_mode="global",
    )

    assert report.count("## 原始证据索引") == 1
    assert report.count("- [S1]") == 1
    assert report.count("- [S2]") == 1
    assert "platform=wb" in report
    assert "source_id=post-1" in report
    assert "evidence_ids=ev-1, ev-1-other-crawl" in report


def test_paragraph_cannot_cite_catalog_source_it_does_not_own():
    catalog, refs = catalog_fixture()
    formatter = ReportFormattingNode(ExplodingLLM())
    paragraph = {
        "title": "越权引用",
        "paragraph_latest_state": "星巴克UBE新品偏甜。[S2]",
        "summary_status": "grounded",
        "evidence_refs": [refs[0]],
    }

    with pytest.raises(CatalogIntegrityError):
        formatter.run(
            [paragraph],
            evidence_catalog=catalog,
            evidence_catalog_mode="global",
        )


def test_unknown_citation_and_missing_catalog_fail_closed():
    catalog, refs = catalog_fixture()
    formatter = ReportFormattingNode(ExplodingLLM())
    paragraph = {
        "title": "未知引用",
        "paragraph_latest_state": "星巴克UBE新品很好喝。[S99]",
        "summary_status": "grounded",
        "evidence_refs": [refs[0]],
    }

    with pytest.raises((CatalogIntegrityError, EvidenceCatalogError)):
        formatter.run(
            [paragraph],
            evidence_catalog=catalog,
            evidence_catalog_mode="global",
        )
    with pytest.raises(CatalogIntegrityError):
        formatter.run([paragraph], evidence_catalog_mode="global")


def test_evidence_insufficient_paragraph_does_not_create_empty_index():
    catalog, _ = catalog_fixture()
    formatter = ReportFormattingNode(ExplodingLLM())
    paragraph = {
        "title": "无证据章节",
        "paragraph_latest_state": "证据不足，未生成结论。",
        "summary_status": "evidence_insufficient",
        "evidence_refs": [],
        "failure_code": "EVIDENCE_INSUFFICIENT",
    }

    with pytest.raises(Exception):
        formatter.run(
            [paragraph],
            evidence_catalog=catalog,
            evidence_catalog_mode="global",
        )

