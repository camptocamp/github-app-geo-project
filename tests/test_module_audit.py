# Copyright (c) 2026, Camptocamp SA

"""Tests for the audit module."""

import asyncio
import base64
import datetime as dt
import json
import logging
import os
import re
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import anyio
import githubkit.exception
import githubkit_schemas.latest.models
import pytest
import yaml
from multi_repo_automation.editor import JSON5List

from github_app_geo_project import models, module
from github_app_geo_project.module import utils as module_utils
from github_app_geo_project.module.audit import (
    _PRIORITY_TRIVY_FILESYSTEM,
    _TRIVY_FILESYSTEM_KEY,
    Audit,
    _create_pull_request_if_changes,
    _dashboard_vuln_section_versions,
    _EventData,
    _finalize_pull_request_body,
    _fixed_vulnerabilities_markdown,
    _IntermediateStatus,
    _OutputRendererData,
    _pinned_vulnerabilities_markdown,
    _process_config_migration,
    _process_dpkg,
    _process_renovate,
    _process_trivy,
    _process_trivy_filesystem,
    _process_trivy_published,
    _published_dashboard_counts,
    _published_per_version_summaries,
    _published_version_output_slug,
    _PublishedVersionSummary,
    _remove_dashboard_vuln_section,
    _TransversalStatus,
    _TransversalStatusPart,
    _TransversalStatusRepo,
    _TransversalStatusTool,
    _TransversalStatusVulnerabilities,
    _trivy_image_output_slug,
    _TrivyImageDetail,
    _TrivyImagesSummary,
    _TrivySummaryApplication,
    _TrivySummaryImage,
    _vulnerability_status,
    _VulnerabilityStatus,
)
from github_app_geo_project.module.audit import utils as audit_utils
from github_app_geo_project.module.audit.utils import VulnerabilityData
from github_app_geo_project.templates import render_template


def _make_worktree_mock(clone_path: Path) -> MagicMock:
    """Create a mock for GIT_WORKTREE_CACHE.working_tree async context manager."""
    mock_cm = MagicMock()
    mock_cm.__aenter__ = AsyncMock(return_value=anyio.Path(clone_path))
    mock_cm.__aexit__ = AsyncMock(return_value=None)
    return mock_cm


@pytest.mark.asyncio
async def test_process_renovate_default_branch_success():
    """Test successful Renovate update on default branch."""
    context = Mock()
    context.module_event_data = _EventData(version=None)
    context.github_project = Mock()
    context.github_project.default_branch = AsyncMock(return_value="master")
    context.service_url = "https://example.com/"
    context.job_id = 123

    known_versions = ["1.0", "2.0"]
    with tempfile.TemporaryDirectory() as tmpdirname:
        clone_path = Path(tmpdirname) / "repo"
        clone_path.mkdir()
        github_dir = clone_path / ".github"
        github_dir.mkdir()
        renovate_file = github_dir / "renovate.json5"
        renovate_file.write_text("{\n}")

        mock_cm = _make_worktree_mock(clone_path)
        with (
            patch(
                "github_app_geo_project.module.audit.module_utils.GIT_WORKTREE_CACHE.working_tree",
                return_value=mock_cm,
            ),
            patch("github_app_geo_project.module.audit.editor.EditRenovateConfig") as mock_editor,
        ):
            mock_config = MagicMock()
            mock_editor.return_value = MagicMock(
                __aenter__=AsyncMock(return_value=mock_config),
                __aexit__=AsyncMock(return_value=None),
            )

            with patch(
                "github_app_geo_project.module.audit._create_pull_request_if_changes"
            ) as mock_create_pr:
                mock_create_pr.return_value = (True, [], None)

                result = await _process_renovate(context, known_versions)

                assert result == (True, [])
                assert mock_cm.__aenter__.called

                mock_config.__setitem__.assert_called_once_with(
                    "baseBranchPatterns", ["master", "1.0", "2.0"]
                )

                mock_create_pr.assert_called_once()
                pr_call_args = mock_create_pr.call_args
                assert pr_call_args[0][0] == "master"
                assert pr_call_args[0][1] == "ghci/audit/renovate/master"
                assert pr_call_args[0][2] == "Update Renovate configuration"


@pytest.mark.asyncio
async def test_process_renovate_default_branch_no_security_file():
    """Test Renovate update when SECURITY.md is missing."""
    context = Mock()
    context.module_event_data = _EventData(version=None)
    context.github_project = Mock()
    context.github_project.default_branch = AsyncMock(return_value="master")
    context.service_url = "https://example.com/"
    context.job_id = 123

    known_versions = []
    with tempfile.TemporaryDirectory() as tmpdirname:
        clone_path = Path(tmpdirname) / "repo"
        clone_path.mkdir()
        github_dir = clone_path / ".github"
        github_dir.mkdir()
        renovate_file = github_dir / "renovate.json5"
        renovate_file.write_text("{\n}")

        mock_cm = _make_worktree_mock(clone_path)
        with (
            patch(
                "github_app_geo_project.module.audit.module_utils.GIT_WORKTREE_CACHE.working_tree",
                return_value=mock_cm,
            ),
            patch("github_app_geo_project.module.audit.editor.EditRenovateConfig") as mock_editor,
        ):
            mock_config = MagicMock()
            mock_config.__contains__.return_value = True
            mock_editor.return_value = MagicMock(
                __aenter__=AsyncMock(return_value=mock_config),
                __aexit__=AsyncMock(return_value=None),
            )

            with patch(
                "github_app_geo_project.module.audit._create_pull_request_if_changes"
            ) as mock_create_pr:
                mock_create_pr.return_value = (True, [], None)

                result = await _process_renovate(context, known_versions)

                assert result == (True, [])
                mock_config.__setitem__.assert_not_called()
                mock_config.__delitem__.assert_called_once_with("baseBranchPatterns")
                mock_create_pr.assert_called_once()


@pytest.mark.asyncio
async def test_process_renovate_default_branch_up_to_date():
    """The Renovate config is not rewritten when the baseBranchPatterns are already up to date."""
    context = Mock()
    context.module_event_data = _EventData(version=None)
    context.github_project = Mock()
    context.github_project.default_branch = AsyncMock(return_value="master")
    context.service_url = "https://example.com/"
    context.job_id = 123

    known_versions = ["1.0", "2.0"]
    with tempfile.TemporaryDirectory() as tmpdirname:
        clone_path = Path(tmpdirname) / "repo"
        clone_path.mkdir()
        github_dir = clone_path / ".github"
        github_dir.mkdir()
        renovate_file = github_dir / "renovate.json5"
        renovate_file.write_text("{\n}")

        current_patterns = JSON5List()
        for pattern in ["master", "1.0", "2.0"]:
            current_patterns.append(pattern)

        mock_cm = _make_worktree_mock(clone_path)
        with (
            patch(
                "github_app_geo_project.module.audit.module_utils.GIT_WORKTREE_CACHE.working_tree",
                return_value=mock_cm,
            ),
            patch("github_app_geo_project.module.audit.editor.EditRenovateConfig") as mock_editor,
        ):
            mock_config = MagicMock()
            mock_config.get.return_value = current_patterns
            mock_editor.return_value = MagicMock(
                __aenter__=AsyncMock(return_value=mock_config),
                __aexit__=AsyncMock(return_value=None),
            )

            with patch(
                "github_app_geo_project.module.audit._create_pull_request_if_changes"
            ) as mock_create_pr:
                mock_create_pr.return_value = (True, [], None)

                result = await _process_renovate(context, known_versions)

                assert result == (True, [])
                mock_config.__setitem__.assert_not_called()
                mock_config.__delitem__.assert_not_called()
                mock_create_pr.assert_called_once()


@pytest.mark.asyncio
async def test_process_renovate_default_branch_clone_failure():
    """Test failed worktree creation on default branch scenario."""
    context = Mock()
    context.module_event_data = _EventData(version=None)
    context.github_project = Mock()
    context.github_project.default_branch = AsyncMock(return_value="master")

    known_versions = ["1.0", "2.0"]
    mock_cm = MagicMock()
    mock_cm.__aenter__ = AsyncMock(side_effect=ValueError("Failed to update branch master"))
    with (
        patch(
            "github_app_geo_project.module.audit.module_utils.GIT_WORKTREE_CACHE.working_tree",
            return_value=mock_cm,
        ),
        pytest.raises(ValueError, match="Failed to update branch master"),
    ):
        await _process_renovate(context, known_versions)


@pytest.mark.asyncio
async def test_process_renovate_version_cleanup_success():
    """Test successful version cleanup scenario."""
    context = Mock()
    context.module_event_data = _EventData(version="1.0")
    context.github_project = Mock()
    context.github_project.default_branch = AsyncMock(return_value="master")
    context.service_url = "https://example.com/"
    context.job_id = 123
    with tempfile.TemporaryDirectory() as tmpdirname:
        clone_path = Path(tmpdirname) / "repo"
        clone_path.mkdir()
        github_dir = clone_path / ".github"
        github_dir.mkdir()
        renovate_file = github_dir / "renovate.json5"
        renovate_file.write_text("{}")
        security_file = clone_path / "SECURITY.md"
        security_file.write_text("# Security")

        mock_cm = _make_worktree_mock(clone_path)
        with (
            patch(
                "github_app_geo_project.module.audit.module_utils.GIT_WORKTREE_CACHE.working_tree",
                return_value=mock_cm,
            ),
            patch("github_app_geo_project.module.audit._create_pull_request_if_changes") as mock_create_pr,
        ):
            mock_create_pr.return_value = (True, [], None)

            result = await _process_renovate(context, None)

            assert result == (True, [])
            assert not renovate_file.exists()
            assert not security_file.exists()

            mock_create_pr.assert_called_once()
            pr_call_args = mock_create_pr.call_args
            assert pr_call_args[0][0] == "1.0"
            assert pr_call_args[0][1] == "ghci/audit/renovate/1.0"


@pytest.mark.asyncio
async def test_process_renovate_version_cleanup_clone_failure():
    """Test failed worktree creation on version cleanup scenario."""
    context = Mock()
    context.module_event_data = _EventData(version="1.0")
    context.github_project = Mock()
    context.github_project.default_branch = AsyncMock(return_value="master")
    mock_cm = MagicMock()
    mock_cm.__aenter__ = AsyncMock(side_effect=ValueError("Failed to update branch 1.0"))
    with (
        patch(
            "github_app_geo_project.module.audit.module_utils.GIT_WORKTREE_CACHE.working_tree",
            return_value=mock_cm,
        ),
        pytest.raises(ValueError, match="Failed to update branch 1\\.0"),
    ):
        await _process_renovate(context, None)


@pytest.mark.asyncio
async def test_process_renovate_version_cleanup_files_not_exist():
    """Test version cleanup when files don't exist."""
    context = Mock()
    context.module_event_data = _EventData(version="1.0")
    context.github_project = Mock()
    context.github_project.default_branch = AsyncMock(return_value="master")
    context.service_url = "https://example.com/"
    context.job_id = 123
    with tempfile.TemporaryDirectory() as tmpdirname:
        clone_path = Path(tmpdirname) / "repo"
        clone_path.mkdir()

        mock_cm = _make_worktree_mock(clone_path)
        with (
            patch(
                "github_app_geo_project.module.audit.module_utils.GIT_WORKTREE_CACHE.working_tree",
                return_value=mock_cm,
            ),
            patch("github_app_geo_project.module.audit._create_pull_request_if_changes") as mock_create_pr,
        ):
            mock_create_pr.return_value = (True, [], None)

            result = await _process_renovate(context, None)

            assert result == (True, [])
            mock_create_pr.assert_called_once()


@pytest.mark.asyncio
async def test_process_renovate_version_cleanup_pr_creation_failure():
    """Test version cleanup when PR creation fails."""
    context = Mock()
    context.module_event_data = _EventData(version="1.0")
    context.github_project = Mock()
    context.github_project.default_branch = AsyncMock(return_value="master")
    context.service_url = "https://example.com/"
    context.job_id = 123
    with tempfile.TemporaryDirectory() as tmpdirname:
        clone_path = Path(tmpdirname) / "repo"
        clone_path.mkdir()

        mock_cm = _make_worktree_mock(clone_path)
        with (
            patch(
                "github_app_geo_project.module.audit.module_utils.GIT_WORKTREE_CACHE.working_tree",
                return_value=mock_cm,
            ),
            patch("github_app_geo_project.module.audit._create_pull_request_if_changes") as mock_create_pr,
        ):
            mock_create_pr.return_value = (False, ["Error creating PR"], None)

            result = await _process_renovate(context, None)

            assert result == (False, ["Error creating PR"])


def _make_create_pull_request_if_changes_context() -> Mock:
    context = Mock()
    context.module_event_data = _EventData(type="dpkg", version="4.0")
    context.module_config = {}
    context.github_project = Mock()
    context.github_project.owner = "camptocamp"
    context.github_project.repository = "mapfish-print"
    context.service_url = "https://example.com/"
    context.job_id = 123
    return context


@pytest.mark.asyncio
async def test_create_pull_request_if_changes_stale_pull_request() -> None:
    """A pull request open for too long reports the reason instead of the generic error."""
    context = _make_create_pull_request_if_changes_context()

    pull_request = MagicMock()
    pull_request.html_url = "https://github.com/camptocamp/mapfish-print/pull/4438"
    stale_message = (
        "Pull request [#4438](https://github.com/camptocamp/mapfish-print/pull/4438) is open for 7 days"
    )

    diff_proc = MagicMock()
    diff_proc.returncode = 1
    diff_proc.communicate = AsyncMock(return_value=(b"", b""))

    issue_check = module_utils.DashboardIssue("- [ ] <!-- Dpkg 4.0 --> Update dpkg packages\n")

    with (
        tempfile.TemporaryDirectory() as tmpdirname,
        patch("asyncio.create_subprocess_exec", new=AsyncMock(return_value=diff_proc)),
        patch(
            "github_app_geo_project.module.audit.module_utils.run_timeout",
            new=AsyncMock(return_value=("", True, None)),
        ),
        patch.object(audit_utils, "get_pre_commit_config", return_value={}),
        patch.object(
            module_utils,
            "create_commit_pull_request",
            new=AsyncMock(
                return_value=module_utils.PullRequestResult(
                    module_utils.PullRequestStatus.STALE,
                    pull_request,
                    stale_message,
                )
            ),
        ),
        patch("github_app_geo_project.module.audit._LOGGER") as mock_logger,
    ):
        success, short_message, pull_request_url = await _create_pull_request_if_changes(
            "4.0",
            "ghci/audit/dpkg/4.0",
            "Dpkg 4.0",
            "Update dpkg packages",
            context,
            {},
            anyio.Path(tmpdirname),
            issue_check,
        )

    assert success is False
    assert short_message == [stale_message]
    assert pull_request_url == pull_request.html_url
    assert issue_check.get_title("Dpkg 4.0") == f"Dpkg 4.0: {stale_message}"
    mock_logger.error.assert_not_called()


@pytest.mark.asyncio
async def test_create_pull_request_if_changes_error() -> None:
    """A real commit or push failure keeps logging the generic error and reports no message."""
    context = _make_create_pull_request_if_changes_context()

    diff_proc = MagicMock()
    diff_proc.returncode = 1
    diff_proc.communicate = AsyncMock(return_value=(b"", b""))

    issue_check = module_utils.DashboardIssue("- [ ] <!-- Dpkg 4.0 --> Update dpkg packages\n")

    with (
        tempfile.TemporaryDirectory() as tmpdirname,
        patch("asyncio.create_subprocess_exec", new=AsyncMock(return_value=diff_proc)),
        patch(
            "github_app_geo_project.module.audit.module_utils.run_timeout",
            new=AsyncMock(return_value=("", True, None)),
        ),
        patch.object(audit_utils, "get_pre_commit_config", return_value={}),
        patch.object(
            module_utils,
            "create_commit_pull_request",
            new=AsyncMock(return_value=module_utils.PullRequestResult(module_utils.PullRequestStatus.ERROR)),
        ),
        patch("github_app_geo_project.module.audit._LOGGER") as mock_logger,
    ):
        success, short_message, pull_request_url = await _create_pull_request_if_changes(
            "4.0",
            "ghci/audit/dpkg/4.0",
            "Dpkg 4.0",
            "Update dpkg packages",
            context,
            {},
            anyio.Path(tmpdirname),
            issue_check,
        )

    assert success is False
    assert short_message == []
    assert pull_request_url is None
    mock_logger.error.assert_called_once_with("Error while create commit or pull request")


@pytest.mark.asyncio
async def test_create_pull_request_if_changes_no_changes() -> None:
    """The NO_CHANGES status is a success and closes the pull requests of the previous runs."""
    context = _make_create_pull_request_if_changes_context()

    diff_proc = MagicMock()
    diff_proc.returncode = 1
    diff_proc.communicate = AsyncMock(return_value=(b"", b""))

    issue_check = module_utils.DashboardIssue("- [ ] <!-- Dpkg 4.0 --> Update dpkg packages\n")

    with (
        tempfile.TemporaryDirectory() as tmpdirname,
        patch("asyncio.create_subprocess_exec", new=AsyncMock(return_value=diff_proc)),
        patch(
            "github_app_geo_project.module.audit.module_utils.run_timeout",
            new=AsyncMock(return_value=("", True, None)),
        ),
        patch.object(audit_utils, "get_pre_commit_config", return_value={}),
        patch.object(
            module_utils,
            "create_commit_pull_request",
            new=AsyncMock(
                return_value=module_utils.PullRequestResult(module_utils.PullRequestStatus.NO_CHANGES)
            ),
        ),
        patch.object(module_utils, "close_pull_request_issues", new=AsyncMock()) as mock_close,
    ):
        success, short_message, pull_request_url = await _create_pull_request_if_changes(
            "4.0",
            "ghci/audit/dpkg/4.0",
            "Dpkg 4.0",
            "Update dpkg packages",
            context,
            {},
            anyio.Path(tmpdirname),
            issue_check,
        )

    assert success is True
    assert short_message == []
    assert pull_request_url is None
    mock_close.assert_awaited_once_with(
        "ghci/audit/dpkg/4.0",
        "Audit Dpkg 4.0",
        context.github_project,
    )


def test_get_actions_pull_request_closed() -> None:
    """Test that a closed pull request triggers issue closing action."""
    context = Mock()
    context.module_event_name = "pull_request"
    context.github_event_data = {
        "action": "closed",
        "repository": {"default_branch": "master"},
    }

    event_data = Mock()
    event_data.action = "closed"
    event_data.pull_request = Mock()
    event_data.pull_request.number = 1234
    event_data.pull_request.merged = False
    event_data.pull_request.base = Mock()
    event_data.pull_request.base.ref = "master"

    with patch("githubkit.webhooks.parse_obj", return_value=event_data):
        actions = Audit().get_actions(context)

    assert len(actions) == 1
    assert actions[0].data == _EventData(type="close-pull-request-issues")
    assert actions[0].title == "close-pull-request-issues (1234)"


def test_jobs_unique_on() -> None:
    """Test that the audit jobs are unique per owner, repository and event name."""
    assert Audit().jobs_unique_on() == [
        module.Fields.OWNER,
        module.Fields.REPOSITORY,
        module.Fields.MODULE_EVENT_NAME,
    ]


def test_get_actions_pull_request_closed_merged_default_branch_triggers_renovate() -> None:
    """Test that merged pull request on default branch only closes related issues."""
    context = Mock()
    context.module_event_name = "pull_request"
    context.github_event_data = {
        "action": "closed",
        "repository": {"default_branch": "master"},
    }

    event_data = Mock()
    event_data.action = "closed"
    event_data.pull_request = Mock()
    event_data.pull_request.merged = True
    event_data.pull_request.base = Mock()
    event_data.pull_request.base.ref = "master"

    with patch("githubkit.webhooks.parse_obj", return_value=event_data):
        actions = Audit().get_actions(context)

    assert len(actions) == 1
    assert actions[0].data == _EventData(type="close-pull-request-issues")


def test_get_actions_pull_request_closed_merged_non_default_branch_no_renovate() -> None:
    """Test that merged pull request on non-default branch does not trigger Renovate."""
    context = Mock()
    context.module_event_name = "pull_request"
    context.github_event_data = {
        "action": "closed",
        "repository": {"default_branch": "master"},
    }

    event_data = Mock()
    event_data.action = "closed"
    event_data.pull_request = Mock()
    event_data.pull_request.merged = True
    event_data.pull_request.base = Mock()
    event_data.pull_request.base.ref = "4.0.0"

    with patch("githubkit.webhooks.parse_obj", return_value=event_data):
        actions = Audit().get_actions(context)

    assert len(actions) == 1
    assert actions[0].data == _EventData(type="close-pull-request-issues")


@pytest.mark.asyncio
async def test_process_close_pull_request_issues_action() -> None:
    """Test processing close-pull-request-issues event data."""
    context = Mock()
    context.module_event_data = _EventData(type="close-pull-request-issues")
    context.github_event_data = {"action": "closed"}
    context.github_project = Mock()
    context.issue_data = ""

    event_data = Mock()
    event_data.pull_request = Mock()
    event_data.pull_request.number = 42
    event_data.pull_request.title = "Audit Trivy filesystem check/fix prod-2-9-advance"

    with (
        patch("githubkit.webhooks.parse_obj", return_value=event_data),
        patch(
            "github_app_geo_project.module.audit.module_utils.close_pull_request_related_issues",
            new=AsyncMock(),
        ) as mock_close_related,
    ):
        result = await Audit().process(context)

    mock_close_related.assert_awaited_once_with(context.github_project, 42, event_data.pull_request.title)
    assert result.success is True


def test_get_actions_push_security_md_on_default_branch_triggers_renovate() -> None:
    """Test that SECURITY.md change on default branch triggers outdated and renovate."""
    context = Mock()
    context.module_event_name = "push"
    context.github_event_data = {"ref": "refs/heads/master"}

    event_data = Mock()
    event_data.commits = [Mock(modified=["SECURITY.md"], added=[], removed=[])]
    event_data.ref = "refs/heads/master"
    event_data.repository = Mock()
    event_data.repository.default_branch = "master"

    with patch("githubkit.webhooks.parse_obj", return_value=event_data):
        actions = Audit().get_actions(context)

    assert len(actions) == 2
    assert actions[0].data == _EventData(type="outdated")
    assert actions[1].data == _EventData(type="renovate")


def test_get_actions_push_security_md_on_non_default_branch_no_renovate() -> None:
    """Test that SECURITY.md change on non-default branch does not trigger renovate."""
    context = Mock()
    context.module_event_name = "push"
    context.github_event_data = {"ref": "refs/heads/4.0.0"}

    event_data = Mock()
    event_data.commits = [Mock(modified=["SECURITY.md"], added=[], removed=[])]
    event_data.ref = "refs/heads/4.0.0"
    event_data.repository = Mock()
    event_data.repository.default_branch = "master"

    with patch("githubkit.webhooks.parse_obj", return_value=event_data):
        actions = Audit().get_actions(context)

    assert len(actions) == 1
    assert actions[0].data == _EventData(type="outdated")


def test_vulnerability_data_structure() -> None:
    """Test VulnerabilityData creation."""

    vuln = VulnerabilityData(
        file="requirements.txt",
        package_name="django",
        package_version="3.2.0",
        package_manager="pip",
        severity="high",
        vulnerability_id="SNYK-PYTHON-DJANGO-123456",
        cve_ids=["CVE-2024-12345"],
        cwe_ids=["CWE-79"],
        title="[HIGH] django@3.2.0: [CVE-2024-12345]",
        fixed_in=["3.2.1"],
        is_upgradable=True,
        is_patchable=False,
    )
    assert vuln.file == "requirements.txt"
    assert vuln.severity == "high"
    assert vuln.cve_ids == ["CVE-2024-12345"]
    assert vuln.cwe_ids == ["CWE-79"]


def test_severity_order() -> None:
    """Test severity ordering."""
    from github_app_geo_project.module.audit.utils import SEVERITY_ORDER

    assert SEVERITY_ORDER["low"] < SEVERITY_ORDER["medium"]
    assert SEVERITY_ORDER["medium"] < SEVERITY_ORDER["high"]
    assert SEVERITY_ORDER["high"] < SEVERITY_ORDER["critical"]


def test_vulnerability_deduplication() -> None:
    """Test that VulnerabilityData with same (vulnerability_id, package_version) for the same file is deduplicated."""

    vuln1 = VulnerabilityData(
        file="pyproject.toml",
        package_name="black",
        package_version="24.3.0",
        package_manager="pip",
        severity="high",
        vulnerability_id="SNYK-PYTHON-BLACK-15518063",
        cve_ids=["CVE-2024-12345"],
        cwe_ids=["CWE-22"],
        title="[HIGH] black@24.3.0: [SNYK-PYTHON-BLACK-15518063]",
        fixed_in=["26.3.1"],
        is_upgradable=True,
        is_patchable=False,
    )
    vuln2 = VulnerabilityData(
        file="pyproject.toml",
        package_name="black",
        package_version="24.3.0",
        package_manager="pip",
        severity="high",
        vulnerability_id="SNYK-PYTHON-BLACK-15518063",
        cve_ids=["CVE-2024-12345"],
        cwe_ids=["CWE-22"],
        title="[HIGH] black@24.3.0: [SNYK-PYTHON-BLACK-15518063]",
        fixed_in=["26.3.1"],
        is_upgradable=True,
        is_patchable=False,
    )
    vuln3 = VulnerabilityData(
        file="pyproject.toml",
        package_name="black",
        package_version="24.3.0",
        package_manager="pip",
        severity="high",
        vulnerability_id="SNYK-PYTHON-BLACK-15518063",
        cve_ids=["CVE-2024-12345"],
        cwe_ids=["CWE-22"],
        title="[HIGH] black@24.3.0: [SNYK-PYTHON-BLACK-15518063]",
        fixed_in=["26.3.1"],
        is_upgradable=True,
        is_patchable=False,
    )

    file_vulnerabilities: dict[str, list[VulnerabilityData]] = {}
    for vuln in [vuln1, vuln2, vuln3]:
        existing = file_vulnerabilities.setdefault(vuln.file, [])
        if not any(
            v.vulnerability_id == vuln.vulnerability_id and v.package_version == vuln.package_version
            for v in existing
        ):
            existing.append(vuln)

    assert len(file_vulnerabilities["pyproject.toml"]) == 1
    assert file_vulnerabilities["pyproject.toml"][0].vulnerability_id == "SNYK-PYTHON-BLACK-15518063"


def test_vulnerability_deduplication_different_versions() -> None:
    """Test that different versions of the same vulnerability are not considered duplicates."""

    vuln1 = VulnerabilityData(
        file="pyproject.toml",
        package_name="black",
        package_version="24.3.0",
        package_manager="pip",
        severity="high",
        vulnerability_id="SNYK-PYTHON-BLACK-15518063",
        cve_ids=["CVE-2024-12345"],
        cwe_ids=["CWE-22"],
        title="[HIGH] black@24.3.0: [SNYK-PYTHON-BLACK-15518063]",
        fixed_in=["26.3.1"],
        is_upgradable=True,
        is_patchable=False,
    )
    vuln2 = VulnerabilityData(
        file="pyproject.toml",
        package_name="black",
        package_version="26.3.1",
        package_manager="pip",
        severity="high",
        vulnerability_id="SNYK-PYTHON-BLACK-15518063",
        cve_ids=["CVE-2024-12345"],
        cwe_ids=["CWE-22"],
        title="[HIGH] black@26.3.1: [SNYK-PYTHON-BLACK-15518063]",
        fixed_in=["26.3.1"],
        is_upgradable=True,
        is_patchable=False,
    )

    file_vulnerabilities: dict[str, list[VulnerabilityData]] = {}
    for vuln in [vuln1, vuln2]:
        existing = file_vulnerabilities.setdefault(vuln.file, [])
        if not any(
            v.vulnerability_id == vuln.vulnerability_id and v.package_version == vuln.package_version
            for v in existing
        ):
            existing.append(vuln)

    assert len(file_vulnerabilities["pyproject.toml"]) == 2


def test_issue_body_cleanup() -> None:
    """Test that non-action items are removed from the issue body."""
    from github_app_geo_project.module import utils as module_utils

    DashboardIssue = module_utils.DashboardIssue

    issue = DashboardIssue(
        "## Audit (dpkg/Renovate/Trivy)\n"
        "\n"
        "- [ ] <!-- outdated --> Check outdated version\n"
        "- [ ] <!-- trivy-filesystem --> Check security vulnerabilities in the dependencies with Trivy\n"
        "- [ ] <!-- dpkg --> Update dpkg packages\n"
        "\n"
        "==== pyproject.toml\n"
        "- [HIGH] black@24.3.0: ..\n"
        "==== requirements.txt\n"
        "- [HIGH] dulwich@0.21.7: ..\n"
    )
    issue.issue = [item for item in issue.issue if isinstance(item, module_utils.DashboardIssueItem)]
    result = issue.to_string()
    assert "==== pyproject.toml" not in result
    assert "==== requirements.txt" not in result
    assert "[HIGH]" not in result
    assert "Check outdated version" in result
    assert "Check security vulnerabilities in the dependencies with Trivy" in result
    assert "Update dpkg packages" in result


@pytest.mark.asyncio
async def test_process_archived_repository() -> None:
    from github_app_geo_project.module.audit import Audit

    audit = Audit()
    context = Mock()
    context.module_event_data = _EventData(type="outdated")
    context.github_project = Mock()
    context.github_project.owner = "camptocamp"
    context.github_project.repository = "archived-repo"
    context.module_config = {}
    context.github_event_data = {"type": "event", "name": "daily"}

    github = MagicMock()
    context.github_project.aio_github = github
    rest = MagicMock()
    github.rest = rest
    repos = AsyncMock()
    rest.repos = repos
    response = MagicMock()
    response.parsed_data.archived = True
    repos.async_get.return_value = response

    result = await audit.process(context)
    assert result.success is True
    repos.async_get.assert_called_once_with(
        owner="camptocamp",
        repo="archived-repo",
    )


