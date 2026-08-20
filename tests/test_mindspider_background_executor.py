import subprocess

import pytest

from InsightEngine.utils.query_contract import QueryContract
from mcp_server.crawl_job_store import CrawlJobStore
from mcp_server.mindspider_worker import MindSpiderBackgroundExecutor, PlatformProcessResult


class RecordingScheduler:
    def __init__(self):
        self.calls = []

    def submit(self, function, *args):
        self.calls.append((function, args))


class StaticLoginProbe:
    def check(self, platform):
        return "authenticated"


class Decision:
    def __init__(self, state):
        self.state = state


class InteractiveLoginCoordinator:
    def __init__(self):
        self.calls = []

    def decide(self, platform, crawl_id, interactive_allowed):
        return Decision("interactive")

    def run_interactive(self, platform, crawl_id, operation, *args, **kwargs):
        self.calls.append((platform, crawl_id))
        return operation(*args, **kwargs)


class BrowserProbeCoordinator(InteractiveLoginCoordinator):
    def decide(self, platform, crawl_id, interactive_allowed):
        return Decision("browser_probe" if interactive_allowed else "indeterminate")


class VerificationLoginProbe:
    def decide(self, platform, crawl_id, interactive_allowed):
        return Decision("verification_required")


class FakeProcessRunner:
    def __init__(self, results=None):
        self.results = results or {}
        self.commands = []

    def run(self, command, *, timeout_sec, crawl_id):
        self.commands.append((command, timeout_sec, crawl_id))
        result = self.results.get(command.platform)
        if isinstance(result, Exception):
            raise result
        return result or PlatformProcessResult(return_code=0)


class FakeEvidenceVerifier:
    def __init__(self, results=None):
        self.results = results or {}
        self.calls = []

    def verify(self, *, crawl_id, contract, platform, keywords, started_at):
        self.calls.append((crawl_id, contract.contract_id, platform, keywords, started_at))
        return self.results.get(
            platform,
            {"matched_count": 0, "persisted_count": 0, "linked_count": 0, "accepted_count": 0},
        )


class RecordingReportPublisher:
    def __init__(self):
        self.calls = []

    def publish(self, crawl_id):
        self.calls.append(crawl_id)


class RecordingAudit:
    def __init__(self):
        self.events = []

    def record(self, event, **fields):
        self.events.append((event, fields))


def _contract(platforms=("wb", "bili")):
    return QueryContract.from_components(
        original_query="Use Insight to crawl every platform and save a report",
        topic="McDonald's",
        topic_aliases=("MCD",),
        facets=("new product", "feedback"),
        platforms=platforms,
    )


def _executor(
    tmp_path,
    *,
    scheduler=None,
    runner=None,
    verifier=None,
    login_probe=None,
    report_publisher=None,
    audit=None,
    database_environment=None,
):
    store = CrawlJobStore(tmp_path / "jobs.sqlite3")
    executor = MindSpiderBackgroundExecutor(
        store,
        scheduler=scheduler or RecordingScheduler(),
        login_probe=login_probe or StaticLoginProbe(),
        process_runner=runner or FakeProcessRunner(),
        evidence_verifier=verifier or FakeEvidenceVerifier(),
        python_executable="python.exe",
        media_crawler_root=tmp_path / "MediaCrawler",
        report_publisher=report_publisher,
        audit=audit,
        database_environment=database_environment,
    )
    return store, executor


def test_start_queues_each_platform_and_returns_without_running_workers(tmp_path):
    scheduler = RecordingScheduler()
    store, executor = _executor(tmp_path, scheduler=scheduler)
    contract = _contract()
    store.create_crawl(contract, crawl_id="crawl-1")

    executor.start("crawl-1", contract, {"keywords": (), "timeout_sec": 300})

    assert len(scheduler.calls) == 2
    assert {args[2] for _, args in scheduler.calls} == {"wb", "bili"}
    assert store.get_crawl("crawl-1")["status"] == "queued"


