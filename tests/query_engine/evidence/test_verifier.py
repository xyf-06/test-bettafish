from QueryEngine.evidence.verifier import ClaimVerifier


def make_sample_records(evidence_factory, count, *, job_id="job_a", platforms=("weibo", "douban")):
    return [
        evidence_factory(
            evidence_id=f"ev_{index}",
            job_id=job_id,
            source_type="public_discussion",
            platform=platforms[index % len(platforms)],
            url=f"https://{platforms[index % len(platforms)]}.example/post/{index}",
            canonical_url=f"https://{platforms[index % len(platforms)]}.example/post/{index}",
            title=f"珍宝 sample {index}",
            content=f"王赫野《珍宝》 sample text {index}",
            content_hash=f"sha256:{index}",
            accessibility="full_text",
            author_type="natural_user",
            audience_class="general_public",
        )
        for index in range(count)
    ]


def make_claim(claim_factory, **overrides):
    values = {
        "job_id": "job_a",
        "category": "release_fact",
        "statement": "王赫野《珍宝》已经发布。",
        "evidence_ids": ["ev_1"],
        "metadata": {"named_entities": [], "numeric_values": [], "verbatim_quotes": {}},
    }
    values.update(overrides)
    return claim_factory(**values)


def test_claim_belonging_to_another_job_is_rejected(evidence_factory, claim_factory):
    evidence = [evidence_factory(evidence_id="ev_1", job_id="job_a", content="王赫野《珍宝》发布。")]
    claim = make_claim(claim_factory, job_id="job_b")

    verified = ClaimVerifier("job_a", topic_anchors=["珍宝"]).verify_one(claim, evidence)

    assert verified.status == "rejected"
    assert verified.reason == "claim belongs to another job"
    assert verified is not claim


def test_missing_evidence_ids_are_rejected(evidence_factory, claim_factory):
    evidence = [evidence_factory(evidence_id="ev_1", job_id="job_a", content="王赫野《珍宝》发布。")]
    claim = make_claim(claim_factory, evidence_ids=["ev_1", "ev_missing"])

    verified = ClaimVerifier("job_a", topic_anchors=["珍宝"]).verify_one(claim, evidence)

    assert verified.status == "rejected"
    assert verified.reason == "one or more evidence IDs are missing"


def test_cross_job_evidence_is_rejected(evidence_factory, claim_factory):
    evidence = [evidence_factory(evidence_id="ev_1", job_id="job_b", content="《珍宝》发布。")]
    claim = make_claim(claim_factory, evidence_ids=["ev_1"])

    verified = ClaimVerifier("job_a", topic_anchors=["珍宝"]).verify_one(claim, evidence)

    assert verified.status == "rejected"
    assert verified.reason == "evidence belongs to another job"


def test_unavailable_evidence_is_rejected(evidence_factory, claim_factory):
    evidence = [
        evidence_factory(
            evidence_id="ev_1",
            job_id="job_a",
            content="王赫野《珍宝》发布。",
            accessibility="unavailable",
        )
    ]
    claim = make_claim(claim_factory, evidence_ids=["ev_1"])

    verified = ClaimVerifier("job_a", topic_anchors=["珍宝"]).verify_one(claim, evidence)

    assert verified.status == "rejected"
    assert verified.reason == "unavailable evidence cannot support a claim"


def test_evidence_without_query_anchor_is_rejected_as_cross_topic(evidence_factory, claim_factory):
    evidence = [evidence_factory(evidence_id="ev_1", job_id="job_a", content="另一位歌手发布了无关专辑。")]
    claim = make_claim(claim_factory, statement="另一位歌手发布了无关专辑。")

    verified = ClaimVerifier("job_a", topic_anchors=["王赫野", "珍宝"]).verify_one(claim, evidence)

    assert verified.status == "rejected"
    assert verified.reason == "evidence does not contain a query topic anchor"


