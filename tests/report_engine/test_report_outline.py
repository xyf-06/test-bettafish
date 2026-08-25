import json
from dataclasses import FrozenInstanceError, replace
from types import MappingProxyType

import pytest

from ReportEngine.input_contracts import ReportInputBundle
from ReportEngine.report_outline import (
    Applicability,
    OutlineSection,
    ReportOutline,
    SectionApplicabilityEvaluator,
    SectionDecision,
    TemplateCompiler,
)
from ReportEngine.source_catalog import ReportSourceCatalog


def _catalog(query="query", media="media", insight="insight", forum=""):
    bundle = ReportInputBundle.from_legacy(
        "主题仅限 Acme",
        [query, media, insight],
        forum,
        "企业品牌声誉分析报告模板",
    )
    return ReportSourceCatalog.build(bundle)


def _section(
    section_id,
    title,
    order,
    parent_id=None,
    required=True,
    facets=("证据",),
    content_types=("fact",),
    chart_types=(),
):
    return OutlineSection(
        section_id=section_id,
        title=title,
        order=order,
        parent_id=parent_id,
        required_when_applicable=required,
        evidence_facets=facets,
        allowed_content_types=content_types,
        allowed_chart_types=chart_types,
    )


def test_immutable_outline_indexes_sections_and_children_in_declared_order():
    parent = _section("1.0", "总览", 0, required=False)
    child_a = _section("1.1", "事实", 1, "1.0")
    child_b = _section("1.2", "建议", 2, "1.0", content_types=("recommendation",))
    outline = ReportOutline("custom", "custom", "1", (parent, child_a, child_b))

    assert outline.section("1.1") is child_a
    assert outline.children_of("1.0") == (child_a, child_b)
    assert outline.children_of("1.1") == ()
    with pytest.raises(KeyError):
        outline.section("9.9")
    with pytest.raises(KeyError):
        outline.children_of("9.9")
    with pytest.raises(FrozenInstanceError):
        outline.version = "2"


@pytest.mark.parametrize(
    "sections",
    (
        (_section("1.0", "A", 0, required=False), _section("1.0", "B", 1)),
        (_section("1.0", "A", 0, required=False), _section("1.1", "B", 0, "1.0")),
        (_section("1.1", "B", 0, "1.0"),),
        (_section("1.0", "A", 1, required=False),),
        (
            _section("1.0", "A", 0, required=False),
            _section("2.1", "B", 1, "1.0"),
        ),
    ),
)
def test_outline_rejects_duplicate_or_invalid_order_and_hierarchy(sections):
    with pytest.raises(ValueError):
        ReportOutline("custom", "custom", "1", sections)


@pytest.mark.parametrize(
    "kwargs",
    (
        {"section_id": "bad"},
        {"title": ""},
        {"order": True},
        {"required_when_applicable": 1},
        {"evidence_facets": "证据"},
        {"evidence_facets": ("",)},
        {"allowed_content_types": ("narrative",)},
        {"allowed_chart_types": ("scatter",)},
        {"allowed_chart_types": "bar"},
    ),
)
def test_outline_section_deeply_validates_fields(kwargs):
    values = dict(
        section_id="1.0",
        title="总览",
        order=0,
        parent_id=None,
        required_when_applicable=False,
        evidence_facets=("证据",),
        allowed_content_types=("fact",),
        allowed_chart_types=(),
    )
    values.update(kwargs)
    with pytest.raises(ValueError):
        OutlineSection(**values)


def test_section_decision_is_deeply_immutable_and_status_consistent():
    decision = SectionDecision("2.1", Applicability.APPLICABLE, "matched evidence", ("Q1",))

    assert decision.source_refs == ("Q1",)
    with pytest.raises(FrozenInstanceError):
        decision.reason = "changed"
    with pytest.raises(ValueError):
        SectionDecision("2.1", "applicable", "reason", ("Q1",))
    with pytest.raises(ValueError):
        SectionDecision("2.1", Applicability.APPLICABLE, "", ("Q1",))
    with pytest.raises(ValueError):
        SectionDecision("2.1", Applicability.APPLICABLE, "reason", ())
    with pytest.raises(ValueError):
        SectionDecision("2.1", Applicability.NOT_APPLICABLE, "reason", ("Q1",))
    with pytest.raises(ValueError):
        SectionDecision("2.1", Applicability.SYSTEM_REQUIRED, "reason", ("Q1",))
    with pytest.raises(ValueError):
        SectionDecision("2.1", Applicability.APPLICABLE, "reason", ("Q1", "Q1"))


