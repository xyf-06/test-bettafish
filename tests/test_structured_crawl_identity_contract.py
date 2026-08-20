from mcp_server import error_codes
from mcp_server.crawl_job_store import CrawlJobStore
from mcp_server.crawl_service import CrawlService


EXPECTED_ERROR_CODES = {
    "INVALID_QUERY_CONTRACT",
    "QUERY_CONTRACT_AMBIGUOUS",
    "CONTRACT_MISMATCH",
    "LOGIN_REQUIRED",
    "LOGIN_INDETERMINATE",
    "INTERACTIVE_LOGIN_TIMEOUT",
    "PLATFORM_TIMEOUT",
    "PLATFORM_RATE_LIMITED",
    "PLATFORM_UNAUTHENTICATED",
    "PLATFORM_LOGIN_INDETERMINATE",
    "PLATFORM_VERIFICATION_REQUIRED",
    "PLATFORM_BUSINESS_EMPTY",
    "PLATFORM_API_SOFT_BLOCK",
    "PLATFORM_SCHEMA_CHANGED",
    "PLATFORM_NETWORK_ERROR",
    "CRAWLER_PROCESS_FAILED",
    "DATABASE_WRITE_FAILED",
    "EVIDENCE_LINK_FAILED",
    "NO_RELEVANT_EVIDENCE",
    "WORKER_LOST",
    "REPORT_OWNERSHIP_FAILED",
    "PROCESS_CLEANUP_FAILED",
    "CANCELLED_BY_USER",
}


class RecordingExecutor:
    def start(self, crawl_id, contract, options):
        return None

    def cancel(self, crawl_id):
        return None


def _request():
    return {
        "query_contract": {
            "topic": "Acme",
            "topic_aliases": ["ACME"],
            "facets": ["feedback"],
            "platforms": ["wb"],
            "contract_version": 1,
        }
    }


def test_public_error_code_catalog_matches_the_structured_crawl_contract():
    public_codes = {
        value
        for name, value in vars(error_codes).items()
        if name.isupper() and isinstance(value, str)
    }

    assert public_codes == EXPECTED_ERROR_CODES


def test_start_crawl_generates_and_persists_three_linked_identities(tmp_path):
    store = CrawlJobStore(tmp_path / "jobs.sqlite3")
    service = CrawlService(store, executor=RecordingExecutor())

    created = service.start_crawl(_request())
    snapshot = service.get_crawl_status({"crawl_id": created["crawl_id"]})

    assert created["job_id"].startswith("job_")
    assert created["crawl_id"].startswith("crawl_")
    assert len(created["contract_id"]) == 64
    assert snapshot["job_id"] == created["job_id"]
    assert snapshot["crawl_id"] == created["crawl_id"]
    assert snapshot["contract_id"] == created["contract_id"]
