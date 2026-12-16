from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final
from urllib.parse import urlsplit

from mcp_native_read import ToolRequest
from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from mcp.types import CallToolResult

_SITE_ORIGIN: Final = re.compile(r"https://[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.atlassian\.net")
_API_ISSUE_PATH: Final = re.compile(r"/ex/jira/[^/]+/rest/api/3/issue/[^/]+")


@dataclass(frozen=True, slots=True, repr=False)
class Atlassian:
    cloud_id: str
    issue_key: str
    marker: str

    def __post_init__(self) -> None:
        if not _SITE_ORIGIN.fullmatch(self.cloud_id):
            raise ValueError("expected an Atlassian site origin")
        if not self.issue_key.strip() or not self.marker.strip():
            raise ValueError("expected a Jira issue key and summary marker")
        if self.marker in self.cloud_id or self.marker in self.issue_key:
            raise ValueError("Jira summary marker must be independent of the request")

    def issue_request(self) -> ToolRequest:
        return ToolRequest(
            "getJiraIssue", {"cloudId": self.cloud_id, "issueIdOrKey": self.issue_key}, strict_result=True
        )


@dataclass(frozen=True, slots=True, repr=False)
class Issue:
    key: str
    summary: str
    site_origins: tuple[str, ...]

    def is_from(self, site_origin: str) -> bool:
        return bool(self.site_origins) and all(origin == site_origin for origin in self.site_origins)


class _IssueFields(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, hide_input_in_errors=True)
    summary: str = Field(min_length=1, repr=False)


class _IssueBody(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, hide_input_in_errors=True)
    key: str = Field(min_length=1, repr=False)
    fields: _IssueFields = Field(repr=False)
    self_url: str | None = Field(default=None, alias="self", repr=False)
    browse: str | None = Field(default=None, repr=False)


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields: Final = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate Jira field")
    return fields


def _issue_origin(url: str) -> str:
    parsed: Final = urlsplit(url)
    origin: Final = f"{parsed.scheme}://{parsed.netloc.lower()}"
    if not _SITE_ORIGIN.fullmatch(origin) or not parsed.path.startswith("/"):
        raise ValueError("invalid Jira issue URL")
    return origin


def _self_origin(url: str) -> str | None:
    parsed: Final = urlsplit(url)
    origin: Final = f"{parsed.scheme}://{parsed.netloc.lower()}"
    if origin != "https://api.atlassian.com":
        return _issue_origin(url)
    if not _API_ISSUE_PATH.fullmatch(parsed.path):
        raise ValueError("invalid Jira issue URL")
    return None


def parse_atlassian_issue(result: CallToolResult) -> Issue:
    from mcp.types import TextContent

    structured: Final[object] = result.model_dump(include={"structured_content"}).get("structured_content")
    if (
        result.is_error
        or result.result_type != "complete"
        or len(result.content) != 1
        or not isinstance(result.content[0], TextContent)
        or structured is not None
    ):
        raise ValueError("expected one completed Jira text result")
    issue: Final = _IssueBody.model_validate(json.loads(result.content[0].text, object_pairs_hook=_unique_fields))
    self_origin: Final = _self_origin(issue.self_url) if issue.self_url is not None else None
    browse_origin: Final = _issue_origin(issue.browse) if issue.browse is not None else None
    origins: Final = tuple(origin for origin in (self_origin, browse_origin) if origin is not None)
    return Issue(issue.key, issue.fields.summary, origins)
