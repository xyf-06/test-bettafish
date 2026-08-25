import json
import re
from pathlib import Path

import pytest

from ReportEngine.report_outline import Applicability, TemplateCompiler


TEMPLATE_DIR = Path(__file__).parents[2] / "ReportEngine" / "report_template"
EXPECTED_TEMPLATES = {
    "企业品牌声誉分析报告模板": "brand_reputation",
    "日常或定期舆情监测报告模板": "periodic_monitoring",
    "社会公共热点事件分析报告模板": "public_hotspot",
    "市场竞争格局舆情分析报告模板": "competitive_landscape",
    "特定政策或行业动态舆情分析报告": "policy_industry",
    "突发事件与危机公关舆情报告模板": "crisis_response",
}
EXPECTED_VERSION = "1"
EXPECTED_TOTAL_SECTIONS = 146
EXPECTED_SECTION_COUNTS = {
    "brand_reputation": 28,
    "periodic_monitoring": 21,
    "public_hotspot": 23,
    "competitive_landscape": 26,
    "policy_industry": 23,
    "crisis_response": 25,
}
TOP_RE = re.compile(r"^- \*\*(\d+\.0) (.+)\*\*$")
CHILD_RE = re.compile(r"^  - (\d+\.[1-9]\d*) (.+)$")


def _parse_template_independently(path):
    parsed = []
    parent_id = None
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        top = TOP_RE.fullmatch(raw_line)
        if top:
            parent_id = top.group(1)
            parsed.append((top.group(1), top.group(2), None))
            continue
        child = CHILD_RE.fullmatch(raw_line)
        if child:
            assert parent_id is not None
            parsed.append((child.group(1), child.group(2), parent_id))
            continue
        if raw_line.lstrip().startswith("- "):
            raise AssertionError("unrecognized template bullet: {}".format(raw_line))
    return parsed


def test_structured_definition_has_exact_version_templates_and_schema():
    path = TEMPLATE_DIR / "structured_templates.v1.json"
    definition = json.loads(path.read_text(encoding="utf-8"))

    assert {path.stem for path in TEMPLATE_DIR.glob("*.md")} == set(EXPECTED_TEMPLATES)
    assert set(definition) == {"version", "templates"}
    assert definition["version"] == EXPECTED_VERSION
    assert type(definition["templates"]) is list
    assert len(definition["templates"]) == 6
    assert [item["template_id"] for item in definition["templates"]] == list(EXPECTED_TEMPLATES.values())
    assert [item["template_name"] for item in definition["templates"]] == list(EXPECTED_TEMPLATES)
    assert sum(len(item["sections"]) for item in definition["templates"]) == EXPECTED_TOTAL_SECTIONS
    assert {
        item["template_id"]: len(item["sections"]) for item in definition["templates"]
    } == EXPECTED_SECTION_COUNTS
    assert all(set(item) == {"template_id", "template_name", "sections"} for item in definition["templates"])
    section_keys = {
        "section_id",
        "title",
        "parent_id",
        "required_when_applicable",
        "evidence_facets",
        "allowed_content_types",
        "allowed_chart_types",
    }
    assert all(set(section) == section_keys for item in definition["templates"] for section in item["sections"])


@pytest.mark.parametrize("template_name,template_id", EXPECTED_TEMPLATES.items())
def test_every_builtin_section_matches_markdown_order_title_and_parent(template_name, template_id):
    markdown_sections = _parse_template_independently(TEMPLATE_DIR / (template_name + ".md"))
    outline = TemplateCompiler().load_builtin(template_id)

    assert outline.template_id == template_id
    assert outline.template_name == template_name
    assert outline.version == "1"
    assert len(outline.sections) == EXPECTED_SECTION_COUNTS[template_id]
    assert [(item.section_id, item.title, item.parent_id) for item in outline.sections] == markdown_sections
    assert [item.order for item in outline.sections] == list(range(len(outline.sections)))
    assert len({item.section_id for item in outline.sections}) == len(outline.sections)
    assert outline.section("1.0").required_when_applicable is True
    parent_ids = {item.parent_id for item in outline.sections if item.parent_id is not None}
    leaves = [item for item in outline.sections if item.section_id not in parent_ids]
    assert leaves
    assert all(item.required_when_applicable for item in leaves)
    assert all(item.evidence_facets for item in leaves)
    assert all(
        content_type in {"fact", "interpretation", "recommendation", "limitation"}
        for item in outline.sections
        for content_type in item.allowed_content_types
    )
    assert all(
        chart_type in {"bar", "line", "pie"}
        for item in outline.sections
        for chart_type in item.allowed_chart_types
    )


def test_applicability_enum_values_are_stable():
    assert [item.value for item in Applicability] == [
        "applicable",
        "not_applicable",
        "system_required",
    ]


@pytest.mark.parametrize(
    "mutation",
    (
        lambda value: value.update(extra=True),
        lambda value: value.pop("templates"),
        lambda value: value.update(version=1),
        lambda value: value["templates"][0].update(extra=True),
        lambda value: value["templates"][0]["sections"][0].update(extra=True),
        lambda value: value["templates"][0]["sections"][0].update(allowed_content_types=["unknown"]),
        lambda value: value["templates"][0]["sections"][0].update(allowed_chart_types=["scatter"]),
        lambda value: value["templates"][1].update(template_id=value["templates"][0]["template_id"]),
        lambda value: value["templates"][1].update(template_name=value["templates"][0]["template_name"]),
        lambda value: value["templates"][0]["sections"][1].update(parent_id="9.0"),
    ),
)
def test_compiler_strictly_rejects_invalid_structured_definitions(tmp_path, mutation):
    definition = json.loads((TEMPLATE_DIR / "structured_templates.v1.json").read_text(encoding="utf-8"))
    mutation(definition)
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps(definition, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(ValueError):
        TemplateCompiler(path).load_builtin("brand_reputation")
