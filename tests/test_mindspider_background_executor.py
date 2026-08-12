import subprocess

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


def test_zero_verified_evidence_is_empty_even_when_process_exits_zero(tmp_path):
    store, executor = _executor(tmp_path)
    contract = _contract(("wb",))
    store.create_crawl(contract, crawl_id="crawl-1")

    executor.run_platform("crawl-1", contract, "wb", {"keywords": (), "timeout_sec": 300})

    snapshot = store.get_crawl("crawl-1")
    assert snapshot["status"] == "empty"
    assert snapshot["platforms"][0]["state"] == "empty"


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