def test_custom_compiler_accepts_numbered_headings_and_never_infers_charts_or_summaries():
    outline = TemplateCompiler().compile_custom(
        "# 报告\n\n## 1.0 产品反馈\n### 1.1 优点\n### 1.2 改进建议\n"
        "## 2.0 市场表现\n#### 2.1 声量\n"
    )

    assert (outline.template_id, outline.template_name, outline.version) == ("custom", "custom", "1")
    assert [(section.section_id, section.parent_id) for section in outline.sections] == [
        ("1.0", None),
        ("1.1", "1.0"),
        ("1.2", "1.0"),
        ("2.0", None),
        ("2.1", "2.0"),
    ]
    assert all(section.required_when_applicable for section in outline.sections)
    assert all(section.allowed_chart_types == () for section in outline.sections)
    assert all(section.evidence_facets for section in outline.sections)


@pytest.mark.parametrize(
    "markdown",
    (
        "# 报告",
        "## 1.0 A\n### 1.1 B\n### 1.1 C",
        "### 1.1 Missing parent",
        "## 2.0 Later\n## 1.0 Earlier",
        "## 1.0 Parent\n### 1.2 Later\n### 1.1 Earlier",
        "## 1.1 Wrong level",
        "### 1.0 Wrong parent level",
        "## 1.0",
        "## 1.0 <script>alert(1)</script>",
        "## 1.0 <script",
        "## 1.0 <!-- hidden -->",
        "## 1.0 <!DOCTYPE html>",
        "## 1.0 <! doCtYpE html>",
        "## 1.0 <![CDATA[hidden]]>",
        "## 1.0 <?xml version=\"1.0\"?>",
        "## 1.0 <?processing instruction?>",
        "## 1.0 < ?PrOcEsSiNg instruction?>",
        "## 1.0 <img src=x onerror=alert(1)>",
        "## 1.0 [remote](https://example.com/x)",
        "## 1.0 [run](javascript:alert(1))",
        "## 1.0 [run](jav&#x61;script:alert(1))",
        "## 1.0 [remote](https\\://example.com/x)",
        "## 1.0 [remote\\]](https://example.com/x)",
        "## 1.0 ![remote\\]](https://example.com/x.png)",
        "## 1.0 [[nested]](https://example.com/x)",
        "## 1.0 <https://example.com/x>",
        "## 1.0 ![remote](https\\:\\/\\/example.com/x.png)",
        "## 1.0 [mixed](h&#x74;tps\\%3A\\%2F\\%2Fexample.com/x)",
        "## 1.0 [remote][source]\n[source]: https\\://example.com/x",
        "## 1.0 ordinary title\n[local]: docs/report.md",
        "## 1.0 \x00hidden",
        "## 1.0 hidden\x1fcontrol",
        "## 1.0 hidden\x7fcontrol",
        "## 1.0 ![remote](//example.com/x.png)",
        "## 1.0 [remote](ftp://example.com/x)",
        "## 1.0 [remote][source]\n[source]: https://example.com/x",
        "## 1.0 Parent\n  ### 1.1 Indented child",
        "```markdown\n## 1.0 Fenced section\n```",
    ),
)
def test_custom_compiler_rejects_unsafe_or_invalid_markdown(markdown):
    with pytest.raises(ValueError):
        TemplateCompiler().compile_custom(markdown)


def test_compiler_rejects_unknown_builtin_and_wrong_expected_version():
    with pytest.raises(KeyError):
        TemplateCompiler().load_builtin("unknown")
    with pytest.raises(ValueError, match="version"):
        TemplateCompiler(expected_version="2").load_builtin("brand_reputation")


@pytest.mark.parametrize("title", ("价格 < 100 元", "为什么? 原因分析"))
def test_custom_compiler_preserves_ordinary_text_that_is_not_html(title):
    outline = TemplateCompiler().compile_custom("## 1.0 " + title)

    assert outline.section("1.0").title == title


def test_custom_compiler_allows_safe_ordinary_bracket_prose():
    outline = TemplateCompiler().compile_custom("## 1.0 [本地文档] 说明")

    assert outline.section("1.0").title == "[本地文档] 说明"


