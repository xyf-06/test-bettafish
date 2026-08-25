import hashlib
import json
from collections.abc import Mapping
from dataclasses import FrozenInstanceError, replace

import pytest

from ReportEngine.errors import ReportEngineError
from ReportEngine.input_contracts import ReportInputBundle
from ReportEngine.source_catalog import ReportSourceCatalog
from ReportEngine.verified_datasets import VerifiedDataset, VerifiedDatasetRegistry


def catalog_for_query(content):
    bundle = ReportInputBundle.from_legacy(
        "主题仅限 Acme",
        (content, "media evidence", "insight evidence"),
        "",
        "brief",
    )
    return ReportSourceCatalog.build(bundle)


def canonical_sha(payload):
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def dataset_payload(dataset):
    return {
        "columns": list(dataset.columns),
        "extraction_method": dataset.extraction_method,
        "labels": list(dataset.labels),
        "rows": [list(row) for row in dataset.rows],
        "series_name": dataset.series_name,
        "source_refs": list(dataset.source_refs),
        "title": dataset.title,
        "unit": dataset.unit,
        "values": list(dataset.values),
    }


def structured_record(**changes):
    record = {
        "title": "Regional volume",
        "labels": ["East", "West"],
        "values": [12, 8.5],
        "unit": "items",
        "series_name": "Count",
        "source_refs": ["Q1"],
    }
    record.update(changes)
    return record


def test_strict_table_creates_traceable_immutable_dataset_with_exact_digests():
    catalog = catalog_for_query(
        "# Overview\r\n## Regional statistics\r\n\r\n"
        "| Region | Sample count（items） |\r\n"
        "|:---|---:|\r\n"
        "| East | 1,200 |\r\n"
        "| West | 800 |\r\n"
    )

    registry = VerifiedDatasetRegistry.from_catalog(catalog)
    dataset = registry.get("D1")

    assert dataset.dataset_id == "D1"
    assert dataset.title == "Regional statistics"
    assert dataset.columns == ("Region", "Sample count（items）")
    assert dataset.rows == (("East", "1,200"), ("West", "800"))
    assert dataset.labels == ("East", "West")
    assert dataset.values == (1200.0, 800.0)
    assert dataset.unit == "items"
    assert dataset.series_name == "Sample count"
    assert dataset.source_refs == ("Q1",)
    assert dataset.extraction_method == "strict_markdown_table"
    assert dataset.content_digest == canonical_sha(dataset_payload(dataset))
    assert registry.digest == canonical_sha(
        [
            {
                **dataset_payload(dataset),
                "content_digest": dataset.content_digest,
                "dataset_id": "D1",
            }
        ]
    )
    assert registry.all() == (dataset,)
    assert VerifiedDatasetRegistry.from_catalog(catalog) == registry
    with pytest.raises(FrozenInstanceError):
        dataset.title = "changed"


def test_empty_registry_and_fuzzy_natural_language_never_infer_data():
    empty = VerifiedDatasetRegistry.empty()
    fuzzy = catalog_for_query("多数用户支持，约七成满意；另有 123 条自然语言评论。")

    assert empty.all() == ()
    assert empty.digest == canonical_sha([])
    assert VerifiedDatasetRegistry.from_catalog(fuzzy).all() == ()


@pytest.mark.parametrize(
    "table",
    (
        "| Label | Count |\n|---|---|\n| A | 1 |\n| B | 2 |",
        "| Label | Count (items) |\n|---|---|\n| A | 1 |",
        "| A | B | C |\n|---|---|---|\n| x | 1 | 2 |\n| y | 3 | 4 |",
        "| Label | Count (items) |\n|--|---|\n| A | 1 |\n| B | 2 |",
        "| Label | Count (items) |\n|---|---|\n| A | 1 |\n| A | 2 |",
        "| Label | Count (items) |\n|---|---|\n| A | |\n| B | 2 |",
        "| Label | Count (items) |\n|---|---|\n| A | -1 |\n| B | 2 |",
        "| Label | Count (items) |\n|---|---|\n| A | NaN |\n| B | 2 |",
        "| Label | Count (items) |\n|---|---|\n| A | Infinity |\n| B | 2 |",
        "| Label | Count (items) |\n|---|---|\n| A | 1e3 |\n| B | 2 |",
        "| Label | Count (items) |\n|---|---|\n| A | 12,34 |\n| B | 2 |",
        "| Label | Share (%) |\n|---|---|\n| A | 50% |\n| B | 50 |",
        "| Label | Count (items) |\n|---|---|\n| A \\| nested | 1 |\n| B | 2 |",
        "| Label | Count (items) |\n|---|---|\n| A | 1 |\n| B | 2 |\nprose | extra",
        "| Label | Share (%) |\n|---|---|\n| A | 40 |\n| B | 50 |",
        "| Label | Share (％) |\n|---|---|\n| A | 40 |\n| B | 50 |",
        "| Label | Share (﹪) |\n|---|---|\n| A | 40 |\n| B | 50 |",
        "| Label | Count (items) |\n|---|---|\n| A | 9,007,199,254,740,993 |\n| B | 2 |",
    ),
)
def test_malformed_table_looking_fragments_are_skipped_atomically(table):
    registry = VerifiedDatasetRegistry.from_catalog(catalog_for_query(table))

    assert registry.all() == ()


