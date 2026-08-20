import pytest

from mcp_server.crawl_contracts import parse_query_contract_payload, parse_start_crawl_request
from mcp_server.error_codes import InvalidCrawlRequest


def _request(**overrides):
    request = {
        "query_contract": {
            "topic": "人工智能",
            "platforms": ["wb", "zhihu", "bili", "xhs", "dy"],
        },
        "max_notes_per_platform": 1,
        "timeout_sec": 300,
    }
    request.update(overrides)
    return request


def test_start_crawl_parses_explicit_browser_safety_options():
    _, options = parse_start_crawl_request(
        _request(
            allow_interactive_login=True,
            headless=False,
            get_comments=False,
            get_media=False,
            login_type="qrcode",
        )
    )

    assert options["allow_interactive_login"] is True
    assert options["headless"] is False
    assert options["get_comments"] is False
    assert options["get_media"] is False
    assert options["login_type"] == "qrcode"


def test_start_crawl_rejects_string_boolean_options():
    with pytest.raises(InvalidCrawlRequest, match="allow_interactive_login"):
        parse_start_crawl_request(_request(allow_interactive_login="false"))

    with pytest.raises(InvalidCrawlRequest, match="get_media"):
        parse_start_crawl_request(_request(get_media="false"))


def test_start_crawl_rejects_unsupported_login_type():
    with pytest.raises(InvalidCrawlRequest, match="login_type"):
        parse_start_crawl_request(_request(login_type="cookie"))


def test_contract_without_original_query_uses_topic_in_crawl_boundary():
    contract = parse_query_contract_payload(
        {"topic": "人工智能", "platforms": ["wb"]}
    )

    assert contract.original_query == "人工智能"
