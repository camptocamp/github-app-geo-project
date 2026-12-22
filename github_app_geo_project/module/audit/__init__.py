# Copyright (c) 2026, Camptocamp SA

"""the audit modules."""

import asyncio
import base64
import datetime as dt
import hashlib
import html
import json
import logging
import os
import re
import shutil
import urllib.parse
from typing import Any, TypedDict, cast

import anyio
import githubkit.exception
import githubkit.webhooks
import githubkit_schemas.latest.models
import security_md
import sqlalchemy
import yaml
from multi_repo_automation import aio_editor as editor
from multi_repo_automation.editor import JSON5Item
from pydantic import BaseModel

from github_app_geo_project import models, module
from github_app_geo_project.module import ProcessOutput
from github_app_geo_project.module import utils as module_utils
from github_app_geo_project.module.audit import configuration
from github_app_geo_project.module.audit import pull_request as audit_pull_request
from github_app_geo_project.module.audit import utils as audit_utils
from github_app_geo_project.settings import settings

_LOGGER = logging.getLogger(__name__)

# Don't run two Trivy scans in parallel (the scans are long and resource hungry,
# the image scan and the dependencies scan share the vulnerability database cache)
_TRIVY_LOCK = asyncio.Lock()

_OUTDATED = "Outdated version"
_TRIVY_KEY = "Trivy images"
"""Prefix of the transversal dashboard check listing the scanned container images."""
_TRIVY_PUBLISHED_KEY = "Trivy published images"
"""Prefix of the transversal dashboard check listing the scanned published container images."""
_TRIVY_FILESYSTEM_KEY = "Trivy filesystem check/fix"
"""Prefix of the transversal dashboard entry and pull request title of the dependencies audit."""
_TRIVY_GRADLE_LOCK_KEY = "Trivy Gradle dependency locking"
"""Title of the pull request enabling Gradle dependency locking on a branch without lock files."""
_CLEANUP = "Cleanup"
_CONFIG_MIGRATION_KEY = "Remove the Snyk audit configuration"
"""Title of the pull request removing the configuration of the removed audit features."""
_CONFIG_MIGRATION_BRANCH = "ghci/audit/config-migration"
"""Branch of the pull request removing the configuration of the removed audit features."""
_REMOVED_CONFIG_KEYS: list[str] = ["snyk", "snyk-code"]
"""Keys of the `audit` section of `.github/ghci.yaml` to remove, configuration of removed features."""

_PRIORITY_CLEANUP = module.PRIORITY_STANDARD + 1
"""Priority of the audit `cleanup` jobs (fast, API calls only)."""
_PRIORITY_OUTDATED = module.PRIORITY_STANDARD + 2
"""Priority of the audit `outdated` jobs (fast, reads the `SECURITY.md` file)."""
_PRIORITY_RENOVATE = module.PRIORITY_STANDARD + 3
"""Priority of the audit `renovate` fan-out jobs."""
_PRIORITY_CONFIG_MIGRATION = module.PRIORITY_STANDARD + 4
"""Priority of the audit `config-migration` job (fast, edits `.github/ghci.yaml`)."""
_PRIORITY_FAN_OUT = module.PRIORITY_CRON
"""Priority of the audit dpkg/Trivy fan-out parent jobs (short)."""
_PRIORITY_RENOVATE_VERSION = module.PRIORITY_CRON + 1
"""Priority of the audit per-version `renovate` jobs."""
_PRIORITY_DPKG = module.PRIORITY_CRON + 2
"""Priority of the audit `dpkg` jobs."""
_PRIORITY_TRIVY = module.PRIORITY_CRON + 4
"""Priority of the audit `trivy` container images scan jobs (serialized by `_TRIVY_LOCK`)."""
_PRIORITY_TRIVY_PUBLISHED = module.PRIORITY_CRON + 5
"""Priority of the audit `trivy-published` published container images scan job (serialized by `_TRIVY_LOCK`)."""
_PRIORITY_TRIVY_FILESYSTEM = module.PRIORITY_CRON + 6
"""Priority of the audit `trivy-filesystem` jobs (serialized by `_TRIVY_LOCK`)."""

_SUMMARY_CLASSES = audit_utils.SEVERITY_SUMMARY_CLASSES
"""Severity CSS classes of the transversal dashboard summary parts, by vulnerability severity."""


class _TransversalStatusPart(BaseModel):
    """One part of a dashboard summary, colored by its severity."""

    text: str
    severity: str = ""
    """The vulnerability severity of the part, `none` for a clean scan, empty for a neutral part."""


class _TransversalStatusVulnerabilities(BaseModel):
    """The vulnerability severity counts, split between the fixable ones and all of them."""

    fixable: dict[str, int] = {}
    """The number of vulnerabilities with a known fix, by severity."""
    total: dict[str, int] = {}
    """The number of all the reported vulnerabilities, by severity."""


class _PublishedVersionSummary(BaseModel):
    """The published container images scan summary of a single version."""

    image_count: int = 0
    """Number of distinct image digests published by this version."""
    severity_counts: dict[str, int] = {}
    """Number of vulnerabilities by lowercase severity across the images of this version."""
    fixable_counts: dict[str, int] = {}
    """Number of vulnerabilities with a known fix, by lowercase severity, across the images of this version."""
    scan_errors: int = 0
    """Number of images of this version that could not be scanned or resolved."""
    status: str = ""
    """`success`/`error` of this version on the scan, empty on stored entries from before
    this field, in which case the dashboard row inherits the aggregate entry status."""
    output_url: str | None = None
    """URL of the `trivy-published-<branch>--<version>` detail page, empty on legacy entries."""


class _TransversalStatusTool(BaseModel):
    """Status data for a single check type, stored in transversal status."""

    name: str = ""
    summary: str = ""
    summary_parts: list[_TransversalStatusPart] = []
    """The colored parts of the summary, empty when the summary has no per-severity breakdown."""
    vulnerabilities: _TransversalStatusVulnerabilities | None = None
    """The fixable/total severity counts, only for the checks that report them in this structure."""
    status: str = ""
    logs_url: str | None = None
    output_url: str | None = None
    pull_request_url: str | None = None
    published_per_version: dict[str, _PublishedVersionSummary] = {}
    """Per-version summary, only on the published container images scan entry."""
    published_shared: _PublishedVersionSummary | None = None
    """Summary of the images reached only through floating tags, published images entry only."""


class _VulnerabilityStatus(BaseModel):
    """Vulnerability data stored in the output."""

    file: str
    package_name: str
    package_version: str
    package_manager: str
    severity: str
    vulnerability_id: str
    cve_ids: list[str] = []
    cwe_ids: list[str] = []
    fixed_in: list[str] = []
    is_upgradable: bool = False
    is_patchable: bool = False
    reason: str = ""
    """The reason the vulnerability is ignored (from the ignore file)."""
    id_url: str = ""
    """The URL of the vulnerability page for the main ID, empty when the database has no page."""
    fix_skipped: str = ""
    """The reason the automatic fix of this package was skipped, empty when none was planned."""


class _OutputRendererData(BaseModel):
    """Output renderer data for the audit module stored in the output."""

    branch: str
    vulnerabilities: dict[str, list[_VulnerabilityStatus]]
    ignored_vulnerabilities: dict[str, list[_VulnerabilityStatus]]
    skipped_fixes: list[str] = []
    """The full messages of the fixes that were not applied, kept out of the pull request body."""


def _vulnerability_status(
    vulnerability: audit_utils.VulnerabilityData,
    reason: str = "",
    fix_skipped: str = "",
) -> _VulnerabilityStatus:
    """Convert a vulnerability to the data stored in the output."""
    return _VulnerabilityStatus(
        file=vulnerability.file,
        package_name=vulnerability.package_name,
        package_version=vulnerability.package_version,
        package_manager=vulnerability.package_manager,
        severity=vulnerability.severity,
        vulnerability_id=vulnerability.vulnerability_id,
        cve_ids=vulnerability.cve_ids,
        cwe_ids=vulnerability.cwe_ids,
        fixed_in=vulnerability.fixed_in,
        is_upgradable=vulnerability.is_upgradable,
        is_patchable=vulnerability.is_patchable,
        reason=reason,
        id_url=vulnerability.id_url,
        fix_skipped=fix_skipped,
    )


class _TransversalStatusRepo(BaseModel):
    types: dict[str, _TransversalStatusTool] = {}


class _TransversalStatus(BaseModel):
    """The transversal status."""

    updated: dict[str, dt.datetime] = {}
    """Repository updated time"""
    repositories: dict[str, _TransversalStatusRepo] = {}


class _IntermediateStatus(BaseModel):
    """The intermediate status."""

    status: _TransversalStatusRepo
    known_types: list[str] | None = None
    """When set, the transversal status types that are not in this list are pruned."""


class _DashboardSummaryPart(TypedDict):
    """One part of a dashboard summary rendered with the color of its severity."""

    text: str
    css_class: str
    """The CSS classes colorizing the part, empty for a neutral part."""


_DashboardVulnerabilities = audit_utils.SeveritySummaryGroups
"""The fixable and total severity counts rendered as colored dashboard parts."""


def _dashboard_vulnerabilities(
    vulnerabilities: _TransversalStatusVulnerabilities | None,
) -> _DashboardVulnerabilities | None:
    """Convert the stored severity counts into the colored parts of the dashboard summary."""
    if vulnerabilities is None:
        return None
    return audit_utils.severity_summary_parts(vulnerabilities.fixable, vulnerabilities.total)


class _DashboardBranchRow(TypedDict):
    """One check-type line of a branch of the transversal dashboard."""

    label: str
    """The check displayed by the line: `code`, `Published N images`, `floating tags`, `ArgoCD images`."""
    summary: str
    """The plain summary, displayed in red when the line has no severity-colored parts."""
    summary_parts: list[_DashboardSummaryPart]
    vulnerabilities: _DashboardVulnerabilities | None
    """The fixable/total severity counts, `None` for the checks that do not report them."""
    status: str


class _DashboardBranch(TypedDict):
    """A branch entry of the transversal dashboard."""

    name: str
    rows: list[_DashboardBranchRow]
    """The check-type lines of the branch, empty when every check of the branch is clean."""


class _DashboardRepository(TypedDict):
    """A repository entry of the transversal dashboard."""

    repository: str
    branches: list[_DashboardBranch]


class _DashboardTypeEntry(TypedDict):
    """A full check type entry of the detailed repository view of the transversal dashboard."""

    name: str
    summary: str
    summary_parts: list[_DashboardSummaryPart]
    """The severity-colored parts of the summary, empty when the summary has no breakdown."""
    vulnerabilities: _DashboardVulnerabilities | None
    """The fixable/total severity counts, `None` for the checks that do not report them."""
    status: str
    logs_url: str | None
    output_url: str | None
    pull_request_url: str | None


class _DashboardBranchTypes(TypedDict):
    """A branch entry of the detailed repository view of the transversal dashboard."""

    name: str
    types: list[_DashboardTypeEntry]


class _EventData(BaseModel):
    """The event data."""

    type: str | None = None
    dpkg: bool = False
    trivy_filesystem: bool = False
    trivy_published: bool = False
    is_dashboard: bool = False
    version: str | None = None
    known_versions: list[str] | None = None  # for cleanup
    versions: list[str] | None = None  # the supported versions of the published images scan


def _get_process_output(
    context: module.ProcessContext[configuration.AuditConfiguration, _EventData],
    issue_check: module_utils.DashboardIssue,
    short_message: list[str],
    success: bool,
    intermediate_status: _IntermediateStatus,
) -> module.ProcessOutput[_EventData, _IntermediateStatus]:
    assert context.module_event_data.type is not None
    issue_check.set_check(context.module_event_data.type, checked=False)

    return module.ProcessOutput(
        dashboard=issue_check.to_string(),
        intermediate_status=intermediate_status,
        updated_transversal_status=True,
        success=success,
        check_output={"summary": "\n".join(short_message)} if short_message else {},
    )


async def _process_error(
    context: module.ProcessContext[configuration.AuditConfiguration, _EventData],
    key: str,
    issue_check: module_utils.DashboardIssue,
    error_message: list[str | models.OutputData] | None = None,
    message: str | None = None,
) -> _TransversalStatusTool:
    logs_url = urllib.parse.urljoin(context.service_url, f"logs/{context.job_id}")
    if error_message:
        issue_check.set_title(
            key,
            (f"{key}: {message} ([Logs]({logs_url}))" if message else f"{key} ([Logs]({logs_url}))"),
        )
    elif message:
        issue_check.set_title(key, f"{key}: {message} ([Logs]({logs_url}))")
    else:
        issue_check.set_title(
            key,
            f"{key}: everything is fine ([Logs]({logs_url}))",
        )

    return _TransversalStatusTool(
        name=key, summary=message or "", status="error" if error_message else "success", logs_url=logs_url
    )