@pytest.mark.asyncio
async def test_use_python_version_lazy_install(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """_use_python_version should lazily install the Python version and add the pyenv bin to PATH."""
    from github_app_geo_project.module.audit import _use_python_version

    monkeypatch.setenv("PYENV_ROOT", str(tmp_path))
    bin_dir = tmp_path / "versions" / "3.12.10" / "bin"
    bin_dir.mkdir(parents=True)

    mock_proc = MagicMock()
    mock_proc.communicate = AsyncMock(return_value=(b"Python 3.12.10", b""))
    mock_proc.returncode = 0

    with (
        patch(
            "github_app_geo_project.module.audit.module_utils.ensure_pyenv_python",
            new=AsyncMock(),
        ) as mock_ensure,
        patch("asyncio.create_subprocess_exec", new=AsyncMock(return_value=mock_proc)),
    ):
        env = await _use_python_version("3.12", anyio.Path(str(tmp_path)))

    mock_ensure.assert_awaited_once_with("3.12")
    assert str(bin_dir) in env["PATH"]


def test_get_fnm_root_env_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """get_fnm_root should honor the FNM_DIR environment variable."""
    monkeypatch.setenv("FNM_DIR", str(tmp_path / "custom-fnm"))

    assert str(audit_utils.get_fnm_root()) == str(tmp_path / "custom-fnm")


@pytest.mark.asyncio
async def test_find_node_version_spec_nvmrc_priority(tmp_path: Path) -> None:
    """`.nvmrc` should take precedence over `.node-version` and `.tool-versions`."""
    (tmp_path / ".nvmrc").write_text("24\n")
    (tmp_path / ".node-version").write_text("20.11.0\n")
    (tmp_path / ".tool-versions").write_text("nodejs 18.20.0\n")

    assert await audit_utils.find_node_version_spec(anyio.Path(str(tmp_path))) == "24"


@pytest.mark.asyncio
async def test_find_node_version_spec_fallbacks(tmp_path: Path) -> None:
    """An empty `.nvmrc` should fall back to `.node-version`, then to the `.tool-versions` `nodejs` entry."""
    (tmp_path / ".nvmrc").write_text("\n")
    (tmp_path / ".node-version").write_text("v20.11.0\n")
    assert await audit_utils.find_node_version_spec(anyio.Path(str(tmp_path))) == "v20.11.0"

    (tmp_path / ".node-version").unlink()
    (tmp_path / ".tool-versions").write_text("python 3.13.0\nnodejs 22.14.0\n")
    assert await audit_utils.find_node_version_spec(anyio.Path(str(tmp_path))) == "22.14.0"


@pytest.mark.asyncio
async def test_find_node_version_spec_none(tmp_path: Path) -> None:
    """Without any version file the Node.js version specification should be None."""
    assert await audit_utils.find_node_version_spec(anyio.Path(str(tmp_path))) is None


@pytest.mark.asyncio
async def test_ensure_fnm_node(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """ensure_fnm_node should run `fnm install` in the fnm root."""
    monkeypatch.setenv("FNM_DIR", str(tmp_path / "fnm"))
    audit_utils._NODE_INSTALL_LOCKS.clear()

    with patch(
        "github_app_geo_project.module.utils.run_timeout",
        new=AsyncMock(return_value=("", True, None)),
    ) as mock_run_timeout:
        assert await audit_utils.ensure_fnm_node("24.11.0") is True

    assert mock_run_timeout.await_args_list[0].args[0] == ["fnm", "install", "24.11.0"]
    assert (tmp_path / "fnm").is_dir()
    audit_utils._NODE_INSTALL_LOCKS.clear()


@pytest.mark.asyncio
async def test_ensure_fnm_node_concurrent_single_install(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Concurrent ensures of the same version should be serialized by the per-version lock."""
    monkeypatch.setenv("FNM_DIR", str(tmp_path / "fnm"))
    audit_utils._NODE_INSTALL_LOCKS.clear()
    running = 0
    max_running = 0

    async def fake_run_timeout(command, *args, **kwargs):
        nonlocal running, max_running
        running += 1
        max_running = max(max_running, running)
        await asyncio.sleep(0.01)
        running -= 1
        return ("", True, None)

    with patch(
        "github_app_geo_project.module.utils.run_timeout",
        side_effect=fake_run_timeout,
    ):
        await asyncio.gather(
            audit_utils.ensure_fnm_node("24.11.0"),
            audit_utils.ensure_fnm_node("24.11.0"),
        )

    assert max_running == 1
    audit_utils._NODE_INSTALL_LOCKS.clear()


@pytest.mark.asyncio
async def test_select_node_version_success(tmp_path: Path) -> None:
    """_select_node_version should install the pinned version and prepend its bin directory to PATH."""
    (tmp_path / ".nvmrc").write_text("24\n")
    env = {"PATH": "/usr/bin"}

    with (
        patch(
            "github_app_geo_project.module.audit.utils.ensure_fnm_node",
            new=AsyncMock(return_value=True),
        ) as mock_ensure,
        patch(
            "github_app_geo_project.module.utils.run_timeout",
            new=AsyncMock(
                return_value=("/opt/fnm/node-versions/v24.11.0/installation/bin/node\n", True, None),
            ),
        ) as mock_run_timeout,
    ):
        await audit_utils._select_node_version(env, anyio.Path(str(tmp_path)))

    mock_ensure.assert_awaited_once_with("24")
    assert mock_run_timeout.await_args_list[0].args[0] == [
        "fnm",
        "exec",
        "--using=24",
        "--",
        "node",
        "-p",
        "process.execPath",
    ]
    assert env["PATH"] == "/opt/fnm/node-versions/v24.11.0/installation/bin:/usr/bin"


@pytest.mark.asyncio
async def test_select_node_version_no_file(tmp_path: Path) -> None:
    """Without a version file _select_node_version should leave the environment untouched."""
    env = {"PATH": "/usr/bin"}

    with patch(
        "github_app_geo_project.module.audit.utils.ensure_fnm_node",
        new=AsyncMock(),
    ) as mock_ensure:
        await audit_utils._select_node_version(env, anyio.Path(str(tmp_path)))

    mock_ensure.assert_not_awaited()
    assert env["PATH"] == "/usr/bin"


@pytest.mark.asyncio
async def test_select_node_version_install_failure(tmp_path: Path) -> None:
    """On fnm install failure the system Node.js should be kept."""
    (tmp_path / ".nvmrc").write_text("24\n")
    env = {"PATH": "/usr/bin"}

    with (
        patch(
            "github_app_geo_project.module.audit.utils.ensure_fnm_node",
            new=AsyncMock(return_value=False),
        ),
        patch("github_app_geo_project.module.utils.run_timeout", new=AsyncMock()) as mock_run_timeout,
    ):
        await audit_utils._select_node_version(env, anyio.Path(str(tmp_path)))

    mock_run_timeout.assert_not_awaited()
    assert env["PATH"] == "/usr/bin"


@pytest.mark.asyncio
async def test_select_node_version_resolve_failure(tmp_path: Path) -> None:
    """If the installation directory cannot be resolved the system Node.js should be kept."""
    (tmp_path / ".nvmrc").write_text("lts/*\n")
    env = {"PATH": "/usr/bin"}

    with (
        patch(
            "github_app_geo_project.module.audit.utils.ensure_fnm_node",
            new=AsyncMock(return_value=True),
        ),
        patch(
            "github_app_geo_project.module.utils.run_timeout",
            new=AsyncMock(return_value=(None, False, None)),
        ),
    ):
        await audit_utils._select_node_version(env, anyio.Path(str(tmp_path)))

    assert env["PATH"] == "/usr/bin"


async def _aiter(items):
    for item in items:
        yield item


def _make_request_failed_exception(status_code: int) -> githubkit.exception.RequestFailed:
    response = MagicMock()
    response.status_code = status_code
    return githubkit.exception.RequestFailed(response)


def _named_mock(**attributes) -> MagicMock:
    mock = MagicMock()
    for key, value in attributes.items():
        setattr(mock, key, value)
    return mock


def _cleanup_context(known_versions, branches, issues, outputs) -> Mock:
    """Build a mocked ProcessContext for the audit cleanup job."""
    context = Mock()
    context.module_event_data = _EventData(type="cleanup", known_versions=known_versions)
    context.github_event_data = {}
    context.issue_data = (
        "- [ ] <!-- outdated --> Check outdated version\n"
        "- [ ] <!-- snyk --> Check security vulnerabilities with Snyk\n"
        "- [ ] <!-- dpkg --> Update dpkg packages\n"
    )
    context.service_url = "https://example.com/"
    context.job_id = 42
    context.github_project = MagicMock()
    context.github_project.owner = "owner"
    context.github_project.repository = "repo"
    context.github_project.application.slug = "my-app"
    context.github_project.aio_github.paginate = MagicMock(side_effect=[_aiter(branches), _aiter(issues)])
    context.github_project.aio_github.rest.issues.async_update = AsyncMock()

    outputs_result = MagicMock()
    outputs_result.scalars.return_value = outputs
    context.session = MagicMock()
    context.session.execute = AsyncMock(return_value=outputs_result)
    context.session.delete = AsyncMock()
    context.session.commit = AsyncMock()
    return context


@pytest.mark.asyncio
async def test_process_cleanup_everything_clean() -> None:
    """Without leftovers the cleanup job reports a clean situation."""
    context = _cleanup_context(
        ["1.2", "master"],
        [_named_mock(name="ghci/audit/renovate/master"), _named_mock(name="ghci/audit/trivy-filesystem/1.2")],
        [],
        [_named_mock(name="trivy-filesystem-1.2")],
    )

    with patch(
        "github_app_geo_project.module.audit.module_utils.close_pull_request_issues",
        new=AsyncMock(),
    ) as mock_close:
        result = await Audit().process(context)

    mock_close.assert_not_awaited()
    context.session.delete.assert_not_awaited()
    assert result.success is True
    assert result.check_output == {"summary": "Cleanup: Everything is clean"}
    assert result.updated_transversal_status is True
    assert result.intermediate_status is not None
    cleanup_status = result.intermediate_status.status.types["Cleanup"]
    assert cleanup_status.status == "success"
    assert cleanup_status.summary == "Everything is clean"


@pytest.mark.asyncio
async def test_process_cleanup_removes_leftovers() -> None:
    """The cleanup job closes the leftovers of versions removed from SECURITY.md and reports them."""
    issues = [
        _named_mock(
            title="Pull request Audit Trivy filesystem check/fix 1.1 is open for 14 days",
            number=101,
            html_url="https://github.com/owner/repo/issues/101",
        ),
        _named_mock(
            title="Pull request Audit Cleanup Renovate configuration for version 2.0 is open for 7 days",
            number=102,
            html_url="https://github.com/owner/repo/issues/102",
        ),
        _named_mock(
            title="Pull request Audit Trivy filesystem check/fix 1.2 is open for 6 days",
            number=103,
            html_url="https://github.com/owner/repo/issues/103",
        ),
    ]
    context = _cleanup_context(
        ["1.2", "master"],
        [
            _named_mock(name="ghci/audit/trivy-filesystem/1.1"),
            _named_mock(name="ghci/audit/renovate/2.0"),
            _named_mock(name="ghci/audit/trivy-filesystem/1.2"),
        ],
        issues,
        [_named_mock(name="trivy-filesystem-1.1"), _named_mock(name="trivy-filesystem-1.2")],
    )

    with patch(
        "github_app_geo_project.module.audit.module_utils.close_pull_request_issues",
        new=AsyncMock(),
    ) as mock_close:
        result = await Audit().process(context)

    assert [list(call.args)[:2] for call in mock_close.await_args_list] == [
        ["ghci/audit/trivy-filesystem/1.1", f"Audit {_TRIVY_FILESYSTEM_KEY} 1.1"],
        ["ghci/audit/renovate/2.0", "Audit Cleanup Renovate configuration for version 2.0"],
    ]
    closed_issues = [
        call.kwargs["issue_number"]
        for call in context.github_project.aio_github.rest.issues.async_update.await_args_list
    ]
    assert closed_issues == [101, 102]
    context.session.delete.assert_awaited_once()
    assert context.session.delete.await_args is not None
    assert context.session.delete.await_args.args[0].name == "trivy-filesystem-1.1"
    context.session.commit.assert_awaited_once()
    assert result.check_output is not None
    assert result.check_output["summary"] == "Cleanup: 5 leftover(s) removed"
    assert "trivy-filesystem-1.1" in result.check_output["text"]
    assert result.intermediate_status is not None
    assert result.intermediate_status.status.types["Cleanup"].summary == "5 leftover(s) removed"


@pytest.mark.asyncio
async def test_process_cleanup_removes_snyk_leftovers_of_supported_versions() -> None:
    """The leftovers of the removed Snyk audit are cleaned on every version."""
    issues = [
        _named_mock(
            title="Pull request Audit Snyk check/fix 1.2 is open for 6 days",
            number=101,
            html_url="https://github.com/owner/repo/issues/101",
        ),
    ]
    context = _cleanup_context(
        ["1.2", "master"],
        [_named_mock(name="ghci/audit/snyk/1.2")],
        issues,
        [_named_mock(name="snyk-1.2")],
    )

    with patch(
        "github_app_geo_project.module.audit.module_utils.close_pull_request_issues",
        new=AsyncMock(),
    ) as mock_close:
        result = await Audit().process(context)

    mock_close.assert_awaited_once_with(
        "ghci/audit/snyk/1.2",
        "Audit Snyk check/fix 1.2",
        context.github_project,
    )
    closed_issues = [
        call.kwargs["issue_number"]
        for call in context.github_project.aio_github.rest.issues.async_update.await_args_list
    ]
    assert closed_issues == [101]
    context.session.delete.assert_awaited_once()
    assert context.session.delete.await_args is not None
    assert context.session.delete.await_args.args[0].name == "snyk-1.2"
    assert result.check_output is not None
    assert result.check_output["summary"] == "Cleanup: 3 leftover(s) removed"
    assert "snyk-1.2" in result.check_output["text"]


@pytest.mark.asyncio
async def test_process_cleanup_trivy_images_detail_outputs() -> None:
    """The `trivy-images-<branch>--<image>` detail pages belong to their branch."""
    context = _cleanup_context(
        ["1.2"],
        [],
        [],
        [
            _named_mock(name="trivy-images-main--ghcr-io-img-abcd1234"),
            _named_mock(name="trivy-images-1.2--ghcr-io-img-abcd1234"),
            _named_mock(name="trivy-images-main"),
        ],
    )

    with patch(
        "github_app_geo_project.module.audit.module_utils.close_pull_request_issues",
        new=AsyncMock(),
    ):
        result = await Audit().process(context)

    deleted = [call.args[0].name for call in context.session.delete.await_args_list]
    assert deleted == ["trivy-images-main--ghcr-io-img-abcd1234", "trivy-images-main"]
    assert result.check_output is not None
    assert result.check_output["summary"] == "Cleanup: 2 leftover(s) removed"


@pytest.mark.asyncio
async def test_process_cleanup_without_known_versions_clears_dashboard() -> None:
    """Without any known version (SECURITY.md removed) all the checks are removed from the dashboard."""
    context = _cleanup_context(None, [], [], [])

    with patch(
        "github_app_geo_project.module.audit.module_utils.close_pull_request_issues",
        new=AsyncMock(),
    ):
        result = await Audit().process(context)

    assert result.dashboard is not None
    assert "<!-- outdated -->" not in result.dashboard
    assert "<!-- snyk -->" not in result.dashboard
    assert "<!-- dpkg -->" not in result.dashboard


@pytest.mark.asyncio
async def test_update_transversal_status_prunes_stale_types() -> None:
    """The stale transversal status types are pruned when known_types is set."""
    context = Mock()
    context.github_project.owner = "owner"
    context.github_project.repository = "repo"

    transversal = _TransversalStatus(
        updated={"owner/repo": dt.datetime.now(dt.UTC)},
        repositories={
            "owner/repo": _TransversalStatusRepo(
                types={
                    "Outdated version": _TransversalStatusTool(name="Outdated version", status="success"),
                    "Trivy images 1.1": _TransversalStatusTool(name="Trivy images 1.1", status="success"),
                    "Dpkg 1.1": _TransversalStatusTool(name="Dpkg 1.1", status="success"),
                }
            )
        },
    )
    intermediate = _IntermediateStatus(
        status=_TransversalStatusRepo(),
        known_types=["Outdated version", "Trivy images 1.2", "Cleanup"],
    )

    result = await Audit().update_transversal_status(context, intermediate, transversal)

    types = result.repositories["owner/repo"].types
    assert "Outdated version" in types
    assert "Trivy images 1.1" not in types
    assert "Dpkg 1.1" not in types


@pytest.mark.asyncio
async def test_update_transversal_status_merges_without_known_types() -> None:
    """Without known_types the transversal status types are only merged, never pruned."""
    context = Mock()
    context.github_project.owner = "owner"
    context.github_project.repository = "repo"

    transversal = _TransversalStatus(
        updated={"owner/repo": dt.datetime.now(dt.UTC)},
        repositories={
            "owner/repo": _TransversalStatusRepo(
                types={
                    "Trivy images 1.1": _TransversalStatusTool(name="Trivy images 1.1", status="success"),
                }
            )
        },
    )
    intermediate = _IntermediateStatus(
        status=_TransversalStatusRepo(
            types={
                "Trivy images 1.2": _TransversalStatusTool(name="Trivy images 1.2", status="success"),
            }
        ),
    )

    result = await Audit().update_transversal_status(context, intermediate, transversal)

    types = result.repositories["owner/repo"].types
    assert "Trivy images 1.1" in types
    assert "Trivy images 1.2" in types


@pytest.mark.asyncio
async def test_process_fan_out_prunes_stale_sections_and_types() -> None:
    """The fan-out removes the legacy dashboard sections and prepares the transversal status pruning."""
    context = Mock()
    context.module_event_data = _EventData(dpkg=True)
    context.github_event_data = {}
    context.module_config = {"version-mapping": {}}
    context.issue_data = (
        "- [ ] <!-- outdated --> Check outdated version\n"
        "- [ ] <!-- snyk --> Check security vulnerabilities with Snyk\n"
        "\n"
        "<!-- vulns-1.0 -->\n"
        "- old vulnerability\n"
        "<!-- /vulns-1.0 -->\n"
        "=== 1.1\n"
        "- [HIGH] foo@1.0\n"
        "=== 1.2\n"
        "- [HIGH] bar@2.0\n"
    )
    context.github_project = MagicMock()
    context.github_project.owner = "owner"
    context.github_project.repository = "repo"
    context.github_project.default_branch = AsyncMock(return_value="master")

    security_file = MagicMock(spec=githubkit_schemas.latest.models.ContentFile)
    security_file.content = base64.b64encode(b"# Security policy").decode("utf-8")

    async def async_get_content(owner, repo, path):
        if path == "SECURITY.md":
            return MagicMock(parsed_data=security_file)
        raise _make_request_failed_exception(404)

    context.github_project.aio_github.rest.repos.async_get_content = AsyncMock(side_effect=async_get_content)

    with patch("github_app_geo_project.module.audit.security_md.Security") as mock_security:
        mock_security.return_value.branches.return_value = ["1.2"]
        result = await Audit().process(context)

    assert result.dashboard is not None
    assert "vulns-1.0" not in result.dashboard
    assert "=== 1.1" not in result.dashboard
    assert "foo@1.0" not in result.dashboard
    # The legacy vulnerability sections are removed on every version, they were
    # created by the removed Snyk audit
    assert "=== 1.2" not in result.dashboard
    assert "bar@2.0" not in result.dashboard
    assert "<!-- snyk -->" not in result.dashboard
    assert result.intermediate_status is not None
    assert result.intermediate_status.known_types == [
        "Outdated version",
        "Trivy filesystem check/fix 1.2",
        "Trivy filesystem check/fix master",
        "Cleanup",
    ]
    assert result.actions[0].data == _EventData(type="cleanup", known_versions=["1.2", "master"])
    assert result.actions[1].data == _EventData(type="dpkg", version="1.2")


def _fan_out_context(
    event_data: _EventData,
    security_branches: list[str] | None,
    default_branch: str = "master",
    apps_present: bool = False,
) -> MagicMock:
    """Create a mock process context of the audit fan-out job."""
    context = Mock()
    context.module_event_data = event_data
    context.github_event_data = {}
    context.module_config = {}
    context.issue_data = ""
    context.github_project = MagicMock()
    context.github_project.owner = "owner"
    context.github_project.repository = "repo"
    context.github_project.default_branch = AsyncMock(return_value=default_branch)

    security_file = MagicMock(spec=githubkit_schemas.latest.models.ContentFile)
    security_file.content = base64.b64encode(b"# Security policy").decode("utf-8")

    async def async_get_content(owner, repo, path):
        if path == "SECURITY.md" and security_branches is not None:
            return MagicMock(parsed_data=security_file)
        if path == "apps" and apps_present:
            return MagicMock(parsed_data=MagicMock())
        raise _make_request_failed_exception(404)

    context.github_project.aio_github.rest.repos.async_get_content = AsyncMock(side_effect=async_get_content)
    context.security_md_patcher = patch(
        "github_app_geo_project.module.audit.security_md.Security",
    )
    mock_security = context.security_md_patcher.start()
    mock_security.return_value.branches.return_value = security_branches or []
    return context


@pytest.mark.asyncio
async def test_process_fan_out_filesystem_default_branch() -> None:
    """The dependencies of the default branch are audited too when a SECURITY.md is present."""
    context = _fan_out_context(_EventData(trivy_filesystem=True), ["1.2"])
    try:
        result = await Audit().process(context)
    finally:
        context.security_md_patcher.stop()

    assert result.intermediate_status is not None
    assert result.intermediate_status.known_types == [
        "Outdated version",
        "Trivy filesystem check/fix 1.2",
        "Trivy filesystem check/fix master",
        "Cleanup",
    ]
    assert [action.data for action in result.actions] == [
        _EventData(type="cleanup", known_versions=["1.2", "master"]),
        _EventData(type="trivy-filesystem", version="1.2"),
        _EventData(type="trivy-filesystem", version="master"),
    ]
    assert result.actions[2].priority == _PRIORITY_TRIVY_FILESYSTEM
    assert result.actions[2].title == "trivy-filesystem (master)"


@pytest.mark.asyncio
async def test_process_fan_out_filesystem_default_branch_listed() -> None:
    """The default branch already listed in SECURITY.md is not scanned twice."""
    context = _fan_out_context(_EventData(trivy_filesystem=True), ["1.2", "master"])
    try:
        result = await Audit().process(context)
    finally:
        context.security_md_patcher.stop()

    assert result.intermediate_status is not None
    assert result.intermediate_status.known_types == [
        "Outdated version",
        "Trivy filesystem check/fix 1.2",
        "Trivy filesystem check/fix master",
        "Cleanup",
    ]
    assert [action.data for action in result.actions] == [
        _EventData(type="cleanup", known_versions=["1.2", "master", "master"]),
        _EventData(type="trivy-filesystem", version="1.2"),
        _EventData(type="trivy-filesystem", version="master"),
    ]


@pytest.mark.asyncio
async def test_process_fan_out_no_security_md_no_filesystem_default_branch() -> None:
    """Without SECURITY.md the default branch dependencies are not audited."""
    context = _fan_out_context(_EventData(trivy_filesystem=True), None, apps_present=True)
    try:
        result = await Audit().process(context)
    finally:
        context.security_md_patcher.stop()

    assert result.intermediate_status is not None
    assert result.intermediate_status.known_types == ["Trivy images master", "Cleanup"]
    assert [action.data for action in result.actions] == [
        _EventData(type="cleanup", known_versions=["master"]),
        _EventData(type="trivy", version="master"),
    ]


def test_get_transversal_dashboard_only_trivy_checks() -> None:
    """Only the Trivy check entries are displayed, one per branch and check type."""
    context = module.TransversalDashboardContext(
        status=_TransversalStatus(
            updated={"owner/repo": dt.datetime.now(dt.UTC)},
            repositories={
                "owner/repo": _TransversalStatusRepo(
                    types={
                        "Cleanup": _TransversalStatusTool(
                            name="Cleanup",
                            summary="Everything is clean",
                            status="success",
                        ),
                        "Snyk check/fix 1.2": _TransversalStatusTool(
                            name="Snyk check/fix 1.2", status="success"
                        ),
                        "Trivy images main": _TransversalStatusTool(
                            name="Trivy images main", status="success"
                        ),
                        "Trivy filesystem check/fix 1.21": _TransversalStatusTool(
                            name="Trivy filesystem check/fix 1.21",
                            summary=(
                                "vulnerabilities: fixable: 2 critical, 20 high, 14 medium;"
                                " all: 5 critical, 24 high, 14 medium"
                            ),
                            vulnerabilities=_TransversalStatusVulnerabilities(
                                fixable={"critical": 2, "high": 20, "medium": 14},
                                total={"critical": 5, "high": 24, "medium": 14},
                            ),
                            status="success",
                        ),
                        "Trivy filesystem check/fix 1.2": _TransversalStatusTool(
                            name="Trivy filesystem check/fix 1.2",
                            summary="",
                            status="error",
                        ),
                    }
                )
            },
        ),
        params={},
    )

    output = Audit().get_transversal_dashboard(context)

    repository = output.data["repositories"][0]
    assert repository["branches"] == [
        {
            "name": "1.2",
            "rows": [
                {
                    "label": "code",
                    "summary": "",
                    "summary_parts": [],
                    "vulnerabilities": None,
                    "status": "error",
                }
            ],
        },
        {
            "name": "1.21",
            "rows": [
                {
                    "label": "code",
                    "summary": (
                        "vulnerabilities: fixable: 2 critical, 20 high, 14 medium;"
                        " all: 5 critical, 24 high, 14 medium"
                    ),
                    "summary_parts": [],
                    "vulnerabilities": {
                        "fixable": [
                            {"text": "2 critical", "css_class": "audit-severity-critical"},
                            {"text": "20 high", "css_class": "audit-severity-high"},
                            {"text": "14 medium", "css_class": "audit-severity-medium"},
                        ],
                        "total": [
                            {"text": "5 critical", "css_class": "audit-severity-critical audit-muted"},
                            {"text": "24 high", "css_class": "audit-severity-high audit-muted"},
                            {"text": "14 medium", "css_class": "audit-severity-medium audit-muted"},
                        ],
                    },
                    "status": "success",
                }
            ],
        },
        {"name": "main", "rows": []},
    ]


def test_get_transversal_dashboard_branch_grouping() -> None:
    """The checks are grouped per branch: code first, then the published images of the version."""
    context = module.TransversalDashboardContext(
        status=_TransversalStatus(
            updated={"owner/repo": dt.datetime.now(dt.UTC)},
            repositories={
                "owner/repo": _TransversalStatusRepo(
                    types={
                        "Trivy filesystem check/fix 1.0": _TransversalStatusTool(
                            name="Trivy filesystem check/fix 1.0",
                            summary="1 high vulnerability",
                            summary_parts=[
                                _TransversalStatusPart(text="1 high vulnerability", severity="high")
                            ],
                            status="success",
                        ),
                        "Trivy filesystem check/fix main": _TransversalStatusTool(
                            name="Trivy filesystem check/fix main", status="success"
                        ),
                        "Trivy images main": _TransversalStatusTool(
                            name="Trivy images main", status="success"
                        ),
                        "Trivy published images main": _TransversalStatusTool(
                            name="Trivy published images main",
                            summary="3 images (5 tags), 1 critical",
                            status="success",
                            published_per_version={
                                "1.0": _PublishedVersionSummary(
                                    image_count=1,
                                    severity_counts={"critical": 1},
                                ),
                                "main": _PublishedVersionSummary(
                                    image_count=1,
                                    severity_counts={"high": 2, "medium": 3},
                                ),
                            },
                            published_shared=_PublishedVersionSummary(
                                image_count=1,
                                severity_counts={"low": 4},
                            ),
                        ),
                    }
                )
            },
        ),
        params={},
    )

    output = Audit().get_transversal_dashboard(context)

    repository = output.data["repositories"][0]
    assert repository["branches"] == [
        {
            "name": "1.0",
            "rows": [
                {
                    "label": "code",
                    "summary": "1 high vulnerability",
                    "summary_parts": [{"text": "1 high vulnerability", "css_class": "audit-severity-high"}],
                    "vulnerabilities": None,
                    "status": "success",
                },
                {
                    "label": "Published 1 image",
                    "summary": "",
                    "summary_parts": [],
                    "vulnerabilities": {
                        "fixable": [],
                        "total": [
                            {"text": "1 critical", "css_class": "audit-severity-critical audit-muted"},
                        ],
                    },
                    "status": "success",
                },
            ],
        },
        {
            "name": "main",
            "rows": [
                {
                    "label": "Published 1 image",
                    "summary": "",
                    "summary_parts": [],
                    "vulnerabilities": {
                        "fixable": [],
                        "total": [
                            {"text": "2 high", "css_class": "audit-severity-high audit-muted"},
                            {"text": "3 medium", "css_class": "audit-severity-medium audit-muted"},
                        ],
                    },
                    "status": "success",
                },
                {
                    "label": "floating tags",
                    "summary": "",
                    "summary_parts": [
                        {"text": "1 image", "css_class": ""},
                    ],
                    "vulnerabilities": {
                        "fixable": [],
                        "total": [
                            {"text": "4 low", "css_class": "audit-severity-low audit-muted"},
                        ],
                    },
                    "status": "success",
                },
            ],
        },
    ]


def test_get_transversal_dashboard_legacy_published_entry() -> None:
    """A published entry stored before the per-version summaries keeps its aggregate line."""
    context = module.TransversalDashboardContext(
        status=_TransversalStatus(
            updated={"owner/repo": dt.datetime.now(dt.UTC)},
            repositories={
                "owner/repo": _TransversalStatusRepo(
                    types={
                        "Trivy published images main": _TransversalStatusTool(
                            name="Trivy published images main",
                            summary="40 images (44 tags), 0 critical, 4 scan error(s)",
                            summary_parts=[
                                _TransversalStatusPart(text="40 images (44 tags)"),
                                _TransversalStatusPart(text="0 critical"),
                                _TransversalStatusPart(text="4 scan error(s)", severity="high"),
                            ],
                            status="success",
                        )
                    }
                )
            },
        ),
        params={},
    )

    output = Audit().get_transversal_dashboard(context)

    repository = output.data["repositories"][0]
    assert repository["branches"] == [
        {
            "name": "main",
            "rows": [
                {
                    "label": "Published images",
                    "summary": "40 images (44 tags), 0 critical, 4 scan error(s)",
                    "summary_parts": [
                        {"text": "40 images (44 tags)", "css_class": ""},
                        {"text": "0 critical", "css_class": ""},
                        {"text": "4 scan error(s)", "css_class": "audit-severity-high"},
                    ],
                    "vulnerabilities": None,
                    "status": "success",
                }
            ],
        }
    ]


def _dashboard_status() -> _TransversalStatus:
    """A transversal status with global and per-branch check entries for two repositories."""
    now = dt.datetime.now(dt.UTC)
    return _TransversalStatus(
        updated={"owner/repo": now, "other/repo": now},
        repositories={
            "owner/repo": _TransversalStatusRepo(
                types={
                    "Cleanup": _TransversalStatusTool(
                        name="Cleanup",
                        summary="Everything is clean",
                        status="success",
                    ),
                    "Outdated version": _TransversalStatusTool(
                        name="Outdated version",
                        summary="1 version outdated",
                        status="success",
                    ),
                    "Snyk check/fix 1.2": _TransversalStatusTool(
                        name="Snyk check/fix 1.2",
                        summary="3 vulnerabilities",
                        status="success",
                        logs_url="https://example.com/logs/dpkg",
                        output_url="https://example.com/output/dpkg",
                    ),
                    "Trivy filesystem check/fix 1.2": _TransversalStatusTool(
                        name="Trivy filesystem check/fix 1.2",
                        summary="vulnerabilities: fixable: 2 critical; all: 5 critical",
                        vulnerabilities=_TransversalStatusVulnerabilities(
                            fixable={"critical": 2},
                            total={"critical": 5},
                        ),
                        status="success",
                        output_url="https://example.com/output/trivy-filesystem",
                        pull_request_url="https://example.com/pr/1",
                    ),
                    "Trivy images main": _TransversalStatusTool(
                        name="Trivy images main",
                        summary="",
                        status="error",
                        logs_url="https://example.com/logs/images",
                    ),
                    "Trivy published images main": _TransversalStatusTool(
                        name="Trivy published images main",
                        summary="3 images (4 tags), 1 critical",
                        summary_parts=[
                            _TransversalStatusPart(text="3 images (4 tags)"),
                            _TransversalStatusPart(text="1 critical", severity="critical"),
                        ],
                        status="success",
                        logs_url="https://example.com/logs/published",
                        output_url="https://example.com/output/published",
                        published_per_version={
                            "1.2": _PublishedVersionSummary(
                                image_count=1,
                                severity_counts={"critical": 1},
                                output_url="https://example.com/output/published--1.2",
                            ),
                            "main": _PublishedVersionSummary(image_count=1),
                        },
                        published_shared=_PublishedVersionSummary(
                            image_count=1,
                            severity_counts={"high": 2},
                        ),
                    ),
                }
            ),
            "other/repo": _TransversalStatusRepo(
                types={
                    "Trivy filesystem check/fix 2.0": _TransversalStatusTool(
                        name="Trivy filesystem check/fix 2.0",
                        summary="1 high vulnerability",
                        status="success",
                    )
                }
            ),
        },
    )


def test_get_transversal_dashboard_repository_filter_details() -> None:
    """The view filtered to a single repository shows every check with its links."""
    context = module.TransversalDashboardContext(
        status=_dashboard_status(),
        params={"repository": "owner/repo"},
    )

    output = Audit().get_transversal_dashboard(context)

    assert output.renderer == "github_app_geo_project:module/audit/repository.html"
    assert output.data["repository"] == "owner/repo"
    assert output.data["global_types"] == [
        {
            "name": "Cleanup",
            "summary": "Everything is clean",
            "summary_parts": [],
            "vulnerabilities": None,
            "status": "success",
            "logs_url": None,
            "output_url": None,
            "pull_request_url": None,
        },
        {
            "name": "Outdated version",
            "summary": "1 version outdated",
            "summary_parts": [],
            "vulnerabilities": None,
            "status": "success",
            "logs_url": None,
            "output_url": None,
            "pull_request_url": None,
        },
    ]
    assert output.data["branches"] == [
        {
            "name": "1.2",
            "types": [
                {
                    "name": "Snyk check/fix 1.2",
                    "summary": "3 vulnerabilities",
                    "summary_parts": [],
                    "vulnerabilities": None,
                    "status": "success",
                    "logs_url": "https://example.com/logs/dpkg",
                    "output_url": "https://example.com/output/dpkg",
                    "pull_request_url": None,
                },
                {
                    "name": "Trivy filesystem check/fix 1.2",
                    "summary": "vulnerabilities: fixable: 2 critical; all: 5 critical",
                    "summary_parts": [],
                    "vulnerabilities": {
                        "fixable": [
                            {"text": "2 critical", "css_class": "audit-severity-critical"},
                        ],
                        "total": [
                            {"text": "5 critical", "css_class": "audit-severity-critical audit-muted"},
                        ],
                    },
                    "status": "success",
                    "logs_url": None,
                    "output_url": "https://example.com/output/trivy-filesystem",
                    "pull_request_url": "https://example.com/pr/1",
                },
                {
                    "name": "Published 1 image",
                    "summary": "",
                    "summary_parts": [],
                    "vulnerabilities": {
                        "fixable": [],
                        "total": [
                            {"text": "1 critical", "css_class": "audit-severity-critical audit-muted"},
                        ],
                    },
                    "status": "success",
                    "logs_url": "https://example.com/logs/published",
                    "output_url": "https://example.com/output/published--1.2",
                    "pull_request_url": None,
                },
            ],
        },
        {
            "name": "main",
            "types": [
                {
                    "name": "Trivy images main",
                    "summary": "",
                    "summary_parts": [],
                    "vulnerabilities": None,
                    "status": "error",
                    "logs_url": "https://example.com/logs/images",
                    "output_url": None,
                    "pull_request_url": None,
                },
                {
                    "name": "Trivy published images main",
                    "summary": "3 images (4 tags), 1 critical",
                    "summary_parts": [
                        {"text": "3 images (4 tags)", "css_class": ""},
                        {"text": "1 critical", "css_class": "audit-severity-critical"},
                    ],
                    "vulnerabilities": None,
                    "status": "success",
                    "logs_url": "https://example.com/logs/published",
                    "output_url": "https://example.com/output/published",
                    "pull_request_url": None,
                },
                {
                    "name": "Published 1 image",
                    "summary": "",
                    "summary_parts": [
                        {"text": "no vulnerabilities", "css_class": "audit-severity-none"},
                    ],
                    "vulnerabilities": None,
                    "status": "success",
                    "logs_url": "https://example.com/logs/published",
                    # Per-version summaries stored before the detail pages existed have no link
                    "output_url": None,
                    "pull_request_url": None,
                },
                {
                    "name": "floating tags",
                    "summary": "",
                    "summary_parts": [
                        {"text": "1 image", "css_class": ""},
                    ],
                    "vulnerabilities": {
                        "fixable": [],
                        "total": [
                            {"text": "2 high", "css_class": "audit-severity-high audit-muted"},
                        ],
                    },
                    "status": "success",
                    "logs_url": "https://example.com/logs/published",
                    # The floating images are displayed on the aggregate page
                    "output_url": "https://example.com/output/published",
                    "pull_request_url": None,
                },
            ],
        },
    ]


def test_get_transversal_dashboard_repository_filter_unknown() -> None:
    """A filter on an unknown repository renders an empty page."""
    context = module.TransversalDashboardContext(
        status=_dashboard_status(),
        params={"repository": "unknown/repo"},
    )

    output = Audit().get_transversal_dashboard(context)

    assert output.data["repository"] == ""
    assert output.data["global_types"] == []
    assert output.data["branches"] == []


@pytest.mark.asyncio
async def test_render_dashboard_repository() -> None:
    """The detailed repository view renders the check names, summaries and links."""
    context = module.TransversalDashboardContext(
        status=_dashboard_status(),
        params={"repository": "owner/repo"},
    )
    output = Audit().get_transversal_dashboard(context)

    html = await render_template(output.renderer, output.data)

    assert "<h2>owner/repo</h2>" in html
    assert "<strong>Cleanup</strong>: Everything is clean," in html
    # The Trivy filesystem summary renders the colored fixable counts and the dimmed total counts
    assert '<span class="audit-severity-critical">2 critical</span>' in html
    assert '<span class="audit-severity-critical audit-muted">5 critical</span>' in html
    assert "vulnerabilities:" in html
    assert "fixable:" in html
    assert "<h3>1.2</h3>" in html
    assert '<a href="https://example.com/logs/dpkg">Logs</a>' in html
    assert '<a href="https://example.com/output/trivy-filesystem">Output</a>' in html
    assert '<a href="https://example.com/pr/1">Pull request</a>' in html
    assert '<span class="text-danger">[Error]</span>' in html
    # The published images are split per version in the version sections, each line linking the
    # version detail page and the logs of the shared scan job
    assert "<strong>Published 1 image</strong>" in html
    assert '<a href="https://example.com/output/published--1.2">Output</a>' in html
    # Aggregate entry, the two version lines and the floating tags line
    assert html.count('<a href="https://example.com/logs/published">Logs</a>') == 4
    assert "<strong>floating tags</strong>" in html


@pytest.mark.asyncio
async def test_get_transversal_dashboard_repository_filter_legacy_published() -> None:
    """A published entry without per-version summaries keeps its single aggregate line."""
    context = module.TransversalDashboardContext(
        status=_TransversalStatus(
            updated={"owner/repo": dt.datetime.now(dt.UTC)},
            repositories={
                "owner/repo": _TransversalStatusRepo(
                    types={
                        "Trivy published images main": _TransversalStatusTool(
                            name="Trivy published images main",
                            summary="40 images (44 tags), 0 critical, 4 scan error(s)",
                            summary_parts=[
                                _TransversalStatusPart(text="40 images (44 tags)"),
                                _TransversalStatusPart(text="0 critical"),
                                _TransversalStatusPart(text="4 scan error(s)", severity="high"),
                            ],
                            status="success",
                        )
                    }
                )
            },
        ),
        params={"repository": "owner/repo"},
    )

    output = Audit().get_transversal_dashboard(context)

    branch_types = {
        branch["name"]: [entry["name"] for entry in branch["types"]] for branch in output.data["branches"]
    }
    assert branch_types == {"main": ["Trivy published images main"]}


@pytest.mark.asyncio
async def test_get_transversal_dashboard_repository_filter_failed_version() -> None:
    """A failed version line of the repository-filtered view keeps the error status."""
    context = module.TransversalDashboardContext(
        status=_TransversalStatus(
            updated={"owner/repo": dt.datetime.now(dt.UTC)},
            repositories={
                "owner/repo": _TransversalStatusRepo(
                    types={
                        "Trivy published images main": _TransversalStatusTool(
                            name="Trivy published images main",
                            summary="0 images (1 tags), 1 scan error(s)",
                            status="error",
                            published_per_version={
                                "1.0": _PublishedVersionSummary(image_count=0, scan_errors=1, status="error")
                            },
                            published_shared=_PublishedVersionSummary(image_count=0, scan_errors=1),
                        )
                    }
                )
            },
        ),
        params={"repository": "owner/repo"},
    )

    output = Audit().get_transversal_dashboard(context)

    branches = {branch["name"]: branch["types"] for branch in output.data["branches"]}
    assert branches["1.0"][0]["name"] == "Published 0 images"
    assert branches["1.0"][0]["status"] == "error"
    # The floating tags row has no status of its own: it inherits the aggregate error one
    floating = next(entry for entry in branches["main"] if entry["name"] == "floating tags")
    assert floating["status"] == "error"


@pytest.mark.asyncio
async def test_render_dashboard_repository_unknown() -> None:
    """An unknown repository renders nothing."""
    html = await render_template(
        "github_app_geo_project:module/audit/repository.html",
        {"repository": "", "global_types": [], "branches": []},
    )
    assert html.strip() == ""


def test_remove_dashboard_vuln_section() -> None:
    """The legacy vulnerability sections are removed in both known formats."""
    issue_check = module_utils.DashboardIssue(
        "- [ ] <!-- snyk --> Check security vulnerabilities with Snyk\n"
        "\n"
        "<!-- vulns-1.0 -->\n"
        "- old vulnerability\n"
        "<!-- /vulns-1.0 -->\n"
        "=== 1.1\n"
        "- [HIGH] foo@1.0\n"
        "=== 1.2\n"
        "- [HIGH] bar@2.0\n"
    )

    assert _remove_dashboard_vuln_section(issue_check, "1.0") is True
    assert _remove_dashboard_vuln_section(issue_check, "1.1") is True
    assert _remove_dashboard_vuln_section(issue_check, "9.9") is False

    result = issue_check.to_string()
    assert "vulns-1.0" not in result
    assert "old vulnerability" not in result
    assert "=== 1.1" not in result
    assert "foo@1.0" not in result
    assert "=== 1.2" in result
    assert "bar@2.0" in result


def test_dashboard_vuln_section_versions() -> None:
    """The versions of the legacy vulnerability sections are extracted from the dashboard issue."""
    issue_check = module_utils.DashboardIssue(
        "=== 1.1\n==== pyproject.toml\n- [HIGH] foo@1.0\n<!-- vulns-1.0 -->\n<!-- /vulns-1.0 -->\n"
    )

    assert _dashboard_vuln_section_versions(issue_check) == {"1.1", "1.0"}


def _vulnerability(
    file_name: str = "pyproject.toml",
    package_name: str = "oauthlib",
    package_version: str = "3.2.2",
    severity: str = "high",
    vulnerability_id: str = "SNYK-PYTHON-OAUTHLIB-123456",
    cve_ids: list[str] | None = None,
    fixed_in: list[str] | None = None,
    id_url: str = "",
) -> VulnerabilityData:
    """Build a vulnerability for the tests."""
    return VulnerabilityData(
        file=file_name,
        package_name=package_name,
        package_version=package_version,
        package_manager="pip",
        severity=severity,
        vulnerability_id=vulnerability_id,
        cve_ids=["CVE-2026-12345"] if cve_ids is None else cve_ids,
        cwe_ids=["CWE-79"],
        title=f"[{severity.upper()}] {package_name}@{package_version}: {vulnerability_id}",
        fixed_in=["4.0.0"] if fixed_in is None else fixed_in,
        is_upgradable=True,
        is_patchable=False,
        id_url=id_url,
    )


def test_fixed_vulnerabilities_markdown() -> None:
    """The fixed vulnerabilities are rendered as a markdown list of the pull request body."""
    markdown = _fixed_vulnerabilities_markdown(
        {
            "pyproject.toml": [
                _vulnerability(cve_ids=["CVE-2026-12345", "CVE-2026-67890"]),
            ],
        },
    )

    assert markdown == (
        "## Fixed vulnerabilities\n"
        "\n"
        "- **[HIGH]** `oauthlib` `3.2.2` in `pyproject.toml` — "
        "[CVE-2026-12345](https://nvd.nist.gov/vuln/detail/CVE-2026-12345), "
        "[CVE-2026-67890](https://nvd.nist.gov/vuln/detail/CVE-2026-67890), "
        "`SNYK-PYTHON-OAUTHLIB-123456`"
        " — fixed in `4.0.0`"
    )


def test_fixed_vulnerabilities_markdown_with_url() -> None:
    """The main identifier is linked to the reference page when the scan provides one."""
    markdown = _fixed_vulnerabilities_markdown(
        {
            "pyproject.toml": [
                _vulnerability(
                    vulnerability_id="CVE-2026-12345",
                    cve_ids=["CVE-2026-12345"],
                    id_url="https://nvd.nist.gov/vuln/detail/CVE-2026-12345",
                ),
            ],
        },
    )

    assert markdown == (
        "## Fixed vulnerabilities\n"
        "\n"
        "- **[HIGH]** `oauthlib` `3.2.2` in `pyproject.toml` — "
        "[CVE-2026-12345](https://nvd.nist.gov/vuln/detail/CVE-2026-12345), "
        "[CVE-2026-12345](https://nvd.nist.gov/vuln/detail/CVE-2026-12345)"
        " — fixed in `4.0.0`"
    )


def test_fixed_vulnerabilities_markdown_without_identifier() -> None:
    """A vulnerability without CVE and without fixed version is rendered with the identifier only."""
    markdown = _fixed_vulnerabilities_markdown(
        {"package-lock.json": [_vulnerability(cve_ids=[], fixed_in=[])]},
    )

    assert markdown == (
        "## Fixed vulnerabilities\n"
        "\n"
        "- **[HIGH]** `oauthlib` `3.2.2` in `package-lock.json` — "
        "`SNYK-PYTHON-OAUTHLIB-123456`"
    )


def test_fixed_vulnerabilities_markdown_empty() -> None:
    """Nothing is added to the pull request body when no vulnerability was fixed."""
    assert _fixed_vulnerabilities_markdown({}) == ""


def test_pinned_vulnerabilities_markdown() -> None:
    """The pinned vulnerabilities are rendered in their own section of the pull request body."""
    note = (
        "The floor pins added to the requirements files force the fixed version when the image\n"
        "installs the dependencies."
    )
    markdown = _pinned_vulnerabilities_markdown(
        {
            "ci/requirements.txt": [
                audit_utils.PinnedVulnerability(
                    vulnerability=_vulnerability(
                        file_name="ci/requirements.txt",
                        package_name="filelock",
                        package_version="3.32.7",
                        severity="medium",
                        vulnerability_id="SNYK-PYTHON-FILELOCK-1",
                        cve_ids=[],
                        fixed_in=["4.2.1"],
                    ),
                    pinned_version="4.2.1",
                ),
            ],
        },
        note=note,
    )

    assert markdown == (
        "## Fixes applied (pins added to requirements files)\n"
        "\n"
        f"{note}\n"
        "\n"
        "- **[MEDIUM]** `filelock` `3.32.7` in `ci/requirements.txt` — "
        "`SNYK-PYTHON-FILELOCK-1`"
        " — fixed in `4.2.1` — pinned to `4.2.1`"
    )


def test_pinned_vulnerabilities_markdown_empty() -> None:
    """Nothing is added to the pull request body when no pin was applied."""
    assert _pinned_vulnerabilities_markdown({}, note="Unused note.") == ""


def test_finalize_pull_request_body() -> None:
    """The pull request body ends with the fix details pointer and the logs and output links."""
    body = _finalize_pull_request_body("## Fixed vulnerabilities", "https://example.com/logs/1", None)
    assert body == (
        "## Fixed vulnerabilities\n\n"
        "The details of the applied and skipped fixes are available in the job logs.\n\n"
        "[Logs](https://example.com/logs/1)"
    )
    body = _finalize_pull_request_body("", "https://example.com/logs/1", "https://example.com/output/x")
    assert body.endswith("[Logs](https://example.com/logs/1) | [Output](https://example.com/output/x)")


def test_vulnerability_status() -> None:
    """The vulnerability is fully converted to the data stored in the output."""
    status = _vulnerability_status(
        _vulnerability(),
        "Not compatible with the used Poetry version",
        fix_skipped="upgrade to 4.0.0: version solving failed",
    )

    assert status.model_dump() == {
        "file": "pyproject.toml",
        "package_name": "oauthlib",
        "package_version": "3.2.2",
        "package_manager": "pip",
        "severity": "high",
        "vulnerability_id": "SNYK-PYTHON-OAUTHLIB-123456",
        "cve_ids": ["CVE-2026-12345"],
        "cwe_ids": ["CWE-79"],
        "fixed_in": ["4.0.0"],
        "is_upgradable": True,
        "is_patchable": False,
        "reason": "Not compatible with the used Poetry version",
        "id_url": "",
        "fix_skipped": "upgrade to 4.0.0: version solving failed",
    }


@pytest.mark.asyncio
async def test_process_dpkg_branch_ghci_configuration() -> None:
    """The `audit` section of the stabilization branch `.github/ghci.yaml` is passed to the dpkg audit."""
    context = Mock()
    context.module_event_data = _EventData(type="dpkg", version="1.21")
    context.module_config = {}
    context.github_project = Mock()
    context.github_project.owner = "camptocamp"
    context.github_project.repository = "geoadmin-vue"
    context.service_url = "https://example.com/"
    context.job_id = 123

    intermediate_status = _IntermediateStatus(status=_TransversalStatusRepo())
    with tempfile.TemporaryDirectory() as tmpdirname:
        clone_path = Path(tmpdirname) / "repo"
        (clone_path / ".github").mkdir(parents=True)
        (clone_path / ".github" / "ghci.yaml").write_text("audit:\n  dpkg:\n    sources: {}\n")
        (clone_path / ".github" / "dpkg-versions.yaml").write_text("dpkg-versions: {}\n")
        mock_cm = _make_worktree_mock(clone_path)
        with (
            patch(
                "github_app_geo_project.module.audit.module_utils.GIT_WORKTREE_CACHE.working_tree",
                return_value=mock_cm,
            ),
            patch(
                "github_app_geo_project.module.audit._create_pull_request_if_changes",
            ) as mock_create_pr,
            patch.object(
                audit_utils,
                "dpkg",
                new=AsyncMock(),
            ) as mock_dpkg,
        ):
            mock_create_pr.return_value = (True, [], None)

            messages, success = await _process_dpkg(
                context,
                module_utils.DashboardIssue("- [ ] <!-- dpkg --> Update dpkg packages\n"),
                intermediate_status,
            )

    assert success is True
    assert messages == []
    assert mock_dpkg.await_args is not None
    # The dpkg local configuration of the branch is forwarded to the audit
    assert mock_dpkg.await_args.args[1] == {"sources": {}}
    entry = intermediate_status.status.types["Dpkg 1.21"]
    assert entry.status == "success"
    assert entry.output_url is None


@pytest.mark.asyncio
async def test_process_dpkg_without_versions_file() -> None:
    """Without a dpkg versions file the branch is not updated but the pull request is still managed."""
    context = Mock()
    context.module_event_data = _EventData(type="dpkg", version="1.21")
    context.module_config = {}
    context.github_project = Mock()
    context.github_project.owner = "camptocamp"
    context.github_project.repository = "geoadmin-vue"
    context.service_url = "https://example.com/"
    context.job_id = 123

    intermediate_status = _IntermediateStatus(status=_TransversalStatusRepo())
    with tempfile.TemporaryDirectory() as tmpdirname:
        clone_path = Path(tmpdirname) / "repo"
        mock_cm = _make_worktree_mock(clone_path)
        with (
            patch(
                "github_app_geo_project.module.audit.module_utils.GIT_WORKTREE_CACHE.working_tree",
                return_value=mock_cm,
            ),
            patch(
                "github_app_geo_project.module.audit._create_pull_request_if_changes",
            ) as mock_create_pr,
            patch.object(audit_utils, "dpkg", new=AsyncMock()) as mock_dpkg,
        ):
            mock_create_pr.return_value = (True, [], None)

            _, success = await _process_dpkg(
                context,
                module_utils.DashboardIssue("- [ ] <!-- dpkg --> Update dpkg packages\n"),
                intermediate_status,
            )

    assert success is True
    mock_dpkg.assert_not_awaited()


@pytest.mark.asyncio
async def test_process_removed_snyk_job_types_are_skipped() -> None:
    """The Snyk job types still in the queue are completed with a note instead of running."""
    for job_type in ("snyk", "snyk-code-pull-request"):
        context = Mock()
        context.module_event_data = _EventData(type=job_type, version="1.2")
        context.github_event_data = {}
        context.issue_data = ""
        result = await Audit().process(context)
        assert result.success is True
        assert result.check_output is not None
        assert result.check_output["summary"] == f"The {job_type} audit has been removed."


@pytest.mark.asyncio
async def test_process_config_migration_without_file() -> None:
    """Repositories without a `.github/ghci.yaml` file get no configuration migration."""
    context = Mock()
    context.github_project = MagicMock()
    context.github_project.default_branch = AsyncMock(return_value="master")
    with tempfile.TemporaryDirectory() as tmpdirname:
        clone_path = Path(tmpdirname) / "repo"
        clone_path.mkdir()
        mock_cm = _make_worktree_mock(clone_path)
        with patch(
            "github_app_geo_project.module.audit.module_utils.GIT_WORKTREE_CACHE.working_tree",
            return_value=mock_cm,
        ):
            messages, success = await _process_config_migration(context)

    assert messages == []
    assert success is True


@pytest.mark.asyncio
async def test_process_config_migration_without_removed_keys() -> None:
    """A configuration without the removed keys is left untouched."""
    context = Mock()
    context.github_project = MagicMock()
    context.github_project.default_branch = AsyncMock(return_value="master")
    with tempfile.TemporaryDirectory() as tmpdirname:
        clone_path = Path(tmpdirname) / "repo"
        (clone_path / ".github").mkdir(parents=True)
        (clone_path / ".github" / "ghci.yaml").write_text(
            "audit:\n  trivy:\n    image:\n      enabled: true\n"
        )
        mock_cm = _make_worktree_mock(clone_path)
        with (
            patch(
                "github_app_geo_project.module.audit.module_utils.GIT_WORKTREE_CACHE.working_tree",
                return_value=mock_cm,
            ),
            patch(
                "github_app_geo_project.module.audit._create_pull_request_if_changes",
            ) as mock_create_pr,
        ):
            messages, success = await _process_config_migration(context)

    assert success is True
    assert messages == []
    mock_create_pr.assert_not_awaited()


@pytest.mark.asyncio
async def test_process_config_migration_removes_the_snyk_keys() -> None:
    """The removed audit keys are deleted from `.github/ghci.yaml` and a pull request is opened."""
    context = Mock()
    context.service_url = "https://example.com/"
    context.job_id = 123
    context.github_project = MagicMock()
    context.github_project.default_branch = AsyncMock(return_value="master")
    with tempfile.TemporaryDirectory() as tmpdirname:
        clone_path = Path(tmpdirname) / "repo"
        (clone_path / ".github").mkdir(parents=True)
        ghci_file = clone_path / ".github" / "ghci.yaml"
        ghci_file.write_text(
            "audit:\n"
            "  snyk:\n"
            "    auto-fix: true\n"
            "  snyk-code:\n"
            "    enabled: false\n"
            "  trivy:\n"
            "    image:\n"
            "      enabled: true\n",
        )
        mock_cm = _make_worktree_mock(clone_path)
        with (
            patch(
                "github_app_geo_project.module.audit.module_utils.GIT_WORKTREE_CACHE.working_tree",
                return_value=mock_cm,
            ),
            patch(
                "github_app_geo_project.module.audit._create_pull_request_if_changes",
            ) as mock_create_pr,
        ):
            mock_create_pr.return_value = (True, ["[Pull request](https://github.com/o/r/pull/1)"], None)
            messages, success = await _process_config_migration(context)

            assert success is True
            assert messages == ["[Pull request](https://github.com/o/r/pull/1)"]
            assert mock_create_pr.await_args is not None
            args = mock_create_pr.await_args.args
            assert args[0] == "master"
            assert args[1] == "ghci/audit/config-migration"
            assert args[2] == "Remove the Snyk audit configuration"

            config = yaml.load(ghci_file.read_text(), Loader=yaml.SafeLoader)
            assert list(config["audit"]) == ["trivy"]


@pytest.mark.asyncio
async def test_process_config_migration_removes_the_empty_audit_section() -> None:
    """The `audit` section is removed when it becomes empty."""
    context = Mock()
    context.service_url = "https://example.com/"
    context.job_id = 123
    context.github_project = MagicMock()
    context.github_project.default_branch = AsyncMock(return_value="master")
    with tempfile.TemporaryDirectory() as tmpdirname:
        clone_path = Path(tmpdirname) / "repo"
        (clone_path / ".github").mkdir(parents=True)
        ghci_file = clone_path / ".github" / "ghci.yaml"
        ghci_file.write_text("audit:\n  snyk:\n    auto-fix: true\n")
        mock_cm = _make_worktree_mock(clone_path)
        with (
            patch(
                "github_app_geo_project.module.audit.module_utils.GIT_WORKTREE_CACHE.working_tree",
                return_value=mock_cm,
            ),
            patch(
                "github_app_geo_project.module.audit._create_pull_request_if_changes",
                new=AsyncMock(return_value=(True, [], None)),
            ),
        ):
            _, success = await _process_config_migration(context)

            assert success is True
            assert "audit" not in (yaml.load(ghci_file.read_text(), Loader=yaml.SafeLoader) or {})


def test_get_actions_daily_creates_config_migration() -> None:
    """The `daily` event schedules the configuration migration job."""
    context = Mock()
    context.module_event_name = "dashboard"
    context.github_event_data = {"type": "event", "name": "daily"}
    actions = Audit().get_actions(context)

    types = [action.data.type for action in actions]
    assert "config-migration" in types
    assert "snyk" not in types
    migration = next(action for action in actions if action.data.type == "config-migration")
    assert migration.title == "config-migration"


@pytest.mark.asyncio
async def test_dashboard_renders_trivy_filesystem_summary() -> None:
    """The dashboard renders only the Trivy filesystem summaries, without links."""
    context = module.TransversalDashboardContext(
        status=_TransversalStatus(
            updated={"owner/repo": dt.datetime.now(dt.UTC)},
            repositories={
                "owner/repo": _TransversalStatusRepo(
                    types={
                        "Cleanup": _TransversalStatusTool(
                            name="Cleanup",
                            summary="Everything is clean",
                            status="success",
                            pull_request_url="https://github.com/owner/repo/pull/1",
                        ),
                        "Trivy filesystem check/fix 1.21": _TransversalStatusTool(
                            name="Trivy filesystem check/fix 1.21",
                            summary=(
                                "vulnerabilities: fixable: 2 critical, 20 high, 14 medium;"
                                " all: 5 critical, 24 high, 14 medium"
                            ),
                            vulnerabilities=_TransversalStatusVulnerabilities(
                                fixable={"critical": 2, "high": 20, "medium": 14},
                                total={"critical": 5, "high": 24, "medium": 14},
                            ),
                            status="success",
                            logs_url="https://example.com/logs/1",
                            output_url="https://example.com/output/1",
                            pull_request_url="https://github.com/owner/repo/pull/2",
                        ),
                        "Trivy filesystem check/fix 1.2": _TransversalStatusTool(
                            name="Trivy filesystem check/fix 1.2",
                            summary="",
                            status="success",
                        ),
                    }
                )
            },
        ),
        params={},
    )

    output = Audit().get_transversal_dashboard(context)
    html = await render_template(output.renderer, output.data, nonce="the-nonce")

    # The fixable counts are colored by severity, the total counts are colored and dimmed
    assert "vulnerabilities:" in html
    assert '<span class="audit-severity-critical">2 critical</span>,' in html
    assert '<span class="audit-severity-high">20 high</span>,' in html
    assert '<span class="audit-severity-medium">14 medium</span>' in html
    assert "fixable:" in html
    assert "all:" in html
    assert '<span class="audit-severity-critical audit-muted">5 critical</span>,' in html
    assert '<span class="audit-severity-high audit-muted">24 high</span>,' in html
    assert '<span class="audit-severity-medium audit-muted">14 medium</span>' in html
    # The skipped fixes are not summarized on the dashboard anymore
    assert "skipped" not in html
    # The clean branch is displayed with its name only
    assert "<strong>1.2</strong>" in html
    # No other check entry and no link is displayed
    assert "Everything is clean" not in html
    assert "<a href" not in html.split("</h2>", 1)[1]


@pytest.mark.asyncio
async def test_dashboard_renders_per_version_published_rows() -> None:
    """The published images of a version are rendered on their own line under the branch."""
    context = module.TransversalDashboardContext(
        status=_TransversalStatus(
            updated={"owner/repo": dt.datetime.now(dt.UTC)},
            repositories={
                "owner/repo": _TransversalStatusRepo(
                    types={
                        "Trivy filesystem check/fix 1.0": _TransversalStatusTool(
                            name="Trivy filesystem check/fix 1.0",
                            summary_parts=[
                                _TransversalStatusPart(
                                    text="5 critical vulnerabilities",
                                    severity="critical",
                                )
                            ],
                            status="success",
                        ),
                        "Trivy published images main": _TransversalStatusTool(
                            name="Trivy published images main",
                            summary="2 images (3 tags), 1 critical",
                            status="success",
                            published_per_version={
                                "1.0": _PublishedVersionSummary(
                                    image_count=1,
                                    severity_counts={"critical": 1, "medium": 3},
                                )
                            },
                        ),
                    }
                )
            },
        ),
        params={},
    )

    output = Audit().get_transversal_dashboard(context)
    html = await render_template(output.renderer, output.data, nonce="the-nonce")

    assert "<strong>1.0</strong>" in html
    assert "code:" in html
    assert "Published 1 image:" in html
    assert '<span class="audit-severity-critical">5 critical vulnerabilities</span>' in html
    # The per-version counts are rendered in the fixable/all groups, the total one dimmed
    assert "vulnerabilities:" in html
    assert '<span class="audit-severity-critical audit-muted">1 critical</span>' in html
    assert '<span class="audit-severity-medium audit-muted">3 medium</span>' in html


@pytest.mark.asyncio
async def test_dashboard_renders_images_line_with_fixable_counts() -> None:
    """The ArgoCD images line renders the fixable/all groups and the neutral parts after."""
    context = module.TransversalDashboardContext(
        status=_TransversalStatus(
            updated={"owner/repo": dt.datetime.now(dt.UTC)},
            repositories={
                "owner/repo": _TransversalStatusRepo(
                    types={
                        "Trivy images main": _TransversalStatusTool(
                            name="Trivy images main",
                            summary="2 applications, 3 images, fixable: 1 critical; all: 26 critical",
                            summary_parts=[
                                _TransversalStatusPart(text="2 applications"),
                                _TransversalStatusPart(text="3 images"),
                            ],
                            vulnerabilities=_TransversalStatusVulnerabilities(
                                fixable={"critical": 1},
                                total={"critical": 26},
                            ),
                            status="success",
                        ),
                    }
                )
            },
        ),
        params={},
    )

    output = Audit().get_transversal_dashboard(context)
    html = await render_template(output.renderer, output.data, nonce="the-nonce")

    assert "ArgoCD images:" in html
    assert "fixable:" in html
    assert "all:" in html
    assert '<span class="audit-severity-critical">1 critical</span>' in html
    assert '<span class="audit-severity-critical audit-muted">26 critical</span>' in html
    assert "2 applications" in html
    assert "3 images" in html


@pytest.mark.asyncio
async def test_dashboard_renders_no_vulnerabilities_green() -> None:
    """A `none`-severity part (clean scan) is rendered in green, not colored by severity."""
    context = module.TransversalDashboardContext(
        status=_TransversalStatus(
            updated={"owner/repo": dt.datetime.now(dt.UTC)},
            repositories={
                "owner/repo": _TransversalStatusRepo(
                    types={
                        "Trivy filesystem check/fix 1.2": _TransversalStatusTool(
                            name="Trivy filesystem check/fix 1.2",
                            summary="no vulnerabilities",
                            summary_parts=[
                                _TransversalStatusPart(text="no vulnerabilities", severity="none")
                            ],
                            status="success",
                        ),
                    }
                )
            },
        ),
        params={},
    )

    output = Audit().get_transversal_dashboard(context)
    html = await render_template(output.renderer, output.data, nonce="the-nonce")

    assert '<span class="audit-severity-none">no vulnerabilities</span>' in html


@pytest.mark.asyncio
async def test_dashboard_renders_summary_without_parts() -> None:
    """A stored summary without severity parts (legacy status) is rendered in red."""
    context = module.TransversalDashboardContext(
        status=_TransversalStatus(
            updated={"owner/repo": dt.datetime.now(dt.UTC)},
            repositories={
                "owner/repo": _TransversalStatusRepo(
                    types={
                        "Trivy filesystem check/fix 1.21": _TransversalStatusTool(
                            name="Trivy filesystem check/fix 1.21",
                            summary="5 critical vulnerabilities, 24 high vulnerabilities, 1 package fix skipped",
                            status="success",
                        ),
                    }
                )
            },
        ),
        params={},
    )

    output = Audit().get_transversal_dashboard(context)
    html = await render_template(output.renderer, output.data, nonce="the-nonce")

    assert (
        '<span class="audit-severity-critical">'
        "5 critical vulnerabilities, 24 high vulnerabilities, 1 package fix skipped"
        "</span>"
    ) in html


@pytest.mark.asyncio
async def test_dashboard_renders_error_status() -> None:
    """A failed Trivy filesystem scan is flagged with the error marker."""
    context = module.TransversalDashboardContext(
        status=_TransversalStatus(
            updated={"owner/repo": dt.datetime.now(dt.UTC)},
            repositories={
                "owner/repo": _TransversalStatusRepo(
                    types={
                        "Trivy filesystem check/fix 1.2": _TransversalStatusTool(
                            name="Trivy filesystem check/fix 1.2",
                            summary="Error while scanning the dependencies",
                            status="error",
                        ),
                    }
                )
            },
        ),
        params={},
    )

    output = Audit().get_transversal_dashboard(context)
    html = await render_template(output.renderer, output.data, nonce="the-nonce")

    assert '<span class="audit-severity-critical">Error while scanning the dependencies</span>' in html
    assert '<span class="text-danger">[Error]</span>' in html


async def _render_audit_output(**vulnerabilities: dict[str, list[_VulnerabilityStatus]]) -> str:
    """Render the dependencies summary report output page."""
    renderer_data = _OutputRendererData(
        branch="1.21",
        vulnerabilities=vulnerabilities.get("vulnerabilities", {}),
        ignored_vulnerabilities=vulnerabilities.get("ignored_vulnerabilities", {}),
    )
    return await render_template(
        "github_app_geo_project:module/audit/output.html",
        {"renderer_data": renderer_data.model_dump()},
        nonce="the-nonce",
    )


@pytest.mark.asyncio
async def test_audit_output_without_vulnerability() -> None:
    """The output page reports that no vulnerability was found when everything was fixed."""
    html = await _render_audit_output()

    assert '<style nonce="the-nonce">' in html
    assert "<h2>1.21</h2>" in html
    assert "No vulnerability found." in html


@pytest.mark.asyncio
async def test_audit_output_with_vulnerability() -> None:
    """The output page lists the remaining vulnerabilities without the empty report message."""
    html = await _render_audit_output(
        vulnerabilities={"pyproject.toml": [_vulnerability_status(_vulnerability())]},
    )

    assert "No vulnerability found." not in html
    assert "SNYK-PYTHON-OAUTHLIB-123456" in html


@pytest.mark.asyncio
async def test_find_compatible_java_path(tmp_path: Path) -> None:
    """The newest installed OpenJDK compatible with the Gradle version is selected."""
    jvm_root = tmp_path / "jvm"
    for version in (11, 17, 21, 25):
        bin_dir = jvm_root / f"java-{version}-openjdk-amd64" / "bin"
        bin_dir.mkdir(parents=True)
        (bin_dir / "java").write_text("")
    # An installation without the java binary is ignored
    (jvm_root / "java-19-openjdk-amd64" / "bin").mkdir(parents=True)

    jvm_root_path = anyio.Path(str(jvm_root))
    assert await audit_utils.find_compatible_java_path("8.10.2", jvm_root=jvm_root_path) == str(
        jvm_root / "java-21-openjdk-amd64" / "bin"
    )
    assert await audit_utils.find_compatible_java_path("7.6.4", jvm_root=jvm_root_path) == str(
        jvm_root / "java-17-openjdk-amd64" / "bin"
    )
    assert await audit_utils.find_compatible_java_path("6.9.4", jvm_root=jvm_root_path) == str(
        jvm_root / "java-11-openjdk-amd64" / "bin"
    )
    # Recent or unknown Gradle versions run with the system default Java
    assert await audit_utils.find_compatible_java_path("9.1.0", jvm_root=jvm_root_path) is None
    assert await audit_utils.find_compatible_java_path("abc", jvm_root=jvm_root_path) is None
    # Missing JVM root
    assert (
        await audit_utils.find_compatible_java_path("8.10.2", jvm_root=anyio.Path(str(tmp_path / "missing")))
        is None
    )


def test_is_python_incompatible() -> None:
    """A release requiring a newer Python than the branch is flagged incompatible."""
    assert audit_utils.is_python_incompatible(">=3.11", "3.10") is True
    assert audit_utils.is_python_incompatible(">=3.11", "3.11") is False
    assert audit_utils.is_python_incompatible(">=3.10", "3.10") is False
    assert audit_utils.is_python_incompatible(">=3.9,<4", "3.10") is False
    # No specifier or no branch Python: the pin is kept on a doubt.
    assert audit_utils.is_python_incompatible(None, "3.10") is False
    assert audit_utils.is_python_incompatible("", "3.10") is False
    assert audit_utils.is_python_incompatible(">=3.11", "") is False
    # An unparsable specifier is treated as compatible.
    assert audit_utils.is_python_incompatible("not-a-spec", "3.10") is False


# ---------------------------------------------------------------------------
# Trivy container images scan
# ---------------------------------------------------------------------------


def test_extract_images_handles_string_and_object_forms() -> None:
    """`extract_images` finds images given as a string and as a repository/tag/digest object."""
    manifest = {
        "spec": {
            "containers": [
                {"image": "ghcr.io/camptocamp/foo:1.2.3"},
                {"image": {"repository": "docker.io/library/postgres", "tag": "16"}},
                {"image": {"repository": "ghcr.io/bar/app", "digest": "sha256:abc"}},
            ],
            "initContainers": [{"image": "busybox"}],
        },
        # image-less nested content must be ignored safely
        "metadata": {"name": "app"},
    }
    images = audit_utils.extract_images(manifest)
    assert images == {
        "ghcr.io/camptocamp/foo:1.2.3",
        "docker.io/library/postgres:16",
        "ghcr.io/bar/app@sha256:abc",
        "busybox",
    }


def test_parse_trivy_report_reads_vulnerabilities() -> None:
    """`_parse_trivy_report` maps the Trivy JSON to the typed vulnerabilities."""
    report = {
        "Results": [
            {
                "Vulnerabilities": [
                    {
                        "VulnerabilityID": "CVE-2026-0001",
                        "PkgName": "libssl",
                        "InstalledVersion": "3.0.1",
                        "FixedVersion": "3.0.2",
                        "Severity": "CRITICAL",
                        "Title": "Buffer overflow",
                        "References": ["https://nvd.nist.gov/vuln/detail/CVE-2026-0001"],
                    },
                    {
                        "VulnerabilityID": "GHSA-xxxx-yyyy",
                        "PkgName": "openssl",
                        "InstalledVersion": "1.1.1",
                        "Severity": "CRITICAL",
                    },
                ],
            },
        ],
    }
    vulnerabilities = audit_utils._parse_trivy_report(json.dumps(report))
    assert len(vulnerabilities) == 2
    first = vulnerabilities[0]
    assert first.cve == "CVE-2026-0001"
    assert first.package == "libssl"
    assert first.installed_version == "3.0.1"
    assert first.fixed_version == "3.0.2"
    assert first.severity == "critical"
    assert first.references == ["https://nvd.nist.gov/vuln/detail/CVE-2026-0001"]
    # The second entry has no fix yet.
    assert vulnerabilities[1].fixed_version == ""


def test_parse_trivy_report_invalid_json() -> None:
    """A malformed Trivy output yields no vulnerability instead of raising."""
    assert audit_utils._parse_trivy_report("not json") == []


@pytest.mark.asyncio
async def test_discover_applications_structures_and_exclusion(
    tmp_path: Any,
) -> None:
    """The application discovery honours the environments, the auto structure and the exclusions."""
    root = anyio.Path(str(tmp_path))
    await (root / "apps" / "int" / "client" / "app-one").mkdir(parents=True)
    await (root / "apps" / "prod" / "client" / "app-two").mkdir(parents=True)
    await (root / "apps" / "prod" / "client" / "skip-me").mkdir(parents=True)
    await (root / "apps" / "example" / "int" / "test-app").mkdir(parents=True)
    for directory in [
        "int/client/app-one",
        "prod/client/app-two",
        "prod/client/skip-me",
        "example/int/test-app",
    ]:
        await (root / "apps" / directory / "Chart.yaml").write_text("apiVersion: v2\n", encoding="utf-8")
    # A vendored sub-chart (deeper) must be ignored by the auto detection.
    await (root / "apps" / "int" / "client" / "app-one" / "charts" / "dep").mkdir(parents=True)
    await (root / "apps" / "int" / "client" / "app-one" / "charts" / "dep" / "Chart.yaml").write_text(
        "apiVersion: v2\n",
        encoding="utf-8",
    )

    # `auto` + default environments [int, prod]: the two-level apps are found, example is excluded.
    found = await audit_utils.discover_applications(
        root,
        "apps",
        ["int", "prod"],
        "auto",
        [r"skip-me$"],
    )
    assert found == ["apps/int/client/app-one", "apps/prod/client/app-two"]

    # A single-level repository is also detected by `auto`.
    single_root = anyio.Path(str(tmp_path / "single"))
    await (single_root / "apps" / "int" / "fmeflow").mkdir(parents=True)
    await (single_root / "apps" / "int" / "fmeflow" / "Chart.yaml").write_text(
        "apiVersion: v2\n", encoding="utf-8"
    )
    found_single = await audit_utils.discover_applications(single_root, "apps", ["int", "prod"], "auto", [])
    assert found_single == ["apps/int/fmeflow"]


@pytest.mark.asyncio
async def test_application_images_refreshes_repositories(tmp_path: Path) -> None:
    """The Helm dependencies are updated without `--skip-refresh` and the images are extracted."""
    rendered = "apiVersion: v1\nkind: Pod\nspec:\n  containers:\n    - image: ghcr.io/camptocamp/app:1.0\n"

    async def fake_run_timeout(command: list[str], *args: object, **kwargs: object) -> tuple[str, bool, None]:
        if command[:3] == ["helm", "dependency", "update"]:
            return "", True, None
        return rendered, True, None

    with patch.object(
        audit_utils.module_utils,
        "run_timeout",
        new=AsyncMock(side_effect=fake_run_timeout),
    ) as mock_run_timeout:
        images, error = await audit_utils.application_images(anyio.Path(str(tmp_path)), "apps/int/demo/app")

    assert error == ""
    assert images == {"ghcr.io/camptocamp/app:1.0"}
    commands = [call.args[0] for call in mock_run_timeout.await_args_list]
    # `--skip-refresh` breaks the dependency repositories that are not added with `helm repo add`,
    # see https://github.com/helm/helm/issues/11001 and https://github.com/helm/helm/issues/12921.
    assert commands[0] == ["helm", "dependency", "update"]
    assert not any("--skip-refresh" in command for command in commands)


@pytest.mark.asyncio
async def test_application_images_template_failure(tmp_path: Path) -> None:
    """A failed `helm template` returns no image and an error message."""

    async def fake_run_timeout(command: list[str], *args: object, **kwargs: object) -> tuple[str, bool, None]:
        if command[:3] == ["helm", "dependency", "update"]:
            return "", True, None
        return "", False, None

    with patch.object(
        audit_utils.module_utils,
        "run_timeout",
        new=AsyncMock(side_effect=fake_run_timeout),
    ):
        images, error = await audit_utils.application_images(anyio.Path(str(tmp_path)), "apps/int/demo/app")

    assert images == set()
    assert error == "Failed to render the Helm chart of `apps/int/demo/app`"


@pytest.mark.asyncio
async def test_process_trivy_creates_output_and_transversal_entry() -> None:
    """`_process_trivy` stores the summary and detail outputs and the transversal dashboard entry."""
    context = Mock()
    context.module_event_data = _EventData(type="trivy", version="main")
    context.module_config = {}
    context.github_project = Mock()
    context.github_project.owner = "camptocamp"
    context.github_project.repository = "argocd-gs-gmf-apps"
    context.github_project.token = "tok"
    context.service_url = "https://example.com/"
    context.job_id = 99

    stale_output = Mock()
    stale_output.name = "trivy-images-main--gone-00000000"
    context.session = Mock()
    context.session.execute = AsyncMock(return_value=Mock(scalars=Mock(return_value=[stale_output])))
    context.session.delete = AsyncMock()
    context.session.commit = AsyncMock()

    vulnerability = audit_utils.TrivyVulnerability(
        cve="CVE-2026-0001",
        package="libssl",
        installed_version="3.0.1",
        fixed_version="3.0.2",
        severity="critical",
    )
    vulnerable_image = audit_utils.TrivyImage(
        image="ghcr.io/camptocamp/app:1.0",
        critical_count=1,
        severity_counts={"critical": 1},
        fixable_counts={"critical": 1},
        counts="fixable: 1 critical; all: 1 critical",
        vulnerabilities=[vulnerability],
    )
    below_image = audit_utils.TrivyImage(
        image="ghcr.io/camptocamp/old:3.0",
        critical_count=0,
        severity_counts={"high": 1},
        counts="all: 1 high",
        below_threshold="1 high",
        below_threshold_count=1,
        below_threshold_vulnerabilities=[
            audit_utils.TrivyVulnerability(
                cve="CVE-2026-0002",
                package="curl",
                installed_version="7.88",
                severity="high",
            )
        ],
    )
    report = audit_utils.TrivyReport(
        branch="main",
        applications=[
            audit_utils.TrivyApplication(
                application="apps/int/demo/app",
                images=[
                    vulnerable_image,
                    below_image,
                    audit_utils.TrivyImage(image="ghcr.io/camptocamp/clean:2.0", critical_count=0),
                ],
            ),
            # The image of both applications is scanned once and reported once in detail
            audit_utils.TrivyApplication(
                application="apps/prod/demo/app",
                images=[vulnerable_image],
            ),
        ],
        image_count=3,
        critical_total=1,
        severity_total={"critical": 1, "high": 1},
        fixable_total={"critical": 1},
        counts="fixable: 1 critical; all: 1 critical, 1 high",
        below_threshold_total=1,
        scan_errors=0,
    )

    issue_check = module_utils.DashboardIssue("")
    intermediate_status = _IntermediateStatus(status=_TransversalStatusRepo())

    with tempfile.TemporaryDirectory() as tmpdirname:
        mock_cm = _make_worktree_mock(Path(tmpdirname))
        with (
            patch(
                "github_app_geo_project.module.audit.module_utils.GIT_WORKTREE_CACHE.working_tree",
                return_value=mock_cm,
            ),
            patch.object(
                audit_utils, "trivy_images", new=AsyncMock(return_value=(report, []))
            ) as mock_trivy_images,
            patch(
                "github_app_geo_project.module.audit.module_utils.add_output",
                new=AsyncMock(),
            ) as mock_add_output,
        ):
            short_message, success = await _process_trivy(
                context,
                issue_check,
                intermediate_status,
            )

    assert success is True
    assert short_message == ["2 applications, 3 images, fixable: 1 critical; all: 1 critical, 1 high"]
    mock_trivy_images.assert_awaited_once()
    call = mock_trivy_images.await_args
    assert call is not None
    assert call.args[4] == "tok"

    # One detail page per image with findings (threshold or below), then the summary page
    assert mock_add_output.await_count == 3
    detail_call, detail_below_call, summary_call = mock_add_output.await_args_list
    assert (
        detail_call.args[2] == f"trivy-images-main--{_trivy_image_output_slug('ghcr.io/camptocamp/app:1.0')}"
    )
    assert detail_call.args[3] == "github_app_geo_project:module/audit/image.html"
    detail_data = detail_call.kwargs["renderer_data"]
    assert isinstance(detail_data, _TrivyImageDetail)
    assert detail_data.summary_output_name == "trivy-images-main"
    assert detail_data.applications == ["apps/int/demo/app", "apps/prod/demo/app"]
    assert detail_data.critical_count == 1
    assert detail_data.counts == "fixable: 1 critical; all: 1 critical"
    assert detail_data.vulnerabilities[0].cve == "CVE-2026-0001"
    assert detail_data.below_threshold_vulnerabilities == []

    # The image with only below-threshold vulnerabilities also gets its detail page
    assert (
        detail_below_call.args[2]
        == f"trivy-images-main--{_trivy_image_output_slug('ghcr.io/camptocamp/old:3.0')}"
    )
    detail_below_data = detail_below_call.kwargs["renderer_data"]
    assert isinstance(detail_below_data, _TrivyImageDetail)
    assert detail_below_data.critical_count == 0
    assert detail_below_data.vulnerabilities == []
    assert detail_below_data.below_threshold == "1 high"
    assert [vuln.cve for vuln in detail_below_data.below_threshold_vulnerabilities] == ["CVE-2026-0002"]

    assert summary_call.args[2] == "trivy-images-main"
    assert summary_call.args[3] == "github_app_geo_project:module/audit/images.html"
    summary_data = summary_call.kwargs["renderer_data"]
    assert isinstance(summary_data, _TrivyImagesSummary)
    assert summary_data.applications[0].images[0].output_name == detail_call.args[2]
    assert summary_data.applications[0].images[1].output_name == detail_below_call.args[2]
    # The image without any vulnerability has no detail page
    assert summary_data.applications[0].images[2].output_name == ""
    assert summary_data.applications[1].images[0].output_name == detail_call.args[2]

    # The detail page of the image that is not scanned anymore is removed
    context.session.delete.assert_awaited_once_with(stale_output)
    context.session.commit.assert_awaited()

    types = intermediate_status.status.types
    assert "Trivy images main" in types
    entry = types["Trivy images main"]
    assert entry.status == "success"
    assert [part.text for part in entry.summary_parts] == [
        "2 applications",
        "3 images",
    ]
    assert entry.vulnerabilities is not None
    assert entry.vulnerabilities.fixable == {"critical": 1}
    assert entry.vulnerabilities.total == {"critical": 1, "high": 1}
    assert entry.output_url == "https://example.com/output/camptocamp/argocd-gs-gmf-apps/trivy-images-main"
    assert entry.logs_url == "https://example.com/logs/99"


@pytest.mark.asyncio
async def test_process_trivy_all_failed_is_not_clean() -> None:
    """When every image fails to scan, the entry does not claim `no vulnerabilities`."""
    context = Mock()
    context.module_event_data = _EventData(type="trivy", version="main")
    context.module_config = {}
    context.github_project = Mock()
    context.github_project.owner = "camptocamp"
    context.github_project.repository = "argocd-gs-gmf-apps"
    context.github_project.token = "tok"
    context.service_url = "https://example.com/"
    context.job_id = 99
    context.session = Mock()
    context.session.execute = AsyncMock(return_value=Mock(scalars=Mock(return_value=[])))
    context.session.delete = AsyncMock()
    context.session.commit = AsyncMock()

    report = audit_utils.TrivyReport(
        branch="main",
        applications=[
            audit_utils.TrivyApplication(
                application="apps/int/demo/app",
                images=[audit_utils.TrivyImage(image="ghcr.io/camptocamp/app:1.0", scan_error="DENIED")],
            )
        ],
        image_count=1,
        scan_errors=1,
    )
    issue_check = module_utils.DashboardIssue("")
    intermediate_status = _IntermediateStatus(status=_TransversalStatusRepo())
    with tempfile.TemporaryDirectory() as tmpdirname:
        mock_cm = _make_worktree_mock(Path(tmpdirname))
        with (
            patch(
                "github_app_geo_project.module.audit.module_utils.GIT_WORKTREE_CACHE.working_tree",
                return_value=mock_cm,
            ),
            patch.object(audit_utils, "trivy_images", new=AsyncMock(return_value=(report, []))),
            patch("github_app_geo_project.module.audit.module_utils.add_output", new=AsyncMock()),
        ):
            short_message, success = await _process_trivy(context, issue_check, intermediate_status)

    assert success is False
    assert short_message == ["1 applications, 1 images, 1 scan error(s)"]
    entry = intermediate_status.status.types["Trivy images main"]
    assert entry.status == "error"
    assert [part.text for part in entry.summary_parts] == [
        "1 applications",
        "1 images",
        "1 scan error(s)",
    ]


def test_trivy_image_output_slug() -> None:
    """The slug keeps the image readable, is unique and output-name safe."""
    slug = _trivy_image_output_slug("ghcr.io/camptocamp/app:1.0")
    assert slug.startswith("ghcr.io-camptocamp-app-1.0-")
    assert re.fullmatch(r"[a-z0-9.\-]+-[0-9a-f]{8}", slug)
    assert _trivy_image_output_slug("ghcr.io/camptocamp/app:1.0") == slug
    assert _trivy_image_output_slug("ghcr.io/camptocamp/app:2.0") != slug
    # A digest reference and a very long name stay below the length limit
    long_slug = _trivy_image_output_slug("ghcr.io/camptocamp/" + "a" * 100 + "@sha256:" + "b" * 64)
    assert len(long_slug) <= 80 + 1 + 8


@pytest.mark.asyncio
async def test_process_fan_out_creates_trivy_action_when_apps_present() -> None:
    """The fan-out adds a `trivy` job for the default branch when an `apps/` directory exists."""
    context = Mock()
    context.module_event_data = _EventData(dpkg=False)
    context.github_event_data = {}
    context.module_config = {"version-mapping": {}}
    context.issue_data = ""
    context.github_project = Mock()
    context.github_project.owner = "camptocamp"
    context.github_project.repository = "argocd-gs-gmf-apps"
    context.github_project.default_branch = AsyncMock(return_value="main")

    async def async_get_content(owner, repo, path):
        if path == "apps":
            return MagicMock(parsed_data=[{"name": "int"}])
        raise _make_request_failed_exception(404)

    context.github_project.aio_github.rest.repos.async_get_content = AsyncMock(side_effect=async_get_content)

    result = await Audit().process(context)

    assert result.intermediate_status is not None
    assert "Trivy images main" in result.intermediate_status.known_types
    trivy_actions = [action for action in result.actions if action.data.type == "trivy"]
    assert len(trivy_actions) == 1
    assert trivy_actions[0].data == _EventData(type="trivy", version="main")


def test_get_transversal_dashboard_repository_filter() -> None:
    """`?repository=` shows the details of a single repository, the overview lists the Trivy checks."""
    status = _TransversalStatus(
        updated={
            "camptocamp/argocd-gs-gmf-apps": dt.datetime.now(dt.UTC),
            "camptocamp/other": dt.datetime.now(dt.UTC),
        },
        repositories={
            "camptocamp/argocd-gs-gmf-apps": _TransversalStatusRepo(
                types={"Trivy images main": _TransversalStatusTool(name="Trivy images main")}
            ),
            "camptocamp/other": _TransversalStatusRepo(
                types={
                    "Trivy filesystem check/fix 1.2": _TransversalStatusTool(
                        name="Trivy filesystem check/fix 1.2"
                    )
                }
            ),
        },
    )

    # The repository having no Trivy filesystem entry is displayed with all its checks when filtered
    context = module.TransversalDashboardContext(
        status=status, params={"repository": "camptocamp/argocd-gs-gmf-apps"}
    )
    output = Audit().get_transversal_dashboard(context)
    assert output.renderer == "github_app_geo_project:module/audit/repository.html"
    assert output.data["repository"] == "camptocamp/argocd-gs-gmf-apps"
    assert [branch["name"] for branch in output.data["branches"]] == ["main"]
    assert [type_entry["name"] for type_entry in output.data["branches"][0]["types"]] == ["Trivy images main"]

    context = module.TransversalDashboardContext(status=status, params={"repository": "camptocamp/other"})
    output = Audit().get_transversal_dashboard(context)
    assert output.data["repository"] == "camptocamp/other"
    assert [branch["name"] for branch in output.data["branches"]] == ["1.2"]

    # Without filter, both repositories are displayed: the Trivy images entry is listed too
    context_all = module.TransversalDashboardContext(status=status, params={})
    output_all = Audit().get_transversal_dashboard(context_all)
    listed = {
        repository["repository"]: [branch["name"] for branch in repository["branches"]]
        for repository in output_all.data["repositories"]
    }
    assert listed == {
        "camptocamp/argocd-gs-gmf-apps": ["main"],
        "camptocamp/other": ["1.2"],
    }


def _plain_text(html: str) -> str:
    """The rendered text of a page, without the markup and with normalized whitespace."""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html))


@pytest.mark.asyncio
async def test_render_trivy_images_summary_template() -> None:
    """The summary output template lists the applications and images with links, no vulnerability."""
    summary = _TrivyImagesSummary(
        branch="main",
        applications=[
            _TrivySummaryApplication(
                application="apps/int/demo/app",
                images=[
                    _TrivySummaryImage(
                        image="ghcr.io/camptocamp/app:1.0",
                        output_name="trivy-images-main--ghcr-io-camptocamp-app-1-0-abcd1234",
                        critical_count=1,
                        counts="fixable: 1 critical; all: 1 critical",
                        counts_parts=audit_utils.severity_summary_parts({"critical": 1}, {"critical": 1}),
                    ),
                    _TrivySummaryImage(image="ghcr.io/camptocamp/clean:2.0"),
                    _TrivySummaryImage(
                        image="ghcr.io/camptocamp/old:3.0",
                        counts="all: 1 high, 71 medium, 24 low",
                        counts_parts=audit_utils.severity_summary_parts(
                            {}, {"high": 1, "medium": 71, "low": 24}
                        ),
                    ),
                    _TrivySummaryImage(
                        image="ghcr.io/camptocamp/internal@sha256:abcd",
                        output_name="trivy-images-main--ghcr-io-internal-abcd5678",
                        critical_count=2,
                        collapsed=True,
                    ),
                    _TrivySummaryImage(
                        image="camptocamp.azurecr.io/gs/sidecar:1",
                        skip_reason=(
                            "The registry `camptocamp.azurecr.io` is not supported, the image was not scanned"
                        ),
                    ),
                    _TrivySummaryImage(
                        image="",
                        scan_error="Failed to render the Helm chart of `apps/int/demo/app`",
                    ),
                ],
            ),
        ],
        image_count=5,
        critical_total=3,
        counts="fixable: 1 critical, 1 high; all: 3 critical, 1 high, 71 medium, 24 low",
        counts_parts=audit_utils.severity_summary_parts(
            {"critical": 1, "high": 1}, {"critical": 3, "high": 1, "medium": 71, "low": 24}
        ),
        below_threshold_total=96,
        scan_errors=0,
    )
    html = await render_template(
        "github_app_geo_project:module/audit/images.html",
        {"renderer_data": summary.model_dump()},
        nonce="test-nonce",
    )
    plain = _plain_text(html)
    assert "5 distinct" in html
    assert "apps/int/demo/app" in html
    assert '<a href="trivy-images-main--ghcr-io-camptocamp-app-1-0-abcd1234">' in html
    assert "ghcr.io/camptocamp/app:1.0" in html
    assert "[1 critical]" in html
    assert "[2 critical]" in html
    # The collapsed images keep a muted marker, without their vulnerability list
    assert "audit-collapsed" in html
    # The images without vulnerabilities have no detail link
    assert "ghcr.io/camptocamp/clean:2.0" in html
    assert "clean-2-0" not in html
    assert "no vulnerability" in html
    # The image with only below-threshold vulnerabilities is not reported as clean
    assert "ghcr.io/camptocamp/old:3.0" in html
    assert "[no critical]" in html
    assert "all: 1 high, 71 medium, 24 low" in plain
    # The counts are colored by severity, the total group is dimmed
    assert '<span class="audit-severity-critical">1 critical</span>' in html
    assert '<span class="audit-severity-critical audit-muted">3 critical</span>' in html
    assert '<span class="audit-severity-medium audit-muted">71 medium</span>' in html
    # The header lists the fixable/total severity counts
    assert "fixable: 1 critical, 1 high; all: 3 critical, 1 high, 71 medium, 24 low" in plain
    assert "audit-scan-skipped" in html
    assert "is not supported" in html
    assert "chart rendering failed" in html
    # No vulnerability detail on the summary page
    assert "libssl" not in html
    assert "CVE-" not in html


@pytest.mark.asyncio
async def test_render_trivy_image_detail_template() -> None:
    """The per-image detail output template renders the back link and the vulnerability list."""
    detail = _TrivyImageDetail(
        branch="main",
        summary_output_name="trivy-images-main",
        image="ghcr.io/camptocamp/app:1.0",
        applications=["apps/int/demo/app", "apps/prod/demo/app"],
        critical_count=2,
        counts="fixable: 1 critical; all: 2 critical, 1 high",
        counts_parts=audit_utils.severity_summary_parts({"critical": 1}, {"critical": 2, "high": 1}),
        via_sbom=True,
        vulnerabilities=[
            audit_utils.TrivyVulnerability(
                cve="CVE-2026-0001",
                package="libssl",
                installed_version="3.0.1",
                fixed_version="3.0.2",
                severity="critical",
            ),
            audit_utils.TrivyVulnerability(
                cve="RHSA-2026-0002",
                package="curl",
                installed_version="7.88",
                severity="critical",
            ),
        ],
        below_threshold="1 high",
        below_threshold_vulnerabilities=[
            audit_utils.TrivyVulnerability(
                cve="CVE-2026-0003",
                package="zlib",
                installed_version="1.2",
                severity="high",
            ),
        ],
    )
    html = await render_template(
        "github_app_geo_project:module/audit/image.html",
        {"renderer_data": detail.model_dump()},
        nonce="test-nonce",
    )
    assert '<a href="trivy-images-main"' in html
    assert "ghcr.io/camptocamp/app:1.0" in html
    assert "apps/int/demo/app" in html
    assert "apps/prod/demo/app" in html
    assert "[2 critical]" in html
    assert "fixable: 1 critical; all: 2 critical, 1 high" in _plain_text(html)
    # The counts are colored by severity, the total group is dimmed
    assert '<span class="audit-severity-critical">1 critical</span>;' in html
    assert '<span class="audit-severity-critical audit-muted">2 critical</span>,' in html
    assert '<span class="audit-severity-high audit-muted">1 high</span>' in html
    assert "[via SBOM]" in html
    assert '<a href="https://nvd.nist.gov/vuln/detail/CVE-2026-0001">CVE-2026-0001</a>' in html
    assert "libssl@3.0.1" in html
    assert "Fixed in: 3.0.2" in html
    assert "RHSA-2026-0002" in html
    assert "No fix available" in html
    # The below-threshold vulnerabilities are listed in a collapsed section
    assert "<details>" in html
    assert "1 high below the display threshold" in html
    assert '<a href="https://nvd.nist.gov/vuln/detail/CVE-2026-0003">CVE-2026-0003</a>' in html
    assert "zlib@1.2" in html


@pytest.mark.asyncio
async def test_render_trivy_images_template_legacy_stored_data() -> None:
    """A summary stored before the fixable/all breakdown keeps its below-threshold rendering."""
    legacy = {
        "branch": "main",
        "applications": [
            {
                "application": "apps/int/demo/app",
                "images": [
                    {
                        "image": "ghcr.io/camptocamp/app:1.0",
                        "output_name": "trivy-images-main--app-1-0-abcd1234",
                        "critical_count": 1,
                        "below_threshold": "1 high",
                    },
                    {
                        "image": "ghcr.io/camptocamp/old:3.0",
                        "output_name": "",
                        "critical_count": 0,
                        "below_threshold": "2 medium",
                    },
                ],
            }
        ],
        "image_count": 2,
        "critical_total": 1,
        "below_threshold_total": 3,
        "scan_errors": 0,
    }
    html = await render_template(
        "github_app_geo_project:module/audit/images.html",
        {"renderer_data": legacy},
        nonce="test-nonce",
    )
    normalized = re.sub(r"\s+", " ", html)
    assert "1 critical vulnerabilities, 3 below the display threshold" in normalized
    assert "[1 critical]" in normalized
    assert "(1 high below the display threshold)" in normalized
    assert "[no critical]" in normalized
    assert "(2 medium below the display threshold)" in normalized
    assert "no vulnerabilities" not in normalized


@pytest.mark.asyncio
async def test_render_trivy_image_detail_template_legacy_stored_data() -> None:
    """A detail page stored before the fixable/all breakdown keeps its below-threshold rendering."""
    legacy = {
        "branch": "main",
        "summary_output_name": "trivy-images-main",
        "image": "ghcr.io/camptocamp/old:3.0",
        "applications": ["apps/int/demo/app"],
        "critical_count": 0,
        "below_threshold": "1 high",
        "vulnerabilities": [],
        "below_threshold_vulnerabilities": [],
    }
    html = await render_template(
        "github_app_geo_project:module/audit/image.html",
        {"renderer_data": legacy},
        nonce="test-nonce",
    )
    normalized = re.sub(r"\s+", " ", html)
    assert "[0 critical]" in normalized
    assert "(1 high below the display threshold)" in normalized


@pytest.mark.asyncio
async def test_render_trivy_published_images_template_legacy_stored_data() -> None:
    """A published report stored before the breakdown falls back to its stored counts and parts."""
    legacy = {
        "branch": "main",
        "version": "1.0",
        "summary_output_name": "trivy-published-main",
        "images": [
            {
                "repository": "ghcr.io/camptocamp/img",
                "digest": "sha256:d1",
                "tags": ["1.0"],
                "versions": ["1.0"],
                "critical_count": 1,
                "below_threshold": "1 high",
                "vulnerabilities": [],
                "below_threshold_vulnerabilities": [],
            },
        ],
        "image_count": 1,
        "tag_count": 1,
        "critical_total": 1,
        "below_threshold_total": 1,
        "scan_errors": 0,
        "versions": [
            {
                "name": "1.0",
                "output_name": "trivy-published-main--1.0",
                "image_count": 1,
                "summary_parts": [{"text": "1 critical", "css_class": "audit-severity-critical"}],
            }
        ],
    }
    rendered = await render_template(
        "github_app_geo_project:module/audit/published-images.html",
        {"renderer_data": legacy},
        nonce="test-nonce",
    )
    normalized = re.sub(r"\s+>", ">", " ".join(rendered.split()))
    assert "1 critical vulnerabilities, 1 below the display threshold" in normalized
    assert "[1 critical]" in normalized
    assert "(1 high below the display threshold)" in normalized
    assert '<span class="audit-severity-critical">1 critical</span>' in normalized
    assert "no vulnerabilities" not in normalized


@pytest.mark.asyncio
async def test_render_trivy_images_template_all_failed_is_not_clean() -> None:
    """A summary whose every image failed to scan does not claim `no vulnerabilities`."""
    failed = {
        "branch": "main",
        "applications": [
            {
                "application": "apps/int/demo/app",
                "images": [
                    {
                        "image": "ghcr.io/camptocamp/app:1.0",
                        "output_name": "",
                        "critical_count": 0,
                        "counts": "",
                        "scan_error": "DENIED",
                        "skip_reason": "",
                        "via_sbom": False,
                        "collapsed": False,
                    },
                    {
                        "image": "ghcr.io/camptocamp/other:2.0",
                        "output_name": "",
                        "critical_count": 0,
                        "counts": "",
                        "scan_error": "RATE_LIMITED",
                        "skip_reason": "",
                        "via_sbom": False,
                        "collapsed": False,
                    },
                ],
            }
        ],
        "image_count": 2,
        "critical_total": 0,
        "counts": "",
        "below_threshold_total": 0,
        "scan_errors": 2,
    }
    html = await render_template(
        "github_app_geo_project:module/audit/images.html",
        {"renderer_data": failed},
        nonce="test-nonce",
    )
    normalized = re.sub(r"\s+", " ", html)
    assert "1 applications, 2 distinct images" in normalized
    assert "2 scan error(s)" in normalized
    assert "[DENIED]" in normalized
    assert "[RATE_LIMITED]" in normalized
    assert "no vulnerabilities" not in normalized


@pytest.mark.asyncio
async def test_render_trivy_published_images_template_all_failed_is_not_clean() -> None:
    """A published report whose every image failed to scan does not claim `no vulnerabilities`."""
    failed = {
        "branch": "main",
        "version": "1.0",
        "summary_output_name": "trivy-published-main",
        "images": [
            {
                "repository": "ghcr.io/camptocamp/img",
                "digest": "sha256:d1",
                "tags": ["1.0"],
                "versions": ["1.0"],
                "critical_count": 0,
                "counts": "",
                "scan_error": "DENIED",
                "via_sbom": False,
                "vulnerabilities": [],
                "below_threshold_vulnerabilities": [],
            },
        ],
        "image_count": 1,
        "tag_count": 1,
        "critical_total": 0,
        "severity_total": {},
        "fixable_total": {},
        "counts": "",
        "below_threshold_total": 0,
        "scan_errors": 1,
        "versions": [],
    }
    rendered = await render_template(
        "github_app_geo_project:module/audit/published-images.html",
        {"renderer_data": failed},
        nonce="test-nonce",
    )
    normalized = re.sub(r"\s+>", ">", " ".join(rendered.split()))
    assert "1 distinct images, 1 published tags" in normalized
    assert "1 scan error(s)" in normalized
    assert "[DENIED]" in normalized
    assert "no vulnerabilities" not in normalized


def _dependency_vulnerability(
    file: str = "poetry.lock",
    package: str = "urllib3",
    installed: str = "1.22",
    fixed: str = "2.2.2",
    severity: str = "high",
    vuln_id: str = "CVE-2023-45803",
    dependency_type: str = "poetry",
) -> audit_utils.DependencyVulnerability:
    """Build a Trivy dependency vulnerability for the tests."""
    return audit_utils.DependencyVulnerability(
        file=file,
        package_name=package,
        installed_version=installed,
        dependency_type=dependency_type,
        severity=severity,
        trivy_id=vuln_id,
        fixed_versions=[version.strip() for version in fixed.split(",") if version.strip()],
        cve_ids=[vuln_id] if vuln_id.startswith("CVE-") else [],
        title="Some title",
        id_url=f"https://avd.aquasec.com/nvd/{vuln_id.lower()}",
    )


def test_parse_trivy_fs_report() -> None:
    """The Python and npm dependency results are parsed, the other ecosystems are filtered out."""
    report = {
        "Results": [
            {
                "Target": "poetry.lock",
                "Type": "poetry",
                "Vulnerabilities": [
                    {
                        "VulnerabilityID": "CVE-2023-45803",
                        "PkgName": "urllib3",
                        "InstalledVersion": "1.22",
                        "FixedVersion": "2.0.6, 1.26.17",
                        "Severity": "HIGH",
                        "Aliases": ["CVE-2023-45803", "GHSA-2xjv-v924-q3f7"],
                        "CweIDs": ["CWE-770"],
                        "Title": "Compression bomb",
                        "PrimaryURL": "https://avd.aquasec.com/nvd/cve-2023-45803",
                    },
                ],
            },
            {
                "Target": "ci/requirements.txt",
                "Type": "pip",
                "Vulnerabilities": [
                    {
                        "VulnerabilityID": "SNYK-PYTHON-REQUESTS-1",
                        "PkgName": "requests",
                        "InstalledVersion": "2.19.0",
                        "FixedVersion": "2.20.0",
                        "Severity": "CRITICAL",
                        "Aliases": ["CVE-2018-18074"],
                    },
                ],
            },
            {
                "Target": "frontend/package-lock.json",
                "Type": "npm",
                "Vulnerabilities": [
                    {
                        "VulnerabilityID": "GHSA-9qwh-w84q-p57q",
                        "PkgName": "postcss",
                        "InstalledVersion": "8.4.31",
                        "FixedVersion": "8.4.32",
                        "Severity": "HIGH",
                        "Aliases": ["CVE-2023-44270", "GHSA-9qwh-w84q-p57q"],
                    },
                ],
            },
            {
                "Target": "yarn.lock",
                "Type": "yarn",
                "Vulnerabilities": [{"PkgName": "x"}],
            },
        ],
    }
    vulnerabilities = audit_utils.parse_trivy_fs_report(json.dumps(report))
    assert len(vulnerabilities) == 3
    urllib3 = vulnerabilities[0]
    assert urllib3.file == "poetry.lock"
    assert urllib3.fixed_versions == ["2.0.6", "1.26.17"]
    assert urllib3.severity == "high"
    assert urllib3.cve_ids == ["CVE-2023-45803"]
    assert urllib3.cwe_ids == ["CWE-770"]
    requests_vuln = vulnerabilities[1]
    assert requests_vuln.file == "ci/requirements.txt"
    assert requests_vuln.cve_ids == ["CVE-2018-18074"]
    postcss = vulnerabilities[2]
    assert postcss.file == "frontend/package-lock.json"
    assert postcss.dependency_type == "npm"
    assert postcss.package_name == "postcss"
    assert postcss.fixed_versions == ["8.4.32"]
    assert postcss.cve_ids == ["CVE-2023-44270"]
    assert audit_utils.parse_trivy_fs_report(None) == []
    assert audit_utils.parse_trivy_fs_report("not json") == []


def test_choose_target_version() -> None:
    """The target is the smallest version fixing all the vulnerabilities of the package."""
    assert (
        audit_utils.choose_target_version(
            [
                _dependency_vulnerability(fixed="2.0.6, 1.26.17"),
                _dependency_vulnerability(vuln_id="CVE-2025-66471", fixed="2.6.0"),
            ],
        )
        == "2.6.0"
    )
    assert audit_utils.choose_target_version([_dependency_vulnerability(fixed="1.26.17, 2.0.6")]) == "1.26.17"
    assert audit_utils.choose_target_version([_dependency_vulnerability(fixed="1.10")]) is None
    assert audit_utils.choose_target_version([_dependency_vulnerability(fixed="")]) is None
    assert audit_utils.choose_target_version([_dependency_vulnerability(installed="not-a-version")]) is None


def test_build_dependency_fix_plans() -> None:
    """Plans group the vulnerabilities per file and package, below the threshold or unsupported are skipped."""
    vulnerabilities = [
        _dependency_vulnerability(),
        _dependency_vulnerability(vuln_id="CVE-2024-1", fixed="2.6.0"),
        _dependency_vulnerability(severity="medium", vuln_id="CVE-2024-2", fixed="2.7.1"),
        _dependency_vulnerability(
            file="requirements.txt",
            package="django",
            installed="3.2",
            fixed="4.0",
            dependency_type="pip",
        ),
        _dependency_vulnerability(
            file="Pipfile.lock",
            package="pyyaml",
            installed="5.0",
            fixed="6.0",
            severity="critical",
            dependency_type="pipenv",
        ),
        _dependency_vulnerability(
            file="frontend/package-lock.json",
            package="postcss",
            installed="8.4.31",
            fixed="8.4.32",
            dependency_type="npm",
        ),
        _dependency_vulnerability(
            file="yarn.lock",
            package="xlsx",
            installed="0.18.5",
            fixed="0.20.2",
            severity="critical",
            dependency_type="yarn",
        ),
        _dependency_vulnerability(file="ci/requirements.txt", package="black", fixed="24.0"),
    ]
    plans, skipped = audit_utils.build_dependency_fix_plans(vulnerabilities, "high", ["ci/requirements.txt"])
    assert [(plan.file, plan.package_name, plan.target_version) for plan in plans] == [
        ("frontend/package-lock.json", "postcss", "8.4.32"),
        ("poetry.lock", "urllib3", "2.6.0"),
        ("requirements.txt", "django", "4.0"),
    ]
    messages = [skipped_fix.message() for skipped_fix in skipped]
    assert any("Pipfile.lock" in message and "unsupported" in message for message in messages)
    assert any("yarn.lock" in message and "unsupported" in message for message in messages)
    assert any("black" in message and "files-no-fix" in message for message in messages)


def test_find_and_apply_temp_poetry_constraint_classic() -> None:
    """The classical `[tool.poetry.dependencies]` entries are found and replaced."""
    content = """
[tool.poetry]
name = "p"

[tool.poetry.dependencies]
python = ">=3.10"
urllib3 = ">=1.26,<2"
requests = { version = ">=2.0", extras = ["security"] }

[tool.poetry.group.dev.dependencies]
black = ">=23"
"""
    assert audit_utils.find_pyproject_constraint(content, "urllib3") == "urllib3 >=1.26,<2"
    assert audit_utils.find_pyproject_constraint(content, "python") == "python >=3.10"
    assert audit_utils.find_pyproject_constraint(content, "black") == "black >=23"
    assert audit_utils.find_pyproject_constraint(content, "pyyaml") is None
    modified = audit_utils.apply_temp_poetry_constraint(content, "urllib3", "2.2.2")
    assert 'urllib3 = "==2.2.2"' in modified
    assert ">=1.26,<2" not in modified
    assert "[tool.poetry.dependencies]" in modified
    assert 'python = ">=3.10"' in modified
    injected = audit_utils.apply_temp_poetry_constraint(content, "pyyaml", "6.0.1")
    assert 'pyyaml = "==6.0.1"' in injected
    assert injected.count("[tool.poetry.dependencies]") == 1
    assert "[tool.poetry.group.dev.dependencies]" in injected


def test_find_and_apply_temp_poetry_constraint_pep621() -> None:
    """The PEP 621 `dependencies` array entries are found, replaced and injected."""
    content = """
[project]
name = "p"
dependencies = [
    "requests>=2.19.0",
    "urllib3 >=1.26,<3",  # bounded
]

[tool.poetry]
package-mode = false
"""
    assert audit_utils.find_pyproject_constraint(content, "requests") == "requests >=2.19.0"
    assert audit_utils.find_pyproject_constraint(content, "urllib3") == "urllib3 >=1.26,<3"
    assert audit_utils.find_pyproject_constraint(content, "pyyaml") is None
    modified = audit_utils.apply_temp_poetry_constraint(content, "requests", "2.31.0")
    assert '"requests==2.31.0"' in modified
    assert ">=2.19.0" not in modified
    assert "# bounded" in modified
    injected = audit_utils.apply_temp_poetry_constraint(content, "pyyaml", "6.0.1")
    assert '"pyyaml==6.0.1",' in injected


def test_locked_poetry_version() -> None:
    """The locked version of a package is extracted from a poetry.lock content."""
    content = """
[[package]]
name = "requests"
version = "2.31.0"
description = "x"

[[package]]
name = "urllib3"
version = "2.2.2"
description = "y"
"""
    assert audit_utils.locked_poetry_version(content, "urllib3") == "2.2.2"
    assert audit_utils.locked_poetry_version(content, "pyyaml") is None


def test_bump_requirement_content() -> None:
    """Pins are bumped in place, missing packages get a floor, bounded constraints are skipped."""
    content = "# header\nurllib3==1.22  # http\nDjango>=3.2,<4.0\nblack==24.0.0\n"

    new_content, outcome = audit_utils.bump_requirement_content(content, "urllib3", "2.2.2")
    assert outcome == "bumped"
    assert "urllib3==2.2.2  # http" in new_content

    new_content, outcome = audit_utils.bump_requirement_content(content, "requests", "2.31.0")
    assert outcome == "appended"
    assert new_content.endswith("black==24.0.0\nrequests>=2.31.0\n")

    _, outcome = audit_utils.bump_requirement_content(content, "django", "4.2")
    assert outcome.startswith("skip:")

    _, outcome = audit_utils.bump_requirement_content(content, "black", "24.0.0")
    assert outcome == "already"

    _, outcome = audit_utils.bump_requirement_content(content, "urllib3", "1.21")
    assert outcome == "already"


@pytest.mark.asyncio
async def test_filter_python_incompatible_plans() -> None:
    """Target versions requiring a newer Python than the branch are dropped, npm plans are kept."""
    plans = [
        audit_utils.DependencyFixPlan(
            file="poetry.lock",
            package_name="urllib3",
            installed_version="1.22",
            target_version="2.6.0",
            vulnerabilities=[_dependency_vulnerability(fixed="2.6.0")],
        ),
        audit_utils.DependencyFixPlan(
            file="poetry.lock",
            package_name="black",
            installed_version="22.0",
            target_version="24.0.0",
            vulnerabilities=[_dependency_vulnerability(package="black", fixed="24.0.0")],
        ),
        audit_utils.DependencyFixPlan(
            file="frontend/package-lock.json",
            package_name="postcss",
            installed_version="8.4.31",
            target_version="8.4.32",
            vulnerabilities=[
                _dependency_vulnerability(
                    file="frontend/package-lock.json",
                    package="postcss",
                    installed="8.4.31",
                    fixed="8.4.32",
                    dependency_type="npm",
                )
            ],
        ),
    ]

    async def fake_fetch(session: Any, name: str, version: str) -> str:
        assert name != "postcss", "npm plans must not be checked against PyPI"
        return ">=3.10" if name == "black" else ""

    with patch.object(
        audit_utils,
        "_fetch_requires_python",
        new=AsyncMock(side_effect=fake_fetch),
    ):
        kept, skipped = await audit_utils.filter_python_incompatible_plans(plans, "3.9")
    assert [plan.package_name for plan in kept] == ["postcss", "urllib3"]
    assert len(skipped) == 1
    assert skipped[0].file == "poetry.lock"
    assert "black" in skipped[0].message()
    assert "Python 3.9" in skipped[0].message()

    kept, skipped = await audit_utils.filter_python_incompatible_plans(plans, "")
    assert len(kept) == 3
    assert not skipped


def _make_poetry_run_timeout(lock_success: bool = True) -> AsyncMock:
    """Build a `run_timeout` mock simulating the conservative Poetry lock behaviour."""

    async def fake_run(
        command, env, timeout, success_message, error_message, timeout_message, cwd, error=True
    ):
        directory = Path(cwd)
        if command == ["poetry", "lock"]:
            if not lock_success:
                return "version solving failed", False, None
            pyproject = (directory / "pyproject.toml").read_text(encoding="utf-8")
            match = re.search(r'(\n[a-zA-Z0-9._-]+) = "==([^"]+)"', pyproject)
            if match:
                lock = directory / "poetry.lock"
                content = lock.read_text(encoding="utf-8")
                name = match[1][1:].lstrip()
                content = re.sub(
                    rf'name = "{name}"\nversion = "[^"]+"',
                    f'name = "{name}"\nversion = "{match[2]}"',
                    content,
                )
                lock.write_text(content, encoding="utf-8")
            return "", True, None
        if command == ["poetry", "check", "--lock"]:
            return "", True, None
        msg = f"Unexpected command {command}"
        raise AssertionError(msg)

    return AsyncMock(side_effect=fake_run)


@pytest.mark.asyncio
async def test_fix_poetry_project(tmp_path: Path) -> None:
    """The lock is bumped to the target version and the pyproject.toml is left untouched."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject_content = (
        '[tool.poetry]\nname = "p"\n\n[tool.poetry.dependencies]\npython = ">=3.10"\nurllib3 = ">=1.26"\n'
    )
    pyproject.write_text(pyproject_content, encoding="utf-8")
    lock = tmp_path / "poetry.lock"
    lock_content = '[[package]]\nname = "urllib3"\nversion = "1.22"\ndescription = "HTTP library"\n'
    lock.write_text(lock_content, encoding="utf-8")

    plan = audit_utils.DependencyFixPlan(
        file="poetry.lock",
        package_name="urllib3",
        installed_version="1.22",
        target_version="2.2.2",
        vulnerabilities=[_dependency_vulnerability()],
    )
    with patch.object(audit_utils.module_utils, "run_timeout", new=_make_poetry_run_timeout()):
        applied, skipped, _logs = await audit_utils._fix_poetry_project(
            anyio.Path(str(tmp_path)), "", [plan], os.environ.copy()
        )
    assert applied == ["urllib3 1.22 -> 2.2.2 in `poetry.lock`"]
    assert not skipped
    assert pyproject.read_text(encoding="utf-8") == pyproject_content
    assert 'version = "2.2.2"' in lock.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_fix_poetry_project_version_solving_failed(tmp_path: Path) -> None:
    """A package that cannot be resolved to the fixed version is skipped and the files reverted."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject_content = '[tool.poetry.dependencies]\npython = ">=3.10"\n'
    pyproject.write_text(pyproject_content, encoding="utf-8")
    lock = tmp_path / "poetry.lock"
    lock_content = '[[package]]\nname = "urllib3"\nversion = "1.22"\n'
    lock.write_text(lock_content, encoding="utf-8")

    plan = audit_utils.DependencyFixPlan(
        file="poetry.lock",
        package_name="urllib3",
        installed_version="1.22",
        target_version="2.2.2",
        vulnerabilities=[_dependency_vulnerability()],
    )
    with patch.object(
        audit_utils.module_utils, "run_timeout", new=_make_poetry_run_timeout(lock_success=False)
    ):
        applied, skipped, _logs = await audit_utils._fix_poetry_project(
            anyio.Path(str(tmp_path)), "", [plan], os.environ.copy()
        )
    assert applied == []
    assert "version solving failed" in skipped[0].message()
    assert skipped[0].file == "poetry.lock"
    assert pyproject.read_text(encoding="utf-8") == pyproject_content
    assert lock.read_text(encoding="utf-8") == lock_content


@pytest.mark.asyncio
async def test_fix_poetry_project_constraint_too_strict(tmp_path: Path) -> None:
    """A direct dependency whose constraint forbids the fixed version is left to the dependency updates."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject_content = '[tool.poetry.dependencies]\nurllib3 = ">=1.22,<2"\n'
    pyproject.write_text(pyproject_content, encoding="utf-8")
    (tmp_path / "poetry.lock").write_text(
        '[[package]]\nname = "urllib3"\nversion = "1.22"\n', encoding="utf-8"
    )

    plan = audit_utils.DependencyFixPlan(
        file="poetry.lock",
        package_name="urllib3",
        installed_version="1.22",
        target_version="2.2.2",
        vulnerabilities=[_dependency_vulnerability()],
    )
    with patch.object(audit_utils.module_utils, "run_timeout", new=_make_poetry_run_timeout()):
        applied, skipped, _logs = await audit_utils._fix_poetry_project(
            anyio.Path(str(tmp_path)), "", [plan], os.environ.copy()
        )
    assert applied == []
    assert "does not allow it" in skipped[0].message()


@pytest.mark.asyncio
async def test_fix_requirements_files(tmp_path: Path) -> None:
    """The requirements files are edited and validated, a failing resolution is reverted."""
    requirements = tmp_path / "requirements.txt"
    original = "requests==2.19.0\n"
    requirements.write_text(original, encoding="utf-8")

    plans = [
        audit_utils.DependencyFixPlan(
            file="requirements.txt",
            package_name="requests",
            installed_version="2.19.0",
            target_version="2.31.0",
            vulnerabilities=[
                _dependency_vulnerability(
                    file="requirements.txt",
                    package="requests",
                    installed="2.19.0",
                    fixed="2.31.0",
                    dependency_type="pip",
                ),
            ],
        ),
        audit_utils.DependencyFixPlan(
            file="requirements.txt",
            package_name="urllib3",
            installed_version="1.22",
            target_version="2.2.2",
            vulnerabilities=[
                _dependency_vulnerability(
                    file="requirements.txt", installed="1.22", fixed="2.2.2", dependency_type="pip"
                ),
            ],
        ),
    ]

    run_mock = AsyncMock(return_value=("", True, None))
    with patch.object(audit_utils.module_utils, "run_timeout", new=run_mock):
        applied, skipped, pinned = await audit_utils._fix_requirements_files(
            anyio.Path(str(tmp_path)), plans, os.environ.copy(), ["--only-binary=:all:"]
        )
    assert not skipped
    assert any("requests 2.19.0 -> 2.31.0" in message for message in applied)
    assert any("urllib3 pinned" in message for message in applied)
    assert [item.pinned_version for item in pinned] == ["2.2.2"]
    content = requirements.read_text(encoding="utf-8")
    assert "requests==2.31.0" in content
    assert "urllib3>=2.2.2" in content
    assert run_mock.await_args_list[0].args[0][:5] == ["python", "-m", "pip", "install", "--dry-run"]
    assert "--only-binary=:all:" in run_mock.await_args_list[0].args[0]

    requirements.write_text(original, encoding="utf-8")
    with patch.object(
        audit_utils.module_utils,
        "run_timeout",
        new=AsyncMock(return_value=("ResolutionImpossible", False, None)),
    ):
        _applied, skipped, _pinned = await audit_utils._fix_requirements_files(
            anyio.Path(str(tmp_path)), plans, os.environ.copy(), []
        )
    assert skipped[0].package_name == ""
    assert skipped[0].file == "requirements.txt"
    assert "reverted" in skipped[0].message()
    assert requirements.read_text(encoding="utf-8") == original


def test_restore_exact_npm_versions() -> None:
    """Only the range prefixes added by npm to exact pins are restored, None when nothing changed."""
    original = json.dumps({"name": "p", "dependencies": {"postcss": "8.4.31", "webpack": "^5.0.0"}}) + "\n"
    widened = json.dumps({"name": "p", "dependencies": {"postcss": "^8.4.32", "webpack": "^5.90.0"}}) + "\n"
    restored = audit_utils.restore_exact_npm_versions(original, widened)
    assert restored is not None
    assert '"postcss": "8.4.32"' in restored
    assert '"webpack": "^5.90.0"' in restored
    assert restored.endswith("\n")
    assert audit_utils.restore_exact_npm_versions(original, original) is None
    exact = json.dumps({"dependencies": {"postcss": "8.4.32"}})
    assert (
        audit_utils.restore_exact_npm_versions(json.dumps({"dependencies": {"postcss": "8.4.31"}}), exact)
        is None
    )
    assert audit_utils.restore_exact_npm_versions("not json", exact) is None
    tilde = audit_utils.restore_exact_npm_versions(
        json.dumps({"devDependencies": {"vite": "5.0.0"}}),
        json.dumps({"devDependencies": {"vite": "~5.0.12"}}),
    )
    assert tilde is not None
    assert '"vite": "5.0.12"' in tilde


@pytest.mark.asyncio
async def test_fix_npm_project(tmp_path: Path) -> None:
    """The lock is fixed by npm, the widened pins are restored, a failure is reverted."""
    package_json = tmp_path / "package.json"
    original_json = json.dumps({"name": "p", "dependencies": {"postcss": "8.4.31"}}, indent=2) + "\n"
    package_json.write_text(original_json, encoding="utf-8")
    lock = tmp_path / "package-lock.json"
    original_lock = json.dumps({"name": "p", "lockfileVersion": 3, "packages": {}}, indent=2) + "\n"
    lock.write_text(original_lock, encoding="utf-8")
    plans = [
        audit_utils.DependencyFixPlan(
            file="package-lock.json",
            package_name="postcss",
            installed_version="8.4.31",
            target_version="8.4.32",
            vulnerabilities=[
                _dependency_vulnerability(
                    file="package-lock.json",
                    package="postcss",
                    installed="8.4.31",
                    fixed="8.4.32",
                    dependency_type="npm",
                ),
            ],
        ),
    ]

    async def fixed_run(
        command, env, timeout, success_message, error_message, timeout_message, cwd, error=True
    ):
        assert command == ["npm", "audit", "fix", "--package-lock-only", "--ignore-scripts"]
        fixed_lock = json.loads(original_lock)
        fixed_lock["packages"]["node_modules/postcss"] = {"version": "8.4.32"}
        (Path(cwd) / "package-lock.json").write_text(
            json.dumps(fixed_lock, indent=2) + "\n", encoding="utf-8"
        )
        (Path(cwd) / "package.json").write_text(
            json.dumps({"name": "p", "dependencies": {"postcss": "^8.4.32"}}, indent=2) + "\n",
            encoding="utf-8",
        )
        return "", True, None

    with patch.object(audit_utils.module_utils, "run_timeout", new=AsyncMock(side_effect=fixed_run)):
        applied, skipped, _logs = await audit_utils._fix_npm_project(
            anyio.Path(str(tmp_path)), "", plans, os.environ.copy()
        )
    assert skipped == []
    assert applied == ["postcss 8.4.31 in `package-lock.json`: fixed by `npm audit fix`"]
    assert "8.4.32" in lock.read_text(encoding="utf-8")
    assert json.loads(package_json.read_text(encoding="utf-8"))["dependencies"]["postcss"] == "8.4.32"

    async def failing_run(
        command, env, timeout, success_message, error_message, timeout_message, cwd, error=True
    ):
        (Path(cwd) / "package-lock.json").write_text("broken", encoding="utf-8")
        return "npm error", False, None

    lock.write_text(original_lock, encoding="utf-8")
    package_json.write_text(original_json, encoding="utf-8")
    with patch.object(audit_utils.module_utils, "run_timeout", new=AsyncMock(side_effect=failing_run)):
        applied, skipped, _logs = await audit_utils._fix_npm_project(
            anyio.Path(str(tmp_path)), "", plans, os.environ.copy()
        )
    assert applied == []
    assert [skipped_fix.message() for skipped_fix in skipped] == [
        "postcss 8.4.31 in `package-lock.json`: `npm audit fix` failed, the files are reverted",
    ]
    assert lock.read_text(encoding="utf-8") == original_lock
    assert package_json.read_text(encoding="utf-8") == original_json

    with patch.object(audit_utils.module_utils, "run_timeout", new=AsyncMock(return_value=("", True, None))):
        applied, skipped, _logs = await audit_utils._fix_npm_project(
            anyio.Path(str(tmp_path)), "", plans, os.environ.copy()
        )
    assert applied == []
    assert "no fix inside the current ranges" in skipped[0].message()

    missing = tmp_path / "sub"
    missing.mkdir()
    with patch.object(audit_utils.module_utils, "run_timeout", new=AsyncMock()) as not_run:
        applied, skipped, _logs = await audit_utils._fix_npm_project(
            anyio.Path(str(tmp_path)), "sub", plans, os.environ.copy()
        )
    not_run.assert_not_awaited()
    assert applied == []
    assert "does not exist anymore" in skipped[0].message()


@pytest.mark.asyncio
async def test_trivy_filesystem_npm_flow(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """The npm plans are fixed with npm audit fix after selecting the Node.js version with fnm."""
    (tmp_path / "frontend").mkdir()
    before = [
        _dependency_vulnerability(
            file="frontend/package-lock.json",
            package="postcss",
            installed="8.4.31",
            fixed="8.4.32",
            dependency_type="npm",
        ),
    ]
    with (
        patch.object(
            audit_utils,
            "_trivy_fs_scan",
            new=AsyncMock(side_effect=[(before, True), ([], True)]),
        ),
        patch.object(audit_utils, "_select_node_version", new=AsyncMock()) as mock_select,
        patch.object(
            audit_utils,
            "_fix_npm_project",
            new=AsyncMock(
                return_value=(
                    ["postcss 8.4.31 in `frontend/package-lock.json`: fixed by `npm audit fix`"],
                    [],
                    ["npm audit fix log"],
                ),
            ),
        ) as mock_fix,
        caplog.at_level(logging.INFO, logger="github_app_geo_project.module.audit.utils"),
    ):
        result = await audit_utils.trivy_filesystem(
            "1.0",
            {},
            {},
            os.environ.copy(),
            anyio.Path(str(tmp_path)),
            "3.13",
        )
    mock_select.assert_awaited_once()
    assert mock_fix.await_args.args[1] == "frontend"
    assert result.success
    assert result.skipped_fixes == []
    # The fix details go to the job logs, not to the pull request body
    assert "Fix applied: postcss 8.4.31" in caplog.text
    assert "npm audit fix log" in caplog.text
    assert result.short_messages == ["vulnerabilities: fixable: 1 high; all: 1 high"]


@pytest.mark.asyncio
async def test_trivy_filesystem_flow(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """The dependencies audit fixes the lock, rescans and reports the fixed vulnerabilities."""
    before = [
        _dependency_vulnerability(),
        _dependency_vulnerability(severity="medium", vuln_id="CVE-MED", fixed="1.26.5"),
        _dependency_vulnerability(severity="low", vuln_id="CVE-LOW", fixed="1.26.6"),
    ]
    with (
        patch.object(
            audit_utils,
            "_trivy_fs_scan",
            new=AsyncMock(side_effect=[(before, True), ([], True)]),
        ),
        patch.object(
            audit_utils,
            "_fix_poetry_project",
            new=AsyncMock(
                return_value=(
                    ["urllib3 1.22 -> 2.2.2 in `poetry.lock`"],
                    [
                        audit_utils.SkippedFix(
                            file="poetry.lock",
                            package_name="django",
                            package_version="3.2.0",
                            reason="no fixed version available",
                        )
                    ],
                    ["poetry lock log"],
                ),
            ),
        ) as mock_fix,
        caplog.at_level(logging.INFO, logger="github_app_geo_project.module.audit.utils"),
    ):
        result = await audit_utils.trivy_filesystem(
            "1.0",
            {},
            {},
            os.environ.copy(),
            anyio.Path(str(tmp_path)),
            "",
        )
    assert result.success
    mock_fix.assert_awaited_once()
    assert [vuln.vulnerability_id for vulns in result.fixed_vulnerabilities.values() for vuln in vulns] == [
        "CVE-2023-45803",
        "CVE-MED",
        "CVE-LOW",
    ]
    assert result.vulnerabilities == {}
    assert [skipped_fix.message() for skipped_fix in result.skipped_fixes] == [
        "django 3.2.0 in `poetry.lock`: no fixed version available",
    ]
    # The fix details go to the job logs, not to the pull request body
    assert "Fix applied: urllib3 1.22 -> 2.2.2" in caplog.text
    assert "Fix skipped: django 3.2.0 in `poetry.lock`: no fixed version available" in caplog.text
    assert "poetry lock log" in caplog.text
    # The summary lists the fixable counts and the total counts, in decreasing severity order
    assert result.short_messages == [
        "vulnerabilities: fixable: 1 high, 1 medium, 1 low; all: 1 high, 1 medium, 1 low"
    ]
    assert result.summary_parts == []
    assert result.vulnerability_counts == {"high": 1, "medium": 1, "low": 1}
    assert result.fixable_vulnerability_counts == {"high": 1, "medium": 1, "low": 1}


@pytest.mark.asyncio
async def test_trivy_filesystem_summary_no_fixable(tmp_path: Path) -> None:
    """When no vulnerability has a known fix, the summary lists only the `all` group."""
    before = [
        _dependency_vulnerability(severity="critical", vuln_id="CVE-1", fixed=""),
        _dependency_vulnerability(severity="high", vuln_id="CVE-2", fixed=""),
        _dependency_vulnerability(severity="high", vuln_id="CVE-3", fixed=""),
    ]
    with (
        patch.object(audit_utils, "_trivy_fs_scan", new=AsyncMock(return_value=(before, True))),
        patch.object(audit_utils, "_fix_poetry_project", new=AsyncMock()) as mock_fix,
    ):
        result = await audit_utils.trivy_filesystem(
            "1.0",
            {},
            {},
            os.environ.copy(),
            anyio.Path(str(tmp_path)),
            "",
        )
    assert result.success
    mock_fix.assert_not_awaited()
    assert result.vulnerability_counts == {"critical": 1, "high": 2}
    assert result.fixable_vulnerability_counts == {}
    assert result.short_messages == ["vulnerabilities: all: 1 critical, 2 high"]


def test_format_vulnerability_counts() -> None:
    """The fixable group precedes the total one and is omitted when there is nothing to fix."""
    assert (
        audit_utils.format_vulnerability_counts(
            {"critical": 2, "high": 20, "medium": 14}, {"critical": 5, "high": 24, "medium": 14}
        )
        == "vulnerabilities: fixable: 2 critical, 20 high, 14 medium; all: 5 critical, 24 high, 14 medium"
    )
    assert audit_utils.format_vulnerability_counts({"low": 1}, {"high": 2, "low": 1}) == (
        "vulnerabilities: fixable: 1 low; all: 2 high, 1 low"
    )
    assert audit_utils.format_vulnerability_counts({}, {"medium": 3}) == "vulnerabilities: all: 3 medium"


def test_format_image_severity_counts() -> None:
    """The image counts summary lists the fixable group first and omits it when empty."""
    assert audit_utils.format_image_severity_counts(
        {"critical": 11, "high": 73, "medium": 47, "low": 3},
        {"critical": 11, "high": 76, "medium": 55, "low": 6},
    ) == ("fixable: 11 critical, 73 high, 47 medium, 3 low; all: 11 critical, 76 high, 55 medium, 6 low")
    assert audit_utils.format_image_severity_counts({}, {"critical": 26}) == "all: 26 critical"
    assert audit_utils.format_image_severity_counts({}, {}) == ""


def test_severity_summary_parts() -> None:
    """The parts are ordered by decreasing severity, colored, with the total group dimmed."""
    groups = audit_utils.severity_summary_parts(
        {"medium": 3, "critical": 1},
        {"unknown": 2, "medium": 5, "critical": 1},
    )
    assert groups["fixable"] == [
        {"text": "1 critical", "css_class": "audit-severity-critical"},
        {"text": "3 medium", "css_class": "audit-severity-medium"},
    ]
    assert groups["total"] == [
        {"text": "1 critical", "css_class": "audit-severity-critical audit-muted"},
        {"text": "5 medium", "css_class": "audit-severity-medium audit-muted"},
        # The `unknown` severity has no color, but the total group stays dimmed
        {"text": "2 unknown", "css_class": "audit-muted"},
    ]
    assert audit_utils.severity_summary_parts({"low": 0}, {"high": 0}) == {"fixable": [], "total": []}


@pytest.mark.asyncio
async def test_trivy_filesystem_auto_fix_disabled(tmp_path: Path) -> None:
    """With the automatic fixes disabled no file is touched and the vulnerabilities are reported."""
    before = [_dependency_vulnerability()]
    with (
        patch.object(
            audit_utils,
            "_trivy_fs_scan",
            new=AsyncMock(side_effect=[(before, True)]),
        ),
        patch.object(audit_utils, "_fix_poetry_project", new=AsyncMock()) as mock_fix,
    ):
        result = await audit_utils.trivy_filesystem(
            "1.0",
            {"auto-fix": False},
            {},
            os.environ.copy(),
            anyio.Path(str(tmp_path)),
            "",
        )
    mock_fix.assert_not_awaited()
    assert result.success
    assert result.fixed_vulnerabilities == {}
    assert any(message.title == "Auto-fix disabled" for message in result.messages)
    assert len(result.vulnerabilities["poetry.lock"]) == 1


def test_skipped_fix_message_and_badge() -> None:
    """The skipped fix message is the full log line, the badge is the short output annotation."""
    skipped_fix = audit_utils.SkippedFix(
        file="poetry.lock",
        package_name="urllib3",
        package_version="1.26.20",
        target_version="2.8.0",
        reason="version solving failed, the fixed version is not installable with the other constraints",
    )
    assert skipped_fix.message() == (
        "urllib3 1.26.20 -> 2.8.0 in `poetry.lock`:"
        " version solving failed, the fixed version is not installable with the other constraints"
    )
    assert skipped_fix.badge() == (
        "upgrade to 2.8.0: version solving failed,"
        " the fixed version is not installable with the other constraints"
    )
    file_level = audit_utils.SkippedFix(file="requirements.txt", reason="the fixes do not resolve")
    assert file_level.message() == "in `requirements.txt`: the fixes do not resolve"
    assert file_level.badge() == "the fixes do not resolve"


@pytest.mark.asyncio
async def test_trivy_filesystem_scan_failure(tmp_path: Path) -> None:
    """A scan failure is reported as an error of the job."""
    with patch.object(audit_utils, "_trivy_fs_scan", new=AsyncMock(return_value=([], False))):
        result = await audit_utils.trivy_filesystem(
            "1.0",
            {},
            {},
            os.environ.copy(),
            anyio.Path(str(tmp_path)),
            "",
        )
    assert not result.success
    assert result.short_messages == ["Error while scanning the dependencies"]
    # No severity breakdown: the dashboard falls back to the plain red summary
    assert result.summary_parts == []


@pytest.mark.asyncio
async def test_trivy_filesystem_no_vulnerabilities(tmp_path: Path) -> None:
    """A clean scan displays an explicit `no vulnerabilities` instead of an empty summary."""
    with patch.object(audit_utils, "_trivy_fs_scan", new=AsyncMock(side_effect=[([], True)])):
        result = await audit_utils.trivy_filesystem(
            "1.0",
            {},
            {},
            os.environ.copy(),
            anyio.Path(str(tmp_path)),
            "",
        )
    assert result.success
    assert result.short_messages == ["no vulnerabilities"]
    assert result.summary_parts == [("no vulnerabilities", "none")]


def test_sorted_severity_counts() -> None:
    """The severities are sorted by decreasing severity, not alphabetically."""
    counts = {"critical": 8, "high": 25, "low": 27, "medium": 27}
    assert [name for name, _number in audit_utils.sorted_severity_counts(counts)] == [
        "critical",
        "high",
        "medium",
        "low",
    ]


def _gradle_dependency_vulnerability(
    file: str = "gradle.lockfile",
    package: str = "junit:junit",
    installed: str = "4.13",
    fixed: str = "4.13.1",
    severity: str = "high",
    vuln_id: str = "CVE-2020-15250",
) -> audit_utils.DependencyVulnerability:
    """Build a Trivy Gradle dependency vulnerability for the tests."""
    return audit_utils.DependencyVulnerability(
        file=file,
        package_name=package,
        installed_version=installed,
        dependency_type="gradle",
        severity=severity,
        trivy_id=vuln_id,
        fixed_versions=[version.strip() for version in fixed.split(",") if version.strip()],
        cve_ids=[vuln_id] if vuln_id.startswith("CVE-") else [],
        title="Some title",
        id_url=f"https://avd.aquasec.com/nvd/{vuln_id.lower()}",
    )


def test_parse_trivy_fs_report_gradle() -> None:
    """The ``gradle`` dependency results are parsed, keeping the raw ``group:artifact`` coordinate."""
    report = {
        "Results": [
            {
                "Target": "gradle.lockfile",
                "Type": "gradle",
                "Vulnerabilities": [
                    {
                        "VulnerabilityID": "CVE-2020-15250",
                        "PkgName": "junit:junit",
                        "InstalledVersion": "4.13",
                        "FixedVersion": "4.13.1",
                        "Severity": "MEDIUM",
                    },
                ],
            },
        ],
    }
    vulnerabilities = audit_utils.parse_trivy_fs_report(json.dumps(report))
    assert len(vulnerabilities) == 1
    vulnerability = vulnerabilities[0]
    assert vulnerability.file == "gradle.lockfile"
    assert vulnerability.package_name == "junit:junit"
    assert vulnerability.dependency_type == "gradle"
    assert vulnerability.fixed_versions == ["4.13.1"]


def test_choose_java_target_version() -> None:
    """The Maven target is the smallest fixed version above the installed one, None when unsafe."""
    assert (
        audit_utils.choose_java_target_version([_gradle_dependency_vulnerability(fixed="4.13.1,4.13")])
        == "4.13.1"
    )
    assert audit_utils.choose_java_target_version([_gradle_dependency_vulnerability(fixed="4.13")]) is None
    # ``2.0.RELEASE`` is parsed (the qualifier is not a Python version), ``2.1`` is above it
    assert (
        audit_utils.choose_java_target_version(
            [_gradle_dependency_vulnerability(installed="2.0.RELEASE", fixed="2.1")],
        )
        == "2.1"
    )
    # versions with range syntax or unknown shapes cannot be ordered safely
    assert audit_utils.choose_java_target_version([_gradle_dependency_vulnerability(fixed="[2.0,)")]) is None


def test_build_dependency_fix_plans_gradle() -> None:
    """A Gradle vulnerability in a ``gradle.lockfile`` produces a fix plan, the Maven target used."""
    plans, skipped = audit_utils.build_dependency_fix_plans(
        [_gradle_dependency_vulnerability(), _gradle_dependency_vulnerability(severity="medium")],
        "high",
        [],
    )
    assert [(plan.file, plan.package_name, plan.target_version) for plan in plans] == [
        ("gradle.lockfile", "junit:junit", "4.13.1")
    ]
    assert not skipped


def test_bump_version_catalog() -> None:
    """The version catalog bump supports a ``version.ref`` and a literal ``version`` entry."""
    catalog = (
        '[versions]\njunit = "4.13"\n\n'
        "[libraries]\n"
        'junit = { module = "junit:junit", version.ref = "junit" }\n'
        'guava = { module = "com.google.guava:guava", version = "31.0-jre" }\n'
    )
    new_ref, outcome = audit_utils.bump_version_catalog(catalog, "junit:junit", "4.13.1")
    assert outcome == "bumped"
    assert 'junit = "4.13.1"' in new_ref
    assert 'junit = "4.13"' not in new_ref

    new_literal, outcome = audit_utils.bump_version_catalog(catalog, "com.google.guava:guava", "31.1-jre")
    assert outcome == "bumped"
    assert 'version = "31.1-jre"' in new_literal

    missing, outcome = audit_utils.bump_version_catalog(catalog, "org.example:missing", "1.0")
    assert outcome == "not-in-catalog"
    assert missing == catalog


def test_bump_gradle_inline() -> None:
    """The inline build script bump replaces the exact coordinate and not a longer version prefix."""
    content = "dependencies {\n    implementation 'junit:junit:4.13'\n    testImplementation 'junit:junit:4.130'\n}\n"
    new_content, count = audit_utils.bump_gradle_inline(content, "junit:junit", "4.13", "4.13.1")
    assert count == 1
    assert "'junit:junit:4.13.1'" in new_content
    assert "'junit:junit:4.130'" in new_content


def _make_gradle_run_timeout(write_locks_success: bool = True) -> AsyncMock:
    """Build a ``run_timeout`` mock for the Gradle version probe and the lock regeneration."""

    async def fake_run(
        command, env, timeout, success_message, error_message, timeout_message, cwd, error=True
    ):
        if command == ["./gradlew", "--version"]:
            return "Gradle 8.10.2\n", True, None
        if command == ["./gradlew", "--write-locks", "dependencies"]:
            if write_locks_success:
                return "", True, None
            return "BUILD FAILED", False, None
        msg = f"Unexpected command {command}"
        raise AssertionError(msg)

    return AsyncMock(side_effect=fake_run)


@pytest.mark.asyncio
async def test_fix_gradle_projects_catalog(tmp_path: Path) -> None:
    """A vulnerable coordinate is bumped in the version catalog and the locks are regenerated."""
    (tmp_path / "gradlew").write_text("", encoding="utf-8")
    (tmp_path / "gradle").mkdir()
    catalog = tmp_path / "gradle" / "libs.versions.toml"
    catalog.write_text(
        '[versions]\njunit = "4.13"\n\n[libraries]\njunit = { module = "junit:junit", version.ref = "junit" }\n',
        encoding="utf-8",
    )
    (tmp_path / "gradle.lockfile").write_text("junit:junit:4.13=compileClasspath\nempty=\n", encoding="utf-8")

    plan = audit_utils.DependencyFixPlan(
        file="gradle.lockfile",
        package_name="junit:junit",
        installed_version="4.13",
        target_version="4.13.1",
        vulnerabilities=[_gradle_dependency_vulnerability()],
    )
    with (
        patch.object(audit_utils.module_utils, "run_timeout", new=_make_gradle_run_timeout()),
        patch.object(audit_utils, "find_compatible_java_path", new=AsyncMock(return_value=None)),
    ):
        applied, skipped, _logs = await audit_utils._fix_gradle_projects(
            anyio.Path(str(tmp_path)), [plan], os.environ.copy()
        )
    assert not skipped
    assert applied == ["junit:junit 4.13 -> 4.13.1 in `gradle.lockfile`"]
    assert 'junit = "4.13.1"' in catalog.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_fix_gradle_projects_inline_failure_reverts(tmp_path: Path) -> None:
    """When ``./gradlew --write-locks`` fails the build script is reverted and the plan is skipped."""
    (tmp_path / "gradlew").write_text("", encoding="utf-8")
    build = tmp_path / "build.gradle"
    original = "dependencies {\n    implementation 'junit:junit:4.13'\n}\n"
    build.write_text(original, encoding="utf-8")
    (tmp_path / "gradle.lockfile").write_text("junit:junit:4.13=compileClasspath\n", encoding="utf-8")

    plan = audit_utils.DependencyFixPlan(
        file="gradle.lockfile",
        package_name="junit:junit",
        installed_version="4.13",
        target_version="4.13.1",
        vulnerabilities=[_gradle_dependency_vulnerability()],
    )
    with (
        patch.object(audit_utils.module_utils, "run_timeout", new=_make_gradle_run_timeout(False)),
        patch.object(audit_utils, "find_compatible_java_path", new=AsyncMock(return_value=None)),
    ):
        applied, skipped, _logs = await audit_utils._fix_gradle_projects(
            anyio.Path(str(tmp_path)), [plan], os.environ.copy()
        )
    assert applied == []
    assert any("--write-locks failed, reverted" in skipped_fix.message() for skipped_fix in skipped)
    assert build.read_text(encoding="utf-8") == original


@pytest.mark.asyncio
async def test_fix_gradle_projects_no_wrapper(tmp_path: Path) -> None:
    """Without a Gradle wrapper in the repository the plans are skipped, nothing is run."""
    plan = audit_utils.DependencyFixPlan(
        file="gradle.lockfile",
        package_name="junit:junit",
        installed_version="4.13",
        target_version="4.13.1",
        vulnerabilities=[_gradle_dependency_vulnerability()],
    )
    applied, skipped, _logs = await audit_utils._fix_gradle_projects(
        anyio.Path(str(tmp_path)), [plan], os.environ.copy()
    )
    assert applied == []
    assert any("no Gradle wrapper" in skipped_fix.message() for skipped_fix in skipped)


def _make_bootstrap_run_timeout(
    locks_present: bool = False,
    write_locks_success: bool = True,
) -> AsyncMock:
    """Build a ``run_timeout`` mock simulating the lockfile bootstrap (``git ls-files`` and Gradle)."""

    async def fake_run(
        command, env, timeout, success_message, error_message, timeout_message, cwd, error=True
    ):
        if command[:2] == ["git", "ls-files"]:
            return ("gradle.lockfile\n" if locks_present else ""), True, None
        if command == ["./gradlew", "--version"]:
            return "Gradle 8.10.2\n", True, None
        if command == ["./gradlew", "--write-locks", "dependencies"]:
            if write_locks_success:
                Path(cwd).joinpath("gradle.lockfile").write_text("empty=\n", encoding="utf-8")
                return "", True, None
            return "BUILD FAILED", False, None
        msg = f"Unexpected command {command}"
        raise AssertionError(msg)

    return AsyncMock(side_effect=fake_run)


@pytest.mark.asyncio
async def test_bootstrap_gradle_lockfile(tmp_path: Path) -> None:
    """The bootstrap injects the locking block and generates the lock files."""
    (tmp_path / "gradlew").write_text("", encoding="utf-8")
    build = tmp_path / "build.gradle"
    build.write_text("plugins { id 'java' }\n", encoding="utf-8")
    with (
        patch.object(audit_utils.module_utils, "run_timeout", new=_make_bootstrap_run_timeout()),
        patch.object(audit_utils, "find_compatible_java_path", new=AsyncMock(return_value=None)),
    ):
        changed, detail = await audit_utils.bootstrap_gradle_lockfile(anyio.Path(str(tmp_path)), {})
    assert changed
    assert "generated" in detail
    content = build.read_text(encoding="utf-8")
    assert "activateDependencyLocking" in content
    assert "compileClasspath" in content


@pytest.mark.asyncio
async def test_bootstrap_gradle_lockfile_already_locked(tmp_path: Path) -> None:
    """A project that already has a committed lock file is left untouched."""
    (tmp_path / "gradlew").write_text("", encoding="utf-8")
    (tmp_path / "build.gradle").write_text("", encoding="utf-8")
    with patch.object(audit_utils.module_utils, "run_timeout", new=_make_bootstrap_run_timeout(True)):
        changed, detail = await audit_utils.bootstrap_gradle_lockfile(anyio.Path(str(tmp_path)), {})
    assert not changed
    assert detail == "dependency locking already in place"


@pytest.mark.asyncio
async def test_bootstrap_gradle_lockfile_failure_reverts(tmp_path: Path) -> None:
    """When the generation fails the build script is reverted and nothing is reported as changed."""
    (tmp_path / "gradlew").write_text("", encoding="utf-8")
    build = tmp_path / "build.gradle"
    original = "plugins { id 'java' }\n"
    build.write_text(original, encoding="utf-8")
    with (
        patch.object(
            audit_utils.module_utils,
            "run_timeout",
            new=_make_bootstrap_run_timeout(write_locks_success=False),
        ),
        patch.object(audit_utils, "find_compatible_java_path", new=AsyncMock(return_value=None)),
    ):
        changed, _detail = await audit_utils.bootstrap_gradle_lockfile(anyio.Path(str(tmp_path)), {})
    assert not changed
    assert build.read_text(encoding="utf-8") == original


@pytest.mark.asyncio
async def test_trivy_filesystem_gradle_plans_skip_python_filter(tmp_path: Path) -> None:
    """Gradle plans go to the Gradle fixer and are never passed to the PyPI Python-compatibility filter."""
    before = [_gradle_dependency_vulnerability()]
    with (
        patch.object(audit_utils, "_trivy_fs_scan", new=AsyncMock(side_effect=[(before, True), ([], True)])),
        patch.object(
            audit_utils, "_fix_gradle_projects", new=AsyncMock(return_value=([], [], []))
        ) as mock_fix,
        patch.object(
            audit_utils,
            "filter_python_incompatible_plans",
            new=AsyncMock(return_value=([], [])),
        ) as mock_filter,
    ):
        await audit_utils.trivy_filesystem(
            "1.0",
            {},
            {},
            os.environ.copy(),
            anyio.Path(str(tmp_path)),
            "3.12",
        )
    mock_fix.assert_awaited_once()
    passed_plans = mock_filter.await_args_list[0].args[0]
    assert all(not plan.file.endswith("gradle.lockfile") for plan in passed_plans)


@pytest.mark.asyncio
async def test_parse_trivyignore_reasons(tmp_path: Path) -> None:
    """The reasons and expiries of the .trivyignore.yaml entries are extracted."""
    ignore_file = tmp_path / ".trivyignore.yaml"
    ignore_file.write_text(
        "vulnerabilities:\n"
        "  - id: CVE-2023-45803\n"
        "    reason: Not compatible with the used Python version\n"
        "    expire: 2026-12-31\n"
        "  - id: CVE-2024-1234\n",
        encoding="utf-8",
    )
    reasons = await audit_utils.parse_trivyignore_reasons(anyio.Path(str(ignore_file)))
    assert reasons["CVE-2023-45803"] == "Not compatible with the used Python version, until 2026-12-31"
    assert reasons["CVE-2024-1234"] == ""


@pytest.mark.asyncio
async def test_trivy_filesystem_output_rendering() -> None:
    """The summary report output renders the Trivy vulnerability IDs with their own URL."""
    data = _OutputRendererData(
        branch="1.2",
        vulnerabilities={
            "poetry.lock": [
                _vulnerability_status(
                    audit_utils.dependency_to_vulnerability_data(_dependency_vulnerability()),
                ),
            ],
        },
        ignored_vulnerabilities={},
    )
    html = await render_template(
        "github_app_geo_project:module/audit/output.html",
        {"renderer_data": data.model_dump()},
        nonce="test-nonce",
    )
    assert "urllib3@1.22" in html
    assert "https://avd.aquasec.com/nvd/cve-2023-45803" in html
    assert "security.snyk.io" not in html


@pytest.mark.asyncio
async def test_process_fan_out_trivy_filesystem_jobs() -> None:
    """The fan-out creates one `trivy-filesystem` job per supported version and the default branch."""
    context = Mock()
    context.module_event_data = _EventData(trivy_filesystem=True)
    context.github_event_data = {}
    context.module_config = {"version-mapping": {}}
    context.issue_data = "- [ ] <!-- outdated --> Check outdated version\n"
    context.github_project = MagicMock()
    context.github_project.owner = "owner"
    context.github_project.repository = "repo"
    context.github_project.default_branch = AsyncMock(return_value="master")

    security_file = MagicMock(spec=githubkit_schemas.latest.models.ContentFile)
    security_file.content = base64.b64encode(b"# Security policy").decode("utf-8")

    async def async_get_content(owner, repo, path):
        if path == "SECURITY.md":
            return MagicMock(parsed_data=security_file)
        raise _make_request_failed_exception(404)

    context.github_project.aio_github.rest.repos.async_get_content = AsyncMock(side_effect=async_get_content)

    with patch("github_app_geo_project.module.audit.security_md.Security") as mock_security:
        mock_security.return_value.branches.return_value = ["1.2", "1.3"]
        result = await Audit().process(context)

    actions = [action for action in result.actions if action.data.type == "trivy-filesystem"]
    assert [action.data.version for action in actions] == ["1.2", "1.3", "master"]
    assert [action.priority for action in actions] == [
        _PRIORITY_TRIVY_FILESYSTEM,
        _PRIORITY_TRIVY_FILESYSTEM,
        _PRIORITY_TRIVY_FILESYSTEM,
    ]
    assert not [action for action in result.actions if action.data.type == "snyk"]
    assert "<!-- trivy-filesystem -->" in result.dashboard


@pytest.mark.asyncio
async def test_process_trivy_filesystem_flow() -> None:
    """`_process_trivy_filesystem` renders the pull request body, the output and the transversal entry."""
    context = Mock()
    context.module_event_data = _EventData(type="trivy-filesystem", version="1.2")
    context.module_config = {}
    context.github_project = Mock()
    context.github_project.owner = "owner"
    context.github_project.repository = "repo"
    context.service_url = "https://example.com/"
    context.job_id = 42

    remaining = audit_utils.dependency_to_vulnerability_data(_dependency_vulnerability())
    fixed = audit_utils.dependency_to_vulnerability_data(
        _dependency_vulnerability(
            vuln_id="CVE-2018-18074", package="requests", installed="2.19.0", fixed="2.20.0"
        ),
    )
    ignored_vulnerability = audit_utils.DependencyVulnerability(
        file="requirements.txt",
        package_name="pyyaml",
        installed_version="5.0",
        dependency_type="pip",
        severity="critical",
        trivy_id="CVE-2099-9999",
        fixed_versions=["6.0"],
    )
    audit_result = audit_utils.TrivyFilesystemResult(
        messages=[],
        short_messages=["vulnerabilities: fixable: 1 high, 1 medium; all: 1 critical, 1 high, 1 medium"],
        summary_parts=[],
        success=True,
        vulnerabilities={"poetry.lock": [remaining]},
        fixed_vulnerabilities={"requirements.txt": [fixed]},
        pinned_vulnerabilities={},
        skipped_fixes=[
            audit_utils.SkippedFix(
                file="poetry.lock",
                package_name="urllib3",
                package_version="1.22",
                target_version="2.8.0",
                reason="version solving failed",
            ),
            audit_utils.SkippedFix(
                file="Pipfile.lock",
                package_name="pyyaml",
                reason="not auto-fixable, unsupported file type",
            ),
        ],
        vulnerability_counts={"critical": 1, "high": 1, "medium": 1},
        fixable_vulnerability_counts={"high": 1, "medium": 1},
    )

    issue_check = module_utils.DashboardIssue("")
    intermediate_status = _IntermediateStatus(status=_TransversalStatusRepo())

    with tempfile.TemporaryDirectory() as tmpdirname:
        mock_cm = _make_worktree_mock(Path(tmpdirname))
        with (
            patch(
                "github_app_geo_project.module.audit.module_utils.GIT_WORKTREE_CACHE.working_tree",
                return_value=mock_cm,
            ),
            patch.object(audit_utils, "trivy_filesystem", new=AsyncMock(return_value=audit_result)),
            patch.object(
                audit_utils,
                "trivy_filesystem_ignored",
                new=AsyncMock(
                    return_value={
                        "poetry.lock": [remaining],
                        "requirements.txt": [
                            audit_utils.dependency_to_vulnerability_data(ignored_vulnerability),
                        ],
                    },
                ),
            ),
            patch.object(audit_utils, "find_trivyignore_files", new=AsyncMock(return_value=[])),
            patch(
                "github_app_geo_project.module.audit.module_utils.add_output",
                new=AsyncMock(),
            ) as mock_add_output,
            patch("github_app_geo_project.module.audit._create_pull_request_if_changes") as mock_create_pr,
        ):
            mock_create_pr.return_value = (
                True,
                ["[Pull request](https://github.com/owner/repo/pull/1)"],
                "https://github.com/owner/repo/pull/1",
            )

            short_message, success = await _process_trivy_filesystem(
                context,
                issue_check,
                intermediate_status,
            )

    assert success is True
    assert short_message[0] == "vulnerabilities: fixable: 1 high, 1 medium; all: 1 critical, 1 high, 1 medium"
    assert "[Pull request](https://github.com/owner/repo/pull/1)" in short_message

    mock_add_output.assert_awaited_once()
    call = mock_add_output.await_args
    assert call is not None
    assert call.args[2] == "trivy-filesystem-1.2"
    renderer_data = call.kwargs["renderer_data"]
    # With the default dashboard threshold (critical), the remaining high vulnerability is
    # dropped from the output: vulnerabilities below the threshold are not stored anymore
    assert renderer_data.vulnerabilities == {}
    assert renderer_data.ignored_vulnerabilities["requirements.txt"][0].vulnerability_id == "CVE-2099-9999"
    assert renderer_data.skipped_fixes == [
        "urllib3 1.22 -> 2.8.0 in `poetry.lock`: version solving failed",
        "pyyaml in `Pipfile.lock`: not auto-fixable, unsupported file type",
    ]

    mock_create_pr.assert_awaited_once()
    args = mock_create_pr.await_args.args
    assert args[0] == "1.2"
    assert args[1] == "ghci/audit/trivy-filesystem/1.2"
    assert args[2] == "Trivy filesystem check/fix 1.2"
    body = args[3]
    assert "## Fixed vulnerabilities" in body
    assert "requests" in body
    # The skipped fixes and the raw fix output are no longer embedded in the body, they are in the logs
    assert "## Fixes not applied" not in body
    assert "unsupported file type" not in body
    assert "Applied: requests" not in body
    assert "<details>" not in body
    assert "The details of the applied and skipped fixes are available in the job logs." in body
    assert body.endswith(
        "[Logs](https://example.com/logs/42) | [Output](https://example.com/output/owner/repo/trivy-filesystem-1.2)",
    )

    types = intermediate_status.status.types
    assert "Trivy filesystem check/fix 1.2" in types
    entry = types["Trivy filesystem check/fix 1.2"]
    assert entry.status == "success"
    # The fixable/total severity counts are stored for the transversal dashboard summary
    assert entry.summary_parts == []
    assert entry.vulnerabilities is not None
    assert entry.vulnerabilities.model_dump() == {
        "fixable": {"high": 1, "medium": 1},
        "total": {"critical": 1, "high": 1, "medium": 1},
    }
    assert entry.summary == "vulnerabilities: fixable: 1 high, 1 medium; all: 1 critical, 1 high, 1 medium"
    assert entry.output_url == "https://example.com/output/owner/repo/trivy-filesystem-1.2"
    assert entry.pull_request_url == "https://github.com/owner/repo/pull/1"


def test_docker_image_refs_ghcr_floating_tags() -> None:
    """Floating tags without a placeholder collapse to one reference attributed to no version."""
    docker_config = {
        "images": [{"name": "camptocamp/img", "tags": ["{version}", "latest"]}],
    }
    refs = audit_utils._docker_image_refs(docker_config, ["1.0", "2.0"])

    assert refs[audit_utils._PublishedRef("ghcr.io", "camptocamp/img", "1.0")] == {"1.0"}
    assert refs[audit_utils._PublishedRef("ghcr.io", "camptocamp/img", "2.0")] == {"2.0"}
    assert refs[audit_utils._PublishedRef("ghcr.io", "camptocamp/img", "latest")] == set()
    assert len(refs) == 3


def test_docker_image_refs_dockerhub_default() -> None:
    """A repository without a host falls back to Docker Hub."""
    docker_config = {
        "repository": {"dockerhub": {}},
        "images": [{"name": "camptocamp/img", "tags": ["{version}"]}],
    }
    refs = audit_utils._docker_image_refs(docker_config, ["1.0"])

    assert list(refs) == [audit_utils._PublishedRef("docker.io", "camptocamp/img", "1.0")]


def test_docker_image_refs_unsupported_host_skipped() -> None:
    """A registry that is not ghcr.io or Docker Hub is skipped."""
    docker_config = {
        "repository": {"other": {"host": "quay.io"}},
        "images": [{"name": "camptocamp/img", "tags": ["{version}"]}],
    }
    assert audit_utils._docker_image_refs(docker_config, ["1.0"]) == {}


@pytest.mark.asyncio
async def test_trivy_published_images_groups_tags_by_digest() -> None:
    """Two tags sharing a digest are scanned once and reported together."""
    with tempfile.TemporaryDirectory() as tmpdirname:
        root = Path(tmpdirname)
        (root / ".github").mkdir()
        (root / ".github" / "publish.yaml").write_text(
            "docker:\n"
            "  images:\n"
            "    - name: camptocamp/img\n"
            "      tags: ['{version}', 'latest', 'missing']\n",
            encoding="utf-8",
        )

        async def fake_resolve(_session, _host, _path, tag, _token):
            if tag == "2.0":
                return "sha256:d2", ""
            if tag == "missing":
                return None, "not-published"
            return "sha256:d1", ""

        async def fake_scan(image, _severity, _env, _cwd):
            digest = image.split("@", 1)[1]
            if digest == "sha256:d1":
                return audit_utils.TrivyImage(
                    image=image,
                    critical_count=1,
                    vulnerabilities=[
                        audit_utils.TrivyVulnerability(
                            cve="CVE-2026-0001",
                            package="libssl",
                            installed_version="3.0.1",
                            severity="critical",
                        )
                    ],
                )
            return audit_utils.TrivyImage(image=image)

        with (
            patch.object(audit_utils, "_TRIVY_CACHE_DIR", str(root / "trivy-cache")),
            patch.object(audit_utils, "_resolve_tag_digest", side_effect=fake_resolve),
            patch.object(audit_utils, "scan_image", side_effect=fake_scan),
        ):
            report, _messages = await audit_utils.trivy_published_images(
                "main",
                anyio.Path(root),
                {},
                {},
                ["1.0", "2.0"],
                "token",
            )

    assert report.image_count == 2
    assert report.tag_count == 4
    group = next(image for image in report.images if image.digest == "sha256:d1")
    assert group.tags == ["1.0", "latest"]
    # The floating `latest` tag is not attributed to the other versions
    assert group.versions == ["1.0"]
    assert group.critical_count == 1
    assert group.repository == "ghcr.io/camptocamp/img"
    group2 = next(image for image in report.images if image.digest == "sha256:d2")
    assert group2.tags == ["2.0"]
    assert group2.critical_count == 0


@pytest.mark.asyncio
async def test_process_trivy_published_creates_output_and_entry() -> None:
    """`_process_trivy_published` stores the per-version outputs and the transversal entry."""
    context = Mock()
    context.module_event_data = _EventData(type="trivy-published", version="main", versions=["main", "1.0"])
    context.module_config = {}
    context.github_project = Mock()
    context.github_project.owner = "camptocamp"
    context.github_project.repository = "c2cgeoportal"
    context.github_project.token = "tok"
    context.service_url = "https://example.com/"
    context.job_id = 77

    stale_output = Mock()
    stale_output.name = "trivy-published-main--gone"
    context.session = Mock()
    context.session.execute = AsyncMock(return_value=Mock(scalars=Mock(return_value=[stale_output])))
    context.session.delete = AsyncMock()
    context.session.commit = AsyncMock()

    report = audit_utils.TrivyPublishedReport(
        branch="main",
        images=[
            audit_utils.TrivyPublishedImage(
                repository="ghcr.io/camptocamp/img",
                digest="sha256:d1",
                tags=["1.0", "latest"],
                versions=["1.0", "main"],
                critical_count=1,
                severity_counts={"critical": 1},
                counts="all: 1 critical",
                vulnerabilities=[
                    audit_utils.TrivyVulnerability(
                        cve="CVE-2026-0001",
                        package="libssl",
                        installed_version="3.0.1",
                        severity="critical",
                    )
                ],
            ),
            audit_utils.TrivyPublishedImage(
                repository="ghcr.io/camptocamp/floating",
                digest="sha256:d2",
                tags=["test"],
            ),
        ],
        image_count=2,
        tag_count=3,
        critical_total=1,
        severity_total={"critical": 1},
        counts="all: 1 critical",
        scan_errors=0,
    )
    issue_check = module_utils.DashboardIssue("")
    intermediate_status = _IntermediateStatus(status=_TransversalStatusRepo())

    with tempfile.TemporaryDirectory() as tmpdirname:
        mock_cm = _make_worktree_mock(Path(tmpdirname))
        with (
            patch(
                "github_app_geo_project.module.audit.module_utils.GIT_WORKTREE_CACHE.working_tree",
                return_value=mock_cm,
            ),
            patch.object(audit_utils, "trivy_published_images", new=AsyncMock(return_value=(report, []))),
            patch(
                "github_app_geo_project.module.audit.module_utils.add_output",
                new=AsyncMock(),
            ) as mock_add_output,
        ):
            short_message, success = await _process_trivy_published(
                context,
                issue_check,
                intermediate_status,
            )

    assert success is True
    assert short_message == ["2 images (3 tags), all: 1 critical"]

    # One detail page per version, then the aggregate page
    assert mock_add_output.await_count == 3
    detail_1_0, detail_main, summary_call = mock_add_output.await_args_list
    assert detail_1_0.args[2] == "trivy-published-main--1.0"
    assert detail_1_0.args[3] == "github_app_geo_project:module/audit/published-images.html"
    assert detail_1_0.args[1] == "Trivy published images report main 1.0"
    detail_data = detail_1_0.kwargs["renderer_data"]
    assert isinstance(detail_data, audit_utils.TrivyPublishedReport)
    assert detail_data.version == "1.0"
    assert detail_data.summary_output_name == "trivy-published-main"
    assert [image.digest for image in detail_data.images] == ["sha256:d1"]
    assert detail_data.image_count == 1
    assert detail_data.tag_count == 2
    assert detail_data.critical_total == 1
    assert detail_data.counts == "all: 1 critical"
    assert detail_data.counts_parts == {
        "fixable": [],
        "total": [{"text": "1 critical", "css_class": "audit-severity-critical audit-muted"}],
    }
    assert detail_main.args[2] == "trivy-published-main--main"

    assert summary_call.args[2] == "trivy-published-main"
    summary_data = summary_call.kwargs["renderer_data"]
    assert isinstance(summary_data, dict)
    # The version images are on their detail pages, the aggregate lists the floating ones
    assert [image["digest"] for image in summary_data["images"]] == ["sha256:d2"]
    assert summary_data["versions"] == [
        {
            "name": "1.0",
            "output_name": "trivy-published-main--1.0",
            "image_count": 1,
            "counts": "all: 1 critical",
            "counts_parts": {
                "fixable": [],
                "total": [{"text": "1 critical", "css_class": "audit-severity-critical audit-muted"}],
            },
            "scan_errors": 0,
        },
        {
            "name": "main",
            "output_name": "trivy-published-main--main",
            "image_count": 1,
            "counts": "all: 1 critical",
            "counts_parts": {
                "fixable": [],
                "total": [{"text": "1 critical", "css_class": "audit-severity-critical audit-muted"}],
            },
            "scan_errors": 0,
        },
    ]

    # The detail page of the version that is not scanned anymore is removed
    context.session.delete.assert_awaited_once_with(stale_output)
    context.session.commit.assert_awaited()

    types = intermediate_status.status.types
    assert "Trivy published images main" in types
    entry = types["Trivy published images main"]
    assert entry.status == "success"
    assert [part.text for part in entry.summary_parts] == ["2 images (3 tags)"]
    assert entry.vulnerabilities is not None
    assert entry.vulnerabilities.fixable == {}
    assert entry.vulnerabilities.total == {"critical": 1}
    assert entry.published_shared is not None
    assert entry.published_shared.image_count == 1
    assert sorted(entry.published_per_version) == ["1.0", "main"]
    assert entry.published_per_version["1.0"].image_count == 1
    # The legacy images without severity counts report their threshold count as critical
    assert entry.published_per_version["1.0"].severity_counts == {"critical": 1}
    assert entry.published_per_version["1.0"].output_url == (
        "https://example.com/output/camptocamp/c2cgeoportal/trivy-published-main--1.0"
    )
    assert entry.published_per_version["main"].output_url == (
        "https://example.com/output/camptocamp/c2cgeoportal/trivy-published-main--main"
    )


def test_published_per_version_summaries() -> None:
    """The published scan splits per version, floating-only digests go to the shared summary."""
    report = audit_utils.TrivyPublishedReport(
        branch="main",
        images=[
            audit_utils.TrivyPublishedImage(
                repository="ghcr.io/camptocamp/img",
                digest="sha256:d1",
                tags=["1.0", "latest"],
                versions=["1.0"],
                critical_count=1,
                severity_counts={"critical": 1, "high": 2},
                fixable_counts={"high": 2},
            ),
            audit_utils.TrivyPublishedImage(
                repository="ghcr.io/camptocamp/img",
                digest="sha256:d2",
                tags=["main"],
                versions=["main"],
                severity_counts={"medium": 3},
            ),
            audit_utils.TrivyPublishedImage(
                repository="ghcr.io/camptocamp/img",
                digest="sha256:d3",
                tags=["test"],
                scan_error="The scan timed out",
            ),
        ],
        image_count=3,
        tag_count=4,
    )

    per_version, shared = _published_per_version_summaries(report)

    assert sorted(per_version) == ["1.0", "main"]
    assert per_version["1.0"].image_count == 1
    assert per_version["1.0"].severity_counts == {"critical": 1, "high": 2}
    assert per_version["1.0"].fixable_counts == {"high": 2}
    assert per_version["1.0"].scan_errors == 0
    assert per_version["main"].image_count == 1
    assert per_version["main"].severity_counts == {"medium": 3}
    assert shared is not None
    assert shared.image_count == 1
    assert shared.severity_counts == {}
    assert shared.scan_errors == 1
    # The only image attributed to the floating summary failed: it is not a successful scan
    assert per_version["1.0"].status == "success"
    assert per_version["main"].status == "success"
    assert shared.status == "error"


def test_published_per_version_summaries_status() -> None:
    """The version summary is in error only when nothing was scanned successfully for it."""
    report = audit_utils.TrivyPublishedReport(
        branch="main",
        images=[
            audit_utils.TrivyPublishedImage(
                repository="ghcr.io/camptocamp/img",
                digest="sha256:d1",
                tags=["1.0"],
                versions=["1.0"],
            ),
            audit_utils.TrivyPublishedImage(
                repository="ghcr.io/camptocamp/img",
                digest="",
                tags=["1.0"],
                versions=["1.0"],
                scan_error="Could not resolve the digest of the tag `1.0`: registry error 403",
            ),
            audit_utils.TrivyPublishedImage(
                repository="ghcr.io/camptocamp/other",
                digest="",
                tags=["2.0"],
                versions=["2.0"],
                scan_error="Could not resolve the digest of the tag `2.0`: registry error 403",
            ),
        ],
        image_count=1,
        tag_count=3,
    )

    per_version, shared = _published_per_version_summaries(report)

    assert shared is None
    assert per_version["1.0"].image_count == 1
    assert per_version["1.0"].scan_errors == 1
    assert per_version["1.0"].status == "success"
    assert per_version["2.0"].image_count == 0
    assert per_version["2.0"].scan_errors == 1
    assert per_version["2.0"].status == "error"


def test_published_per_version_summaries_empty() -> None:
    """An empty report produces no per-version and no shared summary."""
    per_version, shared = _published_per_version_summaries(audit_utils.TrivyPublishedReport(branch="main"))

    assert per_version == {}
    assert shared is None


def test_published_dashboard_counts() -> None:
    """The dashboard counts split fixable/total; the clean label is only for a scanned-clean summary."""
    parts, vulnerabilities = _published_dashboard_counts({"critical": 2}, {"critical": 1}, 0)
    assert parts == []
    assert vulnerabilities is not None
    assert vulnerabilities["fixable"] == [{"text": "1 critical", "css_class": "audit-severity-critical"}]
    assert vulnerabilities["total"] == [
        {"text": "2 critical", "css_class": "audit-severity-critical audit-muted"}
    ]

    parts, vulnerabilities = _published_dashboard_counts({}, {}, 0)
    assert vulnerabilities is None
    assert parts == [{"text": "no vulnerabilities", "css_class": "audit-severity-none"}]

    # A version whose every image failed to scan has no reported vulnerability yet is not clean
    parts, vulnerabilities = _published_dashboard_counts({}, {}, 3)
    assert vulnerabilities is None
    assert parts == [{"text": "3 scan error(s)", "css_class": "audit-severity-high"}]


@pytest.mark.asyncio
async def test_process_fan_out_creates_trivy_published_action_when_publish_present() -> None:
    """The fan-out adds a single `trivy-published` job when a publish configuration exists."""
    context = Mock()
    context.module_event_data = _EventData(dpkg=False)
    context.github_event_data = {}
    context.module_config = {"version-mapping": {}}
    context.issue_data = ""
    context.github_project = Mock()
    context.github_project.owner = "camptocamp"
    context.github_project.repository = "c2cgeoportal"
    context.github_project.default_branch = AsyncMock(return_value="main")

    async def async_get_content(owner, repo, path):
        if path == ".github/publish.yaml":
            return MagicMock(parsed_data=MagicMock(content=""))
        raise _make_request_failed_exception(404)

    context.github_project.aio_github.rest.repos.async_get_content = AsyncMock(side_effect=async_get_content)

    result = await Audit().process(context)

    published_actions = [action for action in result.actions if action.data.type == "trivy-published"]
    assert len(published_actions) == 1
    assert published_actions[0].data == _EventData(type="trivy-published", version="main", versions=["main"])
    assert result.intermediate_status is not None
    assert "Trivy published images main" in result.intermediate_status.known_types


@pytest.mark.asyncio
async def test_render_trivy_published_images_template() -> None:
    """The published images output template renders the grouped tags and vulnerabilities."""
    report = audit_utils.TrivyPublishedReport(
        branch="main",
        images=[
            audit_utils.TrivyPublishedImage(
                repository="ghcr.io/camptocamp/img",
                digest="sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
                tags=["1.0", "latest"],
                versions=["1.0", "main"],
                critical_count=1,
                severity_counts={"critical": 1},
                fixable_counts={"critical": 1},
                counts="fixable: 1 critical; all: 1 critical",
                counts_parts=audit_utils.severity_summary_parts({"critical": 1}, {"critical": 1}),
                vulnerabilities=[
                    audit_utils.TrivyVulnerability(
                        cve="CVE-2026-0001",
                        package="libssl",
                        installed_version="3.0.1",
                        fixed_version="3.0.2",
                        severity="critical",
                    )
                ],
            ),
            audit_utils.TrivyPublishedImage(
                repository="docker.io/camptocamp/mapserver",
                digest="sha256:36115bdbd260c22fea306aafcad59f4c44e24e666b4d5cff271688108ec9a96e",
                tags=["7.6-gdal3.7"],
                versions=["7.6-gdal3.7"],
                critical_count=0,
                severity_counts={"high": 1, "medium": 71, "low": 24},
                fixable_counts={"high": 1},
                counts="fixable: 1 high; all: 1 high, 71 medium, 24 low",
                counts_parts=audit_utils.severity_summary_parts(
                    {"high": 1}, {"high": 1, "medium": 71, "low": 24}
                ),
                below_threshold="1 high, 71 medium, 24 low",
                below_threshold_count=96,
                below_threshold_vulnerabilities=[
                    audit_utils.TrivyVulnerability(
                        cve="CVE-2026-0031",
                        package="libxml2",
                        installed_version="2.9.13",
                        fixed_version="2.9.14",
                        severity="high",
                    )
                ],
            ),
        ],
        image_count=2,
        tag_count=3,
        critical_total=1,
        severity_total={"critical": 1, "high": 1, "medium": 71, "low": 24},
        fixable_total={"critical": 1, "high": 1},
        counts="fixable: 1 critical, 1 high; all: 1 critical, 1 high, 71 medium, 24 low",
        counts_parts=audit_utils.severity_summary_parts(
            {"critical": 1, "high": 1}, {"critical": 1, "high": 1, "medium": 71, "low": 24}
        ),
        below_threshold_total=96,
        scan_errors=0,
    )
    rendered = await render_template(
        "github_app_geo_project:module/audit/published-images.html",
        {"renderer_data": report.model_dump()},
        nonce="test-nonce",
    )
    plain = _plain_text(rendered)
    assert "ghcr.io/camptocamp/img" in rendered
    assert "<code>1.0</code>" in rendered
    assert "<code>latest</code>" in rendered
    assert "CVE-2026-0001" in rendered
    assert "libssl@3.0.1" in rendered
    assert "Fixed in: 3.0.2" in rendered
    assert "below the display threshold" in rendered
    # The header lists the fixable/total severity counts, colored with the total group dimmed
    assert "fixable: 1 critical, 1 high; all: 1 critical, 1 high, 71 medium, 24 low" in plain
    assert '<span class="audit-severity-critical audit-muted">1 critical</span>' in rendered
    # The below-threshold vulnerabilities of the clean-from-threshold image are detailed
    assert "[no critical]" in rendered
    assert "fixable: 1 high; all: 1 high, 71 medium, 24 low" in plain
    assert '<span class="audit-severity-low audit-muted">24 low</span>' in rendered
    assert "1 high, 71 medium, 24 low below the display threshold" in rendered
    # The below-threshold vulnerabilities are listed in a collapsed section
    assert "<details>" in rendered
    assert '<a href="https://nvd.nist.gov/vuln/detail/CVE-2026-0031">CVE-2026-0031</a>' in rendered
    assert "libxml2@2.9.13" in rendered


def test_published_version_output_slug() -> None:
    """The version detail output name slug keeps the branch-safe characters."""
    assert _published_version_output_slug("1.2") == "1.2"
    assert _published_version_output_slug("v3.5-rc1") == "v3.5-rc1"
    assert _published_version_output_slug("weird name!") == "weird-name"


@pytest.mark.asyncio
async def test_render_trivy_published_images_version_page() -> None:
    """The per-version published images page shows the version header and the back link."""
    version_report = audit_utils.TrivyPublishedReport(
        branch="main",
        version="1.0",
        summary_output_name="trivy-published-main",
        images=[
            audit_utils.TrivyPublishedImage(
                repository="ghcr.io/camptocamp/img",
                digest="sha256:d1",
                tags=["1.0", "latest"],
                versions=["1.0", "main"],
                critical_count=1,
            )
        ],
        image_count=1,
        tag_count=2,
        critical_total=1,
    )
    rendered = await render_template(
        "github_app_geo_project:module/audit/published-images.html",
        {"renderer_data": version_report.model_dump()},
        nonce="test-nonce",
    )
    # The Prettier wrapping of the attributes is removed for the markup assertions
    normalized = re.sub(r"\s+>", ">", " ".join(rendered.split()))
    assert "main — 1.0" in rendered
    assert (
        '<a href="trivy-published-main">Back to the Trivy published images summary of main</a>' in normalized
    )
    assert "ghcr.io/camptocamp/img" in rendered
    assert "[1 critical]" in rendered
    assert "Published versions" not in rendered


@pytest.mark.asyncio
async def test_render_trivy_published_images_aggregate_sections() -> None:
    """The aggregate page links the version detail pages and details the floating-only images."""
    aggregate = audit_utils.TrivyPublishedReport(
        branch="main",
        images=[
            audit_utils.TrivyPublishedImage(
                repository="ghcr.io/camptocamp/versioned",
                digest="sha256:d1",
                tags=["1.0"],
                versions=["1.0"],
                critical_count=1,
            ),
            audit_utils.TrivyPublishedImage(
                repository="ghcr.io/camptocamp/floating",
                digest="sha256:d2",
                tags=["test"],
            ),
        ],
        image_count=2,
        tag_count=2,
        critical_total=1,
    ).model_dump()
    aggregate["images"] = [image for image in aggregate["images"] if not image["versions"]]
    aggregate["versions"] = [
        {
            "name": "1.0",
            "output_name": "trivy-published-main--1.0",
            "image_count": 1,
            "counts": "all: 1 critical",
            "counts_parts": {
                "fixable": [],
                "total": [{"text": "1 critical", "css_class": "audit-severity-critical audit-muted"}],
            },
            "scan_errors": 0,
        },
        {
            "name": "main",
            "output_name": "trivy-published-main--main",
            "image_count": 1,
            "counts": "",
            "counts_parts": None,
            "scan_errors": 0,
        },
    ]
    rendered = await render_template(
        "github_app_geo_project:module/audit/published-images.html",
        {"renderer_data": aggregate},
        nonce="test-nonce",
    )
    # The Prettier wrapping of the attributes is removed for the markup assertions
    normalized = re.sub(r"\s+>", ">", " ".join(rendered.split()))
    assert "Published versions" in rendered
    assert '<a href="trivy-published-main--1.0"><code>1.0</code></a>: 1 image' in normalized
    # The version counts are colored by severity, the total group is dimmed
    assert '<span class="audit-severity-critical audit-muted">1 critical</span>' in rendered
    assert "1 image, all: 1 critical" in _plain_text(rendered)
    assert '<a href="trivy-published-main--main"><code>main</code></a>: 1 image' in normalized
    assert "Images reached only through floating tags" in rendered
    assert "ghcr.io/camptocamp/floating" in rendered
    # The version images are displayed on their detail pages only
    assert "ghcr.io/camptocamp/versioned" not in rendered


def test_sbom_identity_regexp() -> None:
    assert (
        audit_utils._sbom_identity_regexp("ghcr.io/camptocamp/img@sha256:d1")
        == "^https://github.com/camptocamp/"
    )
    assert audit_utils._sbom_identity_regexp("docker.io/camptocamp/img:latest") is None
    assert audit_utils._sbom_identity_regexp("ghcr.io/") is None


def _cosign_attestation_stdout(sbom: dict[str, Any]) -> str:
    """Build a cosign ``verify-attestation`` JSON output with the SBOM in the payload."""
    payload = base64.b64encode(json.dumps({"predicate": sbom}).encode()).decode()
    return json.dumps([{"critical": {}, "optional": {}, "payload": payload}])


@pytest.mark.asyncio
async def test_fetch_sbom_extracts_the_cyclonedx_predicate() -> None:
    sbom = {"bomFormat": "CycloneDX", "components": [{"name": "libssl", "version": "3.0.1"}]}
    mock_run = AsyncMock(return_value=(_cosign_attestation_stdout(sbom), True, None))
    with patch.object(module_utils, "run_timeout", mock_run):
        result = await audit_utils._fetch_sbom("ghcr.io/camptocamp/img@sha256:d1", {}, anyio.Path("."))

    assert result is not None
    assert json.loads(result) == sbom
    command = mock_run.await_args.args[0]
    assert command[:3] == ["cosign", "verify-attestation", "ghcr.io/camptocamp/img@sha256:d1"]
    assert "--type=cyclonedx" in command
    assert "--certificate-oidc-issuer=https://token.actions.githubusercontent.com" in command
    assert "--certificate-identity-regexp=^https://github.com/camptocamp/" in command


@pytest.mark.asyncio
async def test_fetch_sbom_none_without_attestation() -> None:
    with patch.object(module_utils, "run_timeout", AsyncMock(return_value=("", False, None))):
        assert await audit_utils._fetch_sbom("ghcr.io/camptocamp/img@sha256:d1", {}, anyio.Path(".")) is None
    with patch.object(module_utils, "run_timeout", AsyncMock(return_value=("[]", True, None))):
        assert await audit_utils._fetch_sbom("ghcr.io/camptocamp/img@sha256:d1", {}, anyio.Path(".")) is None


@pytest.mark.asyncio
async def test_fetch_sbom_none_for_unmapped_registry() -> None:
    mock_run = AsyncMock(return_value=("", True, None))
    with patch.object(module_utils, "run_timeout", mock_run):
        assert await audit_utils._fetch_sbom("docker.io/camptocamp/img:latest", {}, anyio.Path(".")) is None
    mock_run.assert_not_awaited()


@pytest.mark.asyncio
async def test_scan_image_uses_the_sbom_when_attested() -> None:
    sbom = {"bomFormat": "CycloneDX", "components": [{"name": "libssl"}]}
    cosign_stdout = _cosign_attestation_stdout(sbom)
    trivy_stdout = json.dumps(
        {
            "Results": [
                {
                    "Vulnerabilities": [
                        {
                            "VulnerabilityID": "CVE-2026-0001",
                            "PkgName": "libssl",
                            "InstalledVersion": "3.0.1",
                            "Severity": "CRITICAL",
                        }
                    ]
                }
            ]
        }
    )
    commands: list[list[str]] = []

    async def fake_run_timeout(command, *args, **kwargs):
        commands.append(list(command))
        if command[0] == "cosign":
            return (cosign_stdout, True, None)
        return (trivy_stdout, True, None)

    with patch.object(module_utils, "run_timeout", side_effect=fake_run_timeout):
        result = await audit_utils.scan_image(
            "ghcr.io/camptocamp/img@sha256:d1", "critical", {}, anyio.Path(".")
        )

    assert commands[1][:2] == ["trivy", "sbom"]
    assert commands[1][-1].endswith("sbom.cdx.json")
    assert result.via_sbom is True
    assert result.critical_count == 1
    assert result.vulnerabilities[0].cve == "CVE-2026-0001"


@pytest.mark.asyncio
async def test_scan_image_falls_back_to_the_image() -> None:
    commands: list[list[str]] = []

    async def fake_run_timeout(command, *args, **kwargs):
        commands.append(list(command))
        if command[0] == "cosign":
            return ("", False, None)
        return (json.dumps({"Results": []}), True, None)

    with patch.object(module_utils, "run_timeout", side_effect=fake_run_timeout):
        result = await audit_utils.scan_image(
            "docker.io/library/postgres:17", "critical", {}, anyio.Path(".")
        )

    assert commands == [
        [
            "trivy",
            "image",
            "--format=json",
            "--severity=LOW,MEDIUM,HIGH,CRITICAL,UNKNOWN",
            "--exit-code=0",
            "docker.io/library/postgres:17",
        ]
    ]
    assert result.via_sbom is False
    assert result.critical_count == 0
    assert not result.scan_error


@pytest.mark.asyncio
async def test_scan_image_splits_vulnerabilities_on_the_threshold() -> None:
    """All severities are scanned, the full details are kept on both sides of the threshold,
    the below-threshold ones with their references dropped for the page size."""
    trivy_stdout = json.dumps(
        {
            "Results": [
                {
                    "Vulnerabilities": [
                        {
                            "VulnerabilityID": "CVE-2026-0002",
                            "PkgName": "curl",
                            "InstalledVersion": "7.88",
                            "FixedVersion": "8.0.0",
                            "Severity": "HIGH",
                            "References": ["https://curl.se/docs/CVE-2026-0002.html"],
                        },
                        {
                            "VulnerabilityID": "CVE-2026-0001",
                            "PkgName": "libssl",
                            "InstalledVersion": "3.0.1",
                            "FixedVersion": "3.0.2",
                            "Severity": "CRITICAL",
                        },
                        {
                            "VulnerabilityID": "CVE-2026-0003",
                            "PkgName": "zlib",
                            "InstalledVersion": "1.2",
                            "Severity": "MEDIUM",
                        },
                    ]
                }
            ]
        }
    )

    commands: list[list[str]] = []

    async def fake_run_timeout(command, *args, **kwargs):
        commands.append(list(command))
        if command[0] == "cosign":
            return ("", False, None)
        return (trivy_stdout, True, None)

    with patch.object(module_utils, "run_timeout", side_effect=fake_run_timeout):
        result = await audit_utils.scan_image(
            "docker.io/library/postgres:17", "critical", {}, anyio.Path(".")
        )

    assert commands[0] == [
        "trivy",
        "image",
        "--format=json",
        "--severity=LOW,MEDIUM,HIGH,CRITICAL,UNKNOWN",
        "--exit-code=0",
        "docker.io/library/postgres:17",
    ]
    assert result.critical_count == 1
    assert result.severity_counts == {"high": 1, "critical": 1, "medium": 1}
    assert result.fixable_counts == {"high": 1, "critical": 1}
    assert result.counts == "fixable: 1 critical, 1 high; all: 1 critical, 1 high, 1 medium"
    assert result.below_threshold == "1 high, 1 medium"
    assert result.below_threshold_count == 2
    assert [vuln.cve for vuln in result.vulnerabilities] == ["CVE-2026-0001"]
    assert [vuln.cve for vuln in result.below_threshold_vulnerabilities] == [
        "CVE-2026-0002",
        "CVE-2026-0003",
    ]
    assert not any(vuln.references for vuln in result.below_threshold_vulnerabilities)

    with patch.object(module_utils, "run_timeout", side_effect=fake_run_timeout):
        result = await audit_utils.scan_image("docker.io/library/postgres:17", "medium", {}, anyio.Path("."))

    assert commands[1] == [
        "trivy",
        "image",
        "--format=json",
        "--severity=LOW,MEDIUM,HIGH,CRITICAL,UNKNOWN",
        "--exit-code=0",
        "docker.io/library/postgres:17",
    ]
    assert result.critical_count == 3
    assert result.below_threshold == ""
    assert result.below_threshold_count == 0
    assert result.below_threshold_vulnerabilities == []
    assert [vuln.cve for vuln in result.vulnerabilities] == [
        "CVE-2026-0001",
        "CVE-2026-0002",
        "CVE-2026-0003",
    ]


def test_image_registry_host() -> None:
    """The registry host is the namespaced first component, `docker.io` otherwise."""
    assert audit_utils._image_registry_host("ghcr.io/camptocamp/img:1.0") == "ghcr.io"
    assert (
        audit_utils._image_registry_host("camptocamp.azurecr.io/gs/img@sha256:d1") == "camptocamp.azurecr.io"
    )
    assert audit_utils._image_registry_host("busybox:1.37") == "docker.io"
    assert audit_utils._image_registry_host("camptocamp/img:1.0") == "docker.io"
    assert audit_utils._image_registry_host("docker.io/library/postgres:17") == "docker.io"
    assert audit_utils._image_registry_host("nginx@sha256:d1") == "docker.io"
    assert audit_utils._image_registry_host("localhost:5000/img:1") == "localhost:5000"


@pytest.mark.asyncio
async def test_scan_image_skips_unsupported_registry() -> None:
    """An image of an unsupported registry is skipped, it is not a scan error."""
    mock_run = AsyncMock()
    with patch.object(module_utils, "run_timeout", mock_run):
        result = await audit_utils.scan_image(
            "camptocamp.azurecr.io/gs/img:1", "critical", {}, anyio.Path(".")
        )
    mock_run.assert_not_awaited()
    assert result.scan_error == ""
    assert result.skip_reason == (
        "The registry `camptocamp.azurecr.io` is not supported, the image was not scanned"
    )


@pytest.mark.asyncio
async def test_scan_image_reports_the_trivy_failure_reason() -> None:
    """The scan error contains the cause extracted from the Trivy stderr."""
    image = "ghcr.io/camptocamp/private:1"
    message = module_utils.AnsiProcessMessage(
        ["trivy", "image", image],
        1,
        "",
        "2026-12-04T09:44:03Z\tFATAL\timage scan error: scan error: failed to initialize source: "
        "failed to get manifest: GET https://ghcr.io/v2/camptocamp/private/manifests/1: DENIED: DENIED\n",
    )

    async def fake_run_timeout(command: list[str], *args: object, **kwargs: object):
        if command[0] == "cosign":
            return "", False, None
        return None, False, message

    with patch.object(module_utils, "run_timeout", side_effect=fake_run_timeout):
        result = await audit_utils.scan_image(image, "critical", {}, anyio.Path("."))

    assert result.scan_error == (
        f"Failed to scan the image `{image}`: image scan error: scan error: failed to initialize source: "
        "failed to get manifest: GET https://ghcr.io/v2/camptocamp/private/manifests/1: DENIED: DENIED"
    )


@pytest.mark.asyncio
async def test_scan_image_reports_the_timeout() -> None:
    """A scan killed by the timeout is reported as a timeout."""
    message = module_utils.AnsiProcessMessage(["trivy", "image", "docker.io/library/img:1"], None, "", "")

    async def fake_run_timeout(command: list[str], *args: object, **kwargs: object):
        if command[0] == "cosign":
            return "", False, None
        return None, False, message

    with patch.object(module_utils, "run_timeout", side_effect=fake_run_timeout):
        result = await audit_utils.scan_image("docker.io/library/img:1", "critical", {}, anyio.Path("."))

    assert result.scan_error == "Failed to scan the image `docker.io/library/img:1`: timeout"


@pytest.mark.asyncio
async def test_scan_image_failure_without_message() -> None:
    """Without process message the scan error stays the generic one."""

    async def fake_run_timeout(command: list[str], *args: object, **kwargs: object):
        if command[0] == "cosign":
            return "", False, None
        return None, False, None

    with patch.object(module_utils, "run_timeout", side_effect=fake_run_timeout):
        result = await audit_utils.scan_image("docker.io/library/img:1", "critical", {}, anyio.Path("."))

    assert result.scan_error == "Failed to scan the image `docker.io/library/img:1`"


def test_trivy_failure_reason_truncates_the_stderr() -> None:
    """An huge stderr line is truncated to keep the report readable."""
    message = module_utils.AnsiProcessMessage(["trivy"], 1, "", f"FATAL {'x' * 400}")
    reason = audit_utils._trivy_failure_reason("img:1", message)
    assert reason == f"Failed to scan the image `img:1`: {'x' * 300}..."


def test_trivy_failure_reason_prefers_the_remote_error() -> None:
    """The remote registry error is the real cause, the local daemon errors are noise."""
    message = module_utils.AnsiProcessMessage(
        ["trivy"],
        1,
        "",
        "2026-12-10T21:33:00Z\tFATAL\tFatal error\trun error: image scan error: scan error: "
        'unable to initialize container image: unable to find the specified image "ghcr.io/camptocamp/private:1" '
        'in ["docker" "containerd" "podman" "remote"]: 4 errors occurred:\n'
        "\t* docker error: unable to inspect the image: failed to connect to the docker API at "
        "unix:///var/run/docker.sock: dial unix /var/run/docker.sock: connect: no such file or directory\n"
        "\t* containerd error: containerd socket not found: /run/containerd/containerd.sock\n"
        "\t* podman error: unable to initialize Podman client: no podman socket found\n"
        "\t* remote error: GET https://ghcr.io/v2/camptocamp/private/manifests/1: "
        "DENIED: requested access to the resource is denied\n",
    )
    reason = audit_utils._trivy_failure_reason("ghcr.io/camptocamp/private:1", message)
    assert reason == (
        "Failed to scan the image `ghcr.io/camptocamp/private:1`: "
        "GET https://ghcr.io/v2/camptocamp/private/manifests/1: DENIED: requested access to the resource is denied"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 403])
async def test_ghcr_access_error_denied(status: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """A denied pull of a private image explains the GitHub App token limitation and the PAT solution."""
    monkeypatch.delenv("GHCR_USERNAME", raising=False)
    monkeypatch.delenv("GHCR_TOKEN", raising=False)
    with patch.object(
        audit_utils,
        "_resolve_tag_digest",
        AsyncMock(return_value=(None, f"registry error {status}")),
    ):
        error = await audit_utils._ghcr_access_error(Mock(), "ghcr.io/camptocamp/private:1", "tok")
    assert error == (
        "Failed to scan the image `ghcr.io/camptocamp/private:1`: ghcr.io denied the pull of this private "
        "image (DENIED): GitHub App installation tokens cannot pull private ghcr.io packages "
        "(GitHub platform limitation). Configure a classic PAT with `read:packages` in "
        "`GHCR_USERNAME`/`GHCR_TOKEN`, or make the package public"
    )


@pytest.mark.asyncio
async def test_ghcr_access_error_denied_with_a_configured_pat(monkeypatch: pytest.MonkeyPatch) -> None:
    """With a configured PAT the denied pull points at the PAT instead of the platform limitation."""
    monkeypatch.setenv("GHCR_USERNAME", "bot")
    monkeypatch.setenv("GHCR_TOKEN", "ghp_pat")
    with patch.object(
        audit_utils,
        "_resolve_tag_digest",
        AsyncMock(return_value=(None, "registry error 403")),
    ):
        error = await audit_utils._ghcr_access_error(Mock(), "ghcr.io/camptocamp/private:1", "tok")
    assert error == (
        "Failed to scan the image `ghcr.io/camptocamp/private:1`: ghcr.io denied the pull (DENIED): "
        "the configured `GHCR_TOKEN` cannot access this private package, check its `read:packages` "
        "scope and the package access"
    )


@pytest.mark.asyncio
async def test_docker_config_dir_uses_the_ghcr_pat_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    """The ghcr.io credential is the configured classic PAT, the installation token otherwise."""
    monkeypatch.setenv("GHCR_USERNAME", "bot")
    monkeypatch.setenv("GHCR_TOKEN", "ghp_pat")
    config_dir = await audit_utils._docker_config_dir({"ghcr.io"}, "ghs_token")
    try:
        async with await anyio.Path(config_dir, "config.json").open(encoding="utf-8") as file:
            config = json.loads(await file.read())
        assert base64.b64decode(config["auths"]["ghcr.io"]["auth"]).decode() == "bot:ghp_pat"
    finally:
        await anyio.Path(config_dir, "config.json").unlink()
        await anyio.Path(config_dir).rmdir()

    monkeypatch.delenv("GHCR_USERNAME")
    monkeypatch.delenv("GHCR_TOKEN")
    config_dir = await audit_utils._docker_config_dir({"ghcr.io"}, "ghs_token")
    try:
        async with await anyio.Path(config_dir, "config.json").open(encoding="utf-8") as file:
            config = json.loads(await file.read())
        assert base64.b64decode(config["auths"]["ghcr.io"]["auth"]).decode() == "ghci:ghs_token"
    finally:
        await anyio.Path(config_dir, "config.json").unlink()
        await anyio.Path(config_dir).rmdir()


@pytest.mark.asyncio
async def test_ghcr_access_error_not_published() -> None:
    """A missing image or tag is reported as not existing, not as a permission problem."""
    with patch.object(
        audit_utils,
        "_resolve_tag_digest",
        AsyncMock(return_value=(None, "not-published")),
    ):
        error = await audit_utils._ghcr_access_error(Mock(), "ghcr.io/camptocamp/img:deleted", "tok")
    assert error == (
        "Failed to scan the image `ghcr.io/camptocamp/img:deleted`: the image or tag does not exist "
        "on ghcr.io (deleted or never published)"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("digest", "resolve_error"),
    [("sha256:d1", ""), (None, "registry error 500"), (None, "registry error: connection reset")],
)
async def test_ghcr_access_error_does_not_block_the_scan(digest: str | None, resolve_error: str) -> None:
    """A successful resolution or a transient registry error lets the scan proceed."""
    with patch.object(
        audit_utils,
        "_resolve_tag_digest",
        AsyncMock(return_value=(digest, resolve_error)),
    ):
        assert await audit_utils._ghcr_access_error(Mock(), "ghcr.io/camptocamp/img:1", "tok") == ""


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("image", "expected_path", "expected_reference"),
    [
        ("ghcr.io/camptocamp/img:1.0", "camptocamp/img", "1.0"),
        ("ghcr.io/camptocamp/img@sha256:d1", "camptocamp/img", "sha256:d1"),
        ("ghcr.io/camptocamp/img", "camptocamp/img", "latest"),
    ],
)
async def test_ghcr_access_error_parses_the_reference(
    image: str, expected_path: str, expected_reference: str
) -> None:
    """The manifest is resolved with the image path and its tag or digest."""
    mock_resolve = AsyncMock(return_value=("sha256:d1", ""))
    with patch.object(audit_utils, "_resolve_tag_digest", mock_resolve):
        await audit_utils._ghcr_access_error(Mock(), image, "tok")
    assert mock_resolve.await_args.args[1:] == ("ghcr.io", expected_path, expected_reference, "tok")


@pytest.mark.asyncio
async def test_scan_image_serializes_the_image_pulls() -> None:
    """Two `trivy image` subprocesses never overlap: the filesystem cache is single writer."""
    active = 0
    max_active = 0

    async def fake_run_timeout(command: list[str], *args: object, **kwargs: object):
        nonlocal active, max_active
        assert command[:2] == ["trivy", "image"]
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.01)
        active -= 1
        return json.dumps({"Results": []}), True, None

    with patch.object(module_utils, "run_timeout", side_effect=fake_run_timeout):
        await asyncio.gather(
            *(
                audit_utils.scan_image(f"docker.io/library/img{i}:1", "critical", {}, anyio.Path("."))
                for i in range(4)
            )
        )

    assert max_active == 1


@pytest.mark.asyncio
async def test_trivy_images_authenticates_the_registries(tmp_path: Path) -> None:
    """A `DOCKER_CONFIG` with the registry credentials is passed to cosign and Trivy."""
    envs: list[dict[str, str]] = []
    configs: list[dict[str, Any]] = []

    async def fake_run_timeout(command: list[str], env: dict[str, str], *args: object, **kwargs: object):
        envs.append(env)
        config_dir = env.get("DOCKER_CONFIG")
        if config_dir is not None:
            with (Path(config_dir) / "config.json").open(encoding="utf-8") as file:
                configs.append(json.load(file))
        if command[0] == "cosign":
            return "", False, None
        return json.dumps({"Results": []}), True, None

    with (
        patch.object(audit_utils, "_TRIVY_CACHE_DIR", str(tmp_path / "trivy-cache")),
        patch.object(
            audit_utils,
            "discover_applications",
            new=AsyncMock(return_value=["apps/int/demo/app"]),
        ),
        patch.object(
            audit_utils,
            "application_images",
            new=AsyncMock(
                return_value=(
                    {
                        "ghcr.io/camptocamp/app:1.0",
                        "camptocamp.azurecr.io/gs/sidecar:1",
                    },
                    "",
                )
            ),
        ),
        patch.object(audit_utils.module_utils, "run_timeout", side_effect=fake_run_timeout),
        patch.object(audit_utils, "_resolve_tag_digest", AsyncMock(return_value=("sha256:d1", ""))),
    ):
        report, _messages = await audit_utils.trivy_images("main", anyio.Path(tmp_path), {}, {}, "ghs_token")

    assert report.image_count == 2
    assert report.scan_errors == 0
    skipped = next(image for image in report.applications[0].images if image.skip_reason)
    assert "camptocamp.azurecr.io" in skipped.skip_reason

    assert envs
    docker_configs = {env["DOCKER_CONFIG"] for env in envs}
    assert len(docker_configs) == 1
    assert configs
    auths = configs[0]["auths"]
    assert list(auths) == ["ghcr.io"]
    assert base64.b64decode(auths["ghcr.io"]["auth"]).decode() == "ghci:ghs_token"
    # The temporary directory is removed once the scan is over.
    assert not Path(next(iter(docker_configs))).exists()


@pytest.mark.asyncio
async def test_trivy_images_collapses_the_configured_images(tmp_path: Path) -> None:
    """The `collapsed-images` patterns collapse only the matching (application, image) pairs."""

    async def fake_run_timeout(command: list[str], *args: object, **kwargs: object):
        if command[0] == "cosign":
            return "", False, None
        return json.dumps({"Results": []}), True, None

    async def fake_application_images(cwd: anyio.Path, application: str) -> tuple[set[str], str]:
        if application == "apps/int/demo/app":
            return {"ghcr.io/camptocamp/internal@sha256:abcd", "docker.io/library/busybox:1"}, ""
        return {"ghcr.io/camptocamp/internal@sha256:abcd", "ghcr.io/camptocamp/public:1.0"}, ""

    with (
        patch.object(audit_utils, "_TRIVY_CACHE_DIR", str(tmp_path / "trivy-cache")),
        patch.object(
            audit_utils,
            "discover_applications",
            new=AsyncMock(return_value=["apps/int/demo/app", "apps/int/demo/other"]),
        ),
        patch.object(
            audit_utils,
            "application_images",
            new=AsyncMock(side_effect=fake_application_images),
        ),
        patch.object(audit_utils.module_utils, "run_timeout", side_effect=fake_run_timeout),
        patch.object(audit_utils, "_resolve_tag_digest", AsyncMock(return_value=("sha256:d1", ""))),
    ):
        report, _messages = await audit_utils.trivy_images(
            "main",
            anyio.Path(tmp_path),
            {
                "collapsed-images": [
                    {"application": "demo/app$", "image": r"^ghcr\.io/camptocamp/internal"},
                    {"image": r"^docker\.io/library/busybox"},
                ]
            },
            {},
            "ghs_token",
        )

    collapsed_by_application = {
        application.application: {image.image: image.collapsed for image in application.images}
        for application in report.applications
    }
    # The image pattern is matched without the digest and an omitted pattern matches everything.
    assert collapsed_by_application["apps/int/demo/app"] == {
        "ghcr.io/camptocamp/internal@sha256:abcd": True,
        "docker.io/library/busybox:1": True,
    }
    # The scan results are shared between the applications: the same image is collapsed
    # only in the application matching the pattern.
    assert collapsed_by_application["apps/int/demo/other"] == {
        "ghcr.io/camptocamp/internal@sha256:abcd": False,
        "ghcr.io/camptocamp/public:1.0": False,
    }


@pytest.mark.asyncio
async def test_trivy_images_reports_the_inaccessible_images(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A denied or missing ghcr.io image gets a clear scan error without running cosign or Trivy."""
    monkeypatch.delenv("GHCR_USERNAME", raising=False)
    monkeypatch.delenv("GHCR_TOKEN", raising=False)
    commands: list[list[str]] = []

    async def fake_run_timeout(command: list[str], *args: object, **kwargs: object):
        commands.append(list(command))
        if command[0] == "cosign":
            return "", False, None
        return json.dumps({"Results": []}), True, None

    async def fake_resolve(_session, _host, path, _reference, _token):
        if path == "camptocamp/private":
            return None, "registry error 403"
        if path == "camptocamp/deleted":
            return None, "not-published"
        return "sha256:d1", ""

    with (
        patch.object(audit_utils, "_TRIVY_CACHE_DIR", str(tmp_path / "trivy-cache")),
        patch.object(
            audit_utils,
            "discover_applications",
            new=AsyncMock(return_value=["apps/int/demo/app"]),
        ),
        patch.object(
            audit_utils,
            "application_images",
            new=AsyncMock(
                return_value=(
                    {
                        "ghcr.io/camptocamp/private:1",
                        "ghcr.io/camptocamp/deleted:1",
                        "ghcr.io/camptocamp/public:1",
                    },
                    "",
                )
            ),
        ),
        patch.object(audit_utils, "_resolve_tag_digest", side_effect=fake_resolve),
        patch.object(audit_utils.module_utils, "run_timeout", side_effect=fake_run_timeout),
    ):
        report, _messages = await audit_utils.trivy_images("main", anyio.Path(tmp_path), {}, {}, "ghs_token")

    assert report.image_count == 3
    assert report.scan_errors == 2
    images = {image.image: image for image in report.applications[0].images}
    assert (
        "GitHub App installation tokens cannot pull private ghcr.io packages"
        in images["ghcr.io/camptocamp/private:1"].scan_error
    )
    assert "does not exist on ghcr.io" in images["ghcr.io/camptocamp/deleted:1"].scan_error
    assert images["ghcr.io/camptocamp/public:1"].scan_error == ""
    # Neither cosign nor Trivy is run for the inaccessible images.
    assert commands
    for command in commands:
        assert "ghcr.io/camptocamp/private:1" not in command
        assert "ghcr.io/camptocamp/deleted:1" not in command
    assert any(command[-1] == "ghcr.io/camptocamp/public:1" for command in commands)


@pytest.mark.asyncio
async def test_trivy_images_render_failures_count_as_scan_errors(tmp_path: Path) -> None:
    """Applications whose chart fails to render count as scan errors of the report."""

    async def fake_application_images(cwd: anyio.Path, application: str) -> tuple[set[str], str]:
        return set(), "Helm template failed"

    with (
        patch.object(audit_utils, "_TRIVY_CACHE_DIR", str(tmp_path / "trivy-cache")),
        patch.object(
            audit_utils,
            "discover_applications",
            new=AsyncMock(return_value=["apps/int/demo/app", "apps/int/demo/other"]),
        ),
        patch.object(
            audit_utils,
            "application_images",
            new=AsyncMock(side_effect=fake_application_images),
        ),
        patch.object(audit_utils.module_utils, "run_timeout", new=AsyncMock()),
    ):
        report, _messages = await audit_utils.trivy_images("main", anyio.Path(tmp_path), {}, {}, "ghs_token")

    assert report.image_count == 0
    assert report.scan_errors == 2
    assert report.counts == ""


@pytest.mark.asyncio
async def test_process_trivy_all_render_failed_is_not_clean() -> None:
    """When every chart fails to render, the entry does not claim `no vulnerabilities`."""
    context = Mock()
    context.module_event_data = _EventData(type="trivy", version="main")
    context.module_config = {}
    context.github_project = Mock()
    context.github_project.owner = "camptocamp"
    context.github_project.repository = "argocd-gs-gmf-apps"
    context.github_project.token = "tok"
    context.service_url = "https://example.com/"
    context.job_id = 99
    context.session = Mock()
    context.session.execute = AsyncMock(return_value=Mock(scalars=Mock(return_value=[])))
    context.session.delete = AsyncMock()
    context.session.commit = AsyncMock()

    report = audit_utils.TrivyReport(
        branch="main",
        applications=[
            audit_utils.TrivyApplication(
                application="apps/int/demo/app",
                images=[audit_utils.TrivyImage(image="", scan_error="Helm template failed")],
            )
        ],
        image_count=0,
        scan_errors=1,
    )
    issue_check = module_utils.DashboardIssue("")
    intermediate_status = _IntermediateStatus(status=_TransversalStatusRepo())
    with tempfile.TemporaryDirectory() as tmpdirname:
        mock_cm = _make_worktree_mock(Path(tmpdirname))
        with (
            patch(
                "github_app_geo_project.module.audit.module_utils.GIT_WORKTREE_CACHE.working_tree",
                return_value=mock_cm,
            ),
            patch.object(audit_utils, "trivy_images", new=AsyncMock(return_value=(report, []))),
            patch("github_app_geo_project.module.audit.module_utils.add_output", new=AsyncMock()),
        ):
            short_message, success = await _process_trivy(context, issue_check, intermediate_status)

    assert success is False
    assert short_message == ["1 applications, 0 images, 1 scan error(s)"]
    entry = intermediate_status.status.types["Trivy images main"]
    assert entry.status == "error"
    assert [part.text for part in entry.summary_parts] == [
        "1 applications",
        "0 images",
        "1 scan error(s)",
    ]


@pytest.mark.asyncio
async def test_process_trivy_skipped_images_are_not_successful_scans() -> None:
    """Skipped images (unsupported registry) do not count as scanned successfully for the status."""
    context = Mock()
    context.module_event_data = _EventData(type="trivy", version="main")
    context.module_config = {}
    context.github_project = Mock()
    context.github_project.owner = "camptocamp"
    context.github_project.repository = "argocd-gs-gmf-apps"
    context.github_project.token = "tok"
    context.service_url = "https://example.com/"
    context.job_id = 99
    context.session = Mock()
    context.session.execute = AsyncMock(return_value=Mock(scalars=Mock(return_value=[])))
    context.session.delete = AsyncMock()
    context.session.commit = AsyncMock()

    report = audit_utils.TrivyReport(
        branch="main",
        applications=[
            audit_utils.TrivyApplication(
                application="apps/int/demo/failed",
                images=[audit_utils.TrivyImage(image="", scan_error="Helm template failed")],
            ),
            audit_utils.TrivyApplication(
                application="apps/int/demo/skipped",
                images=[
                    audit_utils.TrivyImage(
                        image="camptocamp.azurecr.io/gs/img:1",
                        skip_reason=(
                            "The registry `camptocamp.azurecr.io` is not supported, the image was not scanned"
                        ),
                    )
                ],
            ),
        ],
        image_count=1,
        scan_errors=1,
    )
    issue_check = module_utils.DashboardIssue("")
    intermediate_status = _IntermediateStatus(status=_TransversalStatusRepo())
    with tempfile.TemporaryDirectory() as tmpdirname:
        mock_cm = _make_worktree_mock(Path(tmpdirname))
        with (
            patch(
                "github_app_geo_project.module.audit.module_utils.GIT_WORKTREE_CACHE.working_tree",
                return_value=mock_cm,
            ),
            patch.object(audit_utils, "trivy_images", new=AsyncMock(return_value=(report, []))),
            patch("github_app_geo_project.module.audit.module_utils.add_output", new=AsyncMock()),
        ):
            short_message, success = await _process_trivy(context, issue_check, intermediate_status)

    assert success is False
    assert short_message == ["2 applications, 1 images, 1 scan error(s)"]
    entry = intermediate_status.status.types["Trivy images main"]
    assert entry.status == "error"


@pytest.mark.asyncio
async def test_trivy_published_images_resolve_failures_count_as_scan_errors() -> None:
    """Tags whose digest cannot be resolved count as scan errors of the report."""
    with tempfile.TemporaryDirectory() as tmpdirname:
        root = Path(tmpdirname)
        (root / ".github").mkdir()
        (root / ".github" / "publish.yaml").write_text(
            "docker:\n  images:\n    - name: camptocamp/img\n      tags: ['{version}', 'latest']\n",
            encoding="utf-8",
        )

        with (
            patch.object(audit_utils, "_TRIVY_CACHE_DIR", str(root / "trivy-cache")),
            patch.object(
                audit_utils,
                "_resolve_tag_digest",
                AsyncMock(return_value=(None, "registry error 403")),
            ),
            patch.object(audit_utils, "scan_image", new=AsyncMock()) as mock_scan,
        ):
            report, _messages = await audit_utils.trivy_published_images(
                "main",
                anyio.Path(root),
                {},
                {},
                ["1.0", "2.0"],
                "token",
            )

    assert report.image_count == 0
    assert report.tag_count == 3
    assert report.scan_errors == 3
    assert report.counts == ""
    mock_scan.assert_not_awaited()
    # The failed references are reported with their versions, the floating ones without
    failed = {(image.digest, tuple(image.tags), tuple(image.versions)) for image in report.images}
    assert failed == {
        ("", ("1.0",), ("1.0",)),
        ("", ("2.0",), ("2.0",)),
        ("", ("latest",), ()),
    }
    assert all(image.scan_error.startswith("Could not resolve the digest") for image in report.images)


@pytest.mark.asyncio
async def test_process_trivy_published_all_resolve_failed_is_not_clean() -> None:
    """When every digest resolution fails, the entry does not claim `no vulnerabilities`."""
    context = Mock()
    context.module_event_data = _EventData(type="trivy-published", version="main", versions=["main", "1.0"])
    context.module_config = {}
    context.github_project = Mock()
    context.github_project.owner = "camptocamp"
    context.github_project.repository = "c2cgeoportal"
    context.github_project.token = "tok"
    context.service_url = "https://example.com/"
    context.job_id = 77

    stale_output = Mock()
    stale_output.name = "trivy-published-main--gone"
    context.session = Mock()
    context.session.execute = AsyncMock(return_value=Mock(scalars=Mock(return_value=[stale_output])))
    context.session.delete = AsyncMock()
    context.session.commit = AsyncMock()

    report = audit_utils.TrivyPublishedReport(
        branch="main",
        images=[
            audit_utils.TrivyPublishedImage(
                repository="ghcr.io/camptocamp/img",
                digest="",
                tags=["1.0"],
                versions=["1.0"],
                scan_error="Could not resolve the digest of the tag `1.0`: registry error 403",
            ),
            audit_utils.TrivyPublishedImage(
                repository="ghcr.io/camptocamp/other",
                digest="",
                tags=["main"],
                versions=["main"],
                scan_error="Could not resolve the digest of the tag `main`: registry error 403",
            ),
        ],
        image_count=0,
        tag_count=2,
        counts="",
        scan_errors=2,
    )
    issue_check = module_utils.DashboardIssue("")
    intermediate_status = _IntermediateStatus(status=_TransversalStatusRepo())

    with tempfile.TemporaryDirectory() as tmpdirname:
        mock_cm = _make_worktree_mock(Path(tmpdirname))
        with (
            patch(
                "github_app_geo_project.module.audit.module_utils.GIT_WORKTREE_CACHE.working_tree",
                return_value=mock_cm,
            ),
            patch.object(audit_utils, "trivy_published_images", new=AsyncMock(return_value=(report, []))),
            patch(
                "github_app_geo_project.module.audit.module_utils.add_output",
                new=AsyncMock(),
            ) as mock_add_output,
        ):
            short_message, success = await _process_trivy_published(
                context,
                issue_check,
                intermediate_status,
            )

    assert success is False
    assert short_message == ["0 images (2 tags), 2 scan error(s)"]
    # One detail page per version (with its own scan error), then the aggregate page
    assert mock_add_output.await_count == 3
    detail_1_0, detail_main, _summary_call = mock_add_output.await_args_list
    assert detail_1_0.kwargs["status"] is models.OutputStatus.ERROR
    assert detail_1_0.kwargs["renderer_data"].scan_errors == 1
    assert detail_1_0.kwargs["renderer_data"].image_count == 0
    assert detail_main.kwargs["renderer_data"].scan_errors == 1
    entry = intermediate_status.status.types["Trivy published images main"]
    assert entry.status == "error"
    assert [part.text for part in entry.summary_parts] == [
        "0 images (2 tags)",
        "2 scan error(s)",
    ]
    # The failed resolutions are attributed to their versions on the per-version summaries
    assert {
        version: (summary.image_count, summary.scan_errors, summary.status)
        for version, summary in entry.published_per_version.items()
    } == {"1.0": (0, 1, "error"), "main": (0, 1, "error")}


@pytest.mark.asyncio
async def test_dashboard_renders_failed_version_published_rows() -> None:
    """A version whose scan failed keeps the `[Error]` marker on its own dashboard row."""
    context = module.TransversalDashboardContext(
        status=_TransversalStatus(
            updated={"owner/repo": dt.datetime.now(dt.UTC)},
            repositories={
                "owner/repo": _TransversalStatusRepo(
                    types={
                        "Trivy published images main": _TransversalStatusTool(
                            name="Trivy published images main",
                            summary="0 images (2 tags), 2 scan error(s)",
                            status="error",
                            published_per_version={
                                "1.0": _PublishedVersionSummary(
                                    image_count=0,
                                    scan_errors=1,
                                    status="error",
                                ),
                                # Legacy entries stored without a status inherit the aggregate one
                                "2.0": _PublishedVersionSummary(image_count=0, scan_errors=1),
                            },
                        ),
                    }
                )
            },
        ),
        params={},
    )

    output = Audit().get_transversal_dashboard(context)
    html = await render_template(output.renderer, output.data, nonce="the-nonce")
    normalized = re.sub(r"\s+", " ", html)

    assert "<strong>1.0</strong>" in normalized
    assert "<strong>2.0</strong>" in normalized
    # Both rows are in error: the one with its own status, the legacy one by inheritance
    assert normalized.count("Published 0 images:") == 2
    assert normalized.count('<span class="text-danger">[Error]</span>') == 2
    assert "no vulnerabilities" not in normalized