def test_worker_builds_anchored_command_and_completes_only_with_verified_evidence(tmp_path):
    verifier = FakeEvidenceVerifier(
        {"wb": {"matched_count": 3, "persisted_count": 2, "linked_count": 2, "accepted_count": 2}}
    )
    runner = FakeProcessRunner()
    store, executor = _executor(tmp_path, runner=runner, verifier=verifier)
    contract = _contract(("wb",))
    store.create_crawl(contract, crawl_id="crawl-1")

    executor.run_platform("crawl-1", contract, "wb", {"keywords": (), "timeout_sec": 300})

    row = store.get_crawl("crawl-1")["platforms"][0]
    assert row["state"] == "completed"
    assert row["accepted_count"] == 2
    command = runner.commands[0][0]
    assert command.keywords == (
        "McDonald's",
        "McDonald's new product",
        "McDonald's feedback",
        "MCD",
    )
    assert all("Insight" not in keyword and "report" not in keyword for keyword in command.keywords)
    assert row["fetch_state"] == "completed"
    assert row["fetch_source"] == "api"
    assert command.get_media is False


def test_zero_verified_evidence_is_empty_even_when_process_exits_zero(tmp_path):
    store, executor = _executor(tmp_path)
    contract = _contract(("wb",))
    store.create_crawl(contract, crawl_id="crawl-1")

    executor.run_platform("crawl-1", contract, "wb", {"keywords": (), "timeout_sec": 300})

    snapshot = store.get_crawl("crawl-1")
    assert snapshot["status"] == "empty"
    assert snapshot["platforms"][0]["state"] == "empty"
    assert snapshot["platforms"][0]["fetch_state"] == "empty"
    assert snapshot["platforms"][0]["response_class"] == "PLATFORM_BUSINESS_EMPTY"


def test_platform_process_failure_does_not_change_other_platform_state(tmp_path):
    runner = FakeProcessRunner({"wb": PlatformProcessResult(return_code=7, error="failed")})
    store, executor = _executor(tmp_path, runner=runner)
    contract = _contract()
    store.create_crawl(contract, crawl_id="crawl-1")

    executor.run_platform("crawl-1", contract, "wb", {"keywords": (), "timeout_sec": 300})

    rows = {row["platform"]: row for row in store.get_crawl("crawl-1")["platforms"]}
    assert rows["wb"]["state"] == "failed"
    assert rows["wb"]["error_code"] == "CRAWLER_PROCESS_FAILED"
    assert rows["bili"]["state"] == "queued"


def test_worker_does_not_persist_sensitive_child_log_payload(tmp_path):
    payload = "cookie=session-secret token=bearer-secret raw_response=private-content"
    runner = FakeProcessRunner(
        {"wb": PlatformProcessResult(return_code=7, error=payload)}
    )
    store, executor = _executor(tmp_path, runner=runner)
    contract = _contract(("wb",))
    store.create_crawl(contract, crawl_id="crawl-1")

    executor.run_platform("crawl-1", contract, "wb", {"keywords": ()})

    row = store.get_crawl("crawl-1")["platforms"][0]
    assert row["error_message"] == "MindSpider process failed"
    assert "session-secret" not in row["error_message"]
    assert "bearer-secret" not in row["error_message"]
    assert "private-content" not in row["error_message"]


def test_unstructured_process_log_cannot_supply_verification_classification(tmp_path):
    runner = FakeProcessRunner(
        {"wb": PlatformProcessResult(return_code=7, error="Verification required by Xiaohongshu")}
    )
    store, executor = _executor(tmp_path, runner=runner)
    contract = _contract(("wb",))
    store.create_crawl(contract, crawl_id="crawl-1")

    executor.run_platform("crawl-1", contract, "wb", {"keywords": (), "timeout_sec": 30})

    row = store.get_crawl("crawl-1")["platforms"][0]
    assert row["state"] == "failed"
    assert row["fetch_state"] == "failed"
    assert row["response_class"] == "CRAWLER_PROCESS_FAILED"
    assert row["error_message"] == "MindSpider process failed"
    assert row["verification_required"] == 0


def test_platform_timeout_is_terminal_for_only_that_platform(tmp_path):
    runner = FakeProcessRunner({"wb": subprocess.TimeoutExpired(["crawler"], 30)})
    store, executor = _executor(tmp_path, runner=runner)
    contract = _contract()
    store.create_crawl(contract, crawl_id="crawl-1")

    executor.run_platform("crawl-1", contract, "wb", {"keywords": (), "timeout_sec": 30})

    rows = {row["platform"]: row for row in store.get_crawl("crawl-1")["platforms"]}
    assert rows["wb"]["state"] == "timed_out"
    assert rows["wb"]["error_code"] == "PLATFORM_TIMEOUT"
    assert rows["bili"]["state"] == "queued"