def _remove_dashboard_vuln_section(issue_check: module_utils.DashboardIssue, version: str) -> bool:
    """
    Remove the legacy vulnerability section of a version from the dashboard issue.

    Returns True if a section was found and removed.
    """
    vuln_section_start = f"<!-- vulns-{version} -->"
    vuln_section_end = f"<!-- /vulns-{version} -->"
    vuln_title = f"=== {version}"
    found_start = None
    found_end = None
    for i, item in enumerate(issue_check.issue):
        if isinstance(item, str) and item in {vuln_section_start, vuln_title}:
            found_start = i
        if isinstance(item, str) and item == vuln_section_end:
            found_end = i
            break
    if found_start is not None and found_end is not None:
        del issue_check.issue[found_start : found_end + 1]
    elif found_start is not None:
        # New format: remove from the title to the end or next ===
        section_end = len(issue_check.issue)
        for j in range(found_start + 1, len(issue_check.issue)):
            item = issue_check.issue[j]
            if isinstance(item, str) and item.startswith("==="):
                section_end = j
                break
        del issue_check.issue[found_start:section_end]
    else:
        return False
    return True


def _dashboard_vuln_section_versions(issue_check: module_utils.DashboardIssue) -> set[str]:
    """Get the versions that have a legacy vulnerability section in the dashboard issue."""
    versions: set[str] = set()
    for item in issue_check.issue:
        if isinstance(item, str):
            if item.startswith("=== "):
                versions.add(item[len("=== ") :].strip())
            elif item.startswith("<!-- vulns-") and item.endswith(" -->"):
                versions.add(item[len("<!-- vulns-") : -len(" -->")])
    return versions


_VULNERABILITY_ID_URL_PREFIXES = {
    "CVE-": "https://nvd.nist.gov/vuln/detail/",
    "GHSA-": "https://github.com/advisories/",
}
"""URL prefixes of the reference databases of the vulnerability ID prefixes."""


def _vulnerability_reference_url(vulnerability_id: str) -> str:
    """Build the URL of the reference page of a vulnerability ID from its prefix, empty when unknown."""
    for prefix, url_prefix in _VULNERABILITY_ID_URL_PREFIXES.items():
        if vulnerability_id.startswith(prefix):
            return url_prefix + vulnerability_id
    return ""


def _vulnerability_identifiers(vulnerability: audit_utils.VulnerabilityData) -> list[str]:
    """Build the markdown links to the CVE and database pages of a vulnerability."""
    identifiers = [
        f"[{cve_id}](https://nvd.nist.gov/vuln/detail/{cve_id})" for cve_id in vulnerability.cve_ids
    ]
    if vulnerability.id_url:
        identifiers.append(f"[{vulnerability.vulnerability_id}]({vulnerability.id_url})")
    else:
        reference_url = _vulnerability_reference_url(vulnerability.vulnerability_id)
        if reference_url:
            identifiers.append(f"[{vulnerability.vulnerability_id}]({reference_url})")
        else:
            identifiers.append(f"`{vulnerability.vulnerability_id}`")
    return identifiers


def _vulnerability_markdown_line(
    vulnerability: audit_utils.VulnerabilityData,
    file_name: str,
    suffix: str = "",
) -> str:
    """Build a markdown list item for a vulnerability, with an optional suffix."""
    line = (
        f"- **[{vulnerability.severity.upper()}]** `{vulnerability.package_name}`"
        f" `{vulnerability.package_version}` in `{file_name}`"
        f" — {', '.join(_vulnerability_identifiers(vulnerability))}"
    )
    if vulnerability.fixed_in:
        line += f" — fixed in {', '.join(f'`{version}`' for version in vulnerability.fixed_in)}"
    return f"{line}{suffix}"


def _fixed_vulnerabilities_markdown(
    fixed_vulnerabilities: dict[str, list[audit_utils.VulnerabilityData]],
) -> str:
    """Build the markdown list of the vulnerabilities fixed by the current audit run."""
    if not fixed_vulnerabilities:
        return ""
    lines = ["## Fixed vulnerabilities", ""]
    lines.extend(
        _vulnerability_markdown_line(vulnerability, file_name)
        for file_name, vulnerabilities in fixed_vulnerabilities.items()
        for vulnerability in vulnerabilities
    )
    return "\n".join(lines)


def _pinned_vulnerabilities_markdown(
    pinned_vulnerabilities: dict[str, list[audit_utils.PinnedVulnerability]],
    note: str,
) -> str:
    """Build the markdown list of the vulnerabilities addressed by pins added to the requirements files."""
    if not pinned_vulnerabilities:
        return ""
    lines = [
        "## Fixes applied (pins added to requirements files)",
        "",
        note,
        "",
    ]
    lines.extend(
        _vulnerability_markdown_line(
            item.vulnerability,
            file_name,
            suffix=f" — pinned to `{item.pinned_version}`",
        )
        for file_name, pinned in pinned_vulnerabilities.items()
        for item in pinned
    )
    return "\n".join(lines)


def _finalize_pull_request_body(body_md: str, logs_url: str, output_url: str | None) -> str:
    """
    Append the fix details pointer and the links to the pull request body.

    The applied and skipped fix details are no longer embedded in the body, they are written to
    the job logs, linked here together with the output page.
    """
    links = f"[Logs]({logs_url})"
    if output_url:
        links += f" | [Output]({output_url})"
    lines = [
        "The details of the applied and skipped fixes are available in the job logs.",
        links,
    ]
    return "\n\n".join([body_md, *lines]) if body_md else "\n\n".join(lines)


async def _process_renovate(
    context: module.ProcessContext[configuration.AuditConfiguration, _EventData],
    known_versions: list[str] | None,
) -> tuple[bool, list[str]]:
    """
    Process Renovate configuration updates.

    Args:
        context: ProcessContext containing:
            - module_event_data: Event data for the module (_EventData)
            - github_project: GitHub project information
            - module_config: Module configuration (AuditConfiguration)
            - service_url: Service URL for generating links
            - job_id: Job ID for logging
        known_versions: List of known versions to update in baseBranchPatterns

    Returns
    -------
        tuple[bool, list[str]]: True if successful, False otherwise, and the
        messages to display in the check output
    """
    if context.module_event_data.version is None:
        _LOGGER.debug("Process renovate update on default branch")

        assert known_versions is not None

        default_branch = await context.github_project.default_branch()

        async with module_utils.GIT_WORKTREE_CACHE.working_tree(
            context.github_project,
            default_branch,
        ) as new_cwd:
            renovate_config_path = new_cwd / ".github" / "renovate.json5"
            if await renovate_config_path.exists():
                async with editor.EditRenovateConfig(renovate_config_path) as renovate_config:
                    # Add other versions to baseBranchPatterns, avoiding duplicates
                    other_versions = [v for v in known_versions if v != default_branch]
                    if other_versions:
                        desired_patterns: list[str] = [default_branch, *other_versions]
                        current_patterns: Any = renovate_config.get("baseBranchPatterns")
                        if isinstance(current_patterns, JSON5Item):
                            current_patterns = current_patterns.data()
                        # Do not rewrite the file when the value is already up to date, the
                        # serialization of the editor does not match the prettier style and
                        # this would only produce a formatting change reverted by the hooks
                        if current_patterns != desired_patterns:
                            renovate_config["baseBranchPatterns"] = desired_patterns
                    elif "baseBranchPatterns" in renovate_config:
                        # Remove baseBranchPatterns if it only contains the default branch
                        del renovate_config["baseBranchPatterns"]

            logs_url = urllib.parse.urljoin(
                context.service_url,
                f"logs/{context.job_id}",
            )
            success, renovate_messages, _ = await _create_pull_request_if_changes(
                default_branch,
                f"ghci/audit/renovate/{default_branch}",
                "Update Renovate configuration",
                f"Update the stabilization branches in the Renovate configuration\n\n[Logs]({logs_url})",
                context,
                {},
                new_cwd,
                None,
            )
            return success, renovate_messages

    _LOGGER.debug(
        "Process Renovate cleanup for version %s",
        context.module_event_data.version,
    )

    # Never process cleanup on the default branch
    default_branch = await context.github_project.default_branch()
    if context.module_event_data.version == default_branch:
        _LOGGER.debug(
            "Skipping Renovate cleanup for default branch %s",
            default_branch,
        )
        return True, []

    async with module_utils.GIT_WORKTREE_CACHE.working_tree(
        context.github_project,
        context.module_event_data.version,
    ) as new_cwd:
        renovate_config_path = new_cwd / ".github" / "renovate.json5"
        if await renovate_config_path.exists():
            await renovate_config_path.unlink()
        security_md_path = new_cwd / "SECURITY.md"
        if await security_md_path.exists():
            await security_md_path.unlink()

        logs_url = urllib.parse.urljoin(
            context.service_url,
            f"logs/{context.job_id}",
        )
        success, renovate_messages, _ = await _create_pull_request_if_changes(
            context.module_event_data.version,
            f"ghci/audit/renovate/{context.module_event_data.version}",
            f"Cleanup Renovate configuration for version {context.module_event_data.version}",
            f"Remove the Renovate configuration and the SECURITY.md file if they exist\n\n[Logs]({logs_url})",
            context,
            {},
            new_cwd,
            None,
        )
        return success, renovate_messages


async def _process_outdated(
    context: module.ProcessContext[configuration.AuditConfiguration, _EventData],
    issue_check: module_utils.DashboardIssue,
) -> None:
    try:
        security_file = (
            await context.github_project.aio_github.rest.repos.async_get_content(
                owner=context.github_project.owner,
                repo=context.github_project.repository,
                path="SECURITY.md",
            )
        ).parsed_data
        assert isinstance(security_file, githubkit_schemas.latest.models.ContentFile)
        assert security_file.content is not None
        security = security_md.Security(
            base64.b64decode(security_file.content).decode("utf-8"),
        )

        error_message = audit_utils.outdated_versions(security)
        await _process_error(context, _OUTDATED, issue_check, error_message)
    except githubkit.exception.RequestFailed as exception:
        if exception.response.status_code == 404:
            _LOGGER.debug("No SECURITY.md file in the repository")
            await _process_error(
                context,
                _OUTDATED,
                issue_check,
                message="No SECURITY.md file in the repository",
            )
        else:
            _LOGGER.exception("Error while getting SECURITY.md")
            await _process_error(
                context,
                _OUTDATED,
                issue_check,
                message="Error while getting SECURITY.md",
            )
            raise


async def _process_dpkg(
    context: module.ProcessContext[configuration.AuditConfiguration, _EventData],
    issue_check: module_utils.DashboardIssue,
    intermediate_status: _IntermediateStatus,
) -> tuple[list[str], bool]:
    """Update the dpkg package versions of a branch to trigger a rebuild with the fixes."""
    short_message: list[str] = []
    success = True
    branch: str = cast("str", context.module_event_data.version)
    key = f"Dpkg {branch}"
    new_branch = f"ghci/audit/dpkg/{branch}"

    async with module_utils.GIT_WORKTREE_CACHE.working_tree(
        context.github_project,
        branch,
    ) as cwd:
        local_config: configuration.AuditConfiguration = {}

        ghci_config_path = cwd / ".github" / "ghci.yaml"
        if await ghci_config_path.exists():
            async with await ghci_config_path.open("r", encoding="utf-8") as file:
                local_config = yaml.load(
                    await file.read(),
                    Loader=yaml.SafeLoader,
                ).get("audit", {})

        logs_url = urllib.parse.urljoin(
            context.service_url,
            f"logs/{context.job_id}",
        )

        body_md = "Update dpkg packages"

        if (
            await (cwd / "ci" / "dpkg-versions.yaml").exists()
            or await (cwd / ".github" / "dpkg-versions.yaml").exists()
        ):
            await audit_utils.dpkg(
                context.module_config.get("dpkg", {}),
                local_config.get("dpkg", {}),
                cwd,
            )

        body_md = _finalize_pull_request_body(body_md, logs_url, None)

        new_success, pr_messages, pull_request_url = await _create_pull_request_if_changes(
            branch,
            new_branch,
            key,
            body_md,
            context,
            local_config,
            cwd,
            issue_check,
        )
        success &= new_success
        # The transversal dashboard summary is plain text, the pull request link is
        # rendered by the dashboard template from `pull_request_url`.
        transversal_message = ", ".join(short_message)
        short_message.extend(pr_messages)

    intermediate_status.status.types[key] = _TransversalStatusTool(
        name=key,
        summary=transversal_message,
        status="success" if success else "error",
        logs_url=logs_url,
        pull_request_url=pull_request_url,
    )

    return short_message, success