def test_valid_percentage_obeys_total_rule_without_converting_counts_to_shares():
    catalog = catalog_for_query(
        "| Segment | Share (%) |\n|:---|---:|\n| A | 33.33 |\n| B | 66.67 |\n\n"
        "| Segment | Count (items) |\n|---|---|\n| A | 3 |\n| B | 7 |"
    )

    registry = VerifiedDatasetRegistry.from_catalog(catalog)

    assert [dataset.dataset_id for dataset in registry.all()] == ["D1", "D2"]
    assert registry.get("D1").unit == "%"
    assert registry.get("D1").values == (33.33, 66.67)
    assert registry.get("D2").unit == "items"
    assert registry.get("D2").values == (3.0, 7.0)


def test_percentage_tolerance_is_decimal_exact_at_the_boundary():
    within = catalog_for_query(
        "| Segment | Share (%) |\n|---|---|\n| A | 99.99 |\n| B | 0 |"
    )
    outside = catalog_for_query(
        "| Segment | Share (%) |\n|---|---|\n| A | 49.98 |\n| B | 50 |"
    )

    assert len(VerifiedDatasetRegistry.from_catalog(within).all()) == 1
    assert VerifiedDatasetRegistry.from_catalog(outside).all() == ()


def test_structured_records_are_exact_filtered_and_deterministically_rendered():
    catalog = catalog_for_query("trusted evidence")
    valid = structured_record()
    invalid = (
        {key: value for key, value in valid.items() if key != "unit"},
        {**valid, "extra": "forbidden"},
        structured_record(unit=""),
        structured_record(labels=["East"], values=[12, 8]),
        structured_record(values=[12, float("nan")]),
        structured_record(values=[12, True]),
        structured_record(source_refs=["Q9"]),
        structured_record(source_refs=["S1"]),
        structured_record(labels=["East", "East"]),
        structured_record(labels="EW"),
        structured_record(values=[9007199254740993, 8]),
        structured_record(unit="％", values=[40, 50]),
    )

    registry = VerifiedDatasetRegistry.from_structured((valid, *invalid), catalog)

    assert len(registry.all()) == 1
    dataset = registry.get("D1")
    assert dataset.columns == ("label", "Count (items)")
    assert dataset.rows == (("East", "12"), ("West", "8.5"))
    assert dataset.values == (12.0, 8.5)
    assert dataset.extraction_method == "upstream_structured"
    assert dataset.source_refs == ("Q1",)


@pytest.mark.parametrize(
    "records",
    (
        None,
        "records",
        b"records",
        {"title": "x"},
        3,
        set(),
        (record for record in ()),
    ),
)
def test_structured_container_must_be_an_exact_list_or_tuple(records):
    with pytest.raises(ValueError):
        VerifiedDatasetRegistry.from_structured(records, catalog_for_query("trusted"))


def test_structured_records_reject_mapping_subclasses_without_calling_them():
    class HostileMapping(Mapping):
        def __getitem__(self, key):
            raise AssertionError("mapping item access must not run")

        def __iter__(self):
            raise AssertionError("mapping iteration must not run")

        def __len__(self):
            raise AssertionError("mapping length must not run")

    registry = VerifiedDatasetRegistry.from_structured(
        (HostileMapping(), structured_record()), catalog_for_query("trusted")
    )

    assert len(registry.all()) == 1


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("labels", {"East", "West"}),
        ("values", {12, 8.5}),
        ("source_refs", {"Q1"}),
    ),
)
def test_structured_records_reject_unordered_inner_collections(field, value):
    record = structured_record(**{field: value})

    assert VerifiedDatasetRegistry.from_structured(
        (record,), catalog_for_query("trusted")
    ).all() == ()


def test_structured_records_reject_collection_subclasses_without_iterating_them():
    class HostileList(list):
        def __iter__(self):
            raise AssertionError("collection iteration must not run")

    record = structured_record(labels=HostileList(("East", "West")))

    assert VerifiedDatasetRegistry.from_structured(
        (record,), catalog_for_query("trusted")
    ).all() == ()


def test_combined_build_orders_then_deduplicates_exact_identity_only():
    catalog = catalog_for_query(
        "## Table data\n\n"
        "| label | Count (items) |\n|---|---:|\n| East | 12 |\n| West | 8.5 |"
    )
    exact = structured_record()
    distinct_unit = structured_record(unit="responses")
    distinct_provenance = structured_record(source_refs=["M1"])

    registry = VerifiedDatasetRegistry.build(
        catalog, (exact, exact.copy(), distinct_unit, distinct_provenance)
    )

    assert [dataset.dataset_id for dataset in registry.all()] == ["D1", "D2", "D3", "D4"]
    assert [dataset.extraction_method for dataset in registry.all()] == [
        "upstream_structured",
        "upstream_structured",
        "upstream_structured",
        "strict_markdown_table",
    ]
    assert registry.get("D1").unit == "items"
    assert registry.get("D2").unit == "responses"
    assert registry.get("D3").source_refs == ("M1",)
    assert registry.get("D4").title == "Table data"


