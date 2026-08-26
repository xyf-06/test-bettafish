from ReportEngine.input_contracts import ReportInputBundle
from ReportEngine.renderers.html_renderer import ReportRenderContext
from ReportEngine.report_outline import Applicability, OutlineSection, ReportOutline, SectionDecision
from ReportEngine.section_contracts import (
    ChartRequest,
    ContentBlock,
    SectionGenerationResult,
    TableRequest,
)
from ReportEngine.source_catalog import ReportSourceCatalog
from ReportEngine.verified_datasets import VerifiedDatasetRegistry


def make_render_context(
    *, with_dataset=True, with_table=False, model_text="样本中出现口味反馈。"
):
    bundle = ReportInputBundle.from_legacy(
        "麦当劳新品反馈",
        ["查询证据", "媒体证据", "## 反馈\n样本中出现口味反馈。\n\n|渠道|样本数（条）|\n|---|---:|\n|微博|12|\n|小红书|8|"],
        "",
        "企业品牌声誉分析报告模板",
    )
    catalog = ReportSourceCatalog.build(bundle)
    parent = OutlineSection("4.0", "反馈概览", 0, None, False, ("反馈",), ("fact",), ())
    section = OutlineSection("4.1", "情感态度分析", 1, "4.0", True, ("反馈",), ("fact",), ("pie",))
    outline = ReportOutline("brand_reputation", "企业品牌声誉分析报告模板", "1", (parent, section))
    source_ref = next(fragment.source_ref for fragment in catalog.fragments if "反馈" in fragment.content)
    datasets = VerifiedDatasetRegistry.from_catalog(catalog) if with_dataset else VerifiedDatasetRegistry.empty()
    authorized_refs = tuple(
        dict.fromkeys(
            (
                source_ref,
                *(
                    ref
                    for dataset in datasets.all()
                    for ref in dataset.source_refs
                ),
            )
        )
    )
    decisions = {
        "4.0": SectionDecision("4.0", Applicability.NOT_APPLICABLE, "parent omitted", ()),
        "4.1": SectionDecision("4.1", Applicability.APPLICABLE, "matching evidence", authorized_refs),
    }
    charts = (ChartRequest("D1", "pie", "渠道样本"),) if with_dataset else ()
    tables = (
        (TableRequest("D1", "渠道明细", ("渠道", "样本数（条）")),)
        if with_dataset and with_table
        else ()
    )
    result = SectionGenerationResult(
        "4.1",
        "情感态度分析",
        (ContentBlock("fact", model_text, (source_ref,)),),
        tables,
        charts,
    )
    return ReportRenderContext(
        query="麦当劳新品反馈", outline=outline, decisions=decisions,
        sections={"4.1": result}, catalog=catalog, datasets=datasets,
        generated_at="2026-08-24T00:00:00+08:00",
        renderer_version="1",
    )