async def _process_config_migration(
    context: module.ProcessContext[configuration.AuditConfiguration, _EventData],
) -> tuple[list[str], bool]:
    """
    Open a pull request removing the configuration of the audit features that no longer exist.

    The keys listed in `_REMOVED_CONFIG_KEYS` are removed from the `audit` section of the
    `.github/ghci.yaml` file of the default branch. They are ignored at runtime, but the pull
    request keeps the repository configurations clean.
    """
    default_branch = await context.github_project.default_branch()
    async with module_utils.GIT_WORKTREE_CACHE.working_tree(
        context.github_project,
        default_branch,
    ) as cwd:
        ghci_config_path = cwd / ".github" / "ghci.yaml"
        if not await ghci_config_path.exists():
            return [], True

        async with await ghci_config_path.open("r", encoding="utf-8") as file:
            config = yaml.load(await file.read(), Loader=yaml.SafeLoader)
        audit_config = config.get("audit") if isinstance(config, dict) else None
        if not isinstance(audit_config, dict) or not any(key in audit_config for key in _REMOVED_CONFIG_KEYS):
            return [], True

        async with editor.EditYAML(
            ghci_config_path,
            add_pre_commit_configuration_if_modified=False,
            run_pre_commit=False,
        ) as ghci_config:
            edited_audit_config = ghci_config["audit"]
            for key in _REMOVED_CONFIG_KEYS:
                if key in edited_audit_config:
                    del edited_audit_config[key]
            if not edited_audit_config:
                del ghci_config["audit"]

        logs_url = urllib.parse.urljoin(context.service_url, f"logs/{context.job_id}")
        body_md = (
            "Remove the configuration of the audit features that no longer exist in GHCI "
            f"({', '.join(f'`audit.{key}`' for key in _REMOVED_CONFIG_KEYS)}), they were "
            "replaced by the Trivy audits and are ignored by GHCI since the removal.\n\n"
            f"[Logs]({logs_url})"
        )
        success, messages, _ = await _create_pull_request_if_changes(
            default_branch,
            _CONFIG_MIGRATION_BRANCH,
            _CONFIG_MIGRATION_KEY,
            body_md,
            context,
            {},
            cwd,
            None,
        )
        return messages, success


async def _process_trivy_filesystem(
    context: module.ProcessContext[configuration.AuditConfiguration, _EventData],
    issue_check: module_utils.DashboardIssue,
    intermediate_status: _IntermediateStatus,
) -> tuple[list[str], bool]:
    """
    Audit and fix the Python, npm and Gradle dependencies of a branch with Trivy.

    The scan result is stored as an output page (remaining, ignored and low severity
    vulnerabilities), the applied fixes are pushed as a pull request, and a
    `Trivy filesystem check/fix <version>` entry is added to the transversal dashboard.
    A Gradle project without lock files gets its dependency locking enabled on a separate,
    not auto-merged, pull request.
    """
    assert context.module_event_data.version is not None
    branch: str = context.module_event_data.version
    key = f"{_TRIVY_FILESYSTEM_KEY} {branch}"
    new_branch = f"ghci/audit/trivy-filesystem/{branch}"
    short_message: list[str] = []
    success = True
    output_tool = _TransversalStatusTool()
    pull_request_url: str | None = None

    async with module_utils.GIT_WORKTREE_CACHE.working_tree(
        context.github_project,
        branch,
    ) as cwd:
        local_config: configuration.AuditConfiguration = {}
        ghci_config_path = cwd / ".github" / "ghci.yaml"
        if await ghci_config_path.exists():
            async with await ghci_config_path.open("r", encoding="utf-8") as file:
                local_config = yaml.load(
                    await file.read(),
                    Loader=yaml.SafeLoader,
                ).get("audit", {})

        logs_url = urllib.parse.urljoin(
            context.service_url,
            f"logs/{context.job_id}",
        )

        filesystem_config = context.module_config.get("trivy", {}).get("filesystem", {})
        local_filesystem_config = local_config.get("trivy", {}).get("filesystem", {})

        async with _TRIVY_LOCK:
            python_version = await _get_branch_python_version(cwd)
            env = await _use_python_version(python_version, cwd) if python_version else os.environ.copy()

            # Enable Gradle dependency locking on a Gradle project without lock files, in a separate
            # pull request that is never auto-merged: it changes the build behavior and must be reviewed.
            bootstrap_enabled = local_filesystem_config.get(
                "auto-fix",
                filesystem_config.get("auto-fix", configuration.AUTOMATIC_FIX_DEFAULT),
            )
            if bootstrap_enabled:
                bootstrap_changed, bootstrap_detail = await audit_utils.bootstrap_gradle_lockfile(cwd, env)
                if bootstrap_changed:
                    bootstrap_body = (
                        "Enable [Gradle dependency locking](https://docs.gradle.org/current/userguide/"
                        "dependency_locking.html) on the resolvable runtime and compile configurations "
                        "so that the security audit can detect and fix the vulnerable Java dependencies "
                        "of this repository.\n\n"
                        f"{html.escape(bootstrap_detail)}\n\n"
                        "This pull request changes the build behavior: the dependencies become pinned "
                        "in the generated `gradle.lockfile` files. **It is intentionally not auto-merged**,"
                        " review it before merging; the dependency fixes follow on a later audit run once "
                        "it is merged."
                    )
                    (
                        bootstrap_success,
                        bootstrap_messages,
                        _,
                    ) = await _create_pull_request_if_changes(
                        branch,
                        f"ghci/audit/trivy-gradle-lock/{branch}",
                        f"{_TRIVY_GRADLE_LOCK_KEY} {branch}",
                        bootstrap_body,
                        context,
                        local_config,
                        cwd,
                        issue_check,
                        auto_merge=False,
                    )
                    success &= bootstrap_success
                    short_message.extend(bootstrap_messages)
                    # Restore the base state so the dependency scan and fix run without the bootstrap.
                    await module_utils.run_timeout(
                        ["git", "reset", "--hard", f"origin/{branch}"],
                        None,
                        settings.audit.timeouts.git_reset_hard,
                        "Reset after the Gradle locking bootstrap",
                        "Error resetting after the Gradle locking bootstrap",
                        "Timeout resetting after the Gradle locking bootstrap",
                        cwd,
                    )
                    await module_utils.run_timeout(
                        ["git", "clean", "-ffd"],
                        None,
                        settings.audit.timeouts.git_reset_hard,
                        "Clean after the Gradle locking bootstrap",
                        "Error cleaning after the Gradle locking bootstrap",
                        "Timeout cleaning after the Gradle locking bootstrap",
                        cwd,
                    )

            audit_result = await audit_utils.trivy_filesystem(
                branch,
                filesystem_config,
                local_filesystem_config,
                env,
                cwd,
                python_version,
            )
            # A second scan with the ignore policies bypassed to list the ignored vulnerabilities
            all_file_vulns = await audit_utils.trivy_filesystem_ignored(branch, env, cwd)

        non_ignored_keys: set[tuple[str, str, str]] = set()
        for file_name, vulns in audit_result.vulnerabilities.items():
            for vuln in vulns:
                non_ignored_keys.add((vuln.vulnerability_id, vuln.package_version, file_name))
        ignored_vulns: dict[str, list[audit_utils.VulnerabilityData]] = {}
        for file_name, vulns in all_file_vulns.items():
            for vuln in vulns:
                if (vuln.vulnerability_id, vuln.package_version, file_name) not in non_ignored_keys:
                    ignored_vulns.setdefault(file_name, []).append(vuln)

        trivyignore_reasons: dict[str, str] = {}
        for trivyignore_file in await audit_utils.find_trivyignore_files(cwd):
            trivyignore_reasons.update(await audit_utils.parse_trivyignore_reasons(trivyignore_file))

        body_md = _fixed_vulnerabilities_markdown(audit_result.fixed_vulnerabilities)
        pinned_md = _pinned_vulnerabilities_markdown(
            audit_result.pinned_vulnerabilities,
            note=(
                "The floor pins added to the requirements files force the fixed version when the image\n"
                "installs the dependencies."
            ),
        )
        if pinned_md:
            body_md = f"{body_md}\n\n{pinned_md}" if body_md else pinned_md
        # The fix details (applied, skipped with their reason, raw command output) are written to
        # the job logs by `trivy_filesystem`, they are no longer embedded in the pull request body.
        skipped_badges: dict[tuple[str, str], str] = {}
        for skipped_fix in audit_result.skipped_fixes:
            skipped_badges.setdefault((skipped_fix.file, skipped_fix.package_name), skipped_fix.badge())

        output_tool = await _process_error(
            context,
            key,
            issue_check,
            [{"title": m.title, "children": [m.to_html("no-title")]} for m in audit_result.messages],
            ", ".join(audit_result.short_messages),
        )
        success &= audit_result.success

        excluded_files = local_filesystem_config.get(
            "excluded-files",
            filesystem_config.get("excluded-files", configuration.EXCLUDED_FILES_DEFAULT),
        )
        excluded_patterns = [re.compile(pattern) for pattern in excluded_files]
        dashboard_threshold = local_filesystem_config.get(
            "dashboard-severity-threshold",
            filesystem_config.get(
                "dashboard-severity-threshold",
                configuration.TRIVY_FILESYSTEM_DASHBOARD_SEVERITY_THRESHOLD_DEFAULT,
            ),
        )
        min_dashboard_severity = audit_utils.SEVERITY_ORDER.get(dashboard_threshold, 1)

        filtered_vulns: dict[str, list[audit_utils.VulnerabilityData]] = {}
        for file_name, vulns in audit_result.vulnerabilities.items():
            if any(p.search(file_name) for p in excluded_patterns):
                continue
            for vuln in vulns:
                vuln_severity = audit_utils.SEVERITY_ORDER.get(vuln.severity, 0)
                if vuln_severity >= min_dashboard_severity:
                    filtered_vulns.setdefault(file_name, []).append(vuln)

        def _fix_skipped(file_name: str, package_name: str) -> str:
            """Get the badge of the fix skipped for a package, the file-level skip as fallback."""
            return skipped_badges.get((file_name, package_name)) or skipped_badges.get((file_name, ""), "")

        vuln_data = {
            file_name: [
                _vulnerability_status(vuln, fix_skipped=_fix_skipped(file_name, vuln.package_name))
                for vuln in vulns
            ]
            for file_name, vulns in sorted(filtered_vulns.items())
        }
        ignored_data = {
            file_name: [
                _vulnerability_status(
                    vuln,
                    trivyignore_reasons.get(vuln.vulnerability_id, "No reason provided")
                    or "No reason provided",
                )
                for vuln in vulns
            ]
            for file_name, vulns in sorted(ignored_vulns.items())
        }
        output_renderer_data = _OutputRendererData(
            branch=branch,
            vulnerabilities=vuln_data,
            ignored_vulnerabilities=ignored_data,
            skipped_fixes=[skipped_fix.message() for skipped_fix in audit_result.skipped_fixes],
        )

        # Create the output even when everything was fixed, to have a stable output URL
        output_name = f"trivy-filesystem-{branch}"
        await module_utils.add_output(
            context,
            f"Trivy filesystem summary report {branch}",
            output_name,
            "github_app_geo_project:module/audit/output.html",
            status=models.OutputStatus.SUCCESS,
            renderer_data=output_renderer_data,
        )
        output_tool.output_url = urllib.parse.urljoin(
            context.service_url,
            f"output/{context.github_project.owner}/{context.github_project.repository}/{output_name}",
        )

        body_md = _finalize_pull_request_body(body_md, logs_url, output_tool.output_url)

        new_success, pr_messages, pull_request_url = await _create_pull_request_if_changes(
            branch,
            new_branch,
            key,
            body_md,
            context,
            local_config,
            cwd,
            issue_check,
        )
        success &= new_success
        transversal_message = ", ".join(audit_result.short_messages)
        transversal_parts = [
            _TransversalStatusPart(text=text, severity=severity)
            for text, severity in audit_result.summary_parts
        ]
        transversal_vulnerabilities: _TransversalStatusVulnerabilities | None = (
            _TransversalStatusVulnerabilities(
                fixable=audit_result.fixable_vulnerability_counts,
                total=audit_result.vulnerability_counts,
            )
            if audit_result.vulnerability_counts
            else None
        )
        short_message.extend(audit_result.short_messages)
        short_message.extend(pr_messages)

    intermediate_status.status.types[key] = _TransversalStatusTool(
        name=key,
        summary=transversal_message,
        summary_parts=transversal_parts,
        vulnerabilities=transversal_vulnerabilities,
        status="success" if success else "error",
        logs_url=logs_url,
        output_url=output_tool.output_url,
        pull_request_url=pull_request_url,
    )

    return short_message, success


