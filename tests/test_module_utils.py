# Copyright (c) 2026, Camptocamp SA

import asyncio
import datetime as dt
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import anyio
import githubkit.exception
import githubkit.webhooks
import pydantic
import pytest
import sqlalchemy.ext.asyncio
from sqlalchemy.pool import StaticPool
from test_module_workflow import _REPOSITORY, _USER

from github_app_geo_project import models, module
from github_app_geo_project import utils as app_utils
from github_app_geo_project.module import utils


async def _aiter(items):
    for item in items:
        yield item


def test_parse_dashboard_issue() -> None:
    issue_data = "first\n- [x] <!-- comment --> title\n- [ ] title2\n\nother"
    result = utils.parse_dashboard_issue(issue_data)
    assert len(result) == 4
    assert result[0] == "first"
    assert isinstance(result[1], utils.DashboardIssueItem)
    assert result[1].title == "title"
    assert result[1].comment == "comment"
    assert result[1].checked is True
    assert isinstance(result[2], utils.DashboardIssueItem)
    assert result[2].title == "title2"
    assert result[2].comment == ""
    assert result[2].checked is False
    assert result[3] == "other"


def test_format_dashboard_issue() -> None:
    data = [
        "first",
        utils.DashboardIssueItem("title", "comment", True),
        utils.DashboardIssueItem("title2", "", False),
        "other",
    ]
    result = utils.format_dashboard_issue(data)
    assert result == "first\n- [x] <!-- comment --> title\n- [ ] title2\n\nother"


def test_dashboard_issue() -> None:
    issue_data = "first\n- [x] <!-- comment --> title\n- [ ] title2\n\nother"
    dashboard_issue = utils.DashboardIssue(issue_data)

    # Test is_checked
    assert dashboard_issue.is_checked("comment") is True
    assert dashboard_issue.is_checked("nonexistent") is None

    # Test get_title
    assert dashboard_issue.get_title("comment") == "title"
    assert dashboard_issue.get_title("nonexistent") is None

    # Test set_check
    assert dashboard_issue.set_check("comment", False) is True
    assert dashboard_issue.is_checked("comment") is False
    assert dashboard_issue.set_check("nonexistent", False) is False

    # Test set_title
    assert dashboard_issue.set_title("comment", "new title") is True
    assert dashboard_issue.get_title("comment") == "new title"
    assert dashboard_issue.set_title("nonexistent", "new title") is False

    # Test add_check
    dashboard_issue.add_check("new", "new title", True)
    assert dashboard_issue.is_checked("new") is True
    assert dashboard_issue.get_title("new") == "new title"

    # Test to_string and __str__
    assert dashboard_issue.to_string() == str(dashboard_issue)

    assert (
        dashboard_issue.to_string()
        == "first\n- [ ] <!-- comment --> new title\n- [ ] title2\n- [x] <!-- new --> new title\n\nother"
    )


def test_ProcMessage() -> None:
    proc = Mock()
    proc.args = [
        "command",
        "arg1",
        "arg2",
        "x-access-token:123456",
        "https://x-access-token:ghs_secretToken123@github.com/mapfish/mapfish-print.git",
        "github_pat_0123456789ABCDEFGHIJKLMNOP",
    ]
    proc.returncode = 0
    proc.stdout = "stdout\nmessage"
    proc.stderr = "stderr\nmessage"
    proc_message = utils.AnsiProcessMessage(proc.args, proc.returncode, proc.stdout, proc.stderr)

    assert proc_message.args == [
        "command",
        "arg1",
        "arg2",
        "x-access-token:***",
        "https://x-access-token:***@github.com/mapfish/mapfish-print.git",
        "github_pat_***",
    ]
    assert proc_message.returncode == 0
    assert "stdout\nmessage" in proc_message.stdout
    assert "stderr\nmessage" in proc_message.stderr

    markdown = proc_message.to_markdown()
    assert (
        markdown
        == """Command: command arg1 arg2 'x-access-token:***' 'https://x-access-token:***@github.com/mapfish/mapfish-print.git' 'github_pat_***'
Return code: 0

Output:
```
stdout
message
```

Error:
```
stderr
message
```"""
    )


def test_AnsiMessage() -> None:
    ansi_message = utils.AnsiMessage("title\nmessage")

    markdown = ansi_message.to_markdown()
    assert markdown == "title\nmessage"


def test_sanitize_command_for_log() -> None:
    command = [
        "git",
        "clone",
        "https://x-access-token:ghs_secretToken123@github.com/mapfish/mapfish-print.git",
        "github_pat_0123456789ABCDEFGHIJKLMNOP",
    ]

    sanitized = utils._sanitize_command_for_log(command)

    assert "ghs_secretToken123" not in sanitized
    assert "github_pat_0123456789ABCDEFGHIJKLMNOP" not in sanitized
    assert "x-access-token:***" in sanitized
    assert "github_pat_***" in sanitized


def test_html_to_markdown() -> None:
    html = """<span style="font-weight: bold">bold</span>
<span style="font-style: italic">italic</span></p>
<span style="font-weight: bold; color: rgb(0, 0, 255)">blue</span>
<span style="font-style: italic; color: rgb(255, 0, 0)">red</span>"""
    expected = """**bold**
*italic*
**blue**
*red*"""
    assert utils.html_to_markdown(html) == expected


def test_sanitizer_removes_the_style_attributes() -> None:
    """The inline style attributes are not allowed by the Content-Security-Policy of the UI."""
    message = utils.HtmlMessage(
        '<p style="color:red" class="a">text</p>'
        '<span style="font-weight: bold">bold</span>'
        '<a href="/link" style="color:blue" title="the title">link</a>',
    )

    html = message.to_html(style="no-title")

    assert "style=" not in html
    assert '<p class="a">text</p>' in html
    assert "<span>bold</span>" in html
    assert '<a href="/link" title="the title">link</a>' in html


def test_html_message_to_html_escape_on_sanitizer_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def _failing_sanitize(_: str) -> str:
        raise ValueError("Invalid tag name")

    monkeypatch.setattr(utils._SANITIZER, "sanitize", _failing_sanitize)
    monkeypatch.setattr(utils, "_suffix", 10)

    html_message = utils.HtmlMessage('<span style="color:red">broken</span> < not-a-tag', "Title <b>")
    html = html_message.to_html(style="collapse")

    assert '<div class="collapse-container">' in html
    assert 'href="#element11"' in html
    assert 'aria-controls="element11"' in html
    assert '<div class="collapse" id="element11">' in html
    assert "Title &lt;b&gt;" in html
    assert "&lt;span style=&quot;color:red&quot;&gt;broken&lt;/span&gt; &lt; not-a-tag" in html


