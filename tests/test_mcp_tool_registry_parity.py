from mcp_server import bettafish_mcp, bettafish_mcp_streamable_http
from mcp_server.tool_registry import STRUCTURED_CRAWL_TOOL_NAMES, build_structured_crawl_tools
from unittest.mock import patch


def _public_definition(tool):
    return {
        "description": tool["description"],
        "inputSchema": tool["inputSchema"],
    }


def test_stdio_and_http_expose_identical_structured_crawl_tool_schemas():
    assert STRUCTURED_CRAWL_TOOL_NAMES == {
        "start_crawl",
        "get_crawl_status",
        "check_platform_login",
        "query_crawl_evidence",
        "cancel_job",
    }

    for name in STRUCTURED_CRAWL_TOOL_NAMES:
        assert name in bettafish_mcp.TOOLS
        assert name in bettafish_mcp_streamable_http.TOOLS
        assert _public_definition(bettafish_mcp.TOOLS[name]) == _public_definition(
            bettafish_mcp_streamable_http.TOOLS[name]
        )


def test_evidence_tool_schema_requires_crawl_id_and_forbids_extra_fields():
    schema = bettafish_mcp.TOOLS["query_crawl_evidence"]["inputSchema"]

    assert schema["required"] == ["crawl_id"]
    assert schema["additionalProperties"] is False


def test_start_tool_schema_has_server_side_platform_and_resource_limits():
    schema = bettafish_mcp.TOOLS["start_crawl"]["inputSchema"]
    contract = schema["properties"]["query_contract"]

    assert contract["properties"]["platforms"]["items"]["enum"] == [
        "wb",
        "zhihu",
        "bili",
        "xhs",
        "dy",
    ]
    assert contract["properties"]["platforms"]["maxItems"] == 5
    assert contract["properties"]["topic_aliases"]["maxItems"] == 10
    assert contract["properties"]["facets"]["maxItems"] == 12
    assert schema["properties"]["keywords"]["maxItems"] == 20
    assert schema["properties"]["timeout_sec"]["maximum"] == 3600


def test_stdio_and_http_engine_schemas_share_the_structured_query_contract():
    crawl_schema = bettafish_mcp.TOOLS["start_crawl"]["inputSchema"]
    crawl_contract = crawl_schema["properties"]["query_contract"]

    for name in ("run_engine", "start_engine"):
        stdio_schema = bettafish_mcp.TOOLS[name]["inputSchema"]
        http_schema = bettafish_mcp_streamable_http.TOOLS[name]["inputSchema"]

        assert stdio_schema["properties"]["query_contract"] == crawl_contract
        assert http_schema["properties"]["query_contract"] == crawl_contract
        assert stdio_schema == http_schema
        assert "query_contract" not in stdio_schema.get("required", [])


def test_stdio_and_http_engine_handlers_forward_query_contract_to_async_job():
    contract = {
        "original_query": "研究主题仅限 Acme汽车",
        "topic": "Acme汽车",
        "topic_aliases": ["Acme SUV"],
        "facets": ["反馈"],
        "platforms": ["zhihu"],
        "date_range": {"start": "2025-01-01", "end": "2025-12-31"},
        "contract_version": 1,
    }
    arguments = {
        "engine": "insight",
        "query": contract["original_query"],
        "query_contract": contract,
        "save_report": False,
        "timeout_sec": 60,
    }

    for module in (bettafish_mcp, bettafish_mcp_streamable_http):
        with patch.object(
            module,
            "start_engine_job",
            return_value={"job_id": "job-1", "status": "queued"},
        ) as start_job:
            result = module.TOOLS["start_engine"]["handler"](arguments)

        assert result["job_id"] == "job-1"
        assert start_job.call_args.kwargs["query_contract_payload"] == contract


def test_stdio_and_http_reject_ambiguous_legacy_engine_request_before_worker():
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "start_engine",
            "arguments": {
                "engine": "insight",
                "query": "请结合平台数据生成详细报告，但未提供研究对象",
            },
        },
    }

    with patch("mcp_server.bettafish_async_jobs.subprocess.Popen") as popen:
        responses = [
            bettafish_mcp.handle_request(request),
            bettafish_mcp_streamable_http.handle_request(request),
        ]

    for response in responses:
        assert "QUERY_CONTRACT_AMBIGUOUS" in response["result"]["content"][0]["text"]
    popen.assert_not_called()


def test_structured_tool_validation_error_exposes_stable_error_code():
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "start_crawl",
            "arguments": {"query_contract": {"topic": "Acme", "platforms": ["bad"]}},
        },
    }
    responses = [
        bettafish_mcp.handle_request(request),
        bettafish_mcp_streamable_http.handle_request(request),
    ]

    for response in responses:
        assert "INVALID_QUERY_CONTRACT" in response["result"]["content"][0]["text"]


def test_invalid_request_is_rejected_before_service_or_store_initialization():
    provider_calls = []
    tools = build_structured_crawl_tools(lambda: provider_calls.append(True))

    try:
        tools["start_crawl"]["handler"](
            {"query_contract": {"topic": "Acme", "platforms": ["bad"]}}
        )
    except Exception:
        pass

    assert provider_calls == []
