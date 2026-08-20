import pytest

from InsightEngine.utils.query_contract import QueryContract
from mcp_server.crawl_job_store import CrawlJobStore
from mcp_server.crawl_reports import StructuredCrawlReportService
from mcp_server.crawl_service import CrawlService
from mcp_server.error_codes import StructuredCrawlError
from mcp_server.mindspider_worker import MindSpiderBackgroundExecutor
from mcp_server.structured_crawl_config import StructuredCrawlFlags, threshold_actions


class NoopExecutor:
    def start(self, crawl_id, contract, options):
        raise AssertionError("blocked crawl must not start")


class Probe:
    def check(self, platform):
        return "authenticated"


class Runner:
    def run(self, command, *, timeout_sec, crawl_id):
        raise AssertionError("circuit-broken platform must not run")


class Verifier:
    def verify(self, **kwargs):
        raise AssertionError("circuit-broken platform must not verify evidence")


class Evidence:
    def __init__(self, item=None):
        self.item = item

    def query(self, **filters):
        return [] if self.item is None else [self.item]


def _contract():
    return QueryContract.from_components(
        original_query="Analyze Acme",
        topic="Acme",
        platforms=("wb",),
    )


def test_all_structured_flags_default_off():
    flags = StructuredCrawlFlags.from_environment({})

    assert flags.enable_structured_crawl is False
    assert flags.enable_structured_insight_evidence is False
    assert flags.enable_durable_crawl_store is False
    assert flags.enable_owned_process_supervision is False
    assert flags.shadow_mode is False


def test_flag_parser_accepts_only_explicit_true_values():
    flags = StructuredCrawlFlags.from_environment(
        {
            "ENABLE_STRUCTURED_CRAWL": "true",
            "ENABLE_STRUCTURED_INSIGHT_EVIDENCE": "1",
            "ENABLE_DURABLE_CRAWL_STORE": "yes",
            "ENABLE_OWNED_PROCESS_SUPERVISION": "on",
            "STRUCTURED_CRAWL_SHADOW_MODE": "true",
        }
    )

    assert all(
        (
            flags.enable_structured_crawl,
            flags.enable_structured_insight_evidence,
            flags.enable_durable_crawl_store,
            flags.enable_owned_process_supervision,
            flags.shadow_mode,
        )
    )
    assert flags.report_publication_enabled is False


def test_thresholds_never_downgrade_to_unscoped_evidence():
    assert threshold_actions(
        {
            "contract_mismatch_count": 1,
            "report_ownership_error_count": 1,
            "evidence_link_failure_rate": 0.03,
            "platform_timeout_rate": {"zhihu": 0.31},
            "no_evidence_report_count": 1,
            "non_owned_termination_attempt_count": 1,
            "owned_process_residual_jobs_15m": 2,
        }
    ) == {
        "block_report_publication": True,
        "pause_new_structured_tasks": True,
        "circuit_break_platforms": ["zhihu"],
        "disable_forced_cleanup": True,
        "disable_automatic_force_kill": True,
        "allow_legacy_evidence_fallback": False,
    }


def test_pause_threshold_blocks_new_crawl_before_job_creation(tmp_path):
    store = CrawlJobStore(tmp_path / "jobs.sqlite3")
    service = CrawlService(
        store,
        executor=NoopExecutor(),
        rollout_actions={"pause_new_structured_tasks": True},
    )
    contract = _contract()

    with pytest.raises(StructuredCrawlError) as exc_info:
        service.start_crawl(
            {
                "query_contract": {
                    "topic": contract.topic,
                    "platforms": list(contract.platforms),
                    "contract_id": contract.contract_id,
                }
            }
        )

    assert exc_info.value.code == "CRAWLER_PROCESS_FAILED"
    assert store.list_crawl_ids() == []


def test_platform_threshold_circuit_breaks_only_named_platform(tmp_path):
    store = CrawlJobStore(tmp_path / "jobs.sqlite3")
    contract = _contract()
    store.create_crawl(contract, crawl_id="crawl-1")
    executor = MindSpiderBackgroundExecutor(
        store,
        login_probe=Probe(),
        process_runner=Runner(),
        evidence_verifier=Verifier(),
        python_executable="python.exe",
        media_crawler_root=tmp_path / "MediaCrawler",
        rollout_actions={"circuit_break_platforms": ["wb"]},
    )

    executor.run_platform("crawl-1", contract, "wb", {})

    row = store.get_crawl("crawl-1")["platforms"][0]
    assert row["state"] == "rate_limited"
    assert row["fetch_state"] == "rate_limited"
    assert row["response_class"] == "PLATFORM_RATE_LIMITED"
    assert row["probe_reason"] == "rollout_circuit_break"
    assert row["error_code"] == "PLATFORM_RATE_LIMITED"


def test_report_threshold_blocks_publication_before_file_write(tmp_path):
    store = CrawlJobStore(tmp_path / "jobs.sqlite3")
    contract = _contract()
    store.create_crawl(contract, crawl_id="crawl-1", job_id="job-1")
    evidence = {
        "evidence_id": "e-1",
        "crawl_id": "crawl-1",
        "contract_id": contract.contract_id,
        "platform": "wb",
        "accepted": True,
    }
    publisher = StructuredCrawlReportService(
        store,
        Evidence(evidence),
        reports_root=tmp_path / "reports",
        rollout_actions={"block_report_publication": True},
    )

    with pytest.raises(StructuredCrawlError) as exc_info:
        publisher.publish("crawl-1")

    assert exc_info.value.code == "REPORT_OWNERSHIP_FAILED"
    assert not (tmp_path / "reports").exists()