def test_quote_number_and_entity_must_exist_verbatim(evidence_factory, claim_factory):
    evidence = [evidence_factory(evidence_id="ev_1", job_id="job_a", content="王赫野发布专辑《珍宝》。")]
    claim = make_claim(
        claim_factory,
        statement="某公司称销量达到 100 万。",
        evidence_ids=["ev_1"],
        metadata={
            "verbatim_quotes": {"ev_1": "销量达到 100 万"},
            "numeric_values": ["100"],
            "named_entities": ["某公司"],
        },
    )

    verified = ClaimVerifier("job_a", topic_anchors=["珍宝"]).verify_one(claim, evidence)

    assert verified.status == "rejected"
    assert "verbatim quote not found" in verified.reason


def test_named_entities_must_exist_in_selected_evidence(evidence_factory, claim_factory):
    evidence = [evidence_factory(evidence_id="ev_1", job_id="job_a", content="王赫野《珍宝》发行。")]
    claim = make_claim(
        claim_factory,
        evidence_ids=["ev_1"],
        metadata={"verbatim_quotes": {}, "numeric_values": [], "named_entities": ["某公司"]},
    )

    verified = ClaimVerifier("job_a", topic_anchors=["珍宝"]).verify_one(claim, evidence)

    assert verified.status == "rejected"
    assert "named entity not found" in verified.reason


def test_numeric_values_must_exist_in_selected_evidence(evidence_factory, claim_factory):
    evidence = [evidence_factory(evidence_id="ev_1", job_id="job_a", content="王赫野《珍宝》发行。")]
    claim = make_claim(
        claim_factory,
        evidence_ids=["ev_1"],
        metadata={"verbatim_quotes": {}, "numeric_values": ["100"], "named_entities": []},
    )

    verified = ClaimVerifier("job_a", topic_anchors=["珍宝"]).verify_one(claim, evidence)

    assert verified.status == "rejected"
    assert "numeric value not found" in verified.reason


def test_qualitative_reaction_requires_twenty_samples_and_two_platforms(evidence_factory, claim_factory):
    nineteen = make_sample_records(evidence_factory, 19, platforms=("weibo",))
    claim = make_claim(
        claim_factory,
        category="public_reaction",
        evidence_ids=[item.evidence_id for item in nineteen],
        metadata={"sample_ids": [item.evidence_id for item in nineteen]},
    )

    insufficient = ClaimVerifier("job_a", topic_anchors=["珍宝"]).verify_one(claim, nineteen)

    assert insufficient.status == "insufficient"
    assert insufficient.reason == "public reaction requires 20 deduplicated samples across 2 platforms"
    assert insufficient.metadata["sample_size"] == 19
    assert insufficient.metadata["platforms"] == ["weibo"]


def test_public_reaction_accepts_exactly_twenty_samples_across_two_platforms(evidence_factory, claim_factory):
    records = make_sample_records(evidence_factory, 20)
    excluded = [
        evidence_factory(
            evidence_id="ev_fan",
            job_id="job_a",
            source_type="public_discussion",
            platform="weibo",
            content="王赫野《珍宝》粉丝打榜。",
            content_hash="sha256:fan",
            accessibility="full_text",
            author_type="unknown",
            audience_class="fan",
        ),
        evidence_factory(
            evidence_id="ev_marketing",
            job_id="job_a",
            source_type="public_discussion",
            platform="douban",
            content="王赫野《珍宝》官方预售。",
            content_hash="sha256:marketing",
            accessibility="full_text",
            author_type="marketing",
            audience_class="marketing",
        ),
        evidence_factory(
            evidence_id="ev_unknown",
            job_id="job_a",
            source_type="public_discussion",
            platform="zhihu",
            content="王赫野《珍宝》短评。",
            content_hash="sha256:unknown",
            accessibility="full_text",
            author_type="unknown",
            audience_class="unknown",
        ),
    ]
    claim = make_claim(
        claim_factory,
        category="public_reaction",
        evidence_ids=[item.evidence_id for item in records + excluded],
        metadata={
            "sample_ids": [item.evidence_id for item in records + excluded],
            "named_entities": ["珍宝"],
            "numeric_values": [],
            "verbatim_quotes": {},
            "audit_context": "keep me",
        },
    )

    verified = ClaimVerifier("job_a", topic_anchors=["珍宝"]).verify_one(claim, records + excluded)

    assert verified.status == "verified"
    assert verified.reason == "all deterministic evidence rules passed"
    assert verified.metadata["sample_size"] == 20
    assert verified.metadata["sample_ids"] == [item.evidence_id for item in records]
    assert verified.metadata["platforms"] == ["douban", "weibo"]
    assert verified.metadata["named_entities"] == ["珍宝"]
    assert verified.metadata["audit_context"] == "keep me"


