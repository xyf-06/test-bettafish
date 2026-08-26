"""Shared run coordination for the three Streamlit engine pages."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, MutableMapping

from .run_state import (
    RunManifestStore,
    RunStateError,
    decide_run_action,
    execution_key,
    view_key,
)


@dataclass(frozen=True)
class AnalysisResult:
    report_content: str
    state: Any
    report_path: str
    state_path: str


def coordinate_run(
    *,
    session: MutableMapping[str, Any],
    store: RunManifestStore,
    engine: str,
    run_id: str,
    query: str,
    auto_search: bool,
    output_dir: Path | str,
    state_loader: Callable[[str], Any],
    analyze: Callable[[], AnalysisResult],
    render: Callable[[str, Any], None],
    show_status: Callable[[str, str], None],
) -> str:
    """Execute at most once and restore a run-scoped completed view."""

    try:
        manifest = store.load(run_id, engine)
    except RunStateError as exc:
        show_status(exc.code, str(exc))
        return "error"

    action = decide_run_action(
        session, manifest, engine, run_id, query, auto_search
    )
    key = view_key(engine, run_id)

    if action == "display":
        view = session[key]
        render(view["report_content"], view["state"])
        return "displayed"

    if action == "recover":
        return _restore_and_render(
            session=session,
            store=store,
            engine=engine,
            run_id=run_id,
            query=query,
            output_dir=output_dir,
            state_loader=state_loader,
            render=render,
            show_status=show_status,
            result_name="recovered",
        )

    if action == "status":
        if manifest is not None and manifest.status == "failed":
            show_status(manifest.error_code, manifest.error_message or "分析任务失败")
        else:
            show_status("RUN_INCOMPLETE", "该任务未完成；请从主页面发起新任务重试")
        return "status"

    if action == "wait":
        show_status("RUN_MANIFEST_NOT_FOUND", "等待主页面发起或恢复分析任务")
        return "wait"

    session[execution_key(engine, run_id)] = True
    created_manifest = False
    try:
        store.create_running(run_id, engine, query)
        created_manifest = True
        result = analyze()
        if not isinstance(result, AnalysisResult):
            raise RunStateError("RUN_STATE_INVALID", "分析入口未返回页面恢复合同")
        if not result.state_path:
            raise RunStateError("RUN_STATE_INVALID", "分析任务没有保存 State 文件")
        completed, total = _paragraph_counts(result.state)
        store.mark_completed(
            run_id,
            engine,
            query=query,
            report_path=result.report_path,
            state_path=result.state_path,
            completed_paragraphs=completed,
            total_paragraphs=total,
        )
        return _restore_and_render(
            session=session,
            store=store,
            engine=engine,
            run_id=run_id,
            query=query,
            output_dir=output_dir,
            state_loader=state_loader,
            render=render,
            show_status=show_status,
            result_name="completed",
        )
    except Exception as exc:
        if isinstance(exc, RunStateError):
            code = exc.code
            message = str(exc)
        else:
            code = "RUN_FAILED"
            message = "分析任务失败"
        if created_manifest:
            try:
                store.mark_failed(
                    run_id,
                    engine,
                    query=query,
                    error_code=code,
                    error_message=message,
                )
            except RunStateError:
                pass
        show_status(code, message)
        return "failed"


def _restore_and_render(
    *,
    session: MutableMapping[str, Any],
    store: RunManifestStore,
    engine: str,
    run_id: str,
    query: str,
    output_dir: Path | str,
    state_loader: Callable[[str], Any],
    render: Callable[[str, Any], None],
    show_status: Callable[[str, str], None],
    result_name: str,
) -> str:
    try:
        restored = store.restore_completed(
            run_id,
            engine,
            query=query,
            output_dir=output_dir,
            state_loader=state_loader,
        )
    except RunStateError as exc:
        show_status(exc.code, str(exc))
        return "error"
    session[view_key(engine, run_id)] = {
        "run_id": run_id,
        "query": query,
        "status": "completed",
        "report_content": restored.report_content,
        "state": restored.state,
        "report_path": restored.manifest.report_path,
        "error_code": "",
    }
    render(restored.report_content, restored.state)
    return result_name


def _paragraph_counts(state: Any) -> tuple[int, int]:
    completed_getter = getattr(state, "get_completed_paragraphs_count", None)
    total_getter = getattr(state, "get_total_paragraphs_count", None)
    if callable(completed_getter) and callable(total_getter):
        return int(completed_getter()), int(total_getter())
    paragraphs = getattr(state, "paragraphs", ()) or ()
    total = len(paragraphs)
    completed = sum(
        bool(getattr(getattr(item, "research", None), "is_completed", False))
        for item in paragraphs
    )
    return completed, total