def test_interactive_login_runs_the_platform_process_inside_serialized_coordinator(tmp_path):
    coordinator = InteractiveLoginCoordinator()
    runner = FakeProcessRunner()
    store, executor = _executor(tmp_path, runner=runner, login_probe=coordinator)
    contract = _contract(("wb",))
    store.create_crawl(contract, crawl_id="crawl-1")

    executor.run_platform(
        "crawl-1",
        contract,
        "wb",
        {"keywords": (), "timeout_sec": 300, "allow_interactive_login": True},
    )

    assert coordinator.calls == [("wb", "crawl-1")]
    assert len(runner.commands) == 1
    assert store.get_crawl("crawl-1")["platforms"][0]["state"] == "empty"


def test_indeterminate_preflight_delegates_to_real_browser_probe_only_with_opt_in(tmp_path):
    coordinator = BrowserProbeCoordinator()
    runner = FakeProcessRunner()
    store, executor = _executor(tmp_path, runner=runner, login_probe=coordinator)
    contract = _contract(("wb",))
    store.create_crawl(contract, crawl_id="crawl-1")

    executor.run_platform(
        "crawl-1",
        contract,
        "wb",
        {
            "keywords": (),
            "timeout_sec": 300,
            "allow_interactive_login": True,
            "headless": False,
            "get_comments": False,
            "max_notes_per_platform": 1,
        },
    )

    assert coordinator.calls == [("wb", "crawl-1")]
    assert len(runner.commands) == 1
    command = runner.commands[0][0]
    assert command.allow_interactive_login is True
    assert command.headless is False
    assert command.get_comments is False
    assert command.max_notes == 1
    assert store.get_crawl("crawl-1")["platforms"][0]["state"] == "empty"


def test_indeterminate_preflight_never_starts_browser_without_opt_in(tmp_path):
    coordinator = BrowserProbeCoordinator()
    runner = FakeProcessRunner()
    store, executor = _executor(tmp_path, runner=runner, login_probe=coordinator)
    contract = _contract(("wb",))
    store.create_crawl(contract, crawl_id="crawl-1")

    executor.run_platform(
        "crawl-1",
        contract,
        "wb",
        {"keywords": (), "timeout_sec": 300, "allow_interactive_login": False},
    )

    row = store.get_crawl("crawl-1")["platforms"][0]
    assert runner.commands == []
    assert row["state"] == "failed"
    assert row["error_code"] == "LOGIN_INDETERMINATE"


def test_worker_passes_only_configured_database_environment_to_command(tmp_path):
    runner = FakeProcessRunner()
    database_environment = {
        "MINDSPIDER_DB_HOST": "db.internal",
        "MINDSPIDER_DB_USER": "crawler",
        "MINDSPIDER_DB_PASSWORD": "top-secret",
        "MINDSPIDER_DB_NAME": "BettaFishDB",
        "MINDSPIDER_DB_PORT": "3306",
    }
    store, executor = _executor(
        tmp_path,
        runner=runner,
        database_environment=database_environment,
    )
    contract = _contract(("wb",))
    store.create_crawl(contract, crawl_id="crawl-1")

    executor.run_platform("crawl-1", contract, "wb", {"keywords": ()})

    command = runner.commands[0][0]
    assert command.database_environment == database_environment
    assert "top-secret" not in " ".join(command.argv())


def test_last_terminal_platform_publishes_report_once_when_evidence_exists(tmp_path):
    publisher = RecordingReportPublisher()
    verifier = FakeEvidenceVerifier(
        {"wb": {"matched_count": 1, "linked_count": 1, "accepted_count": 1}}
    )
    store, executor = _executor(
        tmp_path, verifier=verifier, report_publisher=publisher
    )
    contract = _contract()
    store.create_crawl(contract, crawl_id="crawl-1")

    executor.run_platform("crawl-1", contract, "wb", {"keywords": ()})
    assert publisher.calls == []
    executor.run_platform("crawl-1", contract, "bili", {"keywords": ()})

    assert publisher.calls == ["crawl-1"]


def test_terminal_empty_crawl_does_not_publish_report(tmp_path):
    publisher = RecordingReportPublisher()
    store, executor = _executor(tmp_path, report_publisher=publisher)
    contract = _contract(("wb",))
    store.create_crawl(contract, crawl_id="crawl-1")

    executor.run_platform("crawl-1", contract, "wb", {"keywords": ()})

    assert publisher.calls == []