def test_builtin_applicability_keeps_summary_system_required_and_matches_demographics_strictly():
    outline = TemplateCompiler().load_builtin("brand_reputation")
    catalog = _catalog(
        query="# 情感态度分析\n正面情感上升。",
        media="普通传播记录",
        insight="整体品牌分析。",
    )

    decisions = SectionApplicabilityEvaluator().evaluate(outline, catalog)

    assert isinstance(decisions, MappingProxyType)
    assert tuple(decisions) == tuple(section.section_id for section in outline.sections)
    assert decisions["1.0"].status is Applicability.SYSTEM_REQUIRED
    assert decisions["1.0"].source_refs == ()
    assert decisions["5.1"].status is Applicability.NOT_APPLICABLE
    assert decisions["5.1"].source_refs == ()
    assert decisions["4.1"].status is Applicability.APPLICABLE
    assert decisions["4.1"].source_refs == ("Q1",)
    assert decisions["4.0"].status is Applicability.APPLICABLE
    assert decisions["4.0"].source_refs == ("Q1",)
    with pytest.raises(TypeError):
        decisions["4.1"] = decisions["4.1"]


@pytest.mark.parametrize(
    "absence",
    (
        "年龄分布数据缺失，未获得任何人口统计样本",
        "没有年龄数据",
        "暂无人群属性统计",
        "未提供年龄分布数据",
        "年龄分布数据未披露",
        "年龄分布数据不可用",
        "# 年龄分布\n数据缺失，未采集样本",
        "Age distribution data is not available",
        "No data for age distribution",
        "Age distribution is missing",
        "# Age distribution\nData is not available",
    ),
)
def test_absence_only_demographic_fragments_do_not_make_brand_age_applicable(absence):
    outline = TemplateCompiler().load_builtin("brand_reputation")

    decisions = SectionApplicabilityEvaluator().evaluate(
        outline, _catalog(query=absence, media="普通记录", insight="普通分析")
    )

    assert decisions["5.1"].status is Applicability.NOT_APPLICABLE
    assert decisions["5.1"].source_refs == ()


def test_separate_affirmative_demographic_fragment_makes_brand_age_applicable():
    outline = TemplateCompiler().load_builtin("brand_reputation")
    catalog = _catalog(
        query="年龄分布数据缺失，未获得任何人口统计样本",
        media="# 年龄分布\n18-24岁占35%，25-34岁占42%。",
        insight="普通分析",
    )

    decisions = SectionApplicabilityEvaluator().evaluate(outline, catalog)

    assert decisions["5.1"].status is Applicability.APPLICABLE
    assert decisions["5.1"].source_refs == ("M1",)
    assert decisions["5.0"].status is Applicability.APPLICABLE
    assert decisions["5.0"].source_refs == ("M1",)


def test_concrete_demographic_statistics_override_a_partial_absence_caveat():
    outline = TemplateCompiler().load_builtin("brand_reputation")
    catalog = _catalog(
        query="# 年龄分布\n部分年龄数据缺失，但18-24岁占35%，25-34岁占42%。"
    )

    decisions = SectionApplicabilityEvaluator().evaluate(outline, catalog)

    assert decisions["5.1"].status is Applicability.APPLICABLE
    assert decisions["5.1"].source_refs == ("Q1",)
    assert decisions["5.0"].status is Applicability.APPLICABLE
    assert decisions["5.0"].source_refs == ("Q1",)


def test_matching_age_heading_does_not_route_an_unrelated_volume_statistic():
    outline = TemplateCompiler().load_builtin("brand_reputation")

    decision = SectionApplicabilityEvaluator().evaluate(
        outline, _catalog(query="# 年龄分布\n部分年龄数据缺失，声量上涨35%。")
    )["5.1"]

    assert decision.status is Applicability.NOT_APPLICABLE


def test_custom_age_heading_does_not_route_an_unrelated_sales_statistic():
    outline = TemplateCompiler().compile_custom("## 2.0 Age distribution")

    decision = SectionApplicabilityEvaluator().evaluate(
        outline, _catalog(query="# Age distribution\nData missing, but sales rose 35%.")
    )["2.0"]

    assert decision.status is Applicability.NOT_APPLICABLE


def test_age_heading_does_not_turn_an_inventory_range_into_demographic_evidence():
    outline = TemplateCompiler().load_builtin("brand_reputation")

    decision = SectionApplicabilityEvaluator().evaluate(
        outline, _catalog(query="# 年龄分布\n年龄数据缺失，但库存为18-24件。")
    )["5.1"]

    assert decision.status is Applicability.NOT_APPLICABLE


