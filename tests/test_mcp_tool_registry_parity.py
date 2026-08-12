from mcp_server import bettafish_mcp, bettafish_mcp_streamable_http
from mcp_server.tool_registry import STRUCTURED_CRAWL_TOOL_NAMES, build_structured_crawl_tools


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
