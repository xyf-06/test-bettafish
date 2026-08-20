import json
from pathlib import Path

import scripts

from scripts.run_five_platform_acceptance import run_acceptance


PLATFORMS = ("wb", "zhihu", "bili", "xhs", "dy")


class FakeClock:
    def __init__(self):
        self.value = 100.0

    def __call__(self):
        return self.value

    def sleep(self, seconds):
        self.value += seconds


class FakeService:
    def __init__(self, *, terminal=True):
        self.terminal = terminal
        self.started = []
        self.evidence_queries = []
        self.cancelled = []

    def start_crawl(self, request):
        self.started.append(request)
        return {
            "job_id": "job-1",
            "crawl_id": "crawl-1",
            "contract_id": "a" * 64,
            "status": "queued",
            "platforms": list(PLATFORMS),
        }

    def get_crawl_status(self, request):
        state = "completed" if self.terminal else "crawling"
        return {
            "job_id": "job-1",
            "crawl_id": "crawl-1",
            "contract_id": "a" * 64,
            "status": "completed" if self.terminal else "running",
            "platforms": [
                {
                    "platform": platform,
                    "state": state,
                    "login_state": "authenticated",
                    "matched_count": 1,
                    "fetched_count": 1,
                    "persisted_count": 1,
                    "linked_count": 1,
                    "accepted_count": 1,
                    "rejected_count": 0,
                    "duplicate_count": 0,
                    "error_code": None,
                }
                for platform in PLATFORMS
            ],
        }

    def query_crawl_evidence(self, request):
        self.evidence_queries.append(request)
        platform = request["platform"]
        return {
            "crawl_id": request["crawl_id"],
            "items": [
                {
                    "evidence_id": f"evidence-{platform}-secret",
                    "crawl_id": "crawl-1",
                    "contract_id": "a" * 64,
                    "platform": platform,
                    "source_id": f"source-{platform}-secret",
                    "source_url": f"https://example.test/{platform}/private-path",
                    "database_verified": True,
                    "accepted": True,
                }
            ],
        }

    def cancel_job(self, request):
        self.cancelled.append(request)
        return {
            "crawl_id": request["crawl_id"],
            "cancellation_requested": True,
            "cleanup": {"terminated": [], "borrowed": [], "mismatched": [], "failed": []},
        }

    def verify_process_cleanup(self, request):
        return {
            "crawl_id": request["crawl_id"],
            "owned_count": len(PLATFORMS),
            "exited_count": len(PLATFORMS),
            "live_count": 0,
            "unverified_count": 0,
            "all_exited": True,
        }


class ClassifiedOutcomeService(FakeService):
    def get_crawl_status(self, request):
        classifications = (
            ("wb", "empty", "authenticated", "PLATFORM_BUSINESS_EMPTY"),
            (
                "zhihu",
                "verification_required",
                "verification_required",
                "PLATFORM_VERIFICATION_REQUIRED",
            ),
            ("bili", "failed", "unauthenticated", "PLATFORM_UNAUTHENTICATED"),
            ("xhs", "rate_limited", "authenticated", "PLATFORM_RATE_LIMITED"),
            ("dy", "failed", "authenticated", "PLATFORM_SCHEMA_CHANGED"),
        )
        return {
            "job_id": "job-1",
            "crawl_id": "crawl-1",
            "contract_id": "a" * 64,
            "status": "failed",
            "platforms": [
                {
                    "platform": platform,
                    "state": state,
                    "login_state": login_state,
                    "matched_count": 0,
                    "fetched_count": 0,
                    "persisted_count": 0,
                    "linked_count": 0,
                    "accepted_count": 0,
                    "rejected_count": 0,
                    "duplicate_count": 0,
                    "error_code": error_code,
                    "response_class": error_code,
                }
                for platform, state, login_state, error_code in classifications
            ],
        }


class LiveProcessService(FakeService):
    def verify_process_cleanup(self, request):
        result = super().verify_process_cleanup(request)
        result.update(exited_count=4, live_count=1, all_exited=False)
        return result


def test_scripts_import_resolves_to_repository_package():
    assert Path(scripts.__file__).resolve() == Path(__file__).parents[1] / "scripts" / "__init__.py"


def test_acceptance_uses_one_bounded_contract_and_current_crawl_evidence():
    service = FakeService()
    clock = FakeClock()

    result = run_acceptance(
        service,
        topic="人工智能",
        platform_timeout_sec=300,
        overall_timeout_sec=30,
        poll_interval_sec=1,
        monotonic=clock,
        sleep=clock.sleep,
    )

    request = service.started[0]
    assert request["query_contract"] == {
        "topic": "人工智能",
        "platforms": list(PLATFORMS),
    }
    assert request["max_notes_per_platform"] == 1
    assert request["timeout_sec"] == 300
    assert request["allow_interactive_login"] is True
    assert request["headless"] is False
    assert request["get_comments"] is False
    assert request["get_media"] is False
    assert request["login_type"] == "qrcode"
    assert service.evidence_queries == [
        {"crawl_id": "crawl-1", "platform": platform, "accepted": True, "limit": 2}
        for platform in PLATFORMS
    ]
    assert result["status"] == "completed"
    assert result["passed"] is True
    assert result["process_cleanup"]["all_exited"] is True
    assert all(item["passed"] for item in result["platforms"])
    assert all(item["database_verified"] for item in result["platforms"])

    serialized = json.dumps(result, ensure_ascii=False)
    assert "private-path" not in serialized
    assert "source-wb-secret" not in serialized
    assert "evidence-wb-secret" not in serialized


def test_acceptance_cancels_exact_crawl_when_overall_deadline_expires():
    service = FakeService(terminal=False)
    clock = FakeClock()

    result = run_acceptance(
        service,
        topic="人工智能",
        platform_timeout_sec=300,
        overall_timeout_sec=2,
        poll_interval_sec=1,
        monotonic=clock,
        sleep=clock.sleep,
    )

    assert service.cancelled == [{"crawl_id": "crawl-1"}]
    assert result["status"] == "timed_out"
    assert result["cleanup"] == {
        "terminated": [],
        "borrowed": [],
        "mismatched": [],
        "failed": [],
    }
    assert {item["result"] for item in result["platforms"]} == {"timed_out"}
    assert result["passed"] is False


def test_acceptance_serializes_each_terminal_platform_classification():
    service = ClassifiedOutcomeService()
    clock = FakeClock()

    result = run_acceptance(
        service,
        topic="人工智能",
        platform_timeout_sec=300,
        overall_timeout_sec=30,
        poll_interval_sec=1,
        monotonic=clock,
        sleep=clock.sleep,
    )

    assert service.cancelled == []
    assert {item["platform"]: item["result"] for item in result["platforms"]} == {
        "wb": "empty",
        "zhihu": "verification_required",
        "bili": "unauthenticated",
        "xhs": "rate_limited",
        "dy": "schema_changed",
    }
    assert result["process_cleanup"]["all_exited"] is True


def test_acceptance_fails_when_an_owned_process_is_still_alive():
    service = LiveProcessService()
    clock = FakeClock()

    result = run_acceptance(
        service,
        topic="人工智能",
        platform_timeout_sec=300,
        overall_timeout_sec=30,
        poll_interval_sec=1,
        monotonic=clock,
        sleep=clock.sleep,
    )

    assert all(item["passed"] for item in result["platforms"])
    assert result["process_cleanup"] == {
        "crawl_id": "crawl-1",
        "owned_count": 5,
        "exited_count": 4,
        "live_count": 1,
        "unverified_count": 0,
        "all_exited": False,
    }
    assert result["passed"] is False