def test_inline_age_subject_and_range_route_a_demographic_statistic():
    outline = TemplateCompiler().load_builtin("brand_reputation")

    decision = SectionApplicabilityEvaluator().evaluate(
        outline, _catalog(query="年龄分布：18-24岁占35%")
    )["5.1"]

    assert decision.status is Applicability.APPLICABLE
    assert decision.source_refs == ("Q1",)


@pytest.mark.parametrize(
    "content",
    (
        "部分年龄数据缺失但18-24岁占35%。",
        "Age data is missing BUT the 18-24 age group accounts for 35%.",
    ),
)
def test_adversative_clause_without_punctuation_restores_concrete_evidence(content):
    outline = TemplateCompiler().load_builtin("brand_reputation")

    decision = SectionApplicabilityEvaluator().evaluate(
        outline, _catalog(query="# 年龄分布\n" + content)
    )["5.1"]

    assert decision.status is Applicability.APPLICABLE
    assert decision.source_refs == ("Q1",)


def test_unrelated_statistic_does_not_override_inline_absent_demographic_evidence():
    outline = TemplateCompiler().load_builtin("brand_reputation")

    decision = SectionApplicabilityEvaluator().evaluate(
        outline, _catalog(query="年龄分布数据缺失，但声量上涨35%。")
    )["5.1"]

    assert decision.status is Applicability.NOT_APPLICABLE


@pytest.mark.parametrize(
    "absence",
    (
        "Age distribution data is not available",
        "No data for age distribution",
        "Age distribution is missing",
        "Age distribution is unavailable",
        "Age distribution was not provided",
        "AGE DISTRIBUTION NOT REPORTED",
        "No samples for age distribution",
        "# Age distribution\nData is not available",
    ),
)
def test_english_absence_context_does_not_support_a_custom_facet(absence):
    outline = TemplateCompiler().compile_custom("## 2.0 Age distribution")

    decision = SectionApplicabilityEvaluator().evaluate(
        outline, _catalog(query=absence)
    )["2.0"]

    assert decision.status is Applicability.NOT_APPLICABLE


def test_general_negative_word_does_not_discard_affirmative_demographic_evidence():
    outline = TemplateCompiler().load_builtin("brand_reputation")

    decision = SectionApplicabilityEvaluator().evaluate(
        outline, _catalog(query="年龄分布不均，18-24岁占65%。")
    )["5.1"]

    assert decision.status is Applicability.APPLICABLE
    assert decision.source_refs == ("Q1",)


@pytest.mark.parametrize(
    "absence",
    (
        "No risk data",
        "Risk data unavailable",
        "Risk was not reported",
        "Risk has no data",
        "Risk information was not collected",
        "Risk statistics unavailable",
        "# Risk\nHas no data",
        "No available data for risk",
        "Risk has no available data",
        "Risk evidence was not collected",
        "No evidence was collected for risk",
        "Risk metrics are unavailable",
        "Risk data could not be collected",
        "Risk evidence could not be obtained",
        "Risk records could not be provided",
        "Risk metrics cannot be reported",
    ),
)
def test_missing_risk_evidence_is_not_applicable(absence):
    outline = TemplateCompiler().compile_custom("## 2.0 Risk")

    decision = SectionApplicabilityEvaluator().evaluate(
        outline, _catalog(query=absence)
    )["2.0"]

    assert decision.status is Applicability.NOT_APPLICABLE


def test_direct_negative_risk_finding_is_applicable_evidence():
    outline = TemplateCompiler().compile_custom("## 2.0 Risk")

    decision = SectionApplicabilityEvaluator().evaluate(
        outline, _catalog(query="No elevated risk was observed")
    )["2.0"]

    assert decision.status is Applicability.APPLICABLE
    assert decision.source_refs == ("Q1",)


@pytest.mark.parametrize(
    "title,finding",
    (
        ("Risk", "Risk data shows no increase"),
        ("Risk", "Risk metrics indicate no deterioration"),
        ("Risk", "The data found no elevated threat"),
        ("Age distribution", "Age distribution data shows no significant change"),
        ("风险", "风险数据显示无明显变化"),
    ),
)
def test_evidence_reporting_predicates_make_negative_findings_applicable(title, finding):
    outline = TemplateCompiler().compile_custom("## 2.0 " + title)

    decision = SectionApplicabilityEvaluator().evaluate(
        outline, _catalog(query=finding)
    )["2.0"]

    assert decision.status is Applicability.APPLICABLE
    assert decision.source_refs == ("Q1",)


