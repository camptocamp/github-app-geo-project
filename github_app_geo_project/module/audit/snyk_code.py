# Copyright (c) 2026, Camptocamp SA

"""Pull request code analysis (SAST) with Snyk Code, part of the audit module."""

import asyncio
import json
import logging
import os
from typing import Any

from github_app_geo_project import configuration
from github_app_geo_project.module import utils as module_utils
from github_app_geo_project.module.audit import configuration as audit_configuration
from github_app_geo_project.module.audit.pull_request import Finding
from github_app_geo_project.settings import settings

_LOGGER = logging.getLogger(__name__)

_MAX_REPORTED_FINDINGS = 50
"""Maximum number of findings listed in the check summary, to keep the summary readable."""

# Don't run two pull request Snyk Code scans in parallel (the scan is long and resource hungry)
_SNYK_CODE_PULL_REQUEST_LOCK = asyncio.Lock()

_LEVEL_SEVERITY = {"error": "high", "warning": "medium", "note": "low", "none": "low"}
"""Snyk Code severity by SARIF result level, Snyk Code does not use the critical severity."""


def parse_findings(stdout: str) -> list[Finding] | None:
    """
    Parse the findings of a ``snyk code test --json`` (SARIF) output.

    Returns ``None`` if the output is not a valid Snyk Code report.
    """
    try:
        report = json.loads(stdout)
    except json.JSONDecodeError:
        _LOGGER.warning("Invalid Snyk Code JSON report")
        return None
    if not isinstance(report, dict):
        _LOGGER.warning("Invalid Snyk Code JSON report, no object at the root")
        return None
    runs = report.get("runs")
    if not isinstance(runs, list):
        _LOGGER.warning("Invalid Snyk Code JSON report, no runs")
        return None
    findings: list[Finding] = []
    for run in runs:
        if not isinstance(run, dict):
            continue
        results = run.get("results")
        if not isinstance(results, list):
            continue
        for result in results:
            if not isinstance(result, dict):
                continue
            findings.append(_result_finding(result))
    return findings


def _result_finding(result: dict[str, Any]) -> Finding:
    """Build a finding from one SARIF result of a Snyk Code report."""
    severity = _LEVEL_SEVERITY.get(str(result.get("level", "warning")), "medium")
    file = ""
    line: int | None = None
    locations = result.get("locations")
    if isinstance(locations, list) and locations and isinstance(locations[0], dict):
        physical_location = locations[0].get("physicalLocation")
        if isinstance(physical_location, dict):
            artifact_location = physical_location.get("artifactLocation")
            if isinstance(artifact_location, dict) and isinstance(artifact_location.get("uri"), str):
                file = artifact_location["uri"]
            region = physical_location.get("region")
            if isinstance(region, dict) and isinstance(region.get("startLine"), int):
                line = region["startLine"]
    message = result.get("message")
    title = str(message.get("text", "")) if isinstance(message, dict) else ""
    return Finding(
        identifier=str(result.get("ruleId", "")),
        severity=severity,
        title=title,
        location=f"{file}:{line}" if line is not None else file,
    )


def _report_lines(ok: bool, findings: list[Finding]) -> list[str]:
    """Build the summary lines of the Snyk Code scan."""
    if not ok:
        return ["**`snyk code test`**: :x: Snyk Code failed to run, see the job logs."]
    if not findings:
        return ["**`snyk code test`**: :heavy_check_mark: No finding with the configured severities."]
    lines = [
        f"**`snyk code test`**: :warning: {len(findings)} finding(s) with the configured severities:",
    ]
    lines.extend(
        f"- `{finding.severity}` {finding.identifier} in `{finding.location}`: {finding.title}"
        for finding in findings[:_MAX_REPORTED_FINDINGS]
    )
    if len(findings) > _MAX_REPORTED_FINDINGS:
        lines.append(f"- ... and {len(findings) - _MAX_REPORTED_FINDINGS} more findings")
    return lines


async def scan(
    github_project: configuration.GithubProject,
    pull_request_number: int,
    config: audit_configuration.SnykCodeConfiguration,
) -> tuple[bool, bool, str]:
    """
    Scan the head of the pull request with Snyk Code.

    Returns the success, whether the findings have to be reported as an
    ``action_required`` warning, and the summary of the check run.
    """
    severity = config.get("severity-threshold", audit_configuration.SNYK_CODE_SEVERITY_THRESHOLD_DEFAULT)
    arguments = config.get("test-arguments", audit_configuration.SNYK_CODE_TEST_ARGUMENTS_DEFAULT)

    async with (
        _SNYK_CODE_PULL_REQUEST_LOCK,
        module_utils.GIT_WORKTREE_CACHE.pull_request_working_tree(
            github_project,
            pull_request_number,
        ) as worktree,
    ):
        stdout, _success, _message = await module_utils.run_timeout(
            [
                "snyk",
                "code",
                "test",
                "--json",
                f"--severity-threshold={severity}",
                *arguments,
                ".",
            ],
            os.environ.copy(),
            settings.audit.timeouts.snyk_code,
            "Snyk Code scan",
            "Snyk Code scan failed",
            "Snyk Code scan timeout",
            worktree,
            error=False,
        )
        # `snyk code test` exits with 1 when it finds issues, its success is not informative;
        # only a parsable SARIF report means the scan ran
        findings = parse_findings(stdout) if stdout else None

    succeeded = findings is not None
    if not succeeded:
        _LOGGER.warning("Snyk Code failed to scan the pull request #%i", pull_request_number)
    elif findings:
        _LOGGER.warning(
            "Snyk Code found %i findings on the pull request #%i",
            len(findings),
            pull_request_number,
        )

    return succeeded, succeeded and bool(findings), "\n".join(_report_lines(succeeded, findings or []))
