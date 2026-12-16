import json
import traceback
from typing import Final

import pytest
from mcp.types import CallToolResult, TextContent
from mcp_native_read import ToolRequest
from slack_read import Slack, parse_slack_thread

CHANNEL: Final = "C0123456789"
OTHER_CHANNEL: Final = "C9876543210"
THREAD: Final = "1700000000.000010"
REPLY: Final = "1700000000.000021"
OTHER_REPLY: Final = "1700000000.000022"
OTHER_THREAD: Final = "1700000000.000011"
MARKER: Final = "slack-reply-sentinel"


def thread_body(
    *,
    channel_id: str = CHANNEL,
    thread_ts: str = THREAD,
    reply_ts: str = REPLY,
    parent_text: str = "parent message",
    reply_text: str = MARKER,
) -> dict[str, object]:
    return {
        "channel_id": channel_id,
        "messages": [
            {"ts": thread_ts, "text": parent_text},
            {"ts": reply_ts, "thread_ts": thread_ts, "text": reply_text},
        ],
    }


def response(body: object, *, is_error: bool = False) -> CallToolResult:
    return CallToolResult(is_error=is_error, content=[TextContent(type="text", text=json.dumps(body))])


def test_request_sends_only_channel_and_exact_parent_timestamp() -> None:
    assert Slack(CHANNEL, THREAD, REPLY, MARKER).thread_request() == ToolRequest(
        "slack_read_thread", {"channel_id": CHANNEL, "message_ts": "1700000000.000010"}, strict_result=True
    )


@pytest.mark.parametrize(
    "thread_ts,reply_ts,marker,reason",
    [
        pytest.param(THREAD, THREAD, MARKER, "must differ", id="parent-as-reply"),
        pytest.param(THREAD, REPLY, THREAD, "independent", id="marker-in-request"),
        pytest.param("1700000000.00001", REPLY, MARKER, "timestamp strings", id="truncated-parent"),
        pytest.param(THREAD, "1700000000.00002", MARKER, "timestamp strings", id="truncated-reply"),
        pytest.param(THREAD, REPLY, " ", "expected a Slack channel and reply marker", id="blank-marker"),
    ],
)
def test_rejects_invalid_fixture(thread_ts: str, reply_ts: str, marker: str, reason: str) -> None:
    with pytest.raises(ValueError, match=reason):
        Slack(CHANNEL, thread_ts, reply_ts, marker)


def test_reads_reply_text_by_its_exact_timestamp() -> None:
    thread: Final = parse_slack_thread(response(thread_body()))
    assert (thread.channel_id, thread.thread_ts, thread.reply_text(REPLY)) == (CHANNEL, THREAD, MARKER)
    assert thread.reply_text("1700000000.00002") is None


def test_preserves_the_actual_channel_when_the_reply_matches() -> None:
    thread: Final = parse_slack_thread(response(thread_body(channel_id=OTHER_CHANNEL)))
    assert (thread.channel_id, thread.reply_text(REPLY)) == (OTHER_CHANNEL, MARKER)


def test_preserves_the_actual_thread_when_the_reply_matches() -> None:
    thread: Final = parse_slack_thread(response(thread_body(thread_ts=OTHER_THREAD)))
    assert (thread.thread_ts, thread.reply_text(REPLY)) == (OTHER_THREAD, MARKER)


def test_marker_on_a_reply_with_a_different_timestamp_does_not_match() -> None:
    thread: Final = parse_slack_thread(response(thread_body(reply_ts=OTHER_REPLY)))
    assert thread.reply_text(REPLY) is None


def test_marker_in_the_parent_is_not_a_reply() -> None:
    thread: Final = parse_slack_thread(response(thread_body(parent_text=MARKER, reply_text="different text")))
    assert thread.reply_text(THREAD) is None
    assert thread.reply_text(REPLY) == "different text"