class _TrivySummaryImage(BaseModel):
    """One image line of the Trivy images summary output."""

    image: str
    """The container image reference, empty when the chart rendering failed."""
    output_name: str = ""
    """Name of the detail output page, empty when the image has no vulnerability at all."""
    critical_count: int = 0
    """Number of vulnerabilities at or above the configured severity threshold."""
    counts: str = ""
    """The `fixable: …; all: …` summary of the severity counts, empty when the scan is clean."""
    counts_parts: audit_utils.SeveritySummaryGroups | None = None
    """The severity counts as colored parts, `None` when the scan is clean."""
    scan_error: str = ""
    """The scan failure reason, empty when the image was scanned successfully."""
    skip_reason: str = ""
    """The reason the image was not scanned (unsupported registry), empty when it was scanned."""
    via_sbom: bool = False
    """True when the scan was performed on the downloaded SBOM attestation instead of the image."""
    collapsed: bool = False
    """True when the image is marked collapsed by the `collapsed-images` configuration."""


class _TrivySummaryApplication(BaseModel):
    """One ArgoCD application of the Trivy images summary output."""

    application: str
    """The application directory path, relative to the repository root."""
    images: list[_TrivySummaryImage] = []
    """The images referenced by the application."""


class _TrivyImagesSummary(BaseModel):
    """The renderer data of the `trivy-images-<branch>` summary output."""

    branch: str
    applications: list[_TrivySummaryApplication] = []
    image_count: int = 0
    """Number of distinct images scanned (an image used by several applications is counted once)."""
    critical_total: int = 0
    """Total number of reported vulnerabilities across the distinct scanned images."""
    counts: str = ""
    """The `fixable: …; all: …` summary of the total severity counts, empty when the scan is clean."""
    counts_parts: audit_utils.SeveritySummaryGroups | None = None
    """The total severity counts as colored parts, `None` when the scan is clean."""
    below_threshold_total: int = 0
    """Total number of vulnerabilities below the display threshold across the distinct scanned images."""
    scan_errors: int = 0
    """Number of images that could not be scanned."""


class _TrivyImageDetail(BaseModel):
    """The renderer data of one `trivy-images-<branch>--<image>` detail output."""

    branch: str
    summary_output_name: str
    """Name of the summary output this detail page belongs to."""
    image: str
    """The container image reference."""
    applications: list[str] = []
    """The ArgoCD application directories that reference this image."""
    critical_count: int = 0
    """Number of vulnerabilities at or above the configured severity threshold."""
    counts: str = ""
    """The `fixable: …; all: …` summary of the severity counts, empty when the scan is clean."""
    counts_parts: audit_utils.SeveritySummaryGroups | None = None
    """The severity counts as colored parts, `None` when the scan is clean."""
    vulnerabilities: list[audit_utils.TrivyVulnerability] = []
    """The reported vulnerabilities at or above the configured severity threshold."""
    below_threshold: str = ""
    """Counts of the vulnerabilities below the severity threshold (`3 high, 12 medium`), empty when none."""
    below_threshold_vulnerabilities: list[audit_utils.TrivyVulnerability] = []
    """The full vulnerabilities below the severity threshold, with the references dropped."""
    via_sbom: bool = False
    """True when the scan was performed on the downloaded SBOM attestation instead of the image."""


def _trivy_image_output_slug(image: str) -> str:
    """Build the detail output name suffix identifying a container image reference."""
    slug = re.sub(r"[^a-z0-9.]+", "-", image.lower()).strip("-.")
    slug = slug[:80].strip("-.")
    digest = hashlib.sha256(image.encode("utf-8")).hexdigest()[:8]
    return f"{slug}-{digest}"


async def _process_trivy(
    context: module.ProcessContext[configuration.AuditConfiguration, _EventData],
    issue_check: module_utils.DashboardIssue,
    intermediate_status: _IntermediateStatus,
) -> tuple[list[str], bool]:
    """
    Scan the container images used by the ArgoCD applications with Trivy.

    The result is split in one `Output` page per image that has a vulnerability to display
    (`trivy-images-<branch>--<image slug>`, below-display-threshold vulnerabilities included) and
    a summary `trivy-images-<branch>` page listing
    the images of each application with their counts and links to the detail pages, so that no
    single page grows with the product of the applications and their vulnerabilities. A
    `Trivy images <branch>` entry is added to the transversal dashboard, linking the summary
    output and the job logs.
    """
    assert context.module_event_data.version is not None
    branch: str = context.module_event_data.version
    key = f"{_TRIVY_KEY} {branch}"
    logs_url = urllib.parse.urljoin(context.service_url, f"logs/{context.job_id}")
    output_name = f"trivy-images-{branch}"
    output_url = urllib.parse.urljoin(
        context.service_url,
        f"output/{context.github_project.owner}/{context.github_project.repository}/{output_name}",
    )

    async with module_utils.GIT_WORKTREE_CACHE.working_tree(
        context.github_project,
        branch,
    ) as cwd:
        local_config: configuration.AuditConfiguration = {}
        ghci_config_path = cwd / ".github" / "ghci.yaml"
        if await ghci_config_path.exists():
            async with await ghci_config_path.open("r", encoding="utf-8") as file:
                local_config = yaml.load(
                    await file.read(),
                    Loader=yaml.SafeLoader,
                ).get("audit", {})

        async with _TRIVY_LOCK:
            report, messages = await audit_utils.trivy_images(
                branch,
                cwd,
                context.module_config.get("trivy", {}).get("image", {}),
                local_config.get("trivy", {}).get("image", {}),
                context.github_project.token,
            )
        for message in messages:
            _LOGGER.info(message)

    # An image that could not be scanned, a chart that failed to render, are errors of the scan
    # itself, not vulnerabilities: the job is in error only when nothing was scanned successfully
    # (every discovered image failed, or no image could be discovered at all). Images of the
    # unsupported registries are skipped, not scanned: they are not a success either.
    scanned_images = {
        image.image
        for app in report.applications
        for image in app.images
        if image.image and not image.skip_reason
    }
    failed_images = {
        image.image for app in report.applications for image in app.images if image.image and image.scan_error
    }
    fatal = report.scan_errors > 0 and scanned_images == failed_images
    success = not fatal

    # One detail page per distinct image that has a reported vulnerability, below the display
    # threshold included (the image is not clean, its findings deserve a page); an image without
    # any vulnerability has nothing to display. An image shared by several applications is
    # scanned once, any application's reference carries the result.
    image_applications: dict[str, list[str]] = {}
    image_results: dict[str, audit_utils.TrivyImage] = {}
    for application in report.applications:
        for image in application.images:
            if image.image:
                image_applications.setdefault(image.image, []).append(application.application)
                image_results[image.image] = image

    detail_names: set[str] = set()
    detailed_images: set[str] = set()
    for image_reference, applications in sorted(image_applications.items()):
        scanned = image_results[image_reference]
        if (
            (not scanned.vulnerabilities and not scanned.below_threshold_vulnerabilities)
            or scanned.scan_error
            or scanned.skip_reason
        ):
            continue
        detail_name = f"{output_name}--{_trivy_image_output_slug(image_reference)}"
        detail_names.add(detail_name)
        detailed_images.add(image_reference)
        await module_utils.add_output(
            context,
            f"Trivy images report {branch}: {image_reference}",
            detail_name,
            "github_app_geo_project:module/audit/image.html",
            status=models.OutputStatus.SUCCESS,
            renderer_data=_TrivyImageDetail(
                branch=branch,
                summary_output_name=output_name,
                image=image_reference,
                applications=sorted(applications),
                critical_count=scanned.critical_count,
                counts=scanned.counts,
                counts_parts=scanned.counts_parts,
                vulnerabilities=scanned.vulnerabilities,
                below_threshold=scanned.below_threshold,
                below_threshold_vulnerabilities=scanned.below_threshold_vulnerabilities,
                via_sbom=scanned.via_sbom,
            ),
        )

    # Remove the detail pages of the images that are not scanned anymore
    stale_result = await context.session.execute(
        sqlalchemy.select(models.Output).where(
            models.Output.owner == context.github_project.owner,
            models.Output.repository == context.github_project.repository,
            models.Output.name.like(f"{output_name}--%"),
        )
    )
    for stale in stale_result.scalars():
        if stale.name not in detail_names:
            _LOGGER.debug("Deleting the stale Trivy images detail output %s", stale.name)
            await context.session.delete(stale)
    await context.session.commit()

    summary_data = _TrivyImagesSummary(
        branch=branch,
        applications=[
            _TrivySummaryApplication(
                application=application.application,
                images=[
                    _TrivySummaryImage(
                        image=image.image,
                        output_name=f"{output_name}--{_trivy_image_output_slug(image.image)}"
                        if image.image in detailed_images
                        else "",
                        critical_count=image.critical_count,
                        counts=image.counts,
                        counts_parts=image.counts_parts,
                        scan_error=image.scan_error,
                        skip_reason=image.skip_reason,
                        via_sbom=image.via_sbom,
                        collapsed=image.collapsed,
                    )
                    for image in application.images
                ],
            )
            for application in report.applications
        ],
        image_count=report.image_count,
        critical_total=report.critical_total,
        counts=report.counts,
        counts_parts=report.counts_parts,
        below_threshold_total=report.below_threshold_total,
        scan_errors=report.scan_errors,
    )
    await module_utils.add_output(
        context,
        f"Trivy images report {branch}",
        output_name,
        "github_app_geo_project:module/audit/images.html",
        status=models.OutputStatus.ERROR if fatal else models.OutputStatus.SUCCESS,
        renderer_data=summary_data,
    )

    summary = f"{len(report.applications)} applications, {report.image_count} images"
    # A scan whose every image failed to scan has no reported vulnerability yet is not clean
    if report.counts or not report.scan_errors:
        summary += f", {report.counts or 'no vulnerabilities'}"
    if report.scan_errors:
        summary += f", {report.scan_errors} scan error(s)"
    short_message = [summary]
    summary_parts = [
        _TransversalStatusPart(text=f"{len(report.applications)} applications"),
        _TransversalStatusPart(text=f"{report.image_count} images"),
    ]
    if not report.severity_total and not report.scan_errors:
        summary_parts.append(_TransversalStatusPart(text="no vulnerabilities", severity="none"))
    if report.scan_errors:
        summary_parts.append(
            _TransversalStatusPart(text=f"{report.scan_errors} scan error(s)", severity="high")
        )

    issue_check.set_title(key, f"{key}: {summary} ([Logs]({logs_url}) | [Output]({output_url}))")
    intermediate_status.status.types[key] = _TransversalStatusTool(
        name=key,
        summary=summary,
        summary_parts=summary_parts,
        vulnerabilities=(
            _TransversalStatusVulnerabilities(fixable=report.fixable_total, total=report.severity_total)
            if report.severity_total
            else None
        ),
        status="success" if success else "error",
        logs_url=logs_url,
        output_url=output_url,
    )

    return short_message, success


def _published_per_version_summaries(
    report: audit_utils.TrivyPublishedReport,
) -> tuple[dict[str, _PublishedVersionSummary], _PublishedVersionSummary | None]:
    """
    Split the published images scan into a summary per version and the floating-only images.

    An image published for several versions is counted in each of them; an image only reached
    through floating tags (attributed to no version) is counted in the shared summary. A tag
    whose digest failed to resolve (an empty-digest image) carries no version, or one version,
    or several: it counts as a scan error of its targets, not as an image.
    """
    per_version: dict[str, _PublishedVersionSummary] = {}
    shared = _PublishedVersionSummary()
    # Number of images and references attributed to each summary, keyed by identity
    attempts: dict[int, int] = {}
    for image in report.images:
        targets = [per_version.setdefault(version, _PublishedVersionSummary()) for version in image.versions]
        if not targets:
            targets = [shared]
        # Legacy scan results (and test fixtures) may carry only the threshold-filtered count.
        counts = image.severity_counts or ({"critical": image.critical_count} if image.critical_count else {})
        for target in targets:
            attempts[id(target)] = attempts.get(id(target), 0) + 1
            if image.digest:
                target.image_count += 1
            for severity, count in counts.items():
                target.severity_counts[severity] = target.severity_counts.get(severity, 0) + count
            for severity, count in image.fixable_counts.items():
                target.fixable_counts[severity] = target.fixable_counts.get(severity, 0) + count
            if image.scan_error:
                target.scan_errors += 1
    # The row of a version is in error when nothing was scanned successfully for it: every image
    # or reference attributed to it failed to scan or to resolve
    for summary in [*per_version.values(), shared]:
        attempted = attempts.get(id(summary), 0)
        if attempted:
            summary.status = "error" if attempted == summary.scan_errors else "success"
    has_shared = bool(shared.image_count or shared.scan_errors)
    return per_version, shared if has_shared else None