def test_registry_lookup_and_column_authorization_do_not_leak_mutation_or_key_errors():
    registry = VerifiedDatasetRegistry.from_structured(
        (structured_record(),), catalog_for_query("trusted")
    )

    assert registry.columns_for("D1") == frozenset(("label", "Count (items)"))
    mapping = registry.allowed_table_columns()
    assert mapping == {"D1": frozenset(("label", "Count (items)"))}
    with pytest.raises(TypeError):
        mapping["D2"] = frozenset(("invented",))
    for dataset_id in ("D0", "D01", "D2", 1, None):
        with pytest.raises(ReportEngineError) as raised:
            registry.get(dataset_id)
        assert raised.value.code == "CHART_DATA_UNVERIFIED"
        assert raised.value.retryable is False
        assert raised.value.details == {}
        assert dataset_id.__repr__() not in str(raised.value)


def test_direct_construction_rejects_tampering_and_invalid_dataset_invariants():
    dataset = VerifiedDatasetRegistry.from_structured(
        (structured_record(),), catalog_for_query("trusted")
    ).get("D1")

    invalid_datasets = (
        lambda: replace(dataset, dataset_id="D01"),
        lambda: replace(dataset, title=" leading"),
        lambda: replace(dataset, columns=("label",)),
        lambda: replace(dataset, rows=(("East", "12"),)),
        lambda: replace(dataset, rows=(("East", "12"), ("West", "8"), ("X", "1"))),
        lambda: replace(dataset, labels=("East", "East")),
        lambda: replace(dataset, values=(12.0, -1.0)),
        lambda: replace(dataset, values=(12.0, float("inf"))),
        lambda: replace(dataset, values=(12.0, True)),
        lambda: replace(dataset, source_refs=("Q0",)),
        lambda: replace(dataset, source_refs=("Q1", "Q1")),
        lambda: replace(dataset, extraction_method="model_inferred"),
        lambda: replace(dataset, content_digest="0" * 64),
    )
    for construct in invalid_datasets:
        with pytest.raises(ValueError):
            construct()

    with pytest.raises(ValueError):
        VerifiedDatasetRegistry(("not-a-dataset",))
    with pytest.raises(ValueError):
        VerifiedDatasetRegistry((replace(dataset, dataset_id="D2"),))
    with pytest.raises(ValueError):
        VerifiedDatasetRegistry((dataset, replace(dataset, dataset_id="D2")))


def test_string_subclasses_cannot_override_strict_scalar_validation():
    class HostileString(str):
        def strip(self):
            return self

        def __iter__(self):
            return iter("safe")

    record = structured_record(title=HostileString(" bad\x00"))

    assert VerifiedDatasetRegistry.from_structured(
        (record,), catalog_for_query("trusted")
    ).all() == ()


def test_table_content_subclasses_are_skipped_without_calling_overrides():
    class HostileTable(str):
        def strip(self, *args, **kwargs):
            raise AssertionError("table string methods must not run")

        def splitlines(self, *args, **kwargs):
            raise AssertionError("table string methods must not run")

    catalog = catalog_for_query("ordinary source text")
    object.__setattr__(
        catalog.fragments[0],
        "content",
        HostileTable(
            "| Label | Count (items) |\n|---|---|\n| A | 1 |\n| B | 2 |"
        ),
    )

    assert VerifiedDatasetRegistry.from_catalog(catalog).all() == ()


def test_extraction_method_subclasses_are_rejected_before_membership():
    class HostileExtraction(str):
        def __hash__(self):
            raise AssertionError("extraction method hashing must not run")

    dataset = VerifiedDatasetRegistry.from_structured(
        (structured_record(),), catalog_for_query("trusted")
    ).get("D1")

    with pytest.raises(ValueError):
        replace(dataset, extraction_method=HostileExtraction("upstream_structured"))


def test_direct_dataset_rejects_unordered_tuple_field_inputs():
    dataset = VerifiedDatasetRegistry.from_structured(
        (structured_record(),), catalog_for_query("trusted")
    ).get("D1")

    with pytest.raises(ValueError):
        replace(dataset, source_refs={"Q1"})


def test_direct_registry_rejects_collection_subclasses_without_iterating_them():
    class HostileDatasets(list):
        def __iter__(self):
            raise AssertionError("registry input iteration must not run")

    with pytest.raises(ValueError):
        VerifiedDatasetRegistry(HostileDatasets())


def test_catalog_arguments_are_exact_and_structured_refs_cannot_be_forged():
    with pytest.raises(ValueError):
        VerifiedDatasetRegistry.from_catalog(object())
    with pytest.raises(ValueError):
        VerifiedDatasetRegistry.from_structured((), object())
    with pytest.raises(ValueError):
        VerifiedDatasetRegistry.build(object())