def test_blank_platform_does_not_satisfy_public_reaction_platform_diversity(evidence_factory, claim_factory):
    records = make_sample_records(evidence_factory, 20, platforms=("weibo",))
    records[-1] = evidence_factory(
        evidence_id="ev_blank_platform",
        job_id="job_a",
        source_type="public_discussion",
        platform="",
        url="https://unknown.example/post/1",
        canonical_url="https://unknown.example/post/1",
        title="珍宝 blank platform",
        content="王赫野《珍宝》 blank platform sample",
        content_hash="sha256:blank-platform",
        accessibility="full_text",
        author_type="natural_user",
        audience_class="general_public",
    )
    claim = make_claim(
        claim_factory,
        category="public_reaction",
        evidence_ids=[item.evidence_id for item in records],
        metadata={"sample_ids": [item.evidence_id for item in records]},
    )

    insufficient = ClaimVerifier("job_a", topic_anchors=["珍宝"]).verify_one(claim, records)

    assert insufficient.status == "insufficient"
    assert insufficient.metadata["sample_size"] == 20
    assert insufficient.metadata["platforms"] == ["weibo"]


def test_sentiment_percentages_require_fifty_stored_texts(evidence_factory, claim_factory):
    records = make_sample_records(evidence_factory, 49)
    labels = {item.evidence_id: "positive" for item in records}
    claim = make_claim(
        claim_factory,
        category="sentiment_percentage",
        evidence_ids=list(labels),
        metadata={"sample_ids": list(labels), "sentiment_labels": labels},
    )

    insufficient = ClaimVerifier("job_a", topic_anchors=["珍宝"]).verify_one(claim, records)

    assert insufficient.status == "insufficient"
    assert insufficient.reason == "sentiment percentage requires 50 deduplicated samples across 2 platforms"
    assert insufficient.metadata["sample_size"] == 49


def test_sentiment_percentages_are_recomputed_for_exactly_fifty_samples(evidence_factory, claim_factory):
    records = make_sample_records(evidence_factory, 50)
    labels = {
        **{item.evidence_id: "positive" for item in records[:20]},
        **{item.evidence_id: "neutral" for item in records[20:40]},
        **{item.evidence_id: "negative" for item in records[40:]},
        "ev_not_selected": "positive",
    }
    claim = make_claim(
        claim_factory,
        category="sentiment_percentage",
        evidence_ids=[item.evidence_id for item in records],
        metadata={
            "sample_ids": [item.evidence_id for item in records],
            "sentiment_labels": labels,
            "named_entities": ["珍宝"],
            "numeric_values": [],
            "verbatim_quotes": {},
            "audit_context": "keep me",
        },
    )

    verified = ClaimVerifier("job_a", topic_anchors=["珍宝"]).verify_one(claim, records)

    assert verified.status == "verified"
    assert verified.metadata["sample_size"] == 50
    assert verified.metadata["platforms"] == ["douban", "weibo"]
    assert verified.metadata["counts"] == {"positive": 20, "neutral": 20, "negative": 10}
    assert verified.metadata["percentages"] == {"positive": 40.0, "neutral": 40.0, "negative": 20.0}
    assert "ev_not_selected" not in verified.metadata["sentiment_labels"]
    assert verified.metadata["named_entities"] == ["珍宝"]
    assert verified.metadata["audit_context"] == "keep me"
    assert verified.statement == "在 50 条可审计样本中，正向 20 条（40.0%）、中性 20 条（40.0%）、负向 10 条（20.0%）。"


def test_sentiment_percentages_require_valid_labels_for_every_filtered_sample(evidence_factory, claim_factory):
    records = make_sample_records(evidence_factory, 50)
    labels = {item.evidence_id: "positive" for item in records[:49]}
    labels[records[49].evidence_id] = "mixed"
    claim = make_claim(
        claim_factory,
        category="sentiment_percentage",
        evidence_ids=[item.evidence_id for item in records],
        metadata={"sample_ids": [item.evidence_id for item in records], "sentiment_labels": labels},
    )

    insufficient = ClaimVerifier("job_a", topic_anchors=["珍宝"]).verify_one(claim, records)

    assert insufficient.status == "insufficient"
    assert insufficient.reason == "sentiment percentage requires valid labels for filtered samples"


