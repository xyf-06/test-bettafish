from QueryEngine.evidence.collectors import OfficialSourceCollector, WebSearchCollector
from QueryEngine.tools.search import SearchResult, TavilyResponse


class FakeAgency:
    def search_sources(self, query, max_results, include_domains):
        assert include_domains in (["music.example"], ["weibo.com"])
        if include_domains == ["weibo.com"]:
            return TavilyResponse(query=query, results=[SearchResult(
                title="Discussion", url="https://weibo.com/post/1",
                content="Public discussion", score=0.5,
            )])
        return TavilyResponse(query=query, results=[SearchResult(
            title="Official album", url="https://music.example/album/1",
            content="Search snippet", score=0.9, published_date="2026-08-01",
        )])

    def basic_search_news(self, query, max_results=7):
        return TavilyResponse(query=query, results=[SearchResult(
            title="Result", url="https://weibo.com/post/1", content="Public discussion", score=0.5,
        )])


class FakeResponse:
    status_code = 200
    text = "<html><body><main>Complete official text</main></body></html>"

    def raise_for_status(self):
        return None


class FakeSession:
    def __init__(self, response=None):
        self.response = response or FakeResponse()
        self.calls = []

    def get(self, url, timeout, headers, allow_redirects=None):
        self.calls.append((url, timeout, headers, allow_redirects))
        return self.response


def test_official_collector_fetches_allowlisted_full_text():
    session = FakeSession()
    collector = OfficialSourceCollector(FakeAgency(), ["music.example"], session=session)

    rows = collector.collect("album official", max_results=5)

    assert rows[0]["source_type"] == "official"
    assert rows[0]["accessibility"] == "full_text"
    assert rows[0]["content"] == "Complete official text"
    assert rows[0]["author_type"] == "official"
    assert rows[0]["metadata"] == {"query": "album official", "collector": "official_source", "score": 0.9}
    assert session.calls[0][1] == 20


def test_official_collector_uses_snippet_when_fetch_fails():
    class FailingSession:
        def get(self, url, timeout, headers, allow_redirects=None):
            raise RuntimeError("offline")

    rows = OfficialSourceCollector(FakeAgency(), ["music.example"], session=FailingSession()).collect("album", 5)

    assert rows[0]["content"] == "Search snippet"
    assert rows[0]["accessibility"] == "snippet_only"


def test_official_collector_skips_results_outside_allowed_domains():
    class MixedAgency:
        def search_sources(self, query, max_results, include_domains):
            assert include_domains == ["music.example"]
            return TavilyResponse(query=query, results=[
                SearchResult(
                    title="Unexpected mirror",
                    url="https://tracker.example/album/1",
                    content="Mirror snippet",
                    score=0.1,
                ),
                SearchResult(
                    title="Official album",
                    url="https://music.example/album/1",
                    content="Search snippet",
                    score=0.9,
                ),
            ])

    session = FakeSession()
    rows = OfficialSourceCollector(MixedAgency(), ["music.example"], session=session).collect("album", 5)

    assert len(rows) == 1
    assert rows[0]["url"] == "https://music.example/album/1"
    assert session.calls == [(
        "https://music.example/album/1",
        20,
        {"User-Agent": "BettaFish evidence collector"},
        False,
    )]


def test_official_collector_skips_invalid_urls_without_aborting_batch():
    class InvalidUrlAgency:
        def search_sources(self, query, max_results, include_domains):
            return TavilyResponse(query=query, results=[
                SearchResult(title="Missing URL", url=None, content="No URL", score=0.1),
                SearchResult(title="Malformed URL", url="https://[broken", content="Bad URL", score=0.1),
                SearchResult(
                    title="Official album",
                    url="https://music.example/album/1",
                    content="Search snippet",
                    score=0.9,
                ),
            ])

    rows = OfficialSourceCollector(InvalidUrlAgency(), ["music.example"], session=FakeSession()).collect("album", 5)

    assert len(rows) == 1
    assert rows[0]["url"] == "https://music.example/album/1"


def test_official_collector_discards_redirects_outside_allowed_domains():
    class RedirectResponse:
        text = "<html><body><main>Redirected mirror text</main></body></html>"
        url = "https://tracker.example/album/1"

        def raise_for_status(self):
            return None

    rows = OfficialSourceCollector(
        FakeAgency(), ["music.example"], session=FakeSession(RedirectResponse())
    ).collect("album", 5)

    assert rows == []


def test_official_collector_discards_redirect_location_outside_allowed_domains():
    class RedirectLocationResponse:
        text = "Redirecting"
        url = "https://music.example/album/1"
        status_code = 302
        headers = {"Location": "https://tracker.example/album/1"}

        def raise_for_status(self):
            return None

    rows = OfficialSourceCollector(
        FakeAgency(), ["music.example"], session=FakeSession(RedirectLocationResponse())
    ).collect("album", 5)

    assert rows == []


def test_official_collector_discards_off_domain_redirect_even_when_status_fails():
    class RedirectErrorResponse:
        text = "Not found"
        url = "https://tracker.example/album/1"

        def raise_for_status(self):
            raise RuntimeError("not found")

    rows = OfficialSourceCollector(
        FakeAgency(), ["music.example"], session=FakeSession(RedirectErrorResponse())
    ).collect("album", 5)

    assert rows == []


def test_web_search_collector_keeps_one_row_per_discovered_result():
    rows = WebSearchCollector(FakeAgency(), {"weibo.com": "weibo"}).collect_public_discussion("album", per_platform=2)

    assert len(rows) == 1
    assert rows[0]["source_type"] == "public_discussion"
    assert rows[0]["metadata"] == {"query": "album", "collector": "public_discussion", "score": 0.5}

