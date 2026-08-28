"""Run-scoped Streamlit UI for Query Engine."""

import locale
import os
import sys
from pathlib import Path

import streamlit as st
from loguru import logger

os.environ["PYTHONIOENCODING"] = "utf-8"
os.environ["PYTHONUTF8"] = "1"

try:
    locale.setlocale(locale.LC_ALL, "en_US.UTF-8")
except locale.Error:
    try:
        locale.setlocale(locale.LC_ALL, "C.UTF-8")
    except locale.Error:
        pass

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from QueryEngine import DeepSearchAgent, Settings
from QueryEngine.state import State
from SingleEngineApp.run_page import AnalysisResult, coordinate_run
from SingleEngineApp.run_state import RunManifestStore, RunStateError
from config import settings


OUTPUT_DIR = "query_engine_streamlit_reports"


def _query_context():
    try:
        params = st.query_params
        query = params.get("query", "")
        auto_search = params.get("auto_search", "false")
        run_id = params.get("run_id", "")
    except AttributeError:
        params = st.experimental_get_query_params()
        query = params.get("query", [""])[0]
        auto_search = params.get("auto_search", ["false"])[0]
        run_id = params.get("run_id", [""])[0]
    values = []
    for value in (query, auto_search, run_id):
        values.append(value[0] if isinstance(value, list) and value else value)
    return str(values[0]), str(values[1]).lower() == "true", str(values[2])


def _build_config():
    if not settings.QUERY_ENGINE_API_KEY:
        raise RunStateError("RUN_CONFIG_INVALID", "未配置 QUERY_ENGINE_API_KEY")
    if not settings.TAVILY_API_KEY:
        raise RunStateError("RUN_CONFIG_INVALID", "未配置 TAVILY_API_KEY")
    return Settings(
        QUERY_ENGINE_API_KEY=settings.QUERY_ENGINE_API_KEY,
        QUERY_ENGINE_BASE_URL=settings.QUERY_ENGINE_BASE_URL,
        QUERY_ENGINE_MODEL_NAME=settings.QUERY_ENGINE_MODEL_NAME or "deepseek-chat",
        TAVILY_API_KEY=settings.TAVILY_API_KEY,
        MAX_REFLECTIONS=2,
        SEARCH_CONTENT_MAX_LENGTH=20000,
        OUTPUT_DIR=OUTPUT_DIR,
        SAVE_INTERMEDIATE_STATES=True,
    )


def _show_status(code: str, message: str):
    text = f"{code}: {message}"
    if code == "RUN_MANIFEST_NOT_FOUND":
        st.info(text)
    elif code == "RUN_INCOMPLETE":
        st.warning(text)
    else:
        st.error(text)


def main():
    st.set_page_config(page_title="Query Agent", page_icon="", layout="wide")
    st.title("Query Agent")
    st.markdown("具备强大网页搜索能力的AI代理")
    st.markdown("广度爬取官方报道与新闻，注重国内外资源相结合理解舆情")
    query, auto_search, run_id = _query_context()
    st.text_area(
        "当前查询",
        value=query or "等待从主页面接收分析内容...",
        height=100,
        disabled=True,
        help="查询内容由主页面的搜索框控制",
        label_visibility="hidden",
    )
    if not run_id:
        if auto_search:
            st.error("RUN_MANIFEST_INVALID: 主页面未提供 run_id")
        elif query:
            st.warning("等待搜索启动信号...")
        return
    if not query.strip():
        st.error("RUN_MANIFEST_INVALID: 查询内容为空")
        return
    coordinate_run(
        session=st.session_state,
        store=RunManifestStore(PROJECT_ROOT),
        engine="query",
        run_id=run_id,
        query=query,
        auto_search=auto_search,
        # The restored legacy QueryEngine writes Markdown and State together.
        output_dir=PROJECT_ROOT / OUTPUT_DIR,
        state_loader=State.load_from_file,
        analyze=lambda: execute_research(query, _build_config()),
        render=lambda final_report, state: display_results(state, final_report),
        show_status=_show_status,
    )


def execute_research(query: str, config: Settings) -> AnalysisResult:
    progress_bar = st.progress(0)
    status_text = st.empty()
    try:
        status_text.text("正在初始化Agent...")
        agent = DeepSearchAgent(config)
        def on_progress(percent, message):
            progress_bar.progress(max(0, min(100, int(percent))))
            status_text.text(str(message))

        # The page must use the public orchestration boundary.  It should not
        # reimplement the agent's legacy paragraph loop.
        final_report = agent.research(query, progress_callback=on_progress)
        progress_bar.progress(100)
        status_text.text("研究完成！")
        return AnalysisResult(
            final_report,
            agent.state,
            agent.last_report_path,
            agent.last_state_path,
        )
    except Exception:
        logger.exception("Query Engine 页面分析失败")
        raise


def display_results(state: State, final_report: str):
    st.header("研究结果")
    summary_tab, sources_tab = st.tabs(["研究小结", "引用信息"])
    with summary_tab:
        st.markdown(final_report)
    with sources_tab:
        _display_sources(state)


def _display_sources(state: State):
    st.info("旧版 QueryEngine 流程不生成结构化证据目录。")

    st.subheader("段落详情")
    for index, paragraph in enumerate(state.paragraphs):
        with st.expander(f"段落 {index + 1}: {paragraph.title}"):
            st.write("**预期内容:**", paragraph.content)
            summary = paragraph.research.latest_summary
            st.write("**最终内容:**", summary[:300] + "..." if len(summary) > 300 else summary)
            st.write("**搜索次数:**", paragraph.research.get_search_count())
            st.write("**反思次数:**", paragraph.research.reflection_iteration)
    st.subheader("搜索历史")
    searches = [search for paragraph in state.paragraphs for search in paragraph.research.search_history]
    for index, search in enumerate(searches):
        with st.expander(f"搜索 {index + 1}: {search.query}"):
            st.write("**URL:**", search.url)
            st.write("**标题:**", search.title)
            st.write("**内容预览:**", search.content[:200] + "..." if len(search.content) > 200 else search.content)
            if search.score:
                st.write("**相关度评分:**", search.score)


if __name__ == "__main__":
    main()
