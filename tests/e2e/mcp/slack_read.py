from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Final, Literal

from mcp_native_read import ToolRequest
from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from mcp.types import CallToolResult

_TIMESTAMP_PATTERN: Final = r"^[0-9]+\.[0-9]{6}$"
_Timestamp = Annotated[str, Field(pattern=_TIMESTAMP_PATTERN)]


@dataclass(frozen=True, slots=True, repr=False)
class Slack:
    channel_id: str
    thread_ts: str
    reply_ts: str
    marker: str

    def __post_init__(self) -> None:
        if not self.channel_id.strip() or not self.marker.strip():
            raise ValueError("expected a Slack channel and reply marker")
        if not all(re.fullmatch(_TIMESTAMP_PATTERN, ts) for ts in (self.thread_ts, self.reply_ts)):
            raise ValueError("expected Slack timestamp strings")
        if self.reply_ts == self.thread_ts:
            raise ValueError("Slack reply must differ from the parent message")
        if self.marker in self.channel_id or self.marker in self.thread_ts:
            raise ValueError("Slack reply marker must be independent of the request")

    def thread_request(self) -> ToolRequest:
        return ToolRequest(
            "slack_read_thread", {"channel_id": self.channel_id, "message_ts": self.thread_ts}, strict_result=True
        )


class _Message(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, hide_input_in_errors=True)
    ts: _Timestamp = Field(repr=False)
    text: str = Field(repr=False)
    thread_ts: _Timestamp | None = Field(default=None, repr=False)
    channel_id: str | None = Field(default=None, repr=False)


class _ThreadBody(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, hide_input_in_errors=True)
    channel_id: str = Field(min_length=1, repr=False)
    messages: list[_Message] = Field(min_length=1, repr=False)
    thread_ts: _Timestamp | None = Field(default=None, repr=False)
    ok: Literal[True] = True
    error: None = None


@dataclass(frozen=True, slots=True, repr=False)
class SlackThread:
    channel_id: str
    thread_ts: str
    replies: tuple[tuple[str, str], ...]

    def reply_text(self, reply_ts: str) -> str | None:
        return next((text for ts, text in self.replies if ts == reply_ts), None)


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields: Final = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate Slack field")
    return fields


def parse_slack_thread(result: CallToolResult) -> SlackThread:
    from mcp.types import TextContent

    structured: Final[object] = result.model_dump(include={"structured_content"}).get("structured_content")
    if (
        result.is_error
        or result.result_type != "complete"
        or len(result.content) != 1
        or not isinstance(result.content[0], TextContent)
        or structured is not None
    ):
        raise ValueError("expected one completed Slack text result")
    try:
        body: Final = _ThreadBody.model_validate(json.loads(result.content[0].text, object_pairs_hook=_unique_fields))
    except ValueError:
        raise ValueError("invalid Slack thread body") from None

    parent, *replies = body.messages
    if body.thread_ts not in (None, parent.ts) or parent.thread_ts not in (None, parent.ts):
        raise ValueError("Slack response has conflicting thread timestamps")
    if any(reply.thread_ts != parent.ts for reply in replies):
        raise ValueError("Slack reply belongs to a different thread")
    if any(message.channel_id not in (None, body.channel_id) for message in body.messages):
        raise ValueError("Slack message belongs to a different channel")
    if len({message.ts for message in body.messages}) != len(body.messages):
        raise ValueError("Slack response has duplicate message timestamps")
    return SlackThread(body.channel_id, parent.ts, tuple((reply.ts, reply.text) for reply in replies))