def test_worker_audits_login_decision_and_evidence_verification(tmp_path):
    audit = RecordingAudit()
    verifier = FakeEvidenceVerifier(
        {"wb": {"linked_count": 3, "accepted_count": 2, "rejected_count": 1}}
    )
    store, executor = _executor(tmp_path, verifier=verifier, audit=audit)
    contract = _contract(("wb",))
    store.create_crawl(contract, crawl_id="crawl-1", job_id="job-1")

    executor.run_platform("crawl-1", contract, "wb", {"keywords": ()})

    assert audit.events == [
        (
            "login_probed",
            {
                "crawl_id": "crawl-1",
                "contract_id": contract.contract_id,
                "platform": "wb",
                "result": "authenticated",
            },
        ),
        (
            "evidence_linked",
            {
                "crawl_id": "crawl-1",
                "contract_id": contract.contract_id,
                "platform": "wb",
                "linked_count": 3,
                "accepted_count": 2,
                "rejected_count": 1,
            },
        ),
    ]


@pytest.mark.parametrize(
    ("platform", "outcome", "expected_state"),
    [
        (
            "xhs",
            {
                "version": 1,
                "login_state": "verification_required",
                "fetch_state": "verification_required",
                "fetch_source": "browser",
                "response_class": "PLATFORM_VERIFICATION_REQUIRED",
                "error_code": "PLATFORM_VERIFICATION_REQUIRED",
                "probe_reason": "verification_required",
            },
            "verification_required",
        ),
        (
            "wb",
            {
                "version": 1,
                "login_state": "authenticated",
                "fetch_state": "rate_limited",
                "fetch_source": "api",
                "response_class": "PLATFORM_RATE_LIMITED",
                "error_code": "PLATFORM_RATE_LIMITED",
                "probe_reason": "rate_limited",
            },
            "rate_limited",
        ),
        (
            "dy",
            {
                "version": 1,
                "login_state": "authenticated",
                "fetch_state": "failed",
                "fetch_source": "api",
                "response_class": "PLATFORM_SCHEMA_CHANGED",
                "error_code": "PLATFORM_SCHEMA_CHANGED",
                "probe_reason": "schema_changed",
            },
            "failed",
        ),
        (
            "dy",
            {
                "version": 1,
                "login_state": "authenticated",
                "fetch_state": "failed",
                "fetch_source": "browser",
                "response_class": "PLATFORM_API_SOFT_BLOCK",
                "error_code": "PLATFORM_API_SOFT_BLOCK",
                "probe_reason": "api_browser_disagreement",
            },
            "failed",
        ),
    ],
)
def test_worker_persists_structured_child_outcome_without_changing_sibling(
    tmp_path, platform, outcome, expected_state
):
    runner = FakeProcessRunner(
        {platform: PlatformProcessResult(return_code=4, outcome=outcome)}
    )
    store, executor = _executor(tmp_path, runner=runner)
    contract = _contract((platform, "bili"))
    store.create_crawl(contract, crawl_id="crawl-1")

    executor.run_platform("crawl-1", contract, platform, {"keywords": ()})

    rows = {row["platform"]: row for row in store.get_crawl("crawl-1")["platforms"]}
    row = rows[platform]
    assert row["state"] == expected_state
    assert row["login_state"] == outcome["login_state"]
    assert row["fetch_state"] == outcome["fetch_state"]
    assert row["fetch_source"] == outcome["fetch_source"]
    assert row["response_class"] == outcome["response_class"]
    assert row["error_code"] == outcome["error_code"]
    assert row["probe_reason"] == outcome["probe_reason"]
    assert row["verification_required"] == int(
        outcome["fetch_state"] == "verification_required"
    )
    assert rows["bili"]["state"] == "queued"


def test_explicit_empty_child_outcome_creates_no_evidence(tmp_path):
    outcome = {
        "version": 1,
        "login_state": "authenticated",
        "fetch_state": "empty",
        "fetch_source": "browser",
        "response_class": "PLATFORM_BUSINESS_EMPTY",
        "error_code": None,
        "probe_reason": "api_browser_both_empty",
    }
    runner = FakeProcessRunner(
        {"wb": PlatformProcessResult(return_code=0, outcome=outcome)}
    )
    verifier = FakeEvidenceVerifier()
    store, executor = _executor(tmp_path, runner=runner, verifier=verifier)
    contract = _contract(("wb",))
    store.create_crawl(contract, crawl_id="crawl-1")

    executor.run_platform("crawl-1", contract, "wb", {"keywords": ()})

    row = store.get_crawl("crawl-1")["platforms"][0]
    assert row["state"] == "empty"
    assert row["fetch_source"] == "browser"
    assert row["accepted_count"] == 0
    assert verifier.calls == []


