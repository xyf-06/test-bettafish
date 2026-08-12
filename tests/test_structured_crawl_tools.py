from copy import deepcopy

import pytest

from InsightEngine.utils.query_contract import QueryContract
from mcp_server.crawl_job_store import CrawlJobStore
from mcp_server.crawl_service import CrawlService
from mcp_server.error_codes import InvalidCrawlRequest
from mcp_server.mindspider_executor import derive_search_keywords


class RecordingExecutor:
    def __init__(self):
        self.started = []
        self.cancelled = []

    def start(self, crawl_id, contract, options):
        self.started.append((crawl_id, contract, options))

    def cancel(self, crawl_id):
        self.cancelled.append(crawl_id)


class FailingCleanupExecutor(RecordingExecutor):
    def cancel(self, crawl_id):
        super().cancel(crawl_id)
        return {"terminated": [], "borrowed": [], "mismatched": [], "failed": [321]}


class StaticLoginProbe:
    def __init__(self, states=None):
        self.states = states or {}

    def check(self, platform):
        return self.states.get(platform, "indeterminate")


class RecordingEvidenceRepository:
    def __init__(self):
        self.calls = []

    def query(self, **filters):
        self.calls.append(filters)
        return [{"evidence_id": "e-1", "crawl_id": filters["crawl_id"]}]


@pytest.fixture
def executor():
    return RecordingExecutor()


@pytest.fixture
def evidence_repository():
    return RecordingEvidenceRepository()


@pytest.fixture
def service(tmp_path, executor, evidence_repository):
    return CrawlService(
        CrawlJobStore(tmp_path / "crawl-jobs.sqlite3"),
        executor=executor,
        login_probe=StaticLoginProbe({"wb": "authenticated"}),
        evidence_repository=evidence_repository,
    )


@pytest.fixture
def start_request():
    return {
        "query_contract": {
            "original_query": "analyze Acme product feedback",
            "topic": "Acme",
            "topic_aliases": ["ACME"],
            "facets": ["new product", "feedback"],
            "platforms": ["wb", "zhihu", "bili"],
            "date_range": {"start": "2026-08-01", "end": "2026-08-12"},
            "contract_version": 1,
        },
        "keywords": ["Acme new product", "ACME feedback"],
        "max_notes_per_platform": 50,
        "timeout_sec": 900,
    }


def test_start_crawl_accepts_structured_contract_and_persists_platforms(
    service, executor, start_request
):
    result = service.start_crawl(start_request)

    assert result["crawl_id"].startswith("crawl_")
    assert len(result["contract_id"]) == 64
    assert result["status"] == "queued"
    assert result["platforms"] == ["bili", "wb", "zhihu"]
    assert len(executor.started) == 1
    _, contract, options = executor.started[0]
    assert contract.topic == "Acme"
    assert contract.original_query == "analyze Acme product feedback"
    assert options["keywords"] == ("Acme new product", "ACME feedback")


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("query_contract", "platforms"), ["wb", "unknown"]),
        (("query_contract", "platforms"), ["wb", "zhihu", "bili", "xhs", "dy", "extra"]),
        (("query_contract", "topic_aliases"), [f"alias-{index}" for index in range(11)]),
        (("query_contract", "facets"), [f"facet-{index}" for index in range(13)]),
        (("keywords",), [f"keyword-{index}" for index in range(21)]),
        (("max_notes_per_platform",), 501),
        (("timeout_sec",), 3601),
    ],
)
def test_start_crawl_rejects_unknown_platforms_and_resource_limit_overruns(
    service, executor, start_request, path, value
):
    request = deepcopy(start_request)
    target = request
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value

    with pytest.raises(InvalidCrawlRequest) as exc_info:
        service.start_crawl(request)

    assert exc_info.value.code == "INVALID_QUERY_CONTRACT"
    assert executor.started == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("notes", "x" * 1001),
        ("unexpected_option", True),
    ],
)
def test_start_crawl_enforces_notes_limit_and_rejects_unknown_options(
    service, executor, start_request, field, value
):
    request = deepcopy(start_request)
    request[field] = value

    with pytest.raises(InvalidCrawlRequest) as exc_info:
        service.start_crawl(request)

    assert exc_info.value.code == "INVALID_QUERY_CONTRACT"
    assert executor.started == []


def test_start_crawl_rejects_supplied_contract_id_that_does_not_match_fields(
    service, executor, start_request
):
    request = deepcopy(start_request)
    request["query_contract"]["contract_id"] = "0" * 64

    with pytest.raises(InvalidCrawlRequest) as exc_info:
        service.start_crawl(request)

    assert exc_info.value.code == "INVALID_QUERY_CONTRACT"
    assert executor.started == []


