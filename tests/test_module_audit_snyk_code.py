# Copyright (c) 2026, Camptocamp SA

"""Tests for the audit module pull request Snyk Code scan."""

import json
import tempfile
from pathlib import Path
from typing import Any
from unittest import mock
from unittest.mock import AsyncMock, MagicMock

import anyio
import pytest

from github_app_geo_project import module
from github_app_geo_project.module.audit import Audit, _EventData, snyk_code
from github_app_geo_project.module.audit import configuration as audit_configuration

_HIGH_FINDING = {
    "ruleId": "python/SqlInjection",
    "level": "error",
    "message": {"text": "Unsanitized input from an HTTP parameter flows into a SQL query."},
    "locations": [
        {
            "physicalLocation": {
                "artifactLocation": {"uri": "app/views.py"},
                "region": {"startLine": 42},
            },
        },
    ],
}

_MEDIUM_FINDING = {
    "ruleId": "python/Xss",
    "level": "warning",
    "message": {"text": "Cross-site scripting."},
    "locations": [
        {
            "physicalLocation": {
                "artifactLocation": {"uri": "app/templates.py"},
                "region": {"startLine": 10},
            },
        },
    ],
}

_LOW_FINDING = {
    "ruleId": "python/HardcodedSecret",
    "level": "note",
    "message": {"text": "Hardcoded secret."},
    "locations": [
        {
            "physicalLocation": {
                "artifactLocation": {"uri": "app/config.py"},
            },
        },
    ],
}


def _report(results: list[dict[str, Any]] | None) -> str:
    """Build a Snyk Code SARIF report with the given results."""
    runs: list[dict[str, Any]] = [{"tool": {"driver": {"name": "SnykCode"}}}]
    if results is not None:
        runs[0]["results"] = results
    return json.dumps({"version": "2.1.0", "runs": runs})


def _make_worktree_mock(worktree_path: Path) -> MagicMock:
    """Create a mock for the pull request working tree async context manager."""
    mock_cm = MagicMock()
    mock_cm.__aenter__ = AsyncMock(return_value=anyio.Path(worktree_path))
    mock_cm.__aexit__ = AsyncMock(return_value=None)
    return mock_cm


def test_parse_findings_severities_and_locations() -> None:
    """`parse_findings` maps the SARIF levels to severities and the locations to file:line."""
    findings = snyk_code.parse_findings(_report([_HIGH_FINDING, _MEDIUM_FINDING, _LOW_FINDING]))
    assert findings is not None
    assert [finding.identifier for finding in findings] == [
        "python/SqlInjection",
        "python/Xss",
        "python/HardcodedSecret",
    ]
    assert [finding.severity for finding in findings] == ["high", "medium", "low"]
    assert [finding.location for finding in findings] == [
        "app/views.py:42",
        "app/templates.py:10",
        "app/config.py",
    ]
    assert findings[0].title == _HIGH_FINDING["message"]["text"]


def test_parse_findings_no_results() -> None:
    """`parse_findings` returns an empty list when the report has no results."""
    assert snyk_code.parse_findings(_report(None)) == []
    assert snyk_code.parse_findings(_report([])) == []


def test_parse_findings_invalid_json() -> None:
    """`parse_findings` returns None when the output is not a Snyk Code report."""
    assert snyk_code.parse_findings("not json") is None
    assert snyk_code.parse_findings(json.dumps({"error": "Snyk Code is not enabled"})) is None
    assert snyk_code.parse_findings(json.dumps([])) is None


def test_parse_findings_missing_level() -> None:
    """A result without a level defaults to the SARIF warning level (medium)."""
    finding = {key: value for key, value in _HIGH_FINDING.items() if key != "level"}
    findings = snyk_code.parse_findings(_report([finding]))
    assert findings is not None
    assert findings[0].severity == "medium"


async def _run_scan(
    worktree_path: Path,
    stdout: str | None,
    success: bool = True,
    config: audit_configuration.SnykCodeConfiguration | None = None,
) -> tuple[bool, bool, str, list[list[str]]]:
    """Run the scan with the working tree and the Snyk Code command mocked."""
    commands: list[list[str]] = []

    async def run_timeout(
        command: list[str],
        env: dict[str, str] | None,
        timeout: Any,
        *args: Any,
        **kwargs: Any,
    ) -> tuple[str | None, bool, None]:
        del env, timeout, args, kwargs
        commands.append(command)
        return stdout, success, None

    with (
        mock.patch(
            "github_app_geo_project.module.audit.snyk_code.module_utils.GIT_WORKTREE_CACHE"
            ".pull_request_working_tree",
            return_value=_make_worktree_mock(worktree_path),
        ),
        mock.patch(
            "github_app_geo_project.module.audit.snyk_code.module_utils.run_timeout",
            new=run_timeout,
        ),
    ):
        succeeded, action_required, summary = await snyk_code.scan(
            MagicMock(),
            42,
            config or {},
        )
    return succeeded, action_required, summary, commands


@pytest.mark.asyncio
async def test_scan_findings_action_required() -> None:
    """Findings are reported as an `action_required` warning, not a failure."""
    with tempfile.TemporaryDirectory() as tmpdirname:
        worktree_path = Path(tmpdirname) / "repo"
        worktree_path.mkdir()

        succeeded, action_required, summary, commands = await _run_scan(
            worktree_path,
            _report([_HIGH_FINDING, _MEDIUM_FINDING]),
            success=False,
        )

    assert succeeded is True
    assert action_required is True
    assert ":warning:" in summary
    assert "python/SqlInjection in `app/views.py:42`" in summary
    assert "python/Xss in `app/templates.py:10`" in summary

    assert commands[0][:3] == ["snyk", "code", "test"]
    assert "--json" in commands[0]
    assert "--severity-threshold=low" in commands[0]
    assert commands[0][-1] == "."


