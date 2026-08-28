from QueryEngine.evidence.normalizer import EvidenceNormalizer
from QueryEngine.utils.text_processing import format_search_results_for_prompt


def test_prompt_format_keeps_source_provenance_as_dicts():
    formatted = format_search_results_for_prompt([
        {
            "evidence_id": "ev_1",
            "title": "Album page",
            "url": "https://music.example/album/1",
            "published_at": "2026-08-01",
            "platform": "music_example",
            "accessibility": "full_text",
            "content": "Release information",
        }
    ], max_length=100)

    assert formatted == [{
        "evidence_id": "ev_1",
        "title": "Album page",
        "url": "https://music.example/album/1",
        "published_at": "2026-08-01",
        "platform": "music_example",
        "accessibility": "full_text",
        "content": "Release information",
    }]


def test_prompt_format_skips_empty_content_and_preserves_published_date():
    formatted = format_search_results_for_prompt([
        {"content": "   ", "url": "https://example.test/empty"},
        {
            "title": "Published date only",
            "url": "https://example.test/post",
            "published_date": "2026-08-02",
            "content": "x" * 12,
        },
    ], max_length=10)

    assert formatted == [{
        "title": "Published date only",
        "url": "https://example.test/post",
        "published_date": "2026-08-02",
        "content": "x" * 10 + "...",
    }]


def test_prompt_format_skips_none_content():
    formatted = format_search_results_for_prompt([
        {"content": None, "url": "https://example.test/none"},
        {"content": "Real content", "url": "https://example.test/real"},
    ])

    assert formatted == [{
        "url": "https://example.test/real",
        "content": "Real content",
    }]


def test_normalizer_canonicalizes_deduplicates_and_preserves_provenance():
    normalizer = EvidenceNormalizer(job_id="job_a")

    records = normalizer.normalize_many([
        {
            "source_type": "media",
            "platform": "web",
            "url": "https://a.test/post?id=1&utm_source=x#section",
            "title": "A",
            "content": "Same   article\ntext",
            "accessibility": "full_text",
            "metadata": {"query": "album", "collector": "web_search", "score": 0.9},
        },
        {
            "source_type": "media",
            "platform": "web",
            "url": "https://a.test/post?id=1&utm_source=y",
            "title": "A copy",
            "content": "Same article text",
            "accessibility": "full_text",
        },
    ])

    assert len(records) == 1
    record = records[0]
    assert record.job_id == "job_a"
    assert record.canonical_url == "https://a.test/post?id=1"
    assert record.content == "Same article text"
    assert record.evidence_id.startswith("ev_")
    assert record.content_hash.startswith("sha256:")
    assert record.metadata == {"query": "album", "collector": "web_search", "score": 0.9}


def test_normalizer_skips_none_content():
    normalizer = EvidenceNormalizer(job_id="job_a")

    records = normalizer.normalize_many([
        {
            "source_type": "media",
            "url": "https://a.test/empty",
            "content": None,
        },
        {
            "source_type": "media",
            "url": "https://a.test/real",
            "content": "Real source text",
        },
    ])

    assert len(records) == 1
    assert records[0].url == "https://a.test/real"
    assert records[0].content == "Real source text"


def test_normalizer_classifies_discussion_conservatively():
    normalizer = EvidenceNormalizer(job_id="job_a")

    records = normalizer.normalize_many([
        {
            "source_type": "public_discussion",
            "url": "https://weibo.com/post/1",
            "content": "I listened to the album and the production feels very polished.",
            "accessibility": "full_text",
        },
        {
            "source_type": "public_discussion",
            "url": "https://weibo.com/post/2",
            "content": "Join the fan club and stream this now!",
            "accessibility": "full_text",
        },
        {
            "source_type": "official",
            "url": "https://music.apple.com/album/1",
            "content": "Official release details.",
            "accessibility": "full_text",
        },
    ])

    assert [(item.platform, item.audience_class, item.author_type) for item in records] == [
        ("weibo", "general_public", "natural_user"),
        ("weibo", "fan", "unknown"),
        ("apple_music", "not_applicable", "official"),
    ]


