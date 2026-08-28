from QueryEngine.evidence.auditor import ReportAuditor
from QueryEngine.evidence.composer import ReportComposer


def test_composer_includes_only_verified_claims(evidence_factory, claim_factory):
    evidence = [evidence_factory(evidence_id="ev_1", title="官方专辑页")]
    verified = claim_factory(
        claim_id="cl_0001",
        category="release_fact",
        statement="《珍宝》已经发行。",
        status="verified",
        evidence_ids=["ev_1"],
    )
    rejected = claim_factory(
        claim_id="cl_0002",
        category="release_fact",
        statement="销量为一百万。",
        status="rejected",
        evidence_ids=["ev_1"],
    )

    report = ReportComposer().compose(
        "王赫野《珍宝》",
        [verified, rejected],
        evidence,
        "limited",
        ["公众样本不足"],
    )

    assert "- 《珍宝》已经发行。 [cl_0001]" in report
    assert "销量为一百万" not in report
    assert "- 证据限制：公众样本不足" in report
    assert "| ev_1 | article | example | 官方专辑页 |" in report


def test_no_verified_claims_produce_short_report_without_fact_bullets(evidence_factory):
    report = ReportComposer().compose(
        "query",
        [],
        [evidence_factory(evidence_id="ev_1")],
        "insufficient",
        ["未获得可验证事实"],
    )

    assert "# 证据不足报告" in report
    assert "查询：query" in report
    assert "证据数量：1" in report
    assert "未获得可验证事实" in report
    assert "无法形成总体结论" in report
    assert not any(line.startswith("- ") for line in report.splitlines())


def test_auditor_accepts_composer_output(evidence_factory, claim_factory):
    evidence = [evidence_factory(evidence_id="ev_1")]
    claim = claim_factory(
        claim_id="cl_0001",
        category="release_fact",
        statement="已验证事实。",
        status="verified",
        evidence_ids=["ev_1"],
    )
    report = ReportComposer().compose("query", [claim], evidence, "complete", [])

    result = ReportAuditor().audit(report, "query", [claim], evidence)

    assert result.passed is True
    assert result.issues == []


def test_auditor_rejects_added_fact_line(evidence_factory, claim_factory):
    evidence = [evidence_factory(evidence_id="ev_1")]
    claim = claim_factory(
        claim_id="cl_0001",
        statement="已验证事实。",
        status="verified",
        evidence_ids=["ev_1"],
    )
    report = "# 报告\n\n## 内容\n\n- 已验证事实。 [cl_0001]\n- 另有 100 万销量。 [cl_9999]\n\n## 来源\n"

    result = ReportAuditor().audit(report, "query", [claim], evidence)

    assert result.passed is False
    assert {item.code for item in result.issues} == {"unknown_claim_id"}


def test_auditor_rejects_altered_wording_under_valid_claim_id(evidence_factory, claim_factory):
    evidence = [evidence_factory(evidence_id="ev_1")]
    claim = claim_factory(
        claim_id="cl_0001",
        statement="已验证事实。",
        status="verified",
        evidence_ids=["ev_1"],
    )
    report = "# 报告\n\n## 内容\n\n- 已验证事实，并且销量很高。 [cl_0001]\n\n## 来源\n"

    result = ReportAuditor().audit(report, "query", [claim], evidence)

    assert result.passed is False
    assert {item.code for item in result.issues} == {"claim_text_changed"}


def test_auditor_rejects_missing_evidence(evidence_factory, claim_factory):
    evidence = [evidence_factory(evidence_id="ev_1")]
    claim = claim_factory(
        claim_id="cl_0001",
        statement="已验证事实。",
        status="verified",
        evidence_ids=["ev_missing"],
    )
    report = "# 报告\n\n## 内容\n\n- 已验证事实。 [cl_0001]\n\n## 来源\n"

    result = ReportAuditor().audit(report, "query", [claim], evidence)

    assert result.passed is False
    assert {item.code for item in result.issues} == {"missing_evidence"}


def test_auditor_rejects_cross_job_evidence(evidence_factory, claim_factory):
    evidence = [evidence_factory(evidence_id="ev_1", job_id="job_other")]
    claim = claim_factory(
        claim_id="cl_0001",
        job_id="job_123",
        statement="已验证事实。",
        status="verified",
        evidence_ids=["ev_1"],
    )
    report = "# 报告\n\n## 内容\n\n- 已验证事实。 [cl_0001]\n\n## 来源\n"

    result = ReportAuditor().audit(report, "query", [claim], evidence)

    assert result.passed is False
    assert {item.code for item in result.issues} == {"cross_job_evidence"}


def test_auditor_rejects_missing_verified_claim_line(evidence_factory, claim_factory):
    evidence = [evidence_factory(evidence_id="ev_1")]
    claim = claim_factory(
        claim_id="cl_0001",
        statement="已验证事实。",
        status="verified",
        evidence_ids=["ev_1"],
    )
    report = "# 报告\n\n## 内容\n\n## 来源\n"

    result = ReportAuditor().audit(report, "query", [claim], evidence)

    assert result.passed is False
    assert {item.code for item in result.issues} == {"missing_claim_line"}


def test_composer_renders_unknown_generic_categories_without_dropping_claims(
    evidence_factory, claim_factory
):
    evidence = [evidence_factory(evidence_id="ev_1")]
    claim = claim_factory(
        claim_id="cl_0001",
        category="regulatory_context",
        statement="已核验监管事实。",
        status="verified",
        evidence_ids=["ev_1"],
    )

    report = ReportComposer().compose("query", [claim], evidence, "limited", [])

    assert "## regulatory context" in report
    assert "- 已核验监管事实。 [cl_0001]" in report
    assert ReportAuditor().audit(report, "query", [claim], evidence).passed is True