@pytest.mark.asyncio
async def test_scan_no_findings() -> None:
    """A clean scan is a success without any warning."""
    with tempfile.TemporaryDirectory() as tmpdirname:
        worktree_path = Path(tmpdirname) / "repo"
        worktree_path.mkdir()

        succeeded, action_required, summary, _commands = await _run_scan(worktree_path, _report([]))

    assert succeeded is True
    assert action_required is False
    assert ":heavy_check_mark:" in summary


@pytest.mark.asyncio
async def test_scan_custom_configuration() -> None:
    """The severity threshold and the extra test arguments come from the configuration."""
    with tempfile.TemporaryDirectory() as tmpdirname:
        worktree_path = Path(tmpdirname) / "repo"
        worktree_path.mkdir()

        _succeeded, _action_required, _summary, commands = await _run_scan(
            worktree_path,
            _report([]),
            config={"severity-threshold": "high", "test-arguments": ["--max-depth=1"]},
        )

    assert "--severity-threshold=high" in commands[0]
    assert "--max-depth=1" in commands[0]


@pytest.mark.asyncio
async def test_scan_tool_failure() -> None:
    """Snyk Code failing to run is reported as a failure, not as a warning."""
    with tempfile.TemporaryDirectory() as tmpdirname:
        worktree_path = Path(tmpdirname) / "repo"
        worktree_path.mkdir()

        succeeded, action_required, summary, _commands = await _run_scan(
            worktree_path,
            None,
            success=False,
        )

    assert succeeded is False
    assert action_required is False
    assert ":x:" in summary


@pytest.mark.asyncio
async def test_scan_invalid_report() -> None:
    """An unparsable Snyk Code report is reported as a failure."""
    with tempfile.TemporaryDirectory() as tmpdirname:
        worktree_path = Path(tmpdirname) / "repo"
        worktree_path.mkdir()

        succeeded, action_required, _summary, _commands = await _run_scan(worktree_path, "not json")

    assert succeeded is False
    assert action_required is False


@pytest.mark.asyncio
async def test_scan_many_findings_truncated() -> None:
    """The summary lists at most the configured number of findings."""
    results = [
        {**_HIGH_FINDING, "ruleId": f"python/Rule{index}"}
        for index in range(snyk_code._MAX_REPORTED_FINDINGS + 10)
    ]
    with tempfile.TemporaryDirectory() as tmpdirname:
        worktree_path = Path(tmpdirname) / "repo"
        worktree_path.mkdir()

        _succeeded, action_required, summary, _commands = await _run_scan(worktree_path, _report(results))

    assert action_required is True
    assert f"{snyk_code._MAX_REPORTED_FINDINGS + 10} finding(s)" in summary
    assert "and 10 more findings" in summary


def _pull_request_event(action: str, number: int = 42) -> MagicMock:
    """Create a mock parsed pull request event."""
    event_data = MagicMock()
    event_data.action = action
    event_data.pull_request.number = number
    return event_data


def _process_context(config: dict[str, Any]) -> MagicMock:
    """Create a mock process context of a Snyk Code pull request job."""
    context = MagicMock(spec=module.ProcessContext)
    context.module_event_name = "pull_request"
    context.github_event_name = "pull_request"
    context.github_event_data = {"action": "synchronize"}
    context.module_event_data = _EventData(type="snyk-code-pull-request")
    context.module_config = config
    context.issue_data = ""
    context.service_url = "https://example.com/"
    context.job_id = 1
    context.github_project = MagicMock()
    return context


@pytest.mark.asyncio
async def test_process_snyk_code_pull_request_disabled() -> None:
    """A disabled scan succeeds without running Snyk Code."""
    audit = Audit()
    context = _process_context({"snyk-code": {"enabled": False}})

    with mock.patch(
        "github_app_geo_project.module.audit.audit_snyk_code.scan",
        new=AsyncMock(),
    ) as scan_mock:
        output = await audit.process(context)

    scan_mock.assert_not_awaited()
    assert output.success is True
    assert output.action_required is False
    assert "disabled" in (output.check_output or {})["summary"]


@pytest.mark.asyncio
async def test_process_snyk_code_pull_request_findings() -> None:
    """Findings are mapped to the `action_required` conclusion of the module output."""
    audit = Audit()
    context = _process_context({})

    with (
        mock.patch(
            "github_app_geo_project.module.audit.audit_snyk_code.scan",
            new=AsyncMock(return_value=(True, True, ":warning: 1 finding")),
        ),
        mock.patch("githubkit.webhooks.parse_obj", return_value=_pull_request_event("synchronize")),
    ):
        output = await audit.process(context)

    assert output.success is True
    assert output.action_required is True
    assert output.check_output == {"summary": ":warning: 1 finding"}


@pytest.mark.asyncio
async def test_process_snyk_code_pull_request_tool_failure() -> None:
    """A Snyk Code tool error fails the check run."""
    audit = Audit()
    context = _process_context({})

    with (
        mock.patch(
            "github_app_geo_project.module.audit.audit_snyk_code.scan",
            new=AsyncMock(return_value=(False, False, ":x: Snyk Code failed to run, see the job logs.")),
        ),
        mock.patch("githubkit.webhooks.parse_obj", return_value=_pull_request_event("synchronize")),
    ):
        output = await audit.process(context)

    assert output.success is False
    assert output.action_required is False