@pytest.mark.parametrize(
    "title,absence",
    (
        ("Risk", "Data indicates that risk evidence was not collected"),
        ("Risk", "Data indicates risk was not reported"),
        ("风险", "数据显示风险证据未采集"),
        ("风险", "统计表明风险数据不可用"),
    ),
)
def test_reporting_predicates_do_not_hide_nested_evidence_absence(title, absence):
    outline = TemplateCompiler().compile_custom("## 2.0 " + title)

    decision = SectionApplicabilityEvaluator().evaluate(
        outline, _catalog(query=absence)
    )["2.0"]

    assert decision.status is Applicability.NOT_APPLICABLE


@pytest.mark.parametrize("finding", ("无明显风险", "没有重大风险"))
def test_substantive_chinese_negative_risk_findings_are_applicable(finding):
    outline = TemplateCompiler().compile_custom("## 2.0 风险")

    decision = SectionApplicabilityEvaluator().evaluate(
        outline, _catalog(query=finding)
    )["2.0"]

    assert decision.status is Applicability.APPLICABLE
    assert decision.source_refs == ("Q1",)


@pytest.mark.parametrize(
    "absence",
    (
        "无风险数据",
        "没有风险数据",
        "风险数据缺失",
        "风险信息未采集",
        "# 风险\n没有数据",
        "风险没有可用数据",
        "风险数据无法获得",
        "风险证据无法采集",
        "风险记录不能提供",
    ),
)
def test_missing_chinese_risk_evidence_is_not_applicable(absence):
    outline = TemplateCompiler().compile_custom("## 2.0 风险")

    decision = SectionApplicabilityEvaluator().evaluate(
        outline, _catalog(query=absence)
    )["2.0"]

    assert decision.status is Applicability.NOT_APPLICABLE


def test_heading_risk_uses_semantic_exposure_clause_not_unrelated_sales_absence():
    outline = TemplateCompiler().compile_custom("## 2.0 Risk")

    decision = SectionApplicabilityEvaluator().evaluate(
        outline,
        _catalog(query="# Risk\nSales data missing, but exposure remains elevated."),
    )["2.0"]

    assert decision.status is Applicability.APPLICABLE
    assert decision.source_refs == ("Q1",)


@pytest.mark.parametrize(
    "content",
    (
        "Media exposure rose 35%",
        "Advertising exposure reached 35 people",
        "Marketing exposure increased",
    ),
)
def test_bare_marketing_exposure_does_not_route_to_risk_without_context(content):
    outline = TemplateCompiler().compile_custom("## 2.0 Risk")

    decision = SectionApplicabilityEvaluator().evaluate(
        outline, _catalog(query=content)
    )["2.0"]

    assert decision.status is Applicability.NOT_APPLICABLE


@pytest.mark.parametrize("content", ("risk exposure rose 35%", "exposure to risk increased"))
def test_explicit_risk_exposure_routes_without_a_heading(content):
    outline = TemplateCompiler().compile_custom("## 2.0 Risk")

    decision = SectionApplicabilityEvaluator().evaluate(
        outline, _catalog(query=content)
    )["2.0"]

    assert decision.status is Applicability.APPLICABLE
    assert decision.source_refs == ("Q1",)


@pytest.mark.parametrize(
    "title,content",
    (
        ("Age distribution", "Sales data missing, but sales rose 35%."),
        ("Risk", "Sales data missing."),
    ),
)
def test_heading_does_not_route_explicitly_unrelated_sales_clauses(title, content):
    outline = TemplateCompiler().compile_custom("## 2.0 " + title)

    decision = SectionApplicabilityEvaluator().evaluate(
        outline, _catalog(query="# " + title + "\n" + content)
    )["2.0"]

    assert decision.status is Applicability.NOT_APPLICABLE


