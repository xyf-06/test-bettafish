"""Report Agent orchestration for the structured-section pipeline."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
import uuid

from loguru import logger

from .errors import ReportEngineError
from .input_contracts import ReportInputBundle
from .llms import LLMClient
from .nodes import SectionGenerationNode, SectionGenerationRequest, TemplateSelectionNode
from .renderers.html_renderer import HTMLReportRenderer, ReportRenderContext
from .report_outline import (
    Applicability,
    SectionApplicabilityEvaluator,
    TemplateCompiler,
)
from .source_catalog import ReportSourceCatalog
from .state import ReportMetadata, ReportState, SectionRunState
from .utils.config import Settings, settings
from .validators import ReportIntegrityValidator
from .verified_datasets import VerifiedDatasetRegistry
from .writers import AtomicReportWriter


ProgressCallback = Callable[[Dict[str, Any]], None]


def publication_run_token(task_id: str) -> str:
    """Return the exact run token embedded in unique publication filenames."""
    if type(task_id) is not str or not task_id:
        raise ValueError("task_id must be a non-empty string")
    token = "".join(
        character for character in task_id
        if character.isalnum() or character in "-_"
    )[:64]
    if not token:
        raise ValueError("task_id has no filename-safe characters")
    return token


def _relative_result_path(path: Path) -> str:
    try:
        return os.path.relpath(path, Path.cwd())
    except ValueError:
        return str(path)


@dataclass(frozen=True)
class PublicationPaths:
    report_path: Path
    state_path: Path

    def as_result(self) -> Dict[str, str]:
        report = self.report_path.resolve()
        state = self.state_path.resolve()
        return {
            "report_filename": report.name,
            "report_filepath": str(report),
            "report_relative_path": _relative_result_path(report),
            "state_filename": state.name,
            "state_filepath": str(state),
            "state_relative_path": _relative_result_path(state),
        }


class ReportAgent:
    """Generate a report from validated sections and deterministic rendering."""

    def __init__(self, config: Optional[Settings] = None):
        self.config = config or settings
        self._setup_logging()
        self.llm_client = self._initialize_llm()
        self._initialize_nodes()
        self.state = ReportState()
        self.last_run_manifest = None
        Path(self.config.OUTPUT_DIR).mkdir(parents=True, exist_ok=True)
        logger.info("Report Agent initialized")
        logger.info("Report LLM: {}", self.llm_client.get_model_info())

    def _setup_logging(self) -> None:
        log_path = Path(self.config.LOG_FILE)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        logger.add(str(log_path), level="INFO")

    def _initialize_llm(self) -> LLMClient:
        return LLMClient(
            api_key=self.config.REPORT_ENGINE_API_KEY,
            model_name=self.config.REPORT_ENGINE_MODEL_NAME,
            base_url=self.config.REPORT_ENGINE_BASE_URL,
        )

    def _initialize_nodes(self) -> None:
        self.template_selection_node = TemplateSelectionNode(
            self.llm_client, self.config.TEMPLATE_DIR
        )
        self.template_compiler = TemplateCompiler(
            expected_version=self.config.REPORT_ENGINE_TEMPLATE_SCHEMA_VERSION
        )
        self.applicability = SectionApplicabilityEvaluator()
        self.section_generation_node = SectionGenerationNode(
            self.llm_client,
            max_regenerations=self.config.REPORT_ENGINE_SECTION_MAX_REGENERATIONS,
            network_max_retries=self.config.REPORT_ENGINE_SECTION_MAX_NETWORK_RETRIES,
            input_token_limit=self.config.REPORT_ENGINE_SECTION_INPUT_TOKEN_LIMIT,
            output_token_limit=self.config.REPORT_ENGINE_SECTION_OUTPUT_TOKEN_LIMIT,
        )
        self.html_renderer = HTMLReportRenderer(
            self.config.REPORT_ENGINE_RENDERER_VERSION
        )
        self.report_validator = ReportIntegrityValidator()

    def generate_report(
        self,
        query: str,
        reports: List[Any],
        forum_logs: str = "",
        custom_template: str = "",
        save_report: bool = True,
        task_id: str = "",
        progress_callback: Optional[ProgressCallback] = None,
    ) -> Dict[str, Any]:
        """Generate and optionally atomically publish a structured report."""

        started_at = datetime.now(timezone.utc)
        self.state = ReportState(
            task_id=task_id,
            query=query,
            generation_mode="structured_sections",
        )
        self.last_run_manifest = None
        self.state.mark_processing()

        try:
            selected = self._select_template(
                query, reports, forum_logs, custom_template
            )
            bundle = ReportInputBundle.from_legacy(
                query, reports, forum_logs, selected["template_name"]
            )
            catalog = ReportSourceCatalog.build(bundle)
            datasets = VerifiedDatasetRegistry.from_catalog(catalog)
            outline = (
                self.template_compiler.compile_custom(custom_template)
                if custom_template
                else self.template_compiler.load_builtin(selected["template_name"])
            )
            self.state.metadata = ReportMetadata(
                query=query,
                template_used=outline.template_name,
                timestamp=started_at.isoformat(),
            )
            decisions = self.applicability.evaluate(outline, catalog)
            self._initialize_section_state(outline, decisions, catalog, datasets)

            validated = {}
            factual_ids = [
                item.section_id
                for item in outline.sections
                if decisions[item.section_id].status is Applicability.APPLICABLE
            ]
            summary_ids = [
                item.section_id
                for item in outline.sections
                if decisions[item.section_id].status is Applicability.SYSTEM_REQUIRED
            ]
            for section_id in (*factual_ids, *summary_ids):
                result = self._generate_section(
                    section_id,
                    outline,
                    decisions,
                    catalog,
                    datasets,
                    validated,
                    progress_callback,
                )
                if result is not None:
                    validated[section_id] = result

            context = self._render_context(
                query, outline, decisions, validated, catalog, datasets
            )
            self.state.mark_rendering()
            html_text, manifest = self.html_renderer.render(context)
            self.report_validator.validate(
                html_text, context, manifest, state=self.state
            )
            self.state.mark_render_validated()
            self.last_run_manifest = manifest
            self.state.html_content = html_text
            elapsed = (datetime.now(timezone.utc) - started_at).total_seconds()
            self.state.metadata = replace(
                self.state.metadata, generation_time=elapsed
            )

            if not save_report:
                self.state.status = "validated"
                return {"html_content": html_text}

            paths = self._publication_paths(query)
            writer = AtomicReportWriter(
                lambda candidate: self.report_validator.validate(
                    candidate, context, manifest, state=self.state
                )
            )
            preexisting_paths = {
                path for path in (paths.report_path, paths.state_path) if path.exists()
            }
            try:
                digest = writer.publish(html_text, paths.report_path)
                self.state.mark_completed(paths.report_path)
                self.state.save_to_file(paths.state_path)
            except Exception:
                self._remove_owned_publication(
                    paths.report_path,
                    owned=paths.report_path not in preexisting_paths,
                )
                self._remove_owned_publication(
                    paths.state_path,
                    owned=paths.state_path not in preexisting_paths,
                )
                self.state.status = "validated"
                self.state.final_report_path = ""
                raise
            return {
                "html_content": html_text,
                **paths.as_result(),
                "content_digest": digest,
                "task_id": self.state.task_id,
            }
        except ReportEngineError as exc:
            self._record_failure(exc.code)
            raise
        except Exception as exc:
            self._record_failure("RUNTIME_FAILURE")
            raise ReportEngineError(
                "RUNTIME_FAILURE", "report pipeline failed", retryable=False
            ) from exc

    def _select_template(
        self,
        query: str,
        reports: List[Any],
        forum_logs: str,
        custom_template: str,
    ) -> Dict[str, Any]:
        if custom_template:
            return {
                "template_name": "custom",
                "template_content": custom_template,
                "selection_reason": "custom template",
            }
        result = self.template_selection_node.run(
            {"query": query, "reports": reports, "forum_logs": forum_logs}
        )
        if type(result) is not dict or type(result.get("template_name")) is not str:
            raise ReportEngineError(
                "RUNTIME_FAILURE", "template selection returned an invalid result"
            )
        return result

    def _initialize_section_state(
        self, outline, decisions, catalog, datasets
    ) -> None:
        self.state.outline_version = outline.version
        self.state.source_catalog_digest = catalog.digest
        self.state.dataset_registry_digest = datasets.digest
        for section in outline.sections:
            decision = decisions[section.section_id]
            required = decision.status is Applicability.SYSTEM_REQUIRED or (
                decision.status is Applicability.APPLICABLE
                and section.required_when_applicable
            )
            status = (
                "not_applicable"
                if decision.status is Applicability.NOT_APPLICABLE
                else "pending"
            )
            self.state.section_states[section.section_id] = SectionRunState(
                section_id=section.section_id,
                required=required,
                status=status,
            )

    def _generate_section(
        self,
        section_id,
        outline,
        decisions,
        catalog,
        datasets,
        validated,
        progress_callback,
    ):
        section = outline.section(section_id)
        decision = decisions[section_id]
        section_state = self.state.section_states[section_id]
        section_state.status = "generating"
        if decision.status is Applicability.SYSTEM_REQUIRED:
            refs = tuple(
                dict.fromkeys(
                    ref
                    for result in validated.values()
                    for block in result.blocks
                    if block.type == "fact"
                    for ref in block.source_refs
                )
            )
        else:
            refs = decision.source_refs
        fragments = tuple(catalog.fragment(ref) for ref in refs)
        allowed_datasets = tuple(
            item
            for item in datasets.all()
            if set(item.source_refs) <= set(refs)
        )
        allowed_dataset_ids = tuple(item.dataset_id for item in allowed_datasets)
        allowed_columns = {
            item.dataset_id: tuple(item.columns) for item in allowed_datasets
        }
        request = SectionGenerationRequest(
            query=self.state.query,
            template_id=outline.template_id,
            template_version=outline.version,
            section=section,
            source_fragments=fragments,
            allowed_dataset_ids=allowed_dataset_ids,
            allowed_table_columns=allowed_columns,
        )
        try:
            outcome = self.section_generation_node.generate(request)
        except ReportEngineError as exc:
            attempts = getattr(exc, "attempts", ())
            self._apply_attempt_audit(section_state, attempts)
            section_state.status = "failed"
            section_state.error_code = exc.code
            self._emit_progress(section_id, decisions, progress_callback)
            if section_state.required:
                wrapped = ReportEngineError(
                    "REQUIRED_SECTION_FAILED",
                    f"required section {section_id} failed",
                    retryable=False,
                    details={"section_id": section_id, "cause_code": exc.code},
                )
                wrapped.attempts = tuple(attempts)
                raise wrapped from exc
            self.state.validation_errors.append(
                {
                    "code": exc.code,
                    "message": f"optional section {section_id} omitted",
                }
            )
            return None

        section_state.status = "validated"
        section_state.error_code = None
        self._apply_attempt_audit(section_state, outcome.attempts)
        section_state.result_summary = {
            "block_count": len(outcome.result.blocks),
            "table_count": len(outcome.result.table_requests),
            "chart_count": len(outcome.result.chart_requests),
        }
        self._emit_progress(section_id, decisions, progress_callback)
        return outcome.result

    @staticmethod
    def _apply_attempt_audit(section_state, attempts) -> None:
        if not attempts:
            return
        final_attempt = attempts[-1]
        section_state.attempts = len(attempts)
        section_state.finish_reason = final_attempt.finish_reason
        section_state.input_tokens = final_attempt.input_tokens
        section_state.output_tokens = final_attempt.output_tokens

    def _emit_progress(self, section_id, decisions, callback) -> None:
        if callback is None:
            return
        callback(
            {
                "section_id": section_id,
                "status": self.state.section_states[section_id].status,
                "applicable_section_count": sum(
                    item.status is not Applicability.NOT_APPLICABLE
                    for item in decisions.values()
                ),
                "validated_section_count": sum(
                    item.status == "validated"
                    for item in self.state.section_states.values()
                ),
                "omitted_section_count": sum(
                    item.status in {"not_applicable", "failed"}
                    for item in self.state.section_states.values()
                ),
            }
        )

    def _render_context(
        self, query, outline, decisions, validated, catalog, datasets
    ) -> ReportRenderContext:
        return ReportRenderContext(
            query=query,
            outline=outline,
            decisions=decisions,
            sections=validated,
            catalog=catalog,
            datasets=datasets,
            generated_at=datetime.now(timezone.utc).isoformat(),
            renderer_version=self.config.REPORT_ENGINE_RENDERER_VERSION,
        )

    def _publication_paths(self, query: str) -> PublicationPaths:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
        suffix = uuid.uuid4().hex[:12]
        query_safe = "".join(
            char for char in query if char.isalnum() or char in "-_"
        )[:30] or "report"
        task_safe = publication_run_token(self.state.task_id)
        stem = f"{query_safe}_{task_safe}_{timestamp}_{suffix}"
        output = Path(self.config.OUTPUT_DIR)
        return PublicationPaths(
            output / f"final_report_{stem}.html",
            output / f"report_state_{stem}.json",
        )

    @staticmethod
    def _remove_owned_publication(path: Path, *, owned: bool = True) -> None:
        if not owned:
            return
        try:
            path.unlink()
        except FileNotFoundError:
            pass

    def _record_failure(self, code: str) -> None:
        self.state.html_content = ""
        if self.state.status == "completed":
            self.state.status = "validated"
            self.state.final_report_path = ""
        if self.state.status != "failed":
            self.state.mark_failed(code)
        self.state.validation_errors.append(
            {"code": code, "message": "report generation failed"}
        )

    def get_progress_summary(self) -> Dict[str, Any]:
        return self.state.to_dict()

    def load_state(self, filepath: str) -> None:
        self.state = ReportState.load_from_file(filepath)

    def save_state(self, filepath: str) -> None:
        self.state.save_to_file(filepath)

    def load_input_files(self, file_paths: Dict[str, str]) -> Dict[str, Any]:
        """Retain the legacy file-loading helper for non-manifest callers."""
        content: Dict[str, Any] = {"reports": [], "forum_logs": ""}
        for engine in ("query", "media", "insight"):
            if engine not in file_paths:
                continue
            try:
                content["reports"].append(
                    Path(file_paths[engine]).read_text(encoding="utf-8")
                )
            except (OSError, UnicodeError):
                logger.exception("Failed to load {} report", engine)
                content["reports"].append("")
        if "forum" in file_paths:
            try:
                content["forum_logs"] = Path(file_paths["forum"]).read_text(
                    encoding="utf-8"
                )
            except (OSError, UnicodeError):
                logger.exception("Failed to load forum log")
        return content

    # Kept until Task 13 solely so older callers fail explicitly instead of silently
    # falling back to single-shot HTML generation.
    def _generate_html_report(self, *_args, **_kwargs):
        raise ReportEngineError(
            "INVALID_STATE_TRANSITION", "legacy HTML generation is disabled"
        )

    def _save_report(self, *_args, **_kwargs):
        raise ReportEngineError(
            "INVALID_STATE_TRANSITION", "legacy report saving is disabled"
        )


def create_agent(config_file: Optional[str] = None) -> ReportAgent:
    del config_file
    return ReportAgent(Settings())