def test_same_reply_must_have_both_timestamp_and_marker() -> None:
    thread: Final = parse_slack_thread(
        response(
            {
                "channel_id": CHANNEL,
                "messages": [
                    {"ts": THREAD, "text": "parent"},
                    {"ts": OTHER_REPLY, "thread_ts": THREAD, "text": MARKER},
                    {"ts": REPLY, "thread_ts": THREAD, "text": "different text"},
                ],
            }
        )
    )
    assert thread.reply_text(REPLY) == "different text"


def test_parent_only_has_no_matching_reply() -> None:
    thread: Final = parse_slack_thread(response({"channel_id": CHANNEL, "messages": [{"ts": THREAD, "text": MARKER}]}))
    assert thread.reply_text(REPLY) is None


@pytest.mark.parametrize(
    "fields,reason",
    [
        pytest.param({"thread_ts": OTHER_THREAD}, "different thread", id="foreign-thread"),
        pytest.param({"thread_ts": None}, "different thread", id="unbound-reply"),
        pytest.param({"channel_id": OTHER_CHANNEL}, "different channel", id="foreign-channel"),
        pytest.param({"ts": THREAD}, "duplicate message timestamps", id="duplicate-parent"),
    ],
)
def test_rejects_a_contradictory_reply(fields: dict[str, object], reason: str) -> None:
    body: Final = {
        "channel_id": CHANNEL,
        "messages": [
            {"ts": THREAD, "text": "parent"},
            {"ts": REPLY, "thread_ts": THREAD, "text": MARKER, **fields},
        ],
    }
    with pytest.raises(ValueError, match=reason):
        parse_slack_thread(response(body))


def test_rejects_conflicting_thread_identity_in_envelope() -> None:
    with pytest.raises(ValueError, match="conflicting thread timestamps"):
        parse_slack_thread(response({**thread_body(), "thread_ts": OTHER_THREAD}))


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({}, id="empty-object"),
        pytest.param({"channel_id": CHANNEL, "messages": []}, id="empty-messages"),
        pytest.param({"channel_id": CHANNEL, "message_ts": THREAD}, id="echoed-request"),
        pytest.param({"channel_id": CHANNEL, "messages": [{"ts": 1700000000.000010, "text": MARKER}]}, id="numeric-ts"),
        pytest.param({"channel_id": CHANNEL, "messages": [{"ts": THREAD}]}, id="missing-text"),
        pytest.param({**thread_body(), "ok": False}, id="unsuccessful-body"),
        pytest.param({**thread_body(), "ok": True, "error": MARKER}, id="error-in-success-body"),
    ],
)
def test_rejects_invalid_thread_body(body: object) -> None:
    with pytest.raises(ValueError, match="invalid Slack thread body"):
        parse_slack_thread(response(body))


@pytest.mark.parametrize(
    "result",
    [
        pytest.param(response(thread_body(), is_error=True), id="tool-error"),
        pytest.param(CallToolResult(content=[]), id="no-content"),
        pytest.param(
            CallToolResult.model_validate(
                {
                    "content": [{"type": "text", "text": json.dumps(thread_body())}],
                    "structuredContent": {"channel_id": OTHER_CHANNEL},
                }
            ),
            id="contradictory-structured-content",
        ),
    ],
)
def test_rejects_an_invalid_tool_envelope(result: CallToolResult) -> None:
    with pytest.raises(ValueError, match="expected one completed Slack text result"):
        parse_slack_thread(result)


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(MARKER, id="malformed-json"),
        pytest.param(f'{{"channel_id":"{MARKER}",{json.dumps(thread_body())[1:]}', id="duplicate-field"),
        pytest.param(json.dumps({**thread_body(), "channel_id": [MARKER]}), id="invalid-channel"),
    ],
)
def test_invalid_response_diagnostics_hide_the_sentinel(text: str) -> None:
    with pytest.raises(ValueError, match="invalid Slack thread body") as error:
        parse_slack_thread(CallToolResult(content=[TextContent(type="text", text=text)]))
    assert MARKER not in "".join(traceback.format_exception(error.value))


def test_fixture_and_response_representations_hide_the_marker() -> None:
    assert MARKER not in repr(Slack(CHANNEL, THREAD, REPLY, MARKER))
    assert MARKER not in repr(parse_slack_thread(response(thread_body())))