def _published_dashboard_counts(
    severity_counts: dict[str, int],
    fixable_counts: dict[str, int],
    scan_errors: int,
) -> tuple[list[_DashboardSummaryPart], _DashboardVulnerabilities | None]:
    """
    Build the dashboard parts and the fixable/total counts of a published images summary.

    When vulnerabilities are reported, the counts are carried by the `vulnerabilities` structure
    (like the code audit lines) and the parts keep only the scan errors; when the summary is
    clean, the parts carry the `no vulnerabilities` text, but not when the scan failed: a version
    whose every image failed to scan has no reported vulnerability yet is not clean.
    """
    vulnerabilities = (
        _dashboard_vulnerabilities(
            _TransversalStatusVulnerabilities(fixable=fixable_counts, total=severity_counts)
        )
        if severity_counts
        else None
    )
    parts: list[_DashboardSummaryPart] = []
    if not severity_counts and not scan_errors:
        parts.append(_DashboardSummaryPart(text="no vulnerabilities", css_class="audit-severity-none"))
    if scan_errors:
        parts.append(
            _DashboardSummaryPart(text=f"{scan_errors} scan error(s)", css_class="audit-severity-high")
        )
    return parts, vulnerabilities


def _published_version_output_slug(version: str) -> str:
    """Build the detail output name suffix identifying a published version."""
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", version).strip("-.")
    slug = slug[:80].strip("-.")
    # The fallback is unreachable for a Git branch name, kept for pathological values.
    return slug or hashlib.sha256(version.encode("utf-8")).hexdigest()[:8]


class _PublishedVersionLink(TypedDict):
    """One version line of the aggregate published images output page."""

    name: str
    output_name: str
    """Name of the `trivy-published-<branch>--<version>` detail output page."""
    image_count: int
    counts: str
    """The `fixable: …; all: …` summary of the version severity counts, empty when the version is clean."""
    counts_parts: audit_utils.SeveritySummaryGroups | None
    """The version severity counts as colored parts, `None` when the version is clean."""
    scan_errors: int
    """Number of images of the version that could not be scanned or resolved."""


async def _process_trivy_published(
    context: module.ProcessContext[configuration.AuditConfiguration, _EventData],
    issue_check: module_utils.DashboardIssue,
    intermediate_status: _IntermediateStatus,
) -> tuple[list[str], bool]:
    """
    Scan the container images published by the repository with Trivy.

    The images are read from the ``.github/publish.yaml`` configuration of the checked out
    branch for all the supported versions, resolved to their manifest digest through the
    registry API and scanned once per digest; the tags sharing a digest are reported together.
    The images of each version are stored on a ``trivy-published-<branch>--<version>`` detail
    output page; the ``trivy-published-<branch>`` aggregate page lists the versions with their
    counts and links, and the images reached only through floating tags. A
    ``Trivy published images <branch>`` entry is added to the transversal dashboard, with a
    per-version summary (and the detail page URL) used by the dashboard to display one
    published-images line per version.
    """
    assert context.module_event_data.version is not None
    branch: str = context.module_event_data.version
    versions = context.module_event_data.versions or [branch]
    key = f"{_TRIVY_PUBLISHED_KEY} {branch}"
    logs_url = urllib.parse.urljoin(context.service_url, f"logs/{context.job_id}")
    output_name = f"trivy-published-{branch}"
    output_url = urllib.parse.urljoin(
        context.service_url,
        f"output/{context.github_project.owner}/{context.github_project.repository}/{output_name}",
    )

    async with module_utils.GIT_WORKTREE_CACHE.working_tree(
        context.github_project,
        branch,
    ) as cwd:
        local_config: configuration.AuditConfiguration = {}
        ghci_config_path = cwd / ".github" / "ghci.yaml"
        if await ghci_config_path.exists():
            async with await ghci_config_path.open("r", encoding="utf-8") as file:
                local_config = yaml.load(
                    await file.read(),
                    Loader=yaml.SafeLoader,
                ).get("audit", {})

        async with _TRIVY_LOCK:
            report, messages = await audit_utils.trivy_published_images(
                branch,
                cwd,
                context.module_config.get("trivy", {}).get("image", {}),
                local_config.get("trivy", {}).get("image", {}),
                versions,
                context.github_project.token,
            )
        for message in messages:
            _LOGGER.info(message)

    # An image that could not be scanned, and a tag whose digest could not be resolved, are
    # errors of the scan itself, not vulnerabilities: the job is in error when nothing was
    # scanned successfully, every scanned image failed or no tag resolved at all.
    failed_scanned = sum(1 for image in report.images if image.digest and image.scan_error)
    fatal = report.scan_errors > 0 and report.image_count == failed_scanned
    success = not fatal

    per_version, shared = _published_per_version_summaries(report)
    images_by_version: dict[str, list[audit_utils.TrivyPublishedImage]] = {}
    for image in report.images:
        for version in image.versions:
            images_by_version.setdefault(version, []).append(image)

    # One detail page per version publishing images; an image published by several versions is
    # displayed on each of them, as in the per-version summaries of the transversal status.
    detail_names: set[str] = set()
    version_links: list[_PublishedVersionLink] = []
    for version, version_summary in sorted(per_version.items()):
        version_images = images_by_version.get(version, [])
        version_scan_errors = sum(1 for image in version_images if image.scan_error)
        version_counts = audit_utils.format_image_severity_counts(
            version_summary.fixable_counts,
            version_summary.severity_counts,
        )
        version_parts = (
            audit_utils.severity_summary_parts(
                version_summary.fixable_counts,
                version_summary.severity_counts,
            )
            if version_counts
            else None
        )
        detail_name = f"{output_name}--{_published_version_output_slug(version)}"
        detail_names.add(detail_name)
        await module_utils.add_output(
            context,
            f"Trivy published images report {branch} {version}",
            detail_name,
            "github_app_geo_project:module/audit/published-images.html",
            status=models.OutputStatus.ERROR
            if 0 < len(version_images) <= version_scan_errors
            else models.OutputStatus.SUCCESS,
            renderer_data=audit_utils.TrivyPublishedReport(
                branch=branch,
                version=version,
                summary_output_name=output_name,
                images=version_images,
                image_count=sum(1 for image in version_images if image.digest),
                tag_count=sum(len(image.tags) for image in version_images),
                critical_total=sum(image.critical_count for image in version_images),
                severity_total=version_summary.severity_counts,
                fixable_total=version_summary.fixable_counts,
                counts=version_counts,
                counts_parts=version_parts,
                below_threshold_total=sum(image.below_threshold_count for image in version_images),
                scan_errors=version_scan_errors,
            ),
        )
        version_summary.output_url = urllib.parse.urljoin(
            context.service_url,
            f"output/{context.github_project.owner}/{context.github_project.repository}/{detail_name}",
        )
        version_links.append(
            _PublishedVersionLink(
                name=version,
                output_name=detail_name,
                image_count=version_summary.image_count,
                counts=version_counts,
                counts_parts=version_parts,
                scan_errors=version_summary.scan_errors,
            )
        )

    # Remove the detail pages of the versions that are not scanned anymore
    stale_result = await context.session.execute(
        sqlalchemy.select(models.Output).where(
            models.Output.owner == context.github_project.owner,
            models.Output.repository == context.github_project.repository,
            models.Output.name.like(f"{output_name}--%"),
        )
    )
    for stale in stale_result.scalars():
        if stale.name not in detail_names:
            _LOGGER.debug("Deleting the stale Trivy published images detail output %s", stale.name)
            await context.session.delete(stale)
    await context.session.commit()

    aggregate_data = report.model_dump()
    # The version images are displayed on their detail pages; only the images reached through
    # floating tags (attributed to no version) are listed on the aggregate page.
    aggregate_data["images"] = [image.model_dump() for image in report.images if not image.versions]
    aggregate_data["versions"] = version_links
    await module_utils.add_output(
        context,
        f"Trivy published images report {branch}",
        output_name,
        "github_app_geo_project:module/audit/published-images.html",
        status=models.OutputStatus.ERROR if fatal else models.OutputStatus.SUCCESS,
        renderer_data=aggregate_data,
    )

    summary = f"{report.image_count} images ({report.tag_count} tags)"
    # A scan whose every image failed to scan has no reported vulnerability yet is not clean
    if report.counts or not report.scan_errors:
        summary += f", {report.counts or 'no vulnerabilities'}"
    if report.scan_errors:
        summary += f", {report.scan_errors} scan error(s)"
    short_message = [summary]
    summary_parts = [
        _TransversalStatusPart(text=f"{report.image_count} images ({report.tag_count} tags)"),
    ]
    if not report.severity_total and not report.scan_errors:
        summary_parts.append(_TransversalStatusPart(text="no vulnerabilities", severity="none"))
    if report.scan_errors:
        summary_parts.append(
            _TransversalStatusPart(text=f"{report.scan_errors} scan error(s)", severity="high")
        )

    issue_check.set_title(key, f"{key}: {summary} ([Logs]({logs_url}) | [Output]({output_url}))")
    intermediate_status.status.types[key] = _TransversalStatusTool(
        name=key,
        summary=summary,
        summary_parts=summary_parts,
        vulnerabilities=(
            _TransversalStatusVulnerabilities(fixable=report.fixable_total, total=report.severity_total)
            if report.severity_total
            else None
        ),
        status="success" if success else "error",
        logs_url=logs_url,
        output_url=output_url,
        published_per_version=per_version,
        published_shared=shared,
    )

    return short_message, success


async def _process_trivy_pull_request(
    context: module.ProcessContext[configuration.AuditConfiguration, _EventData],
) -> module.ProcessOutput[_EventData, _IntermediateStatus]:
    """
    Scan the head of the pull request for secrets and misconfigurations with Trivy.

    The findings do not fail the pull request: the check run is completed with the
    ``action_required`` conclusion (orange warning), and is red only when Trivy itself
    failed to run.
    """
    trivy_config = context.module_config.get("trivy", {}).get("pull-request", {})
    if not trivy_config.get("enabled", configuration.ENABLE_TRIVY_PULL_REQUEST_SCAN_DEFAULT):
        return module.ProcessOutput(
            check_output={"summary": "Trivy pull request scan disabled for this repository."},
        )

    event_data_pull_request = githubkit.webhooks.parse_obj(
        "pull_request",
        context.github_event_data,
    )
    succeeded, action_required, summary = await audit_pull_request.scan(
        context.github_project,
        event_data_pull_request.pull_request.number,
        trivy_config,
    )
    return module.ProcessOutput(
        success=succeeded,
        action_required=action_required,
        check_output={"summary": summary},
    )


async def _get_branch_python_version(cwd: anyio.Path) -> str:
    """Get the branch Python major.minor from the `.tool-versions` file, empty when not pinned."""
    tool_versions = cwd / ".tool-versions"
    if not await tool_versions.exists():
        return ""
    async with await tool_versions.open("r", encoding="utf-8") as file:
        for line in (await file.read()).splitlines():
            if line.startswith("python "):
                return ".".join(line.split(" ")[1].split(".")[0:2]).strip()
    return ""


async def _use_python_version(python_version: str, cwd: anyio.Path) -> dict[str, str]:
    # Lazily install the Python version, pyenv versions are no more installed at image build.
    await module_utils.ensure_pyenv_python(python_version)
    command = ["pyenv", "local", python_version]
    proc = await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        cwd=cwd,
    )
    async with asyncio.timeout(settings.audit.timeouts.pyenv_local.total_seconds()):
        stdout, stderr = await proc.communicate()
    message = module_utils.AnsiProcessMessage.from_async_artifacts(
        command,
        proc,
        stdout,
        stderr,
    )
    if proc.returncode != 0:
        message.title = f"Error while setting the Python version to {python_version}"
        _LOGGER.error(message)
    else:
        message.title = f"Setting the Python version to {python_version}"
        _LOGGER.debug(message)
    command = ["python", "--version"]
    proc = await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        cwd=cwd,
    )
    async with asyncio.timeout(settings.audit.timeouts.python_version.total_seconds()):
        stdout, stderr = await proc.communicate()

    # Get path from <pyenv root>/versions/{python_version}.*/bin/
    env = os.environ.copy()
    versions_path = anyio.Path(module_utils.get_pyenv_root() / "versions")
    bin_paths = [path async for path in versions_path.glob(f"{python_version}.*/bin")]
    if bin_paths:
        env["PATH"] = f"{bin_paths[0]}:{env['PATH']}"

    message = module_utils.AnsiProcessMessage.from_async_artifacts(
        command,
        proc,
        stdout,
        stderr,
    )
    message.title = "Python version"
    _LOGGER.debug(message)

    # Cleanup the packages
    await anyio.to_thread.run_sync(
        lambda: shutil.rmtree(f"/var/www/.local/lib/python{python_version}", ignore_errors=True)
    )

    return env