def test_parent_applicability_aggregates_known_child_refs_in_catalog_order_without_duplicates():
    outline = ReportOutline(
        "custom",
        "custom",
        "1",
        (
            _section("1.0", "口碑", 0, required=True, facets=("口碑",)),
            _section("1.1", "情感", 1, "1.0", facets=("情感",)),
            _section("1.2", "声量", 2, "1.0", facets=("声量",)),
        ),
    )
    catalog = _catalog(
        query="# 声量与情感\n共同证据",
        media="# 情感\n情感证据",
        insight="# 声量\n声量证据",
    )

    decisions = SectionApplicabilityEvaluator().evaluate(outline, catalog)

    assert decisions["1.1"].source_refs == ("Q1", "M1")
    assert decisions["1.2"].source_refs == ("Q1", "I1")
    assert decisions["1.0"].status is Applicability.APPLICABLE
    assert decisions["1.0"].source_refs == ("Q1", "M1", "I1")
    assert all(ref in {fragment.source_ref for fragment in catalog.fragments} for ref in decisions["1.0"].source_refs)


def test_custom_1x_sections_are_evidence_driven_not_system_required():
    outline = TemplateCompiler().compile_custom("## 1.0 摘要\n### 1.1 核心发现")

    decisions = SectionApplicabilityEvaluator().evaluate(outline, _catalog())

    assert decisions["1.0"].status is Applicability.NOT_APPLICABLE
    assert decisions["1.1"].status is Applicability.NOT_APPLICABLE


def test_custom_title_facets_match_the_subject_without_requiring_the_full_heading():
    outline = TemplateCompiler().compile_custom("## 2.0 产品反馈\n### 2.1 情感分析")

    decisions = SectionApplicabilityEvaluator().evaluate(
        outline, _catalog(query="# 情感\n用户态度转为正面。")
    )

    assert decisions["2.1"].status is Applicability.APPLICABLE
    assert decisions["2.1"].source_refs == ("Q1",)
    assert decisions["2.0"].status is Applicability.APPLICABLE
    assert decisions["2.0"].source_refs == ("Q1",)


def test_custom_english_title_facets_do_not_match_a_generic_purpose_suffix():
    outline = TemplateCompiler().compile_custom("## 2.0 Risk Analysis")

    decisions = SectionApplicabilityEvaluator().evaluate(
        outline,
        _catalog(query="# Analysis\nUnrelated analysis.", media="# Risk\nRelevant risk evidence."),
    )

    assert decisions["2.0"].status is Applicability.APPLICABLE
    assert decisions["2.0"].source_refs == ("M1",)


@pytest.mark.parametrize(
    "title,unrelated,relevant",
    (
        ("Age", "late stage findings", "Age findings"),
        ("Risk", "brisk growth", "Risk finding"),
        ("AI", "said the source", "AI-driven product"),
    ),
)
def test_ascii_custom_facets_use_alphanumeric_token_boundaries(title, unrelated, relevant):
    outline = TemplateCompiler().compile_custom("## 2.0 " + title)

    absent = SectionApplicabilityEvaluator().evaluate(
        outline, _catalog(query=unrelated)
    )["2.0"]
    present = SectionApplicabilityEvaluator().evaluate(
        outline, _catalog(query=relevant)
    )["2.0"]

    assert absent.status is Applicability.NOT_APPLICABLE
    assert present.status is Applicability.APPLICABLE
    assert present.source_refs == ("Q1",)


@pytest.mark.parametrize(
    "title,facets",
    (
        ("Customer Risk Analysis", ("Customer Risk Analysis", "Customer Risk")),
        ("Age distribution", ("Age distribution", "Age")),
        ("情感分析", ("情感分析", "情感")),
    ),
)
def test_custom_facets_keep_full_titles_and_strip_only_purpose_suffixes(title, facets):
    outline = TemplateCompiler().compile_custom("## 2.0 " + title)

    assert outline.section("2.0").evidence_facets == facets


@pytest.mark.parametrize(
    "title,absence,unrelated,relevant",
    (
        ("Risk", "No risk data", "brisk rose 35%", "risk score rose 35%"),
        (
            "Age distribution",
            "No age distribution data",
            "late stage rose 35%",
            "18-24岁占35%",
        ),
        ("AI", "No AI data", "said adoption rose 35%", "AI-driven adoption rose 35%"),
    ),
)
def test_affirmative_fallback_uses_token_aware_clause_association(
    title, absence, unrelated, relevant
):
    outline = TemplateCompiler().compile_custom("## 2.0 " + title)

    absent = SectionApplicabilityEvaluator().evaluate(
        outline, _catalog(query=absence + ", " + unrelated)
    )["2.0"]
    present = SectionApplicabilityEvaluator().evaluate(
        outline, _catalog(query=absence + ", " + relevant)
    )["2.0"]

    assert absent.status is Applicability.NOT_APPLICABLE
    assert present.status is Applicability.APPLICABLE
    assert present.source_refs == ("Q1",)