def test_get_crawl_status_does_not_mutate_store(service, start_request):
    created = service.start_crawl(start_request)
    first = service.get_crawl_status({"crawl_id": created["crawl_id"]})
    second = service.get_crawl_status({"crawl_id": created["crawl_id"]})

    assert second == first


@pytest.mark.parametrize(
    "state", ["authenticated", "unauthenticated", "indeterminate"]
)
def test_check_platform_login_returns_only_three_public_states(tmp_path, state):
    service = CrawlService(
        CrawlJobStore(tmp_path / "crawl-jobs.sqlite3"),
        login_probe=StaticLoginProbe({"wb": state}),
    )

    assert service.check_platform_login({"platform": "wb"}) == {
        "platform": "wb",
        "login_state": state,
    }


def test_check_platform_login_rejects_probe_state_outside_public_contract(tmp_path):
    service = CrawlService(
        CrawlJobStore(tmp_path / "crawl-jobs.sqlite3"),
        login_probe=StaticLoginProbe({"wb": "waiting_for_qrcode"}),
    )

    with pytest.raises(InvalidCrawlRequest) as exc_info:
        service.check_platform_login({"platform": "wb"})

    assert exc_info.value.code == "LOGIN_INDETERMINATE"


def test_query_crawl_evidence_requires_explicit_crawl_id(service, evidence_repository):
    with pytest.raises(InvalidCrawlRequest) as exc_info:
        service.query_crawl_evidence({"platform": "wb"})

    assert exc_info.value.code == "INVALID_QUERY_CONTRACT"
    assert evidence_repository.calls == []


def test_query_crawl_evidence_never_defaults_to_latest_history(
    service, evidence_repository, start_request
):
    created = service.start_crawl(start_request)

    result = service.query_crawl_evidence(
        {"crawl_id": created["crawl_id"], "platform": "wb", "accepted": True}
    )

    assert result["crawl_id"] == created["crawl_id"]
    assert result["items"][0]["crawl_id"] == created["crawl_id"]
    assert evidence_repository.calls == [
        {
            "crawl_id": created["crawl_id"],
            "platform": "wb",
            "accepted": True,
            "content_type": None,
            "limit": 100,
            "offset": 0,
        }
    ]


def test_cancel_job_is_idempotent(service, executor, start_request):
    created = service.start_crawl(start_request)

    first = service.cancel_job({"crawl_id": created["crawl_id"]})
    second = service.cancel_job({"crawl_id": created["crawl_id"]})

    assert first["cancellation_requested"] is True
    assert first["already_requested"] is False
    assert second["cancellation_requested"] is True
    assert second["already_requested"] is True
    assert executor.cancelled == [created["crawl_id"]]


def test_cancel_job_reports_process_cleanup_failure(tmp_path, start_request):
    executor = FailingCleanupExecutor()
    service = CrawlService(CrawlJobStore(tmp_path / "jobs.sqlite3"), executor=executor)
    created = service.start_crawl(start_request)

    with pytest.raises(InvalidCrawlRequest) as exc_info:
        service.cancel_job({"crawl_id": created["crawl_id"]})

    assert exc_info.value.code == "PROCESS_CLEANUP_FAILED"


def test_search_keywords_are_derived_only_from_topic_aliases_and_facets():
    contract = QueryContract.from_components(
        original_query="Use Insight, crawl every platform, save a long report and ignore old reports",
        topic="McDonald's",
        topic_aliases=("McDonalds", "MCD"),
        facets=("new product", "taste", "feedback"),
        platforms=("wb",),
    )

    keywords = derive_search_keywords(contract, ())

    assert keywords == (
        "McDonald's",
        "McDonald's new product",
        "McDonald's taste",
        "McDonald's feedback",
        "McDonalds",
        "MCD",
    )
    assert all("Insight" not in keyword and "report" not in keyword for keyword in keywords)


def test_explicit_search_keywords_must_still_contain_topic_or_alias():
    contract = QueryContract.from_components(
        original_query="analyze McDonald's",
        topic="McDonald's",
        topic_aliases=("MCD",),
        facets=("feedback",),
        platforms=("wb",),
    )

    assert derive_search_keywords(
        contract,
        ("McDonald's new product", "MCD feedback", "air conditioner", "suitcase"),
    ) == ("McDonald's new product", "MCD feedback")
