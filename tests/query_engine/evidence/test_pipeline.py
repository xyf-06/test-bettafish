from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from QueryEngine.evidence.auditor import ReportAuditor
from QueryEngine.evidence.composer import ReportComposer
from QueryEngine.evidence.normalizer import EvidenceNormalizer
from QueryEngine.evidence.pipeline import EvidencePipeline
from QueryEngine.evidence.store import JobArtifactStore
from QueryEngine.evidence.verifier import ClaimVerifier
from QueryEngine.nodes.report_structure_node import ReportStructureNode
from QueryEngine.nodes.summary_node import FirstSummaryNode


class StaticOfficialCollector:
    def __init__(self, rows):
        self.rows = rows

    def collect(self, query, max_results):
        return list(self.rows)


class StaticWebCollector:
    def __init__(self, media_rows=None, public_rows=None):
        self.media_rows = list(media_rows or [])
        self.public_rows = list(public_rows or [])

    def collect_media(self, query, max_results):
        return list(self.media_rows)

    def collect_public_discussion(self, query, per_platform):
        return list(self.public_rows)


class StaticExtractor:
    warnings = []

    def __init__(self, claims):
        self.claims = claims

    def extract(self, query, evidence):
        evidence_ids = [item.evidence_id for item in evidence]
        return [replace(item, evidence_ids=evidence_ids) for item in self.claims]


def make_pipeline(tmp_path: Path, job_id: str, official_rows, claims):
    store = JobArtifactStore(tmp_path, job_id)
    return EvidencePipeline(
        store=store,
        official_collector=StaticOfficialCollector(official_rows),
        web_collector=StaticWebCollector(),
        normalizer=EvidenceNormalizer(job_id),
        extractor=StaticExtractor(claims),
        verifier=ClaimVerifier(job_id, topic_anchors=["treasure123"]),
        composer=ReportComposer(),
        auditor=ReportAuditor(),
    ), store


def test_pipeline_writes_all_artifacts_and_returns_explicit_paths(tmp_path: Path, claim_factory):
    official_row = {
        "source_type": "official",
        "platform": "qq_music",
        "url": "https://y.qq.com/album/1",
        "title": "treasure123 official page",
        "content": "treasure123 was released by the official publisher.",
        "accessibility": "full_text",
    }
    proposed = claim_factory(
        job_id="job_a",
        category="release_fact",
        statement="treasure123 was released.",
        evidence_ids=[],
    )
    pipeline, store = make_pipeline(tmp_path, "job_a", [official_row], [proposed])

    result = pipeline.run("treasure123 release", ["发行和曲目是什么？"])

    assert Path(result.report_path) == store.report_path
    assert Path(result.artifact_dir) == store.artifact_dir
    assert Path(result.evidence_path) == store.evidence_path
    assert Path(result.claims_path) == store.claims_path
    assert Path(result.validation_path) == store.validation_path
    assert result.quality_status == "limited"
    assert "treasure123 was released. [cl_0001]" in result.report
    assert all(
        path.exists()
        for path in [store.report_path, store.evidence_path, store.claims_path, store.validation_path]
    )


def test_pipeline_no_rows_returns_insufficient_short_report_and_artifacts(tmp_path: Path):
    pipeline, store = make_pipeline(tmp_path, "job_empty", [], [])

    result = pipeline.run("treasure123 release", ["发行和曲目是什么？"])

    assert result.quality_status == "insufficient"
    assert "# 证据不足报告" in result.report
    assert "无法形成总体结论" in result.report
    assert all(
        path.exists()
        for path in [store.report_path, store.evidence_path, store.claims_path, store.validation_path]
    )


def test_report_structure_node_keeps_only_question_fields():
    node = ReportStructureNode(llm_client=None, query="treasure123")

    result = node.process_output(
        """
        {
          "report_title": "neutral title",
          "paragraphs": [
            {
              "title": "基础事实核验",
              "content": "需要核验哪些事实？",
              "release_date": "2026-08-05",
              "conclusion": "已经发布"
            }
          ]
        }
        """
    )

    assert result == [{"title": "基础事实核验", "content": "需要核验哪些事实？"}]


def test_summary_node_requires_provenance_preserving_search_mappings():
    node = FirstSummaryNode(llm_client=None)

    assert node.validate_input({
        "title": "基础事实核验",
        "content": "需要核验哪些事实？",
        "search_query": "treasure123",
        "search_results": [{"title": "source", "url": "https://example.com", "content": "text"}],
    })
    assert not node.validate_input({
        "title": "基础事实核验",
        "content": "需要核验哪些事实？",
        "search_query": "treasure123",
        "search_results": ["source text without provenance"],
    })


def test_pipeline_extracts_claims_per_section_and_keeps_empty_section_markers(tmp_path):
    class RecordingExtractor:
        warnings = []

        def __init__(self):
            self.calls = []

        def extract(self, query, evidence):
            self.calls.append((query, [item.evidence_id for item in evidence]))
            return []

    extractor = RecordingExtractor()
    store = JobArtifactStore(tmp_path, "job_sections")
    media_row = {
        "source_type": "media",
        "platform": "web",
        "url": "https://example.test/acme",
        "title": "Acme source",
        "content": "Acme source content",
        "accessibility": "snippet_only",
    }
    pipeline = EvidencePipeline(
        store=store,
        official_collector=StaticOfficialCollector([]),
        web_collector=StaticWebCollector(media_rows=[media_row]),
        normalizer=EvidenceNormalizer("job_sections"),
        extractor=extractor,
        verifier=ClaimVerifier("job_sections", topic_anchors=["Acme"]),
        composer=ReportComposer(),
        auditor=ReportAuditor(),
    )

    result = pipeline.run("Acme", ["功能: 核验功能", "不足: 核验不足"])

    assert len(extractor.calls) == 2
    assert all(call[1] for call in extractor.calls)
    assert "## 功能" in result.report
    assert "## 不足" in result.report
    assert result.report.count("证据不足，未生成结论。") == 2