def test_tracklist_and_credits_require_full_official_text(evidence_factory, claim_factory):
    media = evidence_factory(
        evidence_id="ev_1",
        job_id="job_a",
        source_type="media",
        content="王赫野《珍宝》曲目表。",
        accessibility="full_text",
    )
    official = evidence_factory(
        evidence_id="ev_2",
        job_id="job_a",
        source_type="official",
        content="王赫野《珍宝》曲目表。",
        accessibility="full_text",
    )

    verifier = ClaimVerifier("job_a", topic_anchors=["珍宝"])

    tracklist_insufficient = verifier.verify_one(
        make_claim(claim_factory, category="tracklist", evidence_ids=["ev_1"]), [media]
    )
    credits_insufficient = verifier.verify_one(
        make_claim(claim_factory, category="credits", evidence_ids=["ev_1"]), [media]
    )
    tracklist_verified = verifier.verify_one(
        make_claim(claim_factory, category="tracklist", evidence_ids=["ev_2"]), [official]
    )
    credits_verified = verifier.verify_one(
        make_claim(claim_factory, category="credits", evidence_ids=["ev_2"]), [official]
    )

    assert tracklist_insufficient.status == "insufficient"
    assert tracklist_insufficient.reason == "tracklist and credits require full official text"
    assert credits_insufficient.status == "insufficient"
    assert credits_insufficient.reason == "tracklist and credits require full official text"
    assert tracklist_verified.status == "verified"
    assert credits_verified.status == "verified"


def test_release_fact_requires_official_or_two_independent_media_hosts(evidence_factory, claim_factory):
    one_media = evidence_factory(
        evidence_id="ev_1",
        job_id="job_a",
        source_type="media",
        canonical_url="https://media-a.example/story/1",
        content="王赫野《珍宝》发布。",
    )
    same_host = evidence_factory(
        evidence_id="ev_2",
        job_id="job_a",
        source_type="media",
        canonical_url="https://media-a.example/story/2",
        content="王赫野《珍宝》发布。",
    )
    other_host = evidence_factory(
        evidence_id="ev_3",
        job_id="job_a",
        source_type="media",
        canonical_url="https://media-b.example/story/1",
        content="王赫野《珍宝》发布。",
    )
    official = evidence_factory(
        evidence_id="ev_4",
        job_id="job_a",
        source_type="official",
        content="王赫野《珍宝》发布。",
        accessibility="snippet_only",
    )

    verifier = ClaimVerifier("job_a", topic_anchors=["珍宝"])

    insufficient = verifier.verify_one(
        make_claim(claim_factory, category="release_fact", evidence_ids=["ev_1", "ev_2"]),
        [one_media, same_host],
    )
    media_verified = verifier.verify_one(
        make_claim(claim_factory, category="release_fact", evidence_ids=["ev_1", "ev_3"]),
        [one_media, other_host],
    )
    official_verified = verifier.verify_one(
        make_claim(claim_factory, category="release_fact", evidence_ids=["ev_4"]),
        [official],
    )

    assert insufficient.status == "insufficient"
    assert insufficient.reason == "release fact requires one official source or two independent media sources"
    assert media_verified.status == "verified"
    assert official_verified.status == "verified"


def test_topic_anchors_are_derived_from_query():
    verifier = ClaimVerifier("job_a", query='王赫野新专辑《珍宝》 "Live2026"')

    assert {"王赫野", "珍宝", "Live2026"}.issubset(set(verifier.topic_anchors))


def test_topic_anchor_alphanumeric_identifiers_do_not_include_hyphen_or_underscore():
    verifier = ClaimVerifier("job_a", query="Live-2026 id_7 A1")

    assert "Live-2026" not in verifier.topic_anchors
    assert "id_7" not in verifier.topic_anchors
    assert {"Live", "2026", "id", "A1"}.issubset(set(verifier.topic_anchors))

