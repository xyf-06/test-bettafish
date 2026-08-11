# MindSpider Session Recognition and Realtime Collection Design

## Goal

Make Insight realtime prefetch accurately distinguish authentication, platform API failures,
empty searches, timeouts, and successful collection. Reuse the persisted MindSpider CDP
browser profile without treating an API parsing error as a request for a QR-code login.

## Scope

This change affects MindSpider's platform launcher and MediaCrawler startup paths, plus the
Insight prefetch result adapter. It does not read, copy, or modify the user's everyday Chrome
profile, stored cookies, existing reports, or database records.

## Design

### 1. Explicit Session Probe Result

Introduce a small result type with these statuses:

- `authenticated`: the persisted CDP profile passed the platform's authenticated endpoint check.
- `unauthenticated`: the platform explicitly reported an anonymous or expired session.
- `probe_error`: a network, signature, selector, or response-schema error prevented a reliable
  determination.

Platform startup must only open the interactive QR-code flow after `unauthenticated` and only
when interactive login is enabled. `probe_error` becomes a failed diagnostic result with the
original reason; it must never be silently converted into a QR-code login attempt. Existing
explicit cookie login remains supported and takes precedence when a platform cookie is configured.

The launcher will use profile-first wording when no explicit cookie is supplied. It must no longer
claim that it is launching QR-code login merely to reuse a cached profile.

### 2. Persisted Profile Boundary

Each platform continues to use its own persisted directory under
`MediaCrawler/browser_data/cdp_<platform>_user_data_dir`. This is the only browser profile the
crawler may reuse. It avoids Chrome's profile locking and cookie encryption boundary in the
user's everyday Chrome profile.

The session probe runs after CDP connection and platform landing-page navigation. It records the
profile directory, probe status, and diagnostic reason without logging cookie values.

### 3. Requested Collection Limits

The caller's `max_notes` is an actual content cap. A platform API may request its minimum page
size (10 or 20) but must retain and fetch comments for only the first remaining requested items.
The crawler must not mutate `CRAWLER_MAX_NOTES_COUNT` upward to its page size.

The prefetch configuration retains an explicit comment cap. Realtime calls can request a bounded
sample without accidentally collecting comments for an entire API page.

### 4. Process and Result Reporting

The Insight wrapper starts each platform process in a terminable process group. On timeout it
terminates the launcher, crawler, and browser descendants, waits for exit, and returns a
`timed_out` result. A normal process exit with no matching result is represented as
`completed_empty`, not as a successful evidence acquisition.

Per-platform result metadata contains `login_status`, `login_method`, `content_count`,
`comment_count`, `outcome`, and `error` where relevant. Counts are derived from records created
in the current run, not hard-coded zero values. Insight only treats a platform as evidence-bearing
when `content_count` is positive.

## Expected Behaviour

- A valid persisted Zhihu or Bilibili profile proceeds directly to search with no QR-code UI.
- A Xiaohongshu API `KeyError` is reported as `probe_error`; it does not become a false login
  failure.
- A logged-in Douyin search that returns no items is reported as `completed_empty`.
- A request for two items does not fetch ten or twenty items and their complete comment threads.
- A timed-out platform leaves no crawler or CDP Chrome process running.

## Tests

- No cookie plus an authenticated profile: skip interactive login.
- No cookie plus an unauthenticated profile: allow visible login only when enabled.
- A probe exception: return `probe_error` and do not invoke QR-code login.
- Requested limit smaller than platform page size: persist and comment-fetch only the requested
  number of items.
- A timeout: terminate the process tree and return accurate metadata.
- A completed empty search: return `completed_empty`, not evidence success.

## Non-goals

- Bypassing platform access controls, solving platform-side anti-bot challenges, or extracting
  cookies from a normal Chrome profile.
- Altering the evidence guard or generating conclusions without collected source evidence.
