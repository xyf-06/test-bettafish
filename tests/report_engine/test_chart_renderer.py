import xml.etree.ElementTree as ET
import copy

import pytest

from ReportEngine.errors import ReportEngineError
from ReportEngine.input_contracts import ReportInputBundle
from ReportEngine.section_contracts import ChartRequest
from ReportEngine.source_catalog import ReportSourceCatalog
from ReportEngine.verified_datasets import (
    VerifiedDatasetRegistry,
    _dataset_identity,
    _dataset_payload,
    _sha256,
)
from ReportEngine.renderers.chart_renderer import ChartRenderer, _fmt


def registry_for(unit="items", values=(12, 8, 4)):
    catalog = ReportSourceCatalog.build(
        ReportInputBundle.from_legacy("topic", ("evidence", "media", "insight"), "", "brief")
    )
    record = {
        "title": "Regional volume",
        "labels": ["East", "West", "North"][: len(values)],
        "values": list(values),
        "unit": unit,
        "series_name": "Count",
        "source_refs": ["Q1"],
    }
    return VerifiedDatasetRegistry.from_structured((record,), catalog)


@pytest.mark.parametrize("chart_type", ("bar", "line", "pie"))
def test_renderer_returns_safe_deterministic_svg(chart_type):
    renderer = ChartRenderer()
    request = ChartRequest("D1", chart_type, "Volume <2026>")
    first = renderer.render(request, registry_for())
    second = renderer.render(request, registry_for())

    assert first == second
    root = ET.fromstring(first)
    assert root.attrib["class"] == "report-chart"
    assert root.attrib["viewBox"] == "0 0 720 420"
    assert root.attrib["data-dataset-id"] == "D1"
    assert root.find("{http://www.w3.org/2000/svg}title") is not None
    assert "&lt;" in first
    assert "Q1" in first
    assert "<script" not in first


def test_renderer_rejects_unknown_dataset_as_stable_asset_error():
    with pytest.raises(ReportEngineError) as raised:
        ChartRenderer().render(ChartRequest("D1", "bar", "Title"), VerifiedDatasetRegistry.empty())
    assert raised.value.code == "ASSET_RENDER_FAILED"
    assert raised.value.retryable is False
    assert raised.value.details == {}


def test_count_pie_does_not_infer_percentages():
    svg = ChartRenderer().render(ChartRequest("D1", "pie", "Counts"), registry_for())
    assert "%" not in svg


def test_percent_pie_preserves_percent_unit():
    svg = ChartRenderer().render(
        ChartRequest("D1", "pie", "Shares"), registry_for("%", (40, 35, 25))
    )
    assert "unit: %" in svg


def test_renderer_rejects_noncanonical_dimensions():
    with pytest.raises(ValueError):
        ChartRenderer(500, 300)


def test_renderer_ignores_forged_by_id_entry_and_uses_canonical_dataset():
    registry = registry_for()
    canonical = registry.datasets[0]
    forged = copy.copy(canonical)
    object.__setattr__(forged, "title", "FORGED DATASET")
    object.__setattr__(forged, "content_digest", _sha256(_dataset_payload(forged)))
    object.__setattr__(registry, "_by_id", {"D1": forged})

    svg = ChartRenderer().render(ChartRequest("D1", "bar", "Title"), registry)

    assert "FORGED DATASET" not in svg


def test_renderer_rejects_more_than_32_categories():
    registry = registry_for()
    dataset = registry.datasets[0]
    labels = tuple("L{}".format(index) for index in range(33))
    values = tuple(float(index + 1) for index in range(33))
    rows = tuple((label, str(value)) for label, value in zip(labels, values))
    object.__setattr__(dataset, "labels", labels)
    object.__setattr__(dataset, "values", values)
    object.__setattr__(dataset, "rows", rows)
    object.__setattr__(dataset, "content_digest", _sha256(_dataset_payload(dataset)))
    object.__setattr__(registry, "digest", _sha256([_dataset_identity(dataset)]))

    with pytest.raises(ReportEngineError) as raised:
        ChartRenderer().render(ChartRequest("D1", "bar", "Title"), registry)
    assert raised.value.code == "ASSET_RENDER_FAILED"


@pytest.mark.parametrize("field", ("title", "unit", "series_name", "label"))
def test_renderer_rejects_overlong_visible_strings(field):
    registry = registry_for()
    dataset = registry.datasets[0]
    value = "x" * 257
    if field == "title":
        object.__setattr__(dataset, "title", value)
    elif field == "unit":
        object.__setattr__(dataset, "unit", value)
    elif field == "series_name":
        object.__setattr__(dataset, "series_name", value)
    else:
        labels = (value, *dataset.labels[1:])
        rows = ((value, dataset.rows[0][1]), *dataset.rows[1:])
        object.__setattr__(dataset, "labels", labels)
        object.__setattr__(dataset, "rows", rows)
    object.__setattr__(dataset, "content_digest", _sha256(_dataset_payload(dataset)))
    object.__setattr__(registry, "digest", _sha256([_dataset_identity(dataset)]))

    with pytest.raises(ReportEngineError) as raised:
        ChartRenderer().render(ChartRequest("D1", "bar", "Title"), registry)
    assert raised.value.code == "ASSET_RENDER_FAILED"


def test_renderer_rejects_overlong_source_reference():
    registry = registry_for()
    dataset = registry.datasets[0]
    object.__setattr__(dataset, "source_refs", ("Q" + "1" * 256,))
    object.__setattr__(dataset, "content_digest", _sha256(_dataset_payload(dataset)))
    object.__setattr__(registry, "digest", _sha256([_dataset_identity(dataset)]))

    with pytest.raises(ReportEngineError) as raised:
        ChartRenderer().render(ChartRequest("D1", "bar", "Title"), registry)
    assert raised.value.code == "ASSET_RENDER_FAILED"