async def _create_pull_request_if_changes(
    branch: str,
    new_branch: str,
    key: str,
    body_md: str,
    context: module.ProcessContext[configuration.AuditConfiguration, _EventData],
    local_config: configuration.AuditConfiguration,
    cwd: anyio.Path,
    issue_check: module_utils.DashboardIssue | None,
    auto_merge: bool = True,
) -> tuple[bool, list[str], str | None]:
    """Create a pull request if there are changes to commit."""
    success = True
    short_message: list[str] = []
    pull_request_url: str | None = None

    command = ["git", "diff", "--quiet"]
    diff_proc = await asyncio.create_subprocess_exec(*command, cwd=cwd)
    try:
        async with asyncio.timeout(settings.audit.timeouts.git_diff.total_seconds()):
            await diff_proc.communicate()
        if diff_proc.returncode != 0:
            command = ["git", "diff"]
            await module_utils.run_timeout(
                command,
                env=None,
                timeout=settings.audit.timeouts.git_diff,
                success_message="Changes to be committed",
                error_message="Git diff failed",
                timeout_message="Git diff timed out",
                cwd=cwd,
                error=False,
            )

            pre_commit_config = audit_utils.get_pre_commit_config(
                context.module_config,
                local_config,
            )
            pull_request_result = await module_utils.create_commit_pull_request(
                branch,
                new_branch,
                f"Audit {key}",
                body_md,
                context.github_project,
                cwd,
                pre_commit_config.get("enabled", True),
                pre_commit_config.get("skip-hooks", []),
                auto_merge=auto_merge,
            )
            success &= pull_request_result.success
            pull_request = pull_request_result.pull_request
            if pull_request_result.status is module_utils.PullRequestStatus.STALE:
                # The pull request is open for too long: the reminder issue is already
                # updated and a warning logged by `create_pull_request`. Report the reason
                # in the check output and the dashboard instead of a generic error.
                assert pull_request is not None
                assert pull_request_result.message is not None
                pull_request_url = pull_request.html_url
                short_message.append(pull_request_result.message)
                if issue_check is not None:
                    issue_check.set_title(
                        key,
                        f"{key}: {pull_request_result.message}",
                    )
            elif pull_request_result.status is module_utils.PullRequestStatus.NO_CHANGES:
                # The pre-commit hooks reverted all the changes, the configuration is up
                # to date, close the pull requests and issues of the previous runs.
                await module_utils.close_pull_request_issues(
                    new_branch,
                    f"Audit {key}",
                    context.github_project,
                )
            elif not pull_request_result.success:
                _LOGGER.error(
                    "Error while create commit or pull request",
                )
            elif pull_request is not None:
                pull_request_url = pull_request.html_url
                if issue_check is not None:
                    issue_check.set_title(
                        key,
                        f"{key} ([Pull request]({pull_request.html_url}))",
                    )
                    short_message.append(
                        f"[Pull request]({pull_request.html_url})",
                    )

        else:
            _LOGGER.debug("No changes to commit")
            await module_utils.close_pull_request_issues(
                new_branch,
                f"Audit {key}",
                context.github_project,
            )
    except TimeoutError:
        try:
            diff_proc.kill()
        except ProcessLookupError:
            _LOGGER.debug(
                "diff_proc already terminated before kill() after timeout; ignoring ProcessLookupError",
            )
        raise

    return success, short_message, pull_request_url