def test_completed_child_outcome_still_verifies_run_evidence(tmp_path):
    outcome = {
        "version": 1,
        "login_state": "authenticated",
        "fetch_state": "completed",
        "fetch_source": "api",
        "response_class": "success",
        "error_code": None,
        "probe_reason": "completed",
    }
    runner = FakeProcessRunner(
        {"wb": PlatformProcessResult(return_code=0, outcome=outcome)}
    )
    verifier = FakeEvidenceVerifier(
        {"wb": {"linked_count": 1, "accepted_count": 1}}
    )
    store, executor = _executor(tmp_path, runner=runner, verifier=verifier)
    contract = _contract(("wb",))
    store.create_crawl(contract, crawl_id="crawl-1")

    executor.run_platform("crawl-1", contract, "wb", {"keywords": ()})

    row = store.get_crawl("crawl-1")["platforms"][0]
    assert row["state"] == "completed"
    assert row["accepted_count"] == 1
    assert len(verifier.calls) == 1


def test_delegated_login_enters_crawling_before_structured_terminal_outcome(tmp_path):
    outcome = {
        "version": 1,
        "login_state": "authenticated",
        "fetch_state": "empty",
        "fetch_source": "browser",
        "response_class": "PLATFORM_BUSINESS_EMPTY",
        "error_code": None,
        "probe_reason": "api_browser_both_empty",
    }
    coordinator = InteractiveLoginCoordinator()
    runner = FakeProcessRunner(
        {"wb": PlatformProcessResult(return_code=0, outcome=outcome)}
    )
    verifier = FakeEvidenceVerifier()
    store, executor = _executor(
        tmp_path,
        runner=runner,
        verifier=verifier,
        login_probe=coordinator,
    )
    contract = _contract(("wb",))
    store.create_crawl(contract, crawl_id="crawl-1")

    executor.run_platform(
        "crawl-1",
        contract,
        "wb",
        {"keywords": (), "allow_interactive_login": True},
    )

    row = store.get_crawl("crawl-1")["platforms"][0]
    assert row["state"] == "empty"
    assert row["login_state"] == "authenticated"
    assert verifier.calls == []


def test_delegated_login_preserves_structured_verification_terminal(tmp_path):
    outcome = {
        "version": 1,
        "login_state": "verification_required",
        "fetch_state": "verification_required",
        "fetch_source": "browser",
        "response_class": "PLATFORM_VERIFICATION_REQUIRED",
        "error_code": "PLATFORM_VERIFICATION_REQUIRED",
        "probe_reason": "verification_required",
    }
    coordinator = InteractiveLoginCoordinator()
    runner = FakeProcessRunner(
        {"xhs": PlatformProcessResult(return_code=4, outcome=outcome)}
    )
    store, executor = _executor(
        tmp_path, runner=runner, login_probe=coordinator
    )
    contract = _contract(("xhs",))
    store.create_crawl(contract, crawl_id="crawl-1")

    executor.run_platform(
        "crawl-1",
        contract,
        "xhs",
        {"keywords": (), "allow_interactive_login": True},
    )

    row = store.get_crawl("crawl-1")["platforms"][0]
    assert row["state"] == "verification_required"
    assert row["login_state"] == "verification_required"
    assert row["verification_required"] == 1


def test_preflight_verification_is_not_downgraded_to_indeterminate(tmp_path):
    runner = FakeProcessRunner()
    store, executor = _executor(
        tmp_path, runner=runner, login_probe=VerificationLoginProbe()
    )
    contract = _contract(("xhs",))
    store.create_crawl(contract, crawl_id="crawl-1")

    executor.run_platform("crawl-1", contract, "xhs", {"keywords": ()})

    row = store.get_crawl("crawl-1")["platforms"][0]
    assert runner.commands == []
    assert row["state"] == "verification_required"
    assert row["login_state"] == "verification_required"
    assert row["fetch_state"] == "verification_required"
    assert row["error_code"] == "PLATFORM_VERIFICATION_REQUIRED"