@pytest.mark.parametrize(
    "value",
    ("\ufdd0", "\ufdef", "\ufffe", "\uffff", "\U0001fdd0", "\U0001fffe", "\U0010ffff"),
)
def test_renderer_rejects_xml_noncharacters(value):
    registry = registry_for()
    dataset = registry.datasets[0]
    object.__setattr__(dataset, "title", value)
    object.__setattr__(dataset, "content_digest", _sha256(_dataset_payload(dataset)))
    object.__setattr__(registry, "digest", _sha256([_dataset_identity(dataset)]))

    with pytest.raises(ReportEngineError) as raised:
        ChartRenderer().render(ChartRequest("D1", "bar", "Title"), registry)
    assert raised.value.code == "ASSET_RENDER_FAILED"


@pytest.mark.parametrize("field", ("title", "label"))
@pytest.mark.parametrize("value", ("\U0001fdd0", "\U0001fffe", "\U0010ffff"))
def test_renderer_rejects_noncharacters_in_request_and_labels(field, value):
    registry = registry_for()
    dataset = registry.datasets[0]
    if field == "title":
        request = ChartRequest("D1", "bar", value)
    else:
        labels = (value, *dataset.labels[1:])
        rows = ((value, dataset.rows[0][1]), *dataset.rows[1:])
        object.__setattr__(dataset, "labels", labels)
        object.__setattr__(dataset, "rows", rows)
        object.__setattr__(dataset, "content_digest", _sha256(_dataset_payload(dataset)))
        object.__setattr__(registry, "digest", _sha256([_dataset_identity(dataset)]))
        request = ChartRequest("D1", "bar", "Title")

    with pytest.raises(ReportEngineError) as raised:
        ChartRenderer().render(request, registry)
    assert raised.value.code == "ASSET_RENDER_FAILED"


def test_renderer_rejects_too_many_source_refs_even_with_recomputed_digests():
    registry = registry_for()
    dataset = registry.datasets[0]
    source_refs = tuple("Q{}".format(index) for index in range(1, 1001))
    object.__setattr__(dataset, "source_refs", source_refs)
    object.__setattr__(dataset, "content_digest", _sha256(_dataset_payload(dataset)))
    object.__setattr__(registry, "digest", _sha256([_dataset_identity(dataset)]))

    with pytest.raises(ReportEngineError) as raised:
        ChartRenderer().render(ChartRequest("D1", "bar", "Title"), registry)
    assert raised.value.code == "ASSET_RENDER_FAILED"


@pytest.mark.parametrize("field", ("columns", "rows", "extraction_method"))
def test_renderer_rejects_valid_looking_structural_tampering(field):
    registry = registry_for()
    dataset = registry.datasets[0]
    if field == "columns":
        object.__setattr__(dataset, "columns", ("region", "Count (items)"))
    elif field == "rows":
        object.__setattr__(dataset, "rows", (("East", "12.0"), ("West", "8"), ("North", "4")))
    else:
        object.__setattr__(dataset, "extraction_method", "strict_markdown_table")
    object.__setattr__(dataset, "content_digest", _sha256(_dataset_payload(dataset)))
    object.__setattr__(registry, "digest", _sha256([_dataset_identity(dataset)]))

    with pytest.raises(ReportEngineError) as raised:
        ChartRenderer().render(ChartRequest("D1", "bar", "Title"), registry)
    assert raised.value.code == "ASSET_RENDER_FAILED"


def test_renderer_dimensions_and_palette_are_immutable_contract_values():
    renderer = ChartRenderer(palette=["#111111"])
    renderer.width = 1200
    renderer.height = 900
    renderer.palette = ("#ffffff",)

    svg = renderer.render(ChartRequest("D1", "bar", "Title"), registry_for())

    assert 'viewBox="0 0 720 420"' in svg
    assert 'width="720"' in svg and 'height="420"' in svg
    assert "#111111" in svg
    assert "#ffffff" not in svg


@pytest.mark.parametrize("field", ("columns", "rows", "extraction_method", "dataset_id"))
def test_renderer_rejects_tampered_structural_fields(field):
    registry = registry_for()
    dataset = registry.datasets[0]
    if field == "columns":
        object.__setattr__(dataset, "columns", ("only-one",))
    elif field == "rows":
        object.__setattr__(dataset, "rows", (("East", "12"),))
    elif field == "extraction_method":
        object.__setattr__(dataset, "extraction_method", "forged")
    else:
        object.__setattr__(dataset, "dataset_id", "D9")
    object.__setattr__(dataset, "content_digest", _sha256(_dataset_payload(dataset)))
    object.__setattr__(registry, "digest", _sha256([_dataset_identity(dataset)]))

    with pytest.raises(ReportEngineError) as raised:
        ChartRenderer().render(ChartRequest("D1", "bar", "Title"), registry)
    assert raised.value.code == "ASSET_RENDER_FAILED"


def test_renderer_handles_near_max_float_without_overflowing_ticks():
    registry = registry_for(values=(1.0e308, 5.0e307, 1.0e307))

    svg = ChartRenderer().render(ChartRequest("D1", "bar", "Huge"), registry)

    assert "nan" not in svg.lower()
    assert "inf" not in svg.lower()
    assert 'class="tick">0</text>' in svg


def test_renderer_rejects_invalid_geometry_formatting():
    with pytest.raises(ValueError):
        _fmt(float("inf"))