class Audit(
    module.Module[
        configuration.AuditConfiguration,
        _EventData,
        _TransversalStatus,
        _IntermediateStatus,
    ],
):
    """The audit module."""

    def title(self) -> str:
        """Get the title of the module."""
        return "Audit (dpkg/Renovate/Trivy)"

    def description(self) -> str:
        """Get the description of the module."""
        return (
            "Audit the project with Trivy (for the container images and the Python, npm and Gradle "
            "dependencies CVEs), update the dpkg package versions to trigger a "
            "rebuild, and update the Renovate configuration"
        )

    def documentation_url(self) -> str:
        """Get the URL to the documentation page of the module."""
        return "https://github.com/camptocamp/github-app-geo-project/blob/master/github_app_geo_project/module/audit/README.md"

    def required_issue_dashboard(self) -> bool:
        """Check if the module requires an issue dashboard."""
        return True

    def check_name_per_action(self) -> bool:
        """Include the module event name in the check run name, one job is created per type and version."""
        return True

    def jobs_unique_on(self) -> list[module.Fields] | None:
        """Return the list of fields that should be unique for the jobs."""
        return [module.Fields.OWNER, module.Fields.REPOSITORY, module.Fields.MODULE_EVENT_NAME]

    def get_actions(
        self,
        context: module.GetActionContext,
    ) -> list[module.Action[_EventData]]:
        """
        Get the action related to the module and the event.

        Usually the only action allowed to be done in this method is to set the pull request checks status
        Note that this function is called in the web server Pod who has low resources, and this call should be fast
        """
        if context.module_event_name == "pull_request":
            event_data_pull_request = githubkit.webhooks.parse_obj(
                "pull_request",
                context.github_event_data,
            )
            if event_data_pull_request.action == "closed":
                return [
                    module.Action(
                        priority=module.PRIORITY_STANDARD,
                        data=_EventData(type="close-pull-request-issues"),
                        title=f"close-pull-request-issues ({event_data_pull_request.pull_request.number})",
                    )
                ]
            if event_data_pull_request.action in ("opened", "reopened", "synchronize"):
                return [
                    module.Action(
                        priority=module.PRIORITY_STATUS,
                        data=_EventData(type="trivy-pull-request"),
                        title=f"trivy-pull-request ({event_data_pull_request.pull_request.number})",
                    ),
                ]

        if context.module_event_name == "push":
            event_data_push = githubkit.webhooks.parse_obj(
                "push",
                context.github_event_data,
            )
            for commit in event_data_push.commits:
                # Check if SECURITY.md is removed on the default branch
                if (
                    "SECURITY.md" in (commit.removed or [])
                    and event_data_push.ref == f"refs/heads/{event_data_push.repository.default_branch}"
                ):
                    return [
                        module.Action(
                            priority=_PRIORITY_CLEANUP,
                            data=_EventData(type="cleanup"),
                            title="cleanup",
                        ),
                    ]

                if "SECURITY.md" in [
                    *(commit.modified or []),
                    *(commit.added or []),
                ]:
                    if event_data_push.ref == f"refs/heads/{event_data_push.repository.default_branch}":
                        return [
                            module.Action(
                                priority=_PRIORITY_OUTDATED,
                                data=_EventData(type="outdated"),
                                title="outdated",
                            ),
                            module.Action(
                                priority=_PRIORITY_RENOVATE,
                                data=_EventData(type="renovate"),
                                title="renovate",
                            ),
                        ]
                    return [
                        module.Action(
                            priority=_PRIORITY_OUTDATED,
                            data=_EventData(type="outdated"),
                            title="outdated",
                        ),
                    ]
        results: list[module.Action[_EventData]] = []
        dpkg = False
        trivy_filesystem = False
        trivy_published = False
        is_dashboard = context.module_event_name == "dashboard"
        if is_dashboard:
            old_check = module_utils.DashboardIssue(
                context.github_event_data.get("old_data", "").split("<!---->")[0],
            )
            new_check = module_utils.DashboardIssue(
                context.github_event_data.get("new_data", "").split("<!---->")[0],
            )

            if not old_check.is_checked("outdated") and new_check.is_checked(
                "outdated",
            ):
                results.append(
                    module.Action(
                        priority=_PRIORITY_OUTDATED,
                        data=_EventData(type="outdated"),
                        title="outdated",
                    ),
                )
            if not old_check.is_checked("dpkg") and new_check.is_checked("dpkg"):
                dpkg = True
            if not old_check.is_checked("trivy-filesystem") and new_check.is_checked("trivy-filesystem"):
                trivy_filesystem = True
            if not old_check.is_checked("trivy-published") and new_check.is_checked("trivy-published"):
                trivy_published = True

        if (
            context.github_event_data.get("type") == "event"
            and context.github_event_data.get("name") == "daily"
        ):
            results.append(
                module.Action(
                    priority=_PRIORITY_OUTDATED,
                    data=_EventData(type="outdated"),
                    title="outdated",
                )
            )
            results.append(
                module.Action(
                    priority=_PRIORITY_RENOVATE,
                    data=_EventData(type="renovate"),
                    title="renovate",
                )
            )
            results.append(
                module.Action(
                    priority=_PRIORITY_CONFIG_MIGRATION,
                    data=_EventData(type="config-migration"),
                    title="config-migration",
                )
            )
            dpkg = True
            trivy_filesystem = True
            trivy_published = True

        if dpkg or trivy_filesystem or trivy_published:
            results.append(
                module.Action(
                    priority=_PRIORITY_FAN_OUT,
                    data=_EventData(
                        dpkg=dpkg,
                        trivy_filesystem=trivy_filesystem,
                        trivy_published=trivy_published,
                        is_dashboard=is_dashboard,
                    ),
                ),
            )
        return results

    async def process(
        self,
        context: module.ProcessContext[configuration.AuditConfiguration, _EventData],
    ) -> module.ProcessOutput[_EventData, _IntermediateStatus]:
        """
        Process the action.

        Note that this method is called in the queue consuming Pod
        """
        if (
            context.github_event_data.get("type") == "event"
            and context.github_event_data.get("name") == "daily"
        ):
            response = await context.github_project.aio_github.rest.repos.async_get(
                owner=context.github_project.owner,
                repo=context.github_project.repository,
            )
            if response.parsed_data.archived:
                _LOGGER.warning(
                    "Repository %s/%s is archived, skipping audit cron",
                    context.github_project.owner,
                    context.github_project.repository,
                )
                return module.ProcessOutput(success=True)

        issue_check = module_utils.DashboardIssue(context.issue_data)
        short_message: list[str] = []
        success = True
        intermediate_status = _IntermediateStatus(status=_TransversalStatusRepo())

        if context.module_event_data.type == "close-pull-request-issues":
            event_data_pull_request = githubkit.webhooks.parse_obj(
                "pull_request",
                context.github_event_data,
            )
            await module_utils.close_pull_request_related_issues(
                context.github_project,
                event_data_pull_request.pull_request.number,
                event_data_pull_request.pull_request.title,
            )
            return module.ProcessOutput(success=True)

        # Scan the pull request with Trivy, reported as an action required check,
        # this job does not touch the issue dashboard
        if context.module_event_data.type == "trivy-pull-request":
            return await _process_trivy_pull_request(context)

        # The Snyk audits have been removed, the jobs still in the queue are completed
        # with a note instead of running the removed scans
        # TODO(camptocamp/github-app-geo-project#1613): remove once the queue is empty of those jobs
        if context.module_event_data.type in ("snyk", "snyk-code-pull-request"):
            _LOGGER.info(
                "The %s audit has been removed from GHCI, skipping the job",
                context.module_event_data.type,
            )
            return module.ProcessOutput(
                success=True,
                check_output={"summary": f"The {context.module_event_data.type} audit has been removed."},
            )

        # Remove the configuration of the removed audit features from `.github/ghci.yaml`,
        # this job does not touch the issue dashboard
        if context.module_event_data.type == "config-migration":
            messages, success = await _process_config_migration(context)
            return module.ProcessOutput(
                success=success,
                check_output={"summary": "\n".join(messages)} if messages else {},
            )

        # Handle cleanup when SECURITY.md is removed on default branch
        if context.module_event_data.type == "cleanup":
            _LOGGER.info("Cleaning up audit-related pull requests and issues")
            known_versions = context.module_event_data.known_versions or []
            cleaned: list[str] = []
            # Close all audit-related pull requests
            async for branch in context.github_project.aio_github.paginate(
                context.github_project.aio_github.rest.repos.async_list_branches,
                owner=context.github_project.owner,
                repo=context.github_project.repository,
            ):
                branch_name = branch.name
                # The `ghci/audit/snyk/*` branches of every version are leftovers
                # of the removed Snyk audit
                # TODO(camptocamp/github-app-geo-project#1613): remove once all the Snyk audit branches are deleted
                if branch_name.startswith("ghci/audit/snyk/"):
                    _LOGGER.debug("Closing pull requests for branch %s", branch_name)
                    await module_utils.close_pull_request_issues(
                        branch_name,
                        f"Audit Snyk check/fix {branch_name.split('/', 3)[-1]}",
                        context.github_project,
                    )
                    cleaned.append(f"branch and pull requests of `{branch_name}`")
                for key_prefix in ["dpkg", "renovate", "trivy-filesystem", "trivy-gradle-lock"]:
                    if branch_name.startswith(f"ghci/audit/{key_prefix}/"):
                        version = branch_name.split("/", 3)[-1]
                        if version not in known_versions:
                            _LOGGER.debug("Closing pull requests for branch %s", branch_name)
                            issue_message = {
                                "dpkg": f"Audit Dpkg {version}",
                                "renovate": f"Audit Cleanup Renovate configuration for version {version}",
                                "trivy-filesystem": f"Audit {_TRIVY_FILESYSTEM_KEY} {version}",
                                "trivy-gradle-lock": f"Audit {_TRIVY_GRADLE_LOCK_KEY} {version}",
                            }[key_prefix]
                            await module_utils.close_pull_request_issues(
                                branch_name,
                                issue_message,
                                context.github_project,
                            )
                            cleaned.append(f"branch and pull requests of `{branch_name}`")

            renovate_issue_prefix = "Pull request Audit Cleanup Renovate configuration for version "
            issue: githubkit_schemas.latest.models.Issue
            async for issue in context.github_project.aio_github.paginate(
                context.github_project.aio_github.rest.issues.async_list_for_repo,
                owner=context.github_project.owner,
                repo=context.github_project.repository,
                state="open",
                creator=f"{context.github_project.application.slug}[bot]",
            ):
                issue_title: str = issue.title
                issue_version: str | None = None
                # The `Snyk check/fix` issues of every version are leftovers
                # of the removed Snyk audit
                # TODO(camptocamp/github-app-geo-project#1613): remove once all the Snyk audit issues are closed
                legacy_snyk_issue = False
                for key_prefix in ["Snyk check/fix", "Dpkg", _TRIVY_FILESYSTEM_KEY]:
                    prefix = f"Pull request Audit {key_prefix} "
                    if issue_title.startswith(prefix):
                        issue_version = issue_title[len(prefix) :].split(" ", 1)[0]
                        legacy_snyk_issue = key_prefix == "Snyk check/fix"
                        break
                if issue_version is None and issue_title.startswith(renovate_issue_prefix):
                    issue_version = issue_title[len(renovate_issue_prefix) :].split(" ", 1)[0]
                if issue_version is not None and (legacy_snyk_issue or issue_version not in known_versions):
                    _LOGGER.debug("Closing issue %s", issue.html_url)
                    await context.github_project.aio_github.rest.issues.async_update(
                        owner=context.github_project.owner,
                        repo=context.github_project.repository,
                        issue_number=issue.number,
                        state="closed",
                    )
                    cleaned.append(f"issue #{issue.number} ({issue_title})")

            # Remove the outputs of versions that are not supported anymore
            outputs_result = await context.session.execute(
                sqlalchemy.select(models.Output).where(
                    models.Output.owner == context.github_project.owner,
                    models.Output.repository == context.github_project.repository,
                )
            )
            for output in outputs_result.scalars():
                # The `snyk-*` outputs of every version are leftovers of the removed Snyk audit
                # TODO(camptocamp/github-app-geo-project#1613): remove once all the Snyk outputs are deleted
                if output.name.startswith("snyk-"):
                    _LOGGER.debug("Deleting output %s", output.name)
                    await context.session.delete(output)
                    cleaned.append(f"output `{output.name}`")
                    continue
                for output_prefix in ("trivy-images-", "trivy-published-", "trivy-filesystem-"):
                    if not output.name.startswith(output_prefix):
                        continue
                    # The `trivy-images-<branch>--<image slug>` detail pages belong to their branch
                    version = output.name[len(output_prefix) :].split("--", 1)[0]
                    if version not in known_versions:
                        _LOGGER.debug("Deleting output %s", output.name)
                        await context.session.delete(output)
                        cleaned.append(f"output `{output.name}`")
                        break
            await context.session.commit()

            if not known_versions:
                # Clear all checks from dashboard
                issue_check.remove_check("outdated")
                issue_check.remove_check("snyk")
                issue_check.remove_check("dpkg")
                issue_check.remove_check("trivy-filesystem")

            logs_url = urllib.parse.urljoin(context.service_url, f"logs/{context.job_id}")
            summary_parts = []
            if cleaned:
                summary_parts.append(f"{len(cleaned)} leftover(s) removed")
            if summary_parts:
                summary = ", ".join(summary_parts)
                check_text: str | None = "\n".join(f"- {item}" for item in cleaned)
            else:
                summary = "Everything is clean"
                check_text = None
            intermediate_status.status.types[_CLEANUP] = _TransversalStatusTool(
                name=_CLEANUP,
                summary=summary,
                status="success",
                logs_url=logs_url,
            )
            return module.ProcessOutput(
                dashboard=issue_check.to_string(),
                intermediate_status=intermediate_status,
                updated_transversal_status=True,
                success=True,
                check_output=(
                    {"summary": f"Cleanup: {summary}", "text": check_text}
                    if check_text is not None
                    else {"summary": f"Cleanup: {summary}"}
                ),
            )

        # If no SECURITY.md apply on default branch
        key_starts = []
        security_file = None
        try:
            security_file = (
                await context.github_project.aio_github.rest.repos.async_get_content(
                    owner=context.github_project.owner,
                    repo=context.github_project.repository,
                    path="SECURITY.md",
                )
            ).parsed_data
        except githubkit.exception.RequestFailed as exception:
            if exception.response.status_code == 404:
                _LOGGER.debug("No security file in the repository")
            else:
                raise
        if security_file is not None:
            key_starts.append(_OUTDATED)
            issue_check.add_check("outdated", "Check outdated version", checked=False)
        else:
            issue_check.remove_check("outdated")

        # The Snyk audit has been removed, keep removing the legacy dashboard check
        # until all the dashboard issues have been updated
        # TODO(camptocamp/github-app-geo-project#1613): remove once the checks are gone
        issue_check.remove_check("snyk")

        filesystem_settings = context.module_config.get("trivy", {}).get("filesystem", {})
        if security_file is not None and filesystem_settings.get(
            "enabled", configuration.ENABLE_TRIVY_DEPENDENCIES_DEFAULT
        ):
            issue_check.add_check(
                "trivy-filesystem",
                "Check security vulnerabilities in the dependencies with Trivy",
                checked=False,
            )
            key_starts.append(f"{_TRIVY_FILESYSTEM_KEY} ")
        else:
            issue_check.remove_check("trivy-filesystem")

        dpkg_version = None
        try:
            dpkg_version = (
                await context.github_project.aio_github.rest.repos.async_get_content(
                    owner=context.github_project.owner,
                    repo=context.github_project.repository,
                    path=".github/dpkg-versions.yaml",
                )
            ).parsed_data
        except githubkit.exception.RequestFailed as exception:
            if exception.response.status_code == 404:
                _LOGGER.debug("No dpkg-versions.yaml file in the repository")
            else:
                raise
        if (
            security_file is not None
            and context.module_config.get("dpkg", {}).get(
                "enabled",
                configuration.ENABLE_DPKG_DEFAULT,
            )
            and dpkg_version is not None
        ):
            issue_check.add_check("dpkg", "Update dpkg packages", checked=False)
            key_starts.append("Dpkg ")
        else:
            issue_check.remove_check("dpkg")

        if context.module_event_data.type == "renovate" and context.module_config.get("renovate", {}).get(
            "enabled",
            configuration.ENABLE_RENOVATE_DEFAULT,
        ):
            actions = []
            mapped_versions = None
            if context.module_event_data.version is None:
                # Creates new jobs with the versions from the SECURITY.md
                versions = []
                if (
                    isinstance(security_file, githubkit_schemas.latest.models.ContentFile)
                    and security_file.content is not None
                ):
                    security = security_md.Security(
                        base64.b64decode(security_file.content).decode("utf-8"),
                    )

                    versions = security.branches()
                else:
                    _LOGGER.debug(
                        "No SECURITY.md file in the repository, will attempt to remove baseBranchPatterns from Renovate config if present",
                    )
                    versions = []

                mapped_versions = [
                    context.module_config.get("version-mapping", {}).get(version, version)
                    for version in versions
                ]

                _LOGGER.debug("Versions: %s", ", ".join(versions))
                actions.extend(
                    [
                        module.Action(
                            priority=_PRIORITY_RENOVATE_VERSION,
                            data=_EventData(type="renovate", version=version, known_versions=mapped_versions),
                            title=f"renovate ({version})",
                        )
                        for version in mapped_versions
                    ],
                )

            success, renovate_messages = await _process_renovate(context, mapped_versions)
            return module.ProcessOutput(
                actions=actions,
                success=success,
                check_output={"summary": "\n".join(renovate_messages)} if renovate_messages else None,
            )
        if context.module_event_data.type == "outdated":
            await _process_outdated(context, issue_check)
        elif context.module_event_data.version is None:
            default_branch = await context.github_project.default_branch()

            # Determine whether the container images scan (Trivy) applies to this repository:
            # it is enabled by default but only relevant for repositories that have an `apps/`
            # directory of ArgoCD Helm applications.
            trivy_image_config = context.module_config.get("trivy", {}).get("image", {})
            trivy_enabled = trivy_image_config.get("enabled", configuration.ENABLE_TRIVY_DEFAULT)
            trivy_apps_root = trivy_image_config.get(
                "apps-root", configuration.APPLICATIONS_ROOT_DIRECTORY_DEFAULT
            )
            trivy_branches: list[str] = []
            if trivy_enabled:
                apps_present = False
                try:
                    await context.github_project.aio_github.rest.repos.async_get_content(
                        owner=context.github_project.owner,
                        repo=context.github_project.repository,
                        path=trivy_apps_root,
                    )
                    apps_present = True
                except githubkit.exception.RequestFailed as exception:
                    if exception.response.status_code != 404:
                        raise
                if apps_present:
                    trivy_branches = [str(default_branch)]
                    issue_check.add_check(
                        "trivy",
                        "Scan the ArgoCD container images with Trivy",
                        checked=False,
                    )
            if not trivy_branches:
                issue_check.remove_check("trivy")

            # Determine whether the published container images scan (Trivy) applies: it needs the
            # Trivy image scan to be enabled and a `.github/publish.yaml` publishing configuration.
            trivy_published = False
            if trivy_enabled:
                publish_present = False
                try:
                    await context.github_project.aio_github.rest.repos.async_get_content(
                        owner=context.github_project.owner,
                        repo=context.github_project.repository,
                        path=".github/publish.yaml",
                    )
                    publish_present = True
                except githubkit.exception.RequestFailed as exception:
                    if exception.response.status_code != 404:
                        raise
                if publish_present:
                    trivy_published = True
                    issue_check.add_check(
                        "trivy-published",
                        "Scan the published container images with Trivy",
                        checked=False,
                    )
            if not trivy_published:
                issue_check.remove_check("trivy-published")

            # Creates new jobs with the versions from the SECURITY.md
            versions = []
            if (
                isinstance(security_file, githubkit_schemas.latest.models.ContentFile)
                and security_file.content is not None
            ):
                security = security_md.Security(
                    base64.b64decode(security_file.content).decode("utf-8"),
                )

                versions = security.branches()

            # Without a SECURITY.md there is no dependency audit to run; skip entirely unless
            # the Trivy container images scan applies to this repository.
            if not versions and not trivy_branches and not trivy_published:
                _LOGGER.debug(
                    "No SECURITY.md file in the repository and no ArgoCD applications, nothing to audit",
                )
                # Prune all the per-version transversal status entries
                intermediate_status.known_types = [_OUTDATED, _CLEANUP]
                return module.ProcessOutput(
                    actions=[
                        module.Action(
                            priority=_PRIORITY_CLEANUP,
                            data=_EventData(type="cleanup"),
                            title="cleanup",
                        )
                    ],
                    dashboard=issue_check.to_string(),
                    intermediate_status=intermediate_status,
                    updated_transversal_status=True,
                )
            _LOGGER.debug("Versions: %s", ", ".join(versions))

            # Apply version mapping to get the actual branch names used
            mapped_versions = [
                context.module_config.get("version-mapping", {}).get(version, version) for version in versions
            ]

            # The default (development) branch is generally not listed in SECURITY.md, but its
            # dependencies are audited too when a SECURITY.md is present
            filesystem_versions = mapped_versions
            if security_file is not None and default_branch not in mapped_versions:
                filesystem_versions = [*mapped_versions, default_branch]

            all_key_starts = []
            for key in key_starts:
                if key == _OUTDATED:
                    all_key_starts.append(_OUTDATED)
                elif key == f"{_TRIVY_FILESYSTEM_KEY} ":
                    all_key_starts.extend([f"{key}{version}" for version in filesystem_versions])
                else:
                    all_key_starts.extend([f"{key}{version}" for version in mapped_versions])
            all_key_starts.extend([f"{_TRIVY_KEY} {trivy_branch}" for trivy_branch in trivy_branches])
            if trivy_published:
                all_key_starts.append(f"{_TRIVY_PUBLISHED_KEY} {default_branch}")

            # Remove the legacy dashboard vulnerability sections, they were created by the
            # removed Snyk audit and are not created anymore
            for version in sorted(_dashboard_vuln_section_versions(issue_check)):
                _LOGGER.debug("Removing the dashboard vulnerability section of version %s", version)
                _remove_dashboard_vuln_section(issue_check, version)

            # Prune the transversal status entries of versions that are not supported anymore
            intermediate_status.known_types = [*all_key_starts, _CLEANUP]

            actions = [
                module.Action(
                    priority=_PRIORITY_CLEANUP,
                    data=_EventData(
                        type="cleanup",
                        known_versions=[*mapped_versions, default_branch],
                    ),
                    title="cleanup",
                )
            ]
            for version in mapped_versions:
                if context.module_event_data.dpkg and context.module_config.get(
                    "dpkg",
                    {},
                ).get(
                    "enabled",
                    configuration.ENABLE_DPKG_DEFAULT,
                ):
                    actions.append(
                        module.Action(
                            priority=_PRIORITY_DPKG,
                            data=_EventData(type="dpkg", version=version),
                            title=f"dpkg ({version})",
                        ),
                    )
            if context.module_event_data.trivy_filesystem and context.module_config.get("trivy", {}).get(
                "filesystem", {}
            ).get(
                "enabled",
                configuration.ENABLE_TRIVY_DEPENDENCIES_DEFAULT,
            ):
                for version in filesystem_versions:
                    actions.append(
                        module.Action(
                            priority=_PRIORITY_TRIVY_FILESYSTEM,
                            data=_EventData(type="trivy-filesystem", version=version),
                            title=f"trivy-filesystem ({version})",
                        ),
                    )
            for trivy_branch in trivy_branches:
                actions.append(
                    module.Action(
                        priority=_PRIORITY_TRIVY,
                        data=_EventData(type="trivy", version=trivy_branch),
                        title=f"trivy ({trivy_branch})",
                    ),
                )
            if trivy_published:
                actions.append(
                    module.Action(
                        priority=_PRIORITY_TRIVY_PUBLISHED,
                        data=_EventData(
                            type="trivy-published",
                            version=str(default_branch),
                            versions=[*mapped_versions, str(default_branch)],
                        ),
                        title=f"trivy-published ({default_branch})",
                    ),
                )
            return ProcessOutput(
                actions=actions,
                dashboard=issue_check.to_string(),
                intermediate_status=intermediate_status,
                updated_transversal_status=True,
            )
        elif context.module_event_data.type == "trivy":
            short_message, success = await _process_trivy(
                context,
                issue_check,
                intermediate_status,
            )
        elif context.module_event_data.type == "trivy-published":
            short_message, success = await _process_trivy_published(
                context,
                issue_check,
                intermediate_status,
            )
        elif context.module_event_data.type == "trivy-filesystem":
            short_message, success = await _process_trivy_filesystem(
                context,
                issue_check,
                intermediate_status,
            )
        else:
            short_message, success = await _process_dpkg(
                context,
                issue_check,
                intermediate_status,
            )

        return _get_process_output(
            context,
            issue_check,
            short_message,
            success,
            intermediate_status,
        )

    async def update_transversal_status(
        self,
        context: module.ProcessContext[configuration.AuditConfiguration, _EventData],
        intermediate_status: _IntermediateStatus,
        transversal_status: _TransversalStatus,
    ) -> _TransversalStatus:
        """Update the transversal status with the intermediate status."""
        key = f"{context.github_project.owner}/{context.github_project.repository}"
        module_utils.manage_updated_separated(
            transversal_status.updated,
            transversal_status.repositories,
            key,
        )
        existing = transversal_status.repositories.get(key, _TransversalStatusRepo())
        if intermediate_status.known_types is not None:
            for type_key in list(existing.types.keys()):
                if type_key not in intermediate_status.known_types:
                    _LOGGER.debug("Remove the stale transversal status type %s", type_key)
                    del existing.types[type_key]
        existing.types.update(intermediate_status.status.types)
        transversal_status.repositories[key] = existing
        return transversal_status

    async def get_json_schema(self) -> dict[str, Any]:
        """Get the JSON schema of the module configuration."""
        return cast(
            "dict[str, Any]",
            json.loads(
                await (anyio.Path(__file__).parent / "schema.json").read_text(encoding="utf-8"),
            )
            .get("properties", {})
            .get("audit"),
        )

    def get_github_application_permissions(self) -> module.GitHubApplicationPermissions:
        """Get the permissions and events required by the module."""
        return module.GitHubApplicationPermissions(
            {
                "pull_requests": "write",
                "issues": "write",
                "contents": "write",
                "workflows": "write",
                "packages": "read",
            },
            {"push", "pull_request"},
        )

    def has_transversal_dashboard(self) -> bool:
        """Say that the module has a transversal dashboard."""
        return True

    def get_transversal_dashboard(
        self,
        context: module.TransversalDashboardContext[_TransversalStatus],
    ) -> module.TransversalDashboardOutput:
        """Get the transversal dashboard content."""
        # The dashboard can be filtered to a single repository with `?repository=<owner>/<repo>`.
        # When filtered, the page shows the full details of every check; the published images
        # check is split per version like on the overview, one line in each version section.
        selected_repository = context.params.get("repository")
        if selected_repository is not None:
            data = context.status.repositories.get(selected_repository)
            global_types: list[_DashboardTypeEntry] = []
            branch_types: dict[str, list[_DashboardTypeEntry]] = {}
            if data is not None:
                for type_key, type_data in sorted(data.types.items()):
                    entry = _DashboardTypeEntry(
                        name=type_key,
                        summary=type_data.summary,
                        summary_parts=[
                            _DashboardSummaryPart(
                                text=part.text,
                                css_class=_SUMMARY_CLASSES.get(part.severity, ""),
                            )
                            for part in type_data.summary_parts
                        ],
                        vulnerabilities=_dashboard_vulnerabilities(type_data.vulnerabilities),
                        status=type_data.status,
                        logs_url=type_data.logs_url,
                        output_url=type_data.output_url,
                        pull_request_url=type_data.pull_request_url,
                    )
                    if type_key == _OUTDATED or " " not in type_key:
                        global_types.append(entry)
                        continue
                    branch_name = type_key.rsplit(" ", 1)[-1]
                    branch_types.setdefault(branch_name, []).append(entry)
                    if not type_key.startswith(f"{_TRIVY_PUBLISHED_KEY} "):
                        continue
                    # One published-images line per version section, with the link to the
                    # version detail page and to the logs of the scan job; entries stored
                    # before the per-version summaries existed keep their single aggregate line.
                    for version, summary in sorted(type_data.published_per_version.items()):
                        plural = "" if summary.image_count == 1 else "s"
                        parts, vulnerabilities = _published_dashboard_counts(
                            summary.severity_counts,
                            summary.fixable_counts,
                            summary.scan_errors,
                        )
                        branch_types.setdefault(version, []).append(
                            _DashboardTypeEntry(
                                name=f"Published {summary.image_count} image{plural}",
                                summary="",
                                summary_parts=parts,
                                vulnerabilities=vulnerabilities,
                                status=summary.status or type_data.status,
                                # The per-version detail pages have no job of their own: the
                                # images are all scanned by the `trivy-published (<branch>)` job
                                logs_url=type_data.logs_url,
                                output_url=summary.output_url,
                                pull_request_url=None,
                            )
                        )
                    if type_data.published_shared is not None:
                        shared = type_data.published_shared
                        shared_plural = "" if shared.image_count == 1 else "s"
                        parts, vulnerabilities = _published_dashboard_counts(
                            shared.severity_counts,
                            shared.fixable_counts,
                            shared.scan_errors,
                        )
                        branch_types[branch_name].append(
                            _DashboardTypeEntry(
                                name="floating tags",
                                summary="",
                                summary_parts=[
                                    _DashboardSummaryPart(
                                        text=f"{shared.image_count} image{shared_plural}",
                                        css_class="",
                                    ),
                                    *parts,
                                ],
                                vulnerabilities=vulnerabilities,
                                status=shared.status or type_data.status,
                                logs_url=type_data.logs_url,
                                # The floating-only images are displayed on the aggregate page
                                output_url=type_data.output_url,
                                pull_request_url=None,
                            )
                        )
            return module.TransversalDashboardOutput(
                renderer="github_app_geo_project:module/audit/repository.html",
                data={
                    "repository": selected_repository if data is not None else "",
                    "global_types": global_types,
                    "branches": [
                        _DashboardBranchTypes(name=branch_name, types=types)
                        for branch_name, types in sorted(branch_types.items())
                    ],
                },
            )

        repositories: list[_DashboardRepository] = []
        for repository, data in context.status.repositories.items():
            # The page is simplified to the Trivy check summaries, grouped by branch with one
            # line per check type (the code audit and the published images of the version); the
            # other check types are still recorded in the transversal status but not displayed.
            # The Trivy images checks are included so that the repositories of ArgoCD
            # applications, without SECURITY.md, are visible in the dashboard.
            entries: dict[str, list[tuple[str, _TransversalStatusTool]]] = {
                "filesystem": [],
                "published": [],
                "images": [],
            }
            for type_key, type_data in sorted(data.types.items()):
                for kind, prefix in (
                    ("filesystem", f"{_TRIVY_FILESYSTEM_KEY} "),
                    ("published", f"{_TRIVY_PUBLISHED_KEY} "),
                    ("images", f"{_TRIVY_KEY} "),
                ):
                    if type_key.startswith(prefix):
                        entries[kind].append((type_key, type_data))
                        break

            def parts_of(type_data: _TransversalStatusTool) -> list[_DashboardSummaryPart]:
                """Get the severity-colored parts of a stored transversal summary."""
                return [
                    _DashboardSummaryPart(
                        text=part.text,
                        css_class=_SUMMARY_CLASSES.get(part.severity, ""),
                    )
                    for part in type_data.summary_parts
                ]

            rows_by_branch: dict[str, list[_DashboardBranchRow]] = {}
            for type_key, type_data in entries["filesystem"]:
                branch_name = type_key.rsplit(" ", 1)[-1]
                rows = rows_by_branch.setdefault(branch_name, [])
                if (
                    type_data.vulnerabilities
                    or type_data.summary_parts
                    or type_data.summary
                    or (type_data.status == "error")
                ):
                    rows.append(
                        _DashboardBranchRow(
                            label="code",
                            summary=type_data.summary,
                            summary_parts=parts_of(type_data),
                            vulnerabilities=_dashboard_vulnerabilities(type_data.vulnerabilities),
                            status=type_data.status,
                        )
                    )
            for type_key, type_data in entries["published"]:
                branch_name = type_key.rsplit(" ", 1)[-1]
                rows_by_branch.setdefault(branch_name, [])
                if type_data.published_per_version or type_data.published_shared is not None:
                    for version, summary in sorted(type_data.published_per_version.items()):
                        plural = "" if summary.image_count == 1 else "s"
                        parts, vulnerabilities = _published_dashboard_counts(
                            summary.severity_counts,
                            summary.fixable_counts,
                            summary.scan_errors,
                        )
                        rows_by_branch.setdefault(version, []).append(
                            _DashboardBranchRow(
                                label=f"Published {summary.image_count} image{plural}",
                                summary="",
                                summary_parts=parts,
                                vulnerabilities=vulnerabilities,
                                status=summary.status or type_data.status,
                            )
                        )
                    if type_data.published_shared is not None:
                        shared = type_data.published_shared
                        shared_plural = "" if shared.image_count == 1 else "s"
                        parts, vulnerabilities = _published_dashboard_counts(
                            shared.severity_counts,
                            shared.fixable_counts,
                            shared.scan_errors,
                        )
                        rows_by_branch.setdefault(branch_name, []).append(
                            _DashboardBranchRow(
                                label="floating tags",
                                summary="",
                                summary_parts=[
                                    _DashboardSummaryPart(
                                        text=f"{shared.image_count} image{shared_plural}",
                                        css_class="",
                                    ),
                                    *parts,
                                ],
                                vulnerabilities=vulnerabilities,
                                status=shared.status or type_data.status,
                            )
                        )
                elif type_data.summary_parts or type_data.summary or type_data.status == "error":
                    # Entries stored before the per-version summaries existed
                    rows_by_branch[branch_name].append(
                        _DashboardBranchRow(
                            label="Published images",
                            summary=type_data.summary,
                            summary_parts=parts_of(type_data),
                            vulnerabilities=_dashboard_vulnerabilities(type_data.vulnerabilities),
                            status=type_data.status,
                        )
                    )
            for type_key, type_data in entries["images"]:
                branch_name = type_key.rsplit(" ", 1)[-1]
                rows = rows_by_branch.setdefault(branch_name, [])
                if type_data.summary_parts or type_data.summary or type_data.status == "error":
                    rows.append(
                        _DashboardBranchRow(
                            label="ArgoCD images",
                            summary=type_data.summary,
                            summary_parts=parts_of(type_data),
                            vulnerabilities=_dashboard_vulnerabilities(type_data.vulnerabilities),
                            status=type_data.status,
                        )
                    )

            if not rows_by_branch:
                continue
            branches: list[_DashboardBranch] = [
                _DashboardBranch(name=branch_name, rows=rows)
                for branch_name, rows in sorted(rows_by_branch.items())
            ]

            repositories.append(
                _DashboardRepository(
                    repository=repository,
                    branches=branches,
                ),
            )
        return module.TransversalDashboardOutput(
            renderer="github_app_geo_project:module/audit/dashboard.html",
            data={"repositories": repositories},
        )
