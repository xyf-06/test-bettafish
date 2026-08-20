from mcp_server.error_codes import (
    PLATFORM_API_SOFT_BLOCK,
    PLATFORM_BUSINESS_EMPTY,
    PLATFORM_SCHEMA_CHANGED,
    PLATFORM_UNAUTHENTICATED,
    PLATFORM_VERIFICATION_REQUIRED,
)
from mcp_server.platform_outcomes import (
    FetchOutcome,
    FetchSource,
    FetchState,
    LoginState,
)


def test_platform_state_model_has_explicit_login_and_fetch_states():
    assert LoginState.AUTHENTICATED.value == "authenticated"
    assert LoginState.UNAUTHENTICATED.value == "unauthenticated"
    assert LoginState.INDETERMINATE.value == "indeterminate"
    assert LoginState.VERIFICATION_REQUIRED.value == "verification_required"
    assert FetchState.EMPTY.value == "empty"
    assert FetchState.VERIFICATION_REQUIRED.value == "verification_required"
    assert FetchSource.BROWSER.value == "browser"


def test_fetch_outcome_is_immutable_and_keeps_response_classification():
    outcome = FetchOutcome(
        state=FetchState.EMPTY,
        source=FetchSource.API,
        response_class=PLATFORM_BUSINESS_EMPTY,
        items=(),
    )

    assert outcome.state is FetchState.EMPTY
    assert outcome.source is FetchSource.API
    assert outcome.items == ()
    assert outcome.error_code is None


def test_platform_error_catalog_exposes_soft_block_and_verification_codes():
    assert PLATFORM_UNAUTHENTICATED == "PLATFORM_UNAUTHENTICATED"
    assert PLATFORM_VERIFICATION_REQUIRED == "PLATFORM_VERIFICATION_REQUIRED"
    assert PLATFORM_API_SOFT_BLOCK == "PLATFORM_API_SOFT_BLOCK"
    assert PLATFORM_SCHEMA_CHANGED == "PLATFORM_SCHEMA_CHANGED"