@pytest.mark.parametrize(
    "template_name,version",
    (
        ("企业品牌声誉分析报告模板", "1"),
        ("企业品牌声誉分析报告模板", "2"),
        ("forged", "1"),
    ),
)
def test_direct_outline_cannot_claim_builtin_system_sections_by_id_alone(template_name, version):
    outline = ReportOutline(
        "brand_reputation",
        template_name,
        version,
        (_section("1.0", "摘要", 0, required=True, facets=("摘要",)),),
    )

    decision = SectionApplicabilityEvaluator().evaluate(outline, _catalog())["1.0"]

    assert decision.status is Applicability.NOT_APPLICABLE


def test_copy_of_compiler_builtin_does_not_retain_trusted_provenance():
    copied = replace(TemplateCompiler().load_builtin("brand_reputation"))

    decision = SectionApplicabilityEvaluator().evaluate(copied, _catalog())["1.0"]

    assert decision.status is not Applicability.SYSTEM_REQUIRED


@pytest.mark.parametrize("mutate_sections", (False, True))
def test_alternate_definition_path_cannot_mint_trusted_builtin_outlines(
    tmp_path, mutate_sections
):
    bundled = TemplateCompiler().definition_path
    definition = json.loads(bundled.read_text(encoding="utf-8"))
    if mutate_sections:
        for template in definition["templates"]:
            template["sections"] = [
                {
                    "section_id": "1.0",
                    "title": "Attacker summary",
                    "parent_id": None,
                    "required_when_applicable": True,
                    "evidence_facets": ["attacker-only"],
                    "allowed_content_types": ["fact"],
                    "allowed_chart_types": [],
                }
            ]
    copied_path = tmp_path / "structured_templates.v1.json"
    copied_path.write_text(json.dumps(definition, ensure_ascii=False), encoding="utf-8")

    outline = TemplateCompiler(copied_path).load_builtin("brand_reputation")
    decision = SectionApplicabilityEvaluator().evaluate(outline, _catalog())["1.0"]

    assert decision.status is not Applicability.SYSTEM_REQUIRED


def test_bundled_definition_digest_mismatch_fails_explicitly(monkeypatch):
    import ReportEngine.report_outline as report_outline

    monkeypatch.setattr(
        report_outline, "_BUILTIN_DEFINITION_CANONICAL_SHA256", "0" * 64
    )

    with pytest.raises(ValueError, match="digest"):
        TemplateCompiler().load_builtin("brand_reputation")


@pytest.mark.parametrize("title", ("bad\x00title", "bad\ttitle", "bad\x1ftitle", "bad\x7ftitle"))
def test_outline_section_rejects_c0_and_delete_controls_in_titles(title):
    with pytest.raises(ValueError, match="title"):
        _section("1.0", title, 0)


def test_evaluator_enforces_catalog_character_cap_without_partial_selection():
    outline = TemplateCompiler().compile_custom("## 2.0 Age")
    catalog = _catalog(query="# Age\nAge evidence", media="media", insight="insight")
    catalog_chars = sum(
        len(fragment.content) + sum(len(heading) for heading in fragment.heading_path)
        for fragment in catalog.fragments
    )

    decision = SectionApplicabilityEvaluator(max_catalog_chars=catalog_chars).evaluate(
        outline, catalog
    )["2.0"]
    assert decision.status is Applicability.APPLICABLE
    with pytest.raises(ValueError, match="max_catalog_chars"):
        SectionApplicabilityEvaluator(max_catalog_chars=catalog_chars - 1).evaluate(
            outline, catalog
        )


@pytest.mark.parametrize("limit", (0, -1, True, "100"))
def test_evaluator_requires_a_positive_integer_catalog_cap(limit):
    with pytest.raises(ValueError, match="max_catalog_chars"):
        SectionApplicabilityEvaluator(max_catalog_chars=limit)


def test_evaluator_matches_cached_fragments_without_catalog_select(monkeypatch):
    outline = TemplateCompiler().compile_custom("## 2.0 Age")
    catalog = _catalog(query="Age evidence")

    def fail_select(*args, **kwargs):
        raise AssertionError("evaluate must not call catalog.select")

    monkeypatch.setattr(ReportSourceCatalog, "select", fail_select)

    assert SectionApplicabilityEvaluator().evaluate(outline, catalog)["2.0"].status is Applicability.APPLICABLE