def test_normalizer_classifies_chinese_discussion_markers():
    normalizer = EvidenceNormalizer(job_id="job_a")

    records = normalizer.normalize_many([
        {
            "source_type": "public_discussion",
            "url": "https://weibo.com/post/marketing",
            "content": "官方发布新歌上线，预售购买通道已开启，转发抽奖。",
            "accessibility": "full_text",
        },
        {
            "source_type": "public_discussion",
            "url": "https://weibo.com/post/fan",
            "content": "粉丝后援会组织超话打榜和线下应援活动。",
            "accessibility": "full_text",
        },
    ])

    assert [(item.audience_class, item.author_type) for item in records] == [
        ("marketing", "marketing"),
        ("fan", "unknown"),
    ]


def test_normalizer_does_not_treat_generic_launch_discussion_as_marketing():
    normalizer = EvidenceNormalizer(job_id="job_a")

    records = normalizer.normalize_many([
        {
            "source_type": "public_discussion",
            "url": "https://weibo.com/post/listener",
            "content": "这张专辑终于上线了，我循环听了一天觉得制作很细腻。",
            "accessibility": "full_text",
        },
    ])

    assert (records[0].audience_class, records[0].author_type) == ("general_public", "natural_user")


def test_normalizer_does_not_match_official_inside_unofficial():
    normalizer = EvidenceNormalizer(job_id="job_a")

    records = normalizer.normalize_many([
        {
            "source_type": "public_discussion",
            "url": "https://weibo.com/post/unofficial",
            "content": "This is an unofficial listener discussion about the album production.",
            "accessibility": "full_text",
        },
    ])

    assert (records[0].audience_class, records[0].author_type) == ("general_public", "natural_user")


def test_normalizer_does_not_treat_standalone_official_reference_as_marketing():
    normalizer = EvidenceNormalizer(job_id="job_a")

    records = normalizer.normalize_many([
        {
            "source_type": "public_discussion",
            "url": "https://weibo.com/post/official-reference",
            "content": "I checked the official credits and liked the album production.",
            "accessibility": "full_text",
        },
    ])

    assert (records[0].audience_class, records[0].author_type) == ("general_public", "natural_user")


def test_normalizer_keeps_fan_post_that_mentions_official_release_as_fan():
    normalizer = EvidenceNormalizer(job_id="job_a")

    records = normalizer.normalize_many([
        {
            "source_type": "public_discussion",
            "url": "https://weibo.com/post/fan-official",
            "content": "粉丝后援会整理了 official release 信息并继续打榜。",
            "accessibility": "full_text",
        },
    ])

    assert (records[0].audience_class, records[0].author_type) == ("fan", "unknown")


def test_normalizer_marks_conflicting_fan_and_marketing_signals_unknown():
    normalizer = EvidenceNormalizer(job_id="job_a")

    records = normalizer.normalize_many([
        {
            "source_type": "public_discussion",
            "url": "https://weibo.com/post/official-fan-benefit",
            "content": "粉丝福利，官方预售购买通道开启。",
            "accessibility": "full_text",
        },
    ])

    assert [(record.audience_class, record.author_type) for record in records] == [
        ("unknown", "unknown"),
    ]


def test_canonicalize_url_preserves_non_tracking_query_parameters():
    normalizer = EvidenceNormalizer(job_id="job_a")

    canonical = normalizer.canonicalize_url(
        "https://example.test/post?album=1&spm=abc&from=share&utm_campaign=launch#comments"
    )

    assert canonical == "https://example.test/post?album=1"


def test_normalizer_marks_ambiguous_discussion_unknown_and_ids_are_job_scoped():
    row = {
        "source_type": "public_discussion",
        "url": "https://weibo.com/post/3",
        "content": "Too short",
        "accessibility": "full_text",
    }

    first = EvidenceNormalizer(job_id="job_a").normalize_many([row])[0]
    second = EvidenceNormalizer(job_id="job_b").normalize_many([row])[0]

    assert first.audience_class == "unknown"
    assert first.author_type == "unknown"
    assert first.evidence_id != second.evidence_id

