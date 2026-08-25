"""Grounding and authorization checks for generated report sections."""

import re

from ReportEngine.errors import ReportEngineError
from ReportEngine.section_contracts import (
    SectionGenerationResult,
    SectionValidationContext,
)

_SOURCE_REF_RE = re.compile(r"^[QMIF][1-9]\d*$", re.ASCII)
_CITED_BLOCK_TYPES = frozenset(("fact", "interpretation", "recommendation"))
_KNOWN_CHART_TYPES = frozenset(("bar", "line", "pie"))


class SectionValidator:
    """Validate section identity, citations, and dataset-backed render requests."""

    @classmethod
    def validate(
        cls, result: SectionGenerationResult, context: SectionValidationContext
    ) -> None:
        if (
            type(result) is not SectionGenerationResult
            or type(context) is not SectionValidationContext
        ):
            cls._reject_schema(
                "Section validation received an invalid contract object."
            )
        if (
            result.section_id != context.expected_section_id
            or result.title != context.expected_title
        ):
            cls._reject_schema("Generated section identity does not match the outline.")
        if not result.blocks:
            cls._reject_schema(
                "Generated section must contain at least one content block."
            )

        has_fact = False
        for block in result.blocks:
            if block.type not in context.allowed_content_types:
                cls._reject_schema(
                    "Generated section contains a disallowed content type."
                )
            has_fact = has_fact or block.type == "fact"
            refs = block.source_refs
            if (
                type(refs) is not tuple
                or len(refs) != len(set(refs))
                or any(
                    type(source_ref) is not str
                    or _SOURCE_REF_RE.fullmatch(source_ref) is None
                    or source_ref not in context.allowed_source_refs
                    for source_ref in refs
                )
            ):
                cls._reject_source()
            if block.type in _CITED_BLOCK_TYPES and not refs:
                cls._reject_source()

        if context.requires_fact and not has_fact:
            cls._reject_schema("Generated section requires at least one fact block.")

        table_dataset_ids = set()
        for request in result.table_requests:
            allowed_columns = context.allowed_table_columns.get(request.dataset_id)
            if (
                request.dataset_id not in context.allowed_dataset_ids
                or request.dataset_id in table_dataset_ids
                or allowed_columns is None
                or not set(request.visible_columns) <= allowed_columns
            ):
                cls._reject_chart_data()
            if not request.visible_columns or len(request.visible_columns) != len(
                set(request.visible_columns)
            ):
                cls._reject_schema("Table requests require unique visible columns.")
            table_dataset_ids.add(request.dataset_id)

        chart_dataset_ids = set()
        for request in result.chart_requests:
            if (
                request.dataset_id not in context.allowed_dataset_ids
                or request.dataset_id in chart_dataset_ids
                or request.chart_type not in _KNOWN_CHART_TYPES
                or request.chart_type not in context.allowed_chart_types
            ):
                cls._reject_chart_data()
            chart_dataset_ids.add(request.dataset_id)

        return None

    @staticmethod
    def _reject_schema(message: str) -> None:
        raise ReportEngineError("SECTION_SCHEMA_INVALID", message, retryable=True)

    @staticmethod
    def _reject_source() -> None:
        raise ReportEngineError(
            "SECTION_SOURCE_UNSUPPORTED",
            "Generated section contains a missing or unsupported source reference.",
            retryable=True,
        )

    @staticmethod
    def _reject_chart_data() -> None:
        raise ReportEngineError(
            "CHART_DATA_UNVERIFIED",
            "Generated section requests unverified chart or table data.",
            retryable=True,
        )


__all__ = ["SectionValidator"]