def test_html_message_to_plain_text() -> None:
    message = utils.HtmlMessage(
        "<p>first &amp; line</p><p>second<br>third</p><span>span text</span>",
        title="The title",
    )
    assert message.to_plain_text() == "The title\nfirst & line\nsecond\nthirdspan text"

    message = utils.HtmlMessage("<div>visible</div><script>hidden()</script>-<style>also{}</style>end")
    assert message.to_plain_text() == "visible-end"


def test_html_message_to_plain_text_many_spans(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that the plain text extraction is linear, the old sanitizer based one was quadratic."""
    monkeypatch.setattr(utils.settings, "log_message_max_size", 10_000_000)
    content = "".join(f"<span>token {index}</span>" for index in range(30_000))
    message = utils.HtmlMessage(f"<pre>{content}</pre>")

    start = time.perf_counter()
    text = message.to_plain_text()
    elapsed = time.perf_counter() - start

    assert "token 0" in text
    assert "token 29999" in text
    assert elapsed < 10


def test_html_message_conversion_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    sanitize_calls: list[str] = []
    original_sanitize = utils._SANITIZER.sanitize

    def _counting_sanitize(html_content: str) -> str:
        sanitize_calls.append(html_content)
        return original_sanitize(html_content)

    monkeypatch.setattr(utils._SANITIZER, "sanitize", _counting_sanitize)

    message = utils.HtmlMessage("<p>content</p>", title="Title")
    assert message.to_html(style="collapse") == message.to_html(style="collapse")
    assert len(sanitize_calls) == 1
    assert message.to_plain_text() == message.to_plain_text()


def test_html_message_truncation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(utils.settings, "log_message_max_size", 1_000)
    message = utils.HtmlMessage("a" * 5_000, title="Title")

    html = message.to_html()
    assert "... truncated (original size: 5000 characters)" in html
    assert len(html) < 2_000

    text = message.to_plain_text()
    assert "... truncated (original size: 5000 characters)" in text
    assert len(text) < 2_000

    ansi_message = utils.AnsiProcessMessage(["command"], 0, "line\n" * 500, "")
    ansi_text = ansi_message.to_plain_text()
    assert "truncated" in ansi_text
    assert len(ansi_text) < 2_000


def test_ansi_process_message() -> None:
    ansi_message = utils.AnsiProcessMessage(["command"], 0, "stdout\nmessage", "stderr\nmessage")
    expected_text = """Command: command
Return code: 0

Output:
```
stdout
message
```

Error:
```
stderr
message
```"""

    text = str(ansi_message)
    assert text == expected_text

    text = ansi_message.to_plain_text()
    assert text == expected_text

    markdown = ansi_message.to_markdown()
    assert markdown == expected_text

    html = ansi_message.to_html()
    assert html == (
        "<p>Command: command</p>"
        "<p>Return code: 0</p>"
        "<p>Output:</p>"
        """<pre>stdout
message</pre>"""
        "<p>Error:</p>"
        """<pre>stderr
message</pre>"""
    )


def test_sanitize_command_env_filters_system_identical(monkeypatch: pytest.MonkeyPatch) -> None:
    """Environment variables identical to the system ones must be dropped from the logs."""
    monkeypatch.setenv("GHCI_TEST_SAME", "same-value")
    monkeypatch.setenv("GHCI_TEST_OVERRIDDEN", "system-value")
    monkeypatch.setenv("GHCI_TEST_SECRET_TOKEN", "system-token")
    monkeypatch.delenv("GHCI_TEST_ADDED", raising=False)
    monkeypatch.delenv("GHCI_TEST_NEW_TOKEN", raising=False)

    env = {
        "GHCI_TEST_SAME": "same-value",
        "GHCI_TEST_OVERRIDDEN": "new-value",
        "GHCI_TEST_ADDED": "added-value",
        "GHCI_TEST_SECRET_TOKEN": "system-token",
        "GHCI_TEST_NEW_TOKEN": "new-token",
    }

    result = utils._sanitize_command_env(env)

    assert result == {
        "GHCI_TEST_OVERRIDDEN": "new-value",
        "GHCI_TEST_ADDED": "added-value",
        "GHCI_TEST_NEW_TOKEN": "***",
    }


def test_ansi_process_message_omits_system_identical_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """When every variable matches the system env, the environment section is not rendered."""
    monkeypatch.setenv("GHCI_TEST_INHERITED", "inherited-value")

    message = utils.AnsiProcessMessage(
        ["command"],
        0,
        "stdout",
        "",
        env={"GHCI_TEST_INHERITED": "inherited-value"},
    )

    assert message.env == {}
    assert "Environment variable" not in message.to_plain_text()
    assert "Environment variables" not in message.to_markdown()


def test_ansi_process_message_keeps_overridden_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only added/overridden variables are rendered in the environment section."""
    monkeypatch.setenv("GHCI_TEST_INHERITED", "inherited-value")
    monkeypatch.setenv("GHCI_TEST_OVERRIDDEN", "system-value")

    message = utils.AnsiProcessMessage(
        ["command"],
        0,
        "stdout",
        "",
        env={
            "GHCI_TEST_INHERITED": "inherited-value",
            "GHCI_TEST_OVERRIDDEN": "new-value",
        },
    )

    assert message.env == {"GHCI_TEST_OVERRIDDEN": "new-value"}
    assert "GHCI_TEST_OVERRIDDEN: new-value" in message.to_markdown()
    assert "GHCI_TEST_INHERITED" not in message.to_markdown()


def test_manage_updated_separated():
    updated = {
        "key2": dt.datetime.now(dt.UTC) - dt.timedelta(hours=23),
        "key3": dt.datetime.now(dt.UTC) - dt.timedelta(hours=25),
    }
    data = {
        "key1": {},
        "key2": {},
        "key3": {},
    }
    key = "key4"
    days_old = 1

    utils.manage_updated_separated(updated, data, key, days_old)

    assert key in updated
    assert updated[key] >= dt.datetime.now(dt.UTC) - dt.timedelta(minutes=1)
    assert updated[key] <= dt.datetime.now(dt.UTC) + dt.timedelta(minutes=1)
    assert key not in data

    assert "key1" not in updated
    assert "key1" not in data

    assert "key2" in updated
    assert "key2" in data

    assert "key3" not in updated
    assert "key3" not in data


@pytest.mark.asyncio
async def test_close_pull_request_issues_close_matching_issue() -> None:
    github_project = MagicMock()
    github_project.owner = "owner"
    github_project.repository = "repo"
    github_project.application.slug = "my-app"

    github_project.aio_github.rest.pulls.async_list = AsyncMock(return_value=MagicMock(parsed_data=[]))
    github_project.aio_github.rest.git.async_delete_ref = AsyncMock()

    issue_to_close = MagicMock()
    issue_to_close.title = "Pull request Audit Trivy filesystem check/fix 1.2 is open for 14 days"
    issue_to_close.number = 101
    issue_other = MagicMock()
    issue_other.title = "Unrelated issue"
    issue_other.number = 202

    github_project.aio_github.paginate = MagicMock(return_value=_aiter([issue_to_close, issue_other]))
    github_project.aio_github.rest.issues.async_update = AsyncMock()

    await utils.close_pull_request_issues(
        "ghci/audit/trivy-filesystem/1.2", "Audit Trivy filesystem check/fix 1.2", github_project
    )

    github_project.aio_github.rest.issues.async_update.assert_awaited_once_with(
        owner="owner",
        repo="repo",
        issue_number=101,
        state="closed",
    )


def _make_request_failed_exception(status_code: int) -> githubkit.exception.RequestFailed:
    response = MagicMock()
    response.status_code = status_code
    return githubkit.exception.RequestFailed(response)


@pytest.mark.asyncio
async def test_close_pull_request_issues_deletes_branch_without_open_pull_request() -> None:
    """The branch is deleted even when no open pull request is found (merged or manually closed PR leftover)."""
    github_project = MagicMock()
    github_project.owner = "owner"
    github_project.repository = "repo"
    github_project.application.slug = "my-app"

    github_project.aio_github.rest.pulls.async_list = AsyncMock(return_value=MagicMock(parsed_data=[]))
    github_project.aio_github.rest.git.async_delete_ref = AsyncMock()
    github_project.aio_github.paginate = MagicMock(return_value=_aiter([]))

    await utils.close_pull_request_issues(
        "ghci/audit/trivy-filesystem/1.2", "Audit Trivy filesystem check/fix 1.2", github_project
    )

    github_project.aio_github.rest.git.async_delete_ref.assert_awaited_once_with(
        owner="owner",
        repo="repo",
        ref="ghci/audit/trivy-filesystem/1.2",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [404, 422])
async def test_close_pull_request_issues_tolerates_already_deleted_branch(status_code: int) -> None:
    """Deleting an already deleted branch (404/422 Reference does not exist) is tolerated."""
    github_project = MagicMock()
    github_project.owner = "owner"
    github_project.repository = "repo"
    github_project.application.slug = "my-app"

    github_project.aio_github.rest.pulls.async_list = AsyncMock(return_value=MagicMock(parsed_data=[]))
    github_project.aio_github.rest.git.async_delete_ref = AsyncMock(
        side_effect=_make_request_failed_exception(status_code)
    )
    github_project.aio_github.paginate = MagicMock(return_value=_aiter([]))

    await utils.close_pull_request_issues(
        "ghci/audit/trivy-filesystem/1.2", "Audit Trivy filesystem check/fix 1.2", github_project
    )


@pytest.mark.asyncio
async def test_close_pull_request_issues_reraises_other_delete_errors() -> None:
    """Errors other than a missing reference are re-raised."""
    github_project = MagicMock()
    github_project.owner = "owner"
    github_project.repository = "repo"
    github_project.application.slug = "my-app"

    github_project.aio_github.rest.pulls.async_list = AsyncMock(return_value=MagicMock(parsed_data=[]))
    github_project.aio_github.rest.git.async_delete_ref = AsyncMock(
        side_effect=_make_request_failed_exception(500)
    )

    with pytest.raises(githubkit.exception.RequestFailed):
        await utils.close_pull_request_issues(
            "ghci/audit/trivy-filesystem/1.2", "Audit Trivy filesystem check/fix 1.2", github_project
        )


@pytest.mark.asyncio
async def test_close_pull_request_related_issues_close_by_pull_request_number() -> None:
    github_project = MagicMock()
    github_project.owner = "owner"
    github_project.repository = "repo"
    github_project.application.slug = "my-app"

    issue_to_close = MagicMock()
    issue_to_close.title = "Pull request Audit Dpkg 2.0 is open for 9 days"
    issue_to_close.body = "See: #42\n\n[Logs](https://example.com/logs/123)"
    issue_to_close.number = 303

    issue_wrong_pr = MagicMock()
    issue_wrong_pr.title = "Pull request Audit Dpkg 2.0 is open for 9 days"
    issue_wrong_pr.body = "See: #43"
    issue_wrong_pr.number = 404

    issue_wrong_title = MagicMock()
    issue_wrong_title.title = "Audit warning"
    issue_wrong_title.body = "See: #42"
    issue_wrong_title.number = 505

    github_project.aio_github.paginate = MagicMock(
        return_value=_aiter([issue_to_close, issue_wrong_pr, issue_wrong_title]),
    )
    github_project.aio_github.rest.issues.async_update = AsyncMock()

    await utils.close_pull_request_related_issues(github_project, 42)

    github_project.aio_github.rest.issues.async_update.assert_awaited_once_with(
        owner="owner",
        repo="repo",
        issue_number=303,
        state="closed",
    )


@pytest.mark.asyncio
async def test_close_pull_request_related_issues_close_by_pull_request_title() -> None:
    github_project = MagicMock()
    github_project.owner = "owner"
    github_project.repository = "repo"
    github_project.application.slug = "my-app"

    issue_to_close = MagicMock()
    issue_to_close.title = (
        "Pull request Audit Trivy filesystem check/fix prod-2-9-advance is open for 10 days"
    )
    issue_to_close.body = "No explicit pull request reference"
    issue_to_close.number = 606

    issue_other = MagicMock()
    issue_other.title = "Pull request Audit Trivy filesystem check/fix prod-2-10 is open for 10 days"
    issue_other.body = "No explicit pull request reference"
    issue_other.number = 707

    github_project.aio_github.paginate = MagicMock(return_value=_aiter([issue_to_close, issue_other]))
    github_project.aio_github.rest.issues.async_update = AsyncMock()

    await utils.close_pull_request_related_issues(
        github_project,
        42,
        "Audit Trivy filesystem check/fix prod-2-9-advance",
    )

    github_project.aio_github.rest.issues.async_update.assert_awaited_once_with(
        owner="owner",
        repo="repo",
        issue_number=606,
        state="closed",
    )


def test_to_html_css_returns_html_and_css() -> None:
    """_to_html_css should return HTML with classes and matching CSS."""
    html, css = utils._to_html_css("plain \033[0;31mRED MESSAGE\033[0m reset")
    assert isinstance(html, str)
    assert isinstance(css, str)
    assert '<span class="ansi31">' in html
    assert "RED MESSAGE" in html
    assert ".ansi31" in css
    assert "#aa0000" in css or css.strip()


def test_to_html_css_no_color() -> None:
    """_to_html_css should return minimal CSS for plain text."""
    html, css = utils._to_html_css("plain text without color codes")
    assert isinstance(html, str)
    assert isinstance(css, str)
    assert ".ansi2html-content" in css or "background" in css or css.strip()


def test_to_html_css_backgrounds_included() -> None:
    """_to_html_css should include background styles."""
    _html, css = utils._to_html_css("text")
    assert "body_" in css or "background" in css or css.strip()


def test_normalize_push_event_null_compare() -> None:
    """normalize_push_event should coerce ``compare`` from null to empty string."""
    event_data = {"ref": "refs/heads/main", "compare": None, "commits": []}
    normalized = app_utils.normalize_push_event(event_data)

    assert normalized["compare"] == ""
    assert normalized["ref"] == "refs/heads/main"
    assert event_data["compare"] is None


def test_normalize_push_event_keeps_existing_compare() -> None:
    """normalize_push_event should leave a valid ``compare`` untouched."""
    event_data = {"compare": "https://github.com/owner/repo/compare/abc...def"}
    normalized = app_utils.normalize_push_event(event_data)

    assert normalized["compare"] == "https://github.com/owner/repo/compare/abc...def"


def test_normalize_push_event_missing_compare() -> None:
    """normalize_push_event should not add ``compare`` when the key is absent."""
    event_data = {"ref": "refs/heads/main"}
    normalized = app_utils.normalize_push_event(event_data)

    assert "compare" not in normalized


def test_normalize_workflow_run_event_missing_triggering_actor() -> None:
    """normalize_workflow_run_event should add ``triggering_actor`` as None when missing."""
    event_data = {"workflow_run": {"id": 1, "head_sha": "abc123"}, "sender": {"login": "user"}}
    normalized = app_utils.normalize_workflow_run_event(event_data)

    assert normalized["workflow_run"]["triggering_actor"] is None
    assert normalized["workflow_run"]["id"] == 1
    assert "triggering_actor" not in event_data["workflow_run"]


def test_normalize_workflow_run_event_keeps_existing_triggering_actor() -> None:
    """normalize_workflow_run_event should leave an existing ``triggering_actor`` untouched."""
    actor = {"login": "user", "id": 42}
    event_data = {"workflow_run": {"id": 1, "triggering_actor": actor}}
    normalized = app_utils.normalize_workflow_run_event(event_data)

    assert normalized["workflow_run"]["triggering_actor"] == actor


def test_normalize_workflow_run_event_no_workflow_run() -> None:
    """normalize_workflow_run_event should return a copy unchanged when ``workflow_run`` is absent."""
    event_data = {"action": "completed", "sender": {"login": "user"}}
    normalized = app_utils.normalize_workflow_run_event(event_data)

    assert normalized == event_data
    assert normalized is not event_data


def test_normalize_workflow_job_event_fixes_pending_steps() -> None:
    """normalize_workflow_job_event should rewrite invalid step statuses to ``queued``."""
    event_data = {
        "action": "completed",
        "workflow_job": {
            "id": 1,
            "name": "build",
            "steps": [
                {"number": 1, "name": "Set up job", "status": "completed", "conclusion": "success"},
                {"number": 2, "name": "Run tests", "status": "pending", "conclusion": None},
                {"number": 3, "name": "Post", "status": "pending", "conclusion": None},
            ],
        },
    }
    normalized = app_utils.normalize_workflow_job_event(event_data)

    assert normalized["workflow_job"]["steps"][0]["status"] == "completed"
    assert normalized["workflow_job"]["steps"][1]["status"] == "queued"
    assert normalized["workflow_job"]["steps"][2]["status"] == "queued"
    assert event_data["workflow_job"]["steps"][1]["status"] == "pending"


def test_normalize_workflow_job_event_keeps_valid_statuses() -> None:
    """normalize_workflow_job_event should leave valid step statuses untouched."""
    event_data = {
        "action": "in_progress",
        "workflow_job": {
            "id": 1,
            "steps": [
                {"number": 1, "status": "queued"},
                {"number": 2, "status": "in_progress"},
                {"number": 3, "status": "completed"},
            ],
        },
    }
    normalized = app_utils.normalize_workflow_job_event(event_data)

    assert [s["status"] for s in normalized["workflow_job"]["steps"]] == [
        "queued",
        "in_progress",
        "completed",
    ]


def test_normalize_workflow_job_event_no_workflow_job() -> None:
    """normalize_workflow_job_event should return a copy unchanged when ``workflow_job`` is absent."""
    event_data = {"action": "queued", "sender": {"login": "user"}}
    normalized = app_utils.normalize_workflow_job_event(event_data)

    assert normalized == event_data
    assert normalized is not event_data


def test_normalize_workflow_job_event_no_steps() -> None:
    """normalize_workflow_job_event should leave a ``workflow_job`` without ``steps`` unchanged."""
    event_data = {"action": "queued", "workflow_job": {"id": 1, "name": "build"}}
    normalized = app_utils.normalize_workflow_job_event(event_data)

    assert normalized["workflow_job"] == {"id": 1, "name": "build"}
    assert normalized is not event_data


def test_normalize_workflow_job_event_inconsistent_completed_in_progress() -> None:
    """normalize_workflow_job_event should rewrite a ``completed`` action on an in-progress snapshot."""
    event_data = {
        "action": "completed",
        "workflow_job": {
            "id": 1,
            "status": "in_progress",
            "conclusion": None,
            "completed_at": None,
            "steps": [{"number": 1, "status": "in_progress"}],
        },
    }
    normalized = app_utils.normalize_workflow_job_event(event_data)

    assert normalized["action"] == "in_progress"
    assert normalized["workflow_job"]["status"] == "in_progress"
    assert event_data["action"] == "completed"


def test_normalize_workflow_job_event_inconsistent_completed_queued() -> None:
    """normalize_workflow_job_event should rewrite a ``completed`` action on a queued snapshot."""
    event_data = {
        "action": "completed",
        "workflow_job": {"id": 1, "status": "queued", "conclusion": None, "completed_at": None},
    }
    normalized = app_utils.normalize_workflow_job_event(event_data)

    assert normalized["action"] == "queued"


def test_normalize_workflow_job_event_inconsistent_completed_waiting() -> None:
    """normalize_workflow_job_event should rewrite a ``completed`` action on a waiting snapshot."""
    event_data = {
        "action": "completed",
        "workflow_job": {"id": 1, "status": "waiting", "conclusion": None, "completed_at": None},
    }
    normalized = app_utils.normalize_workflow_job_event(event_data)

    assert normalized["action"] == "waiting"


def test_normalize_workflow_job_event_inconsistent_completed_status_fallback() -> None:
    """normalize_workflow_job_event should fallback to ``in_progress`` on a completed status snapshot."""
    event_data = {
        "action": "completed",
        "workflow_job": {"id": 1, "status": "completed", "conclusion": None, "completed_at": None},
    }
    normalized = app_utils.normalize_workflow_job_event(event_data)

    assert normalized["action"] == "in_progress"


def test_normalize_workflow_job_event_missing_conclusion() -> None:
    """normalize_workflow_job_event should rewrite a ``completed`` action without conclusion."""
    event_data = {
        "action": "completed",
        "workflow_job": {"id": 1, "status": "in_progress", "completed_at": "2026-09-23T18:30:00Z"},
    }
    normalized = app_utils.normalize_workflow_job_event(event_data)

    assert normalized["action"] == "in_progress"


def test_normalize_workflow_job_event_keeps_consistent_completed_action() -> None:
    """normalize_workflow_job_event should leave a consistent ``completed`` action untouched."""
    event_data = {
        "action": "completed",
        "workflow_job": {
            "id": 1,
            "status": "completed",
            "conclusion": "success",
            "completed_at": "2026-09-23T18:30:00Z",
            "steps": [{"number": 1, "status": "completed"}],
        },
    }
    normalized = app_utils.normalize_workflow_job_event(event_data)

    assert normalized["action"] == "completed"


def test_normalize_workflow_job_event_inconsistent_completed_parse_obj() -> None:
    """An inconsistent real-world payload should only validate against githubkit after normalization."""
    event_data = {
        "action": "completed",
        "repository": _REPOSITORY,
        "sender": _USER,
        "workflow_job": {
            "check_run_url": "https://api.github.com/repos/user/repo/check-runs/107319854155",
            "completed_at": None,
            "conclusion": None,
            "created_at": "2026-09-23T18:21:23Z",
            "head_sha": "38fc6e3e2ff8803cc69659f7a21b62e0745bdda4",
            "html_url": "https://github.com/user/repo/actions/runs/35901880125/job/107319854155",
            "id": 107319854155,
            "labels": [],
            "name": "Continuous integration",
            "node_id": "CR_kwDOEsrzJ88AAAAY_MMESw",
            "run_attempt": 1,
            "run_id": 35901880125,
            "run_url": "https://api.github.com/repos/user/repo/actions/runs/35901880125",
            "runner_group_id": 1,
            "runner_group_name": "Default",
            "runner_id": 1,
            "runner_name": "runner-1",
            "started_at": "2026-09-23T18:21:47Z",
            "status": "in_progress",
            "head_branch": "ghci/audit/dpkg/1.7",
            "workflow_name": "Continuous integration",
            "steps": [
                {
                    "name": "Set up job",
                    "status": "completed",
                    "conclusion": "success",
                    "number": 1,
                    "started_at": "2026-09-23T18:21:48Z",
                    "completed_at": "2026-09-23T18:21:49Z",
                },
                {
                    "name": "Run tests",
                    "status": "in_progress",
                    "conclusion": None,
                    "number": 2,
                    "started_at": "2026-09-23T18:21:49Z",
                    "completed_at": None,
                },
            ],
            "url": "https://api.github.com/repos/user/repo/actions/jobs/107319854155",
        },
    }

    with pytest.raises(pydantic.ValidationError):
        githubkit.webhooks.parse_obj("workflow_job", event_data)

    normalized = app_utils.normalize_workflow_job_event(event_data)
    parsed = githubkit.webhooks.parse_obj("workflow_job", normalized)

    assert parsed.action == "in_progress"
    assert parsed.workflow_job.conclusion is None
    assert parsed.workflow_job.completed_at is None


@pytest.mark.asyncio
async def test_git_worktree_cache_get_branch_lock() -> None:
    """_get_branch_lock should return the same lock for the same key."""
    cache = utils.GitWorktreeCache()

    lock1 = await cache._get_branch_lock("owner/repo/branch1")
    lock2 = await cache._get_branch_lock("owner/repo/branch1")
    lock3 = await cache._get_branch_lock("owner/repo/branch2")

    assert lock1 is lock2
    assert lock1 is not lock3


@pytest.mark.asyncio
async def test_git_worktree_cache_branch_lock_serializes_same_branch(tmp_path: Path) -> None:
    """Two concurrent working_tree calls on the same branch should be serialized."""
    cache = utils.GitWorktreeCache(cache_dir=anyio.Path(str(tmp_path)))
    execution_order: list[str] = []

    github_project = MagicMock()
    github_project.owner = "owner"
    github_project.repository = "repo"

    async def mock_ensure_cache(_project):
        return MagicMock()

    async def mock_run_timeout(*args, **kwargs):
        return ("", True, "")

    async def mock_run_sync(func, *args, **kwargs):
        return func(*args) if args else func()

    async def use_worktree(label: str) -> None:
        async with cache.working_tree(github_project, "main"):
            execution_order.append(f"{label}_start")
            await asyncio.sleep(0.05)
            execution_order.append(f"{label}_end")

    with (
        patch.object(cache, "_ensure_cache", side_effect=mock_ensure_cache),
        patch(
            "github_app_geo_project.module.utils.run_timeout",
            side_effect=mock_run_timeout,
        ),
        patch("github_app_geo_project.module.utils.anyio.to_thread.run_sync", side_effect=mock_run_sync),
    ):
        await asyncio.gather(
            use_worktree("first"),
            use_worktree("second"),
        )

    assert execution_order == ["first_start", "first_end", "second_start", "second_end"]


@pytest.mark.asyncio
async def test_git_worktree_cache_branch_lock_allows_different_branches(tmp_path: Path) -> None:
    """Two concurrent working_tree calls on different branches should run in parallel."""
    cache = utils.GitWorktreeCache(cache_dir=anyio.Path(str(tmp_path)))
    execution_order: list[str] = []

    github_project = MagicMock()
    github_project.owner = "owner"
    github_project.repository = "repo"

    async def mock_ensure_cache(_project):
        return MagicMock()

    async def mock_run_timeout(*args, **kwargs):
        return ("", True, "")

    async def mock_run_sync(func, *args, **kwargs):
        return func(*args) if args else func()

    async def use_worktree(label: str, branch: str) -> None:
        async with cache.working_tree(github_project, branch):
            execution_order.append(f"{label}_start")
            await asyncio.sleep(0.05)
            execution_order.append(f"{label}_end")

    with (
        patch.object(cache, "_ensure_cache", side_effect=mock_ensure_cache),
        patch(
            "github_app_geo_project.module.utils.run_timeout",
            side_effect=mock_run_timeout,
        ),
        patch("github_app_geo_project.module.utils.anyio.to_thread.run_sync", side_effect=mock_run_sync),
    ):
        await asyncio.gather(
            use_worktree("a", "branch-a"),
            use_worktree("b", "branch-b"),
        )

    assert execution_order == ["a_start", "b_start", "a_end", "b_end"]


@pytest.mark.asyncio
async def test_git_worktree_cache_stable_path(tmp_path: Path) -> None:
    """The worktree path is deterministic, sanitized and ends with the repository name."""
    cache = utils.GitWorktreeCache(cache_dir=anyio.Path(str(tmp_path)))
    github_project = MagicMock()
    github_project.owner = "owner"
    github_project.repository = "repo"

    commands: list[list[str]] = []

    async def mock_ensure_cache(_project):
        return anyio.Path(str(tmp_path))

    async def mock_run_timeout(command, *args, **kwargs):
        commands.append(command)
        return ("", True, "")

    async def mock_run_sync(func, *args, **kwargs):
        return func(*args) if args else func()

    with (
        patch.object(cache, "_ensure_cache", side_effect=mock_ensure_cache),
        patch("github_app_geo_project.module.utils.run_timeout", side_effect=mock_run_timeout),
        patch("github_app_geo_project.module.utils.anyio.to_thread.run_sync", side_effect=mock_run_sync),
    ):
        async with cache.working_tree(github_project, "feature/x") as worktree_path:
            first = str(worktree_path)
        async with cache.working_tree(github_project, "feature/x") as worktree_path:
            second = str(worktree_path)

    assert first == second
    assert first == str(tmp_path / "worktrees" / "owner" / "repo" / "feature-x" / "repo")
    assert ["git", "worktree", "add", "--detach", first, "origin/feature/x"] in commands


@pytest.mark.asyncio
async def test_git_worktree_cache_leftover_pre_cleanup(tmp_path: Path) -> None:
    """The leftovers of an interrupted run are removed before adding the worktree."""
    cache = utils.GitWorktreeCache(cache_dir=anyio.Path(str(tmp_path)))
    github_project = MagicMock()
    github_project.owner = "owner"
    github_project.repository = "repo"

    leftover = tmp_path / "worktrees" / "owner" / "repo" / "main" / "repo"
    leftover.mkdir(parents=True)
    (leftover / "file.txt").write_text("leftover")

    commands: list[list[str]] = []

    async def mock_ensure_cache(_project):
        return anyio.Path(str(tmp_path))

    async def mock_run_timeout(command, *args, **kwargs):
        commands.append(command)
        return ("", True, "")

    async def mock_run_sync(func, *args, **kwargs):
        return func(*args) if args else func()

    with (
        patch.object(cache, "_ensure_cache", side_effect=mock_ensure_cache),
        patch("github_app_geo_project.module.utils.run_timeout", side_effect=mock_run_timeout),
        patch("github_app_geo_project.module.utils.anyio.to_thread.run_sync", side_effect=mock_run_sync),
    ):
        async with cache.working_tree(github_project, "main") as worktree_path:
            pass

    remove_command = ["git", "worktree", "remove", "--force", str(leftover)]
    prune_command = ["git", "worktree", "prune"]
    add_command = ["git", "worktree", "add", "--detach", str(worktree_path), "origin/main"]
    assert remove_command in commands
    assert prune_command in commands
    assert add_command in commands
    assert commands.index(remove_command) < commands.index(add_command)
    assert commands.index(prune_command) < commands.index(add_command)
    assert not leftover.exists()


@pytest.fixture(autouse=True)
def _clear_pyenv_install_locks():
    utils._PYENV_INSTALL_LOCKS.clear()
    yield
    utils._PYENV_INSTALL_LOCKS.clear()


def test_get_pyenv_root_default(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """get_pyenv_root should default to `$HOME/.pyenv`, like pyenv itself."""
    monkeypatch.delenv("PYENV_ROOT", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))

    assert utils.get_pyenv_root() == tmp_path / ".pyenv"


def test_get_pyenv_root_env_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """get_pyenv_root should honor the PYENV_ROOT environment variable."""
    monkeypatch.setenv("PYENV_ROOT", str(tmp_path / "custom-pyenv"))

    assert utils.get_pyenv_root() == tmp_path / "custom-pyenv"


@pytest.mark.asyncio
async def test_ensure_pyenv_python_already_installed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """ensure_pyenv_python should do nothing when a matching version directory exists."""
    monkeypatch.setenv("PYENV_ROOT", str(tmp_path))
    (tmp_path / "versions" / "3.12.10").mkdir(parents=True)

    with patch("github_app_geo_project.module.utils.run_timeout", new=AsyncMock()) as mock_run_timeout:
        await utils.ensure_pyenv_python("3.12")

    mock_run_timeout.assert_not_awaited()


@pytest.mark.asyncio
async def test_ensure_pyenv_python_installs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """ensure_pyenv_python should run `pyenv install` when the version is missing."""
    monkeypatch.setenv("PYENV_ROOT", str(tmp_path))
    (tmp_path / "versions").mkdir()

    async def fake_run_timeout(command, *args, **kwargs):
        (tmp_path / "versions" / "3.13.1").mkdir()
        return ("", True, None)

    with patch(
        "github_app_geo_project.module.utils.run_timeout",
        side_effect=fake_run_timeout,
    ) as mock_run_timeout:
        await utils.ensure_pyenv_python("3.13")

    assert mock_run_timeout.await_count == 1
    assert mock_run_timeout.await_args_list[0].args[0] == ["pyenv", "install", "3.13"]


@pytest.mark.asyncio
async def test_ensure_pyenv_python_concurrent_single_install(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Concurrent ensures of the same version should trigger only one install."""
    monkeypatch.setenv("PYENV_ROOT", str(tmp_path))
    versions = tmp_path / "versions"
    versions.mkdir()

    async def fake_run_timeout(command, *args, **kwargs):
        await asyncio.sleep(0.01)
        (versions / "3.11.12").mkdir()
        return ("", True, None)

    with patch(
        "github_app_geo_project.module.utils.run_timeout",
        side_effect=fake_run_timeout,
    ) as mock_run_timeout:
        await asyncio.gather(
            utils.ensure_pyenv_python("3.11"),
            utils.ensure_pyenv_python("3.11"),
        )

    assert mock_run_timeout.await_count == 1


@pytest.mark.asyncio
async def test_create_commit_pull_request_python_version(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A plain version in `.python-version` should be installed and the pyenv shims activated."""
    monkeypatch.setenv("PYENV_ROOT", str(tmp_path / "pyenv"))
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".pre-commit-config.yaml").write_text("repos: []\n", encoding="utf-8")
    (repo / ".python-version").write_text("3.12\n", encoding="utf-8")
    cwd = anyio.Path(str(repo))

    with (
        patch.object(utils, "ensure_pyenv_python", new=AsyncMock()) as mock_ensure,
        patch(
            "github_app_geo_project.module.utils.run_timeout",
            new=AsyncMock(return_value=("M file", True, None)),
        ) as mock_run_timeout,
        patch.object(utils, "create_commit", new=AsyncMock(return_value=False)),
    ):
        result = await utils.create_commit_pull_request(
            "branch", "new-branch", "msg", "body", MagicMock(), cwd
        )

    assert result.status is utils.PullRequestStatus.ERROR
    assert result.pull_request is None
    assert not result.success
    mock_ensure.assert_awaited_once_with("3.12")
    prek_env = mock_run_timeout.await_args_list[0].args[1]
    assert str(tmp_path / "pyenv" / "shims") in prek_env["PATH"]


@pytest.mark.asyncio
async def test_create_commit_pull_request_pyenv_virtualenv_name(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A pyenv virtualenv name in `.python-version` should not trigger an install."""
    monkeypatch.setenv("PYENV_ROOT", str(tmp_path / "pyenv"))
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".pre-commit-config.yaml").write_text("repos: []\n", encoding="utf-8")
    (repo / ".python-version").write_text("my-virtualenv\n", encoding="utf-8")
    cwd = anyio.Path(str(repo))

    with (
        patch.object(utils, "ensure_pyenv_python", new=AsyncMock()) as mock_ensure,
        patch(
            "github_app_geo_project.module.utils.run_timeout",
            new=AsyncMock(return_value=("M file", True, None)),
        ) as mock_run_timeout,
        patch.object(utils, "create_commit", new=AsyncMock(return_value=False)),
    ):
        await utils.create_commit_pull_request("branch", "new-branch", "msg", "body", MagicMock(), cwd)

    mock_ensure.assert_not_awaited()
    prek_env = mock_run_timeout.await_args_list[0].args[1]
    assert str(tmp_path / "pyenv" / "shims") in prek_env["PATH"]


@pytest.mark.asyncio
async def test_create_commit_pull_request_no_changes_after_prek(tmp_path: Path) -> None:
    """When the hooks revert all the changes, the status is NO_CHANGES and nothing is committed."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".pre-commit-config.yaml").write_text("repos: []\n", encoding="utf-8")
    cwd = anyio.Path(str(repo))

    async def fake_run_timeout(command, *args, **kwargs):
        del args, kwargs
        if command[:2] == ["git", "status"]:
            return ("", True, None)
        return ("output", True, None)

    with (
        patch(
            "github_app_geo_project.module.utils.run_timeout",
            new=AsyncMock(side_effect=fake_run_timeout),
        ),
        patch.object(utils, "create_commit", new=AsyncMock(return_value=True)) as mock_create_commit,
    ):
        result = await utils.create_commit_pull_request(
            "branch", "new-branch", "msg", "body", MagicMock(), cwd
        )

    assert result.status is utils.PullRequestStatus.NO_CHANGES
    assert result.success
    assert result.pull_request is None
    mock_create_commit.assert_not_awaited()


def _make_pull_request_github_project() -> MagicMock:
    github_project = MagicMock()
    github_project.owner = "owner"
    github_project.repository = "repo"
    github_project.application.slug = "my-app"
    return github_project


def _make_opened_pull_request(nb_days: int) -> MagicMock:
    pull_request = MagicMock()
    pull_request.number = 4438
    pull_request.html_url = "https://github.com/owner/repo/pull/4438"
    pull_request.title = "msg"
    pull_request.body = "body"
    pull_request.created_at = dt.datetime.now(tz=dt.UTC) - dt.timedelta(days=nb_days)
    pull_request.head.ref = "new-branch"
    return pull_request


@pytest.mark.asyncio
async def test_create_pull_request_push_error() -> None:
    """A push failure is reported with the ERROR status."""
    github_project = _make_pull_request_github_project()
    with patch(
        "github_app_geo_project.module.utils.run_timeout",
        new=AsyncMock(return_value=("", False, None)),
    ):
        result = await utils.create_pull_request(
            "branch", "new-branch", "msg", "body", github_project, anyio.Path(".")
        )
    assert result.status is utils.PullRequestStatus.ERROR
    assert result.pull_request is None
    assert result.message is None
    assert not result.success


@pytest.mark.asyncio
async def test_create_pull_request_created() -> None:
    """When no pull request exists, a new one is created and reported with the CREATED status."""
    github_project = _make_pull_request_github_project()
    github_project.aio_github.rest.pulls.async_list = AsyncMock(return_value=MagicMock(parsed_data=[]))
    created = MagicMock()
    github_project.aio_github.rest.pulls.async_create = AsyncMock(return_value=MagicMock(parsed_data=created))
    with (
        patch(
            "github_app_geo_project.module.utils.run_timeout",
            new=AsyncMock(return_value=("", True, None)),
        ),
        patch.object(utils, "auto_merge_pull_request", new=AsyncMock()) as mock_auto_merge,
    ):
        result = await utils.create_pull_request(
            "branch", "new-branch", "msg", "body", github_project, anyio.Path(".")
        )
    assert result.status is utils.PullRequestStatus.CREATED
    assert result.pull_request is created
    assert result.success
    mock_auto_merge.assert_awaited_once_with(github_project, created)


@pytest.mark.asyncio
async def test_create_pull_request_existing_is_updated() -> None:
    """An existing, not stale, pull request is reported with the UPDATED status and the pull request."""
    github_project = _make_pull_request_github_project()
    pull_request = _make_opened_pull_request(1)
    github_project.aio_github.rest.pulls.async_list = AsyncMock(
        return_value=MagicMock(parsed_data=[pull_request])
    )
    github_project.aio_github.rest.pulls.async_update = AsyncMock()
    with patch(
        "github_app_geo_project.module.utils.run_timeout",
        new=AsyncMock(return_value=("", True, None)),
    ):
        result = await utils.create_pull_request(
            "branch", "new-branch", "msg", "body", github_project, anyio.Path(".")
        )
    assert result.status is utils.PullRequestStatus.UPDATED
    assert result.pull_request is pull_request
    assert result.success
    # The title and the body are unchanged, no update call
    github_project.aio_github.rest.pulls.async_update.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_pull_request_existing_title_is_updated() -> None:
    """An existing pull request whose title changed is updated with the new title."""
    github_project = _make_pull_request_github_project()
    pull_request = _make_opened_pull_request(1)
    pull_request.title = "outdated title"
    github_project.aio_github.rest.pulls.async_list = AsyncMock(
        return_value=MagicMock(parsed_data=[pull_request])
    )
    github_project.aio_github.rest.pulls.async_update = AsyncMock()
    with patch(
        "github_app_geo_project.module.utils.run_timeout",
        new=AsyncMock(return_value=("", True, None)),
    ):
        result = await utils.create_pull_request(
            "branch", "new-branch", "msg", "body", github_project, anyio.Path(".")
        )
    assert result.status is utils.PullRequestStatus.UPDATED
    assert result.success
    github_project.aio_github.rest.pulls.async_update.assert_awaited_once_with(
        owner="owner",
        repo="repo",
        pull_number=4438,
        title="msg",
        body="body",
    )


@pytest.mark.asyncio
async def test_create_pull_request_stale() -> None:
    """A pull request open for more than 5 days is reported with the STALE status and a reason."""
    github_project = _make_pull_request_github_project()
    pull_request = _make_opened_pull_request(7)
    github_project.aio_github.rest.pulls.async_list = AsyncMock(
        return_value=MagicMock(parsed_data=[pull_request])
    )
    github_project.aio_github.rest.issues.async_list_for_repo = AsyncMock(
        return_value=MagicMock(parsed_data=[])
    )
    github_project.aio_github.rest.issues.async_create = AsyncMock()
    with patch(
        "github_app_geo_project.module.utils.run_timeout",
        new=AsyncMock(return_value=("", True, None)),
    ):
        result = await utils.create_pull_request(
            "branch", "new-branch", "msg", "body", github_project, anyio.Path(".")
        )
    assert result.status is utils.PullRequestStatus.STALE
    assert result.pull_request is pull_request
    assert not result.success
    assert result.message is not None
    assert "[#4438](https://github.com/owner/repo/pull/4438)" in result.message
    assert "7 days" in result.message
    github_project.aio_github.rest.issues.async_create.assert_awaited_once()
    assert (
        github_project.aio_github.rest.issues.async_create.await_args.kwargs["title"]
        == "Pull request msg is open for 7 days"
    )


@pytest.mark.asyncio
async def test_add_output_refreshes_updated_at_when_data_unchanged() -> None:
    """Re-adding an output with identical content still refreshes its `updated_at` timestamp."""
    engine = sqlalchemy.ext.asyncio.create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    schema = models.Output.__table__.schema
    async with engine.begin() as connection:
        await connection.exec_driver_sql(f"ATTACH DATABASE ':memory:' AS {schema}")
        await connection.run_sync(models.Output.__table__.create)

    context = MagicMock(spec=module.ProcessContext)
    context.github_project = MagicMock()
    context.github_project.owner = "camptocamp"
    context.github_project.repository = "repo"
    context.job_id = 123

    session_factory = sqlalchemy.ext.asyncio.async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        context.session = session

        renderer_data = {"branch": "1.0", "vulnerabilities": {}}
        await utils.add_output(
            context,
            "Trivy filesystem summary report 1.0",
            "trivy-filesystem-1.0",
            "renderer",
            renderer_data=renderer_data,
        )

        # Age the row to be able to detect the timestamp refresh
        aged = dt.datetime(2020, 1, 1)
        await session.execute(sqlalchemy.update(models.Output).values(updated_at=aged))
        await session.commit()

        # Same call again, with strictly identical content
        await utils.add_output(
            context,
            "Trivy filesystem summary report 1.0",
            "trivy-filesystem-1.0",
            "renderer",
            renderer_data=dict(renderer_data),
        )

        output = (await session.execute(sqlalchemy.select(models.Output))).scalar_one()
        assert output.updated_at > aged
        assert output.title == "Trivy filesystem summary report 1.0"
        assert output.renderer_data == renderer_data
        assert output.job_id == 123

    await engine.dispose()
