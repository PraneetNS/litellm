import json
from typing import Final

import pytest
from atlassian_read import Atlassian, Issue, parse_atlassian_issue
from mcp.types import CallToolResult, TextContent
from mcp_native_read import ToolRequest

CLOUD_ID: Final = "https://jira-sandbox.atlassian.net"
OTHER_SITE: Final = "https://other-sandbox.atlassian.net"
ISSUE_KEY: Final = "QA-42"
MARKER: Final = "jira-summary-stub"
OAUTH_SELF: Final = "https://api.atlassian.com/ex/jira/01234567-89ab-cdef-0123-456789abcdef/rest/api/3/issue/10001"


def response(body: object, *, is_error: bool = False) -> CallToolResult:
    return CallToolResult(is_error=is_error, content=[TextContent(type="text", text=json.dumps(body))])


def test_request_sends_cloud_and_issue_without_marker() -> None:
    assert Atlassian(CLOUD_ID, ISSUE_KEY, MARKER).issue_request() == ToolRequest(
        "getJiraIssue", {"cloudId": CLOUD_ID, "issueIdOrKey": ISSUE_KEY}, strict_result=True
    )


def test_rejects_a_marker_present_in_the_request() -> None:
    with pytest.raises(ValueError, match="independent of the request"):
        Atlassian(CLOUD_ID, ISSUE_KEY, ISSUE_KEY)


def test_reads_jira_issue_key_and_summary_without_optional_urls() -> None:
    issue: Final = parse_atlassian_issue(response({"key": ISSUE_KEY, "fields": {"summary": MARKER}}))
    assert issue == Issue(ISSUE_KEY, MARKER, ())
    assert not issue.is_from(CLOUD_ID)


def test_preserves_the_actual_issue_key_even_when_summary_matches() -> None:
    issue: Final = parse_atlassian_issue(response({"key": "QA-43", "fields": {"summary": MARKER}}))
    assert issue == Issue("QA-43", MARKER, ())


def test_marker_in_description_does_not_replace_summary() -> None:
    issue: Final = parse_atlassian_issue(
        response({"key": ISSUE_KEY, "fields": {"summary": "other-summary", "description": MARKER}})
    )
    assert issue == Issue(ISSUE_KEY, "other-summary", ())


@pytest.mark.parametrize(
    "self_site,browse_site,expected",
    [
        pytest.param(CLOUD_ID, CLOUD_ID, True, id="both-match"),
        pytest.param(OTHER_SITE, CLOUD_ID, False, id="wrong-self"),
        pytest.param(CLOUD_ID, OTHER_SITE, False, id="wrong-browse"),
    ],
)
def test_every_returned_issue_url_must_match_the_requested_site(
    self_site: str, browse_site: str, expected: bool
) -> None:
    issue: Final = parse_atlassian_issue(
        response(
            {
                "key": ISSUE_KEY,
                "fields": {"summary": MARKER},
                "self": f"{self_site}/rest/api/3/issue/10001",
                "browse": f"{browse_site}/browse/{ISSUE_KEY}",
            }
        )
    )
    assert issue.is_from(CLOUD_ID) is expected


def test_accepts_oauth_self_and_uses_browse_for_site_identity() -> None:
    issue: Final = parse_atlassian_issue(
        response(
            {
                "key": ISSUE_KEY,
                "fields": {"summary": MARKER},
                "self": OAUTH_SELF,
                "browse": f"{CLOUD_ID}/browse/{ISSUE_KEY}",
            }
        )
    )
    assert issue == Issue(ISSUE_KEY, MARKER, (CLOUD_ID,))
    assert issue.is_from(CLOUD_ID)


def test_oauth_self_alone_does_not_prove_site_identity() -> None:
    issue: Final = parse_atlassian_issue(
        response({"key": ISSUE_KEY, "fields": {"summary": MARKER}, "self": OAUTH_SELF})
    )
    assert issue == Issue(ISSUE_KEY, MARKER, ())
    assert not issue.is_from(CLOUD_ID)


def test_rejects_tool_error_even_when_key_and_summary_match() -> None:
    with pytest.raises(ValueError, match="expected one completed Jira text result"):
        parse_atlassian_issue(response({"key": ISSUE_KEY, "fields": {"summary": MARKER}}, is_error=True))


@pytest.mark.parametrize(
    "text,reason",
    [
        pytest.param("not json", "Expecting value", id="malformed-json"),
        pytest.param(json.dumps({"cloudId": CLOUD_ID, "issueIdOrKey": ISSUE_KEY}), "Field required", id="echoed-input"),
        pytest.param(
            json.dumps({"key": ISSUE_KEY, "fields": {"description": MARKER}}), "Field required", id="missing-summary"
        ),
        pytest.param(
            json.dumps(
                {
                    "key": ISSUE_KEY,
                    "fields": {"summary": MARKER},
                    "browse": f"{CLOUD_ID}.example.invalid/browse/{ISSUE_KEY}",
                }
            ),
            "invalid Jira issue URL",
            id="lookalike-site",
        ),
        pytest.param(
            json.dumps(
                {
                    "key": ISSUE_KEY,
                    "fields": {"summary": MARKER},
                    "self": "https://api.atlassian.com/ex/jira/cloud/rest/api/3/search",
                }
            ),
            "invalid Jira issue URL",
            id="wrong-oauth-self-path",
        ),
        pytest.param(
            f'{{"key":"QA-43","key":"{ISSUE_KEY}","fields":{{"summary":"{MARKER}"}}}}',
            "duplicate Jira field",
            id="duplicate-key",
        ),
    ],
)
def test_rejects_malformed_or_echoed_response(text: str, reason: str) -> None:
    with pytest.raises(ValueError, match=reason):
        parse_atlassian_issue(CallToolResult(content=[TextContent(type="text", text=text)]))
