# Copyright (c) 2026, Camptocamp SA

"""Module to display the status of the workflows in the transversal dashboard."""

import asyncio
import base64
import json
import logging
import os
from typing import Any, cast

import aiohttp
import anyio
import githubkit.exception
import githubkit.webhooks
import githubkit_schemas
import githubkit_schemas.latest
import githubkit_schemas.latest.models
import tag_publish.configuration
import yaml
from pydantic import BaseModel

from github_app_geo_project import module, utils
from github_app_geo_project.configuration import GithubProject
from github_app_geo_project.module import utils as module_utils
from github_app_geo_project.settings import settings

from . import configuration

_LOGGER = logging.getLogger(__name__)
# Don't run clean in parallel
_LOCK = asyncio.Lock()

# The 'tag_publish' versions types matching each event type: the module does not classify
# the deleted branches, so a branch event concerns the feature and stabilization branch
# versions.
_VERSIONS_TYPES_BY_EVENT_TYPE: dict[str, tuple[str, ...]] = {
    "branch": ("feature_branch", "stabilization_branch"),
    "pull_request": ("pull_request",),
}


class CleanError(Exception):
    """Error raised when an error occurs during the clean process."""


class _ActionData(BaseModel):
    type: str
    names: list[str]


class Clean(module.Module[configuration.CleanConfiguration, _ActionData, None, None]):
    """Module used to clean the related artifacts on deleting a branch or on closing a pull request."""

    def title(self) -> str:
        """Get the title of the module."""
        return "Clean feature artifacts"

    def description(self) -> str:
        """Get the description of the module."""
        return "Clean feature branches or pull requests artifacts"

    def documentation_url(self) -> str:
        """Get the URL to the documentation page of the module."""
        return "https://github.com/camptocamp/github-app-geo-project/wiki/Module-%E2%80%90-Clean"

    def get_github_application_permissions(self) -> module.GitHubApplicationPermissions:
        """Get the GitHub application permissions needed by the module."""
        return module.GitHubApplicationPermissions(
            {
                "contents": "write",
            },
            {"pull_request", "delete"},
        )

    async def get_json_schema(self) -> dict[str, Any]:
        """Get the JSON schema for the module."""
        return cast(
            "dict[str, Any]",
            json.loads(
                await (anyio.Path(__file__).parent / "schema.json").read_text(encoding="utf-8"),
            )
            .get("properties", {})
            .get("clean"),
        )

    def get_actions(
        self,
        context: module.GetActionContext,
    ) -> list[module.Action[_ActionData]]:
        """Get the action related to the module and the event."""
        if context.module_event_name == "pull_request":
            event_data_pull_request = githubkit.webhooks.parse_obj(
                "pull_request",
                context.github_event_data,
            )
            if event_data_pull_request.action == "closed":
                return [
                    module.Action(
                        _ActionData(
                            type="pull_request",
                            names=[
                                str(event_data_pull_request.number),
                                event_data_pull_request.pull_request.head.ref,
                            ],
                        ),
                        priority=module.PRIORITY_CRON,
                    ),
                ]
        if context.module_event_name == "delete":
            event_data_delete = githubkit.webhooks.parse_obj(
                "delete",
                context.github_event_data,
            )
            if event_data_delete.ref_type == "branch":
                return [
                    module.Action(
                        _ActionData(type="branch", names=[event_data_delete.ref]),
                        priority=module.PRIORITY_CRON,
                    ),
                ]
        return []

    async def process(
        self,
        context: module.ProcessContext[configuration.CleanConfiguration, _ActionData],
    ) -> module.ProcessOutput[_ActionData, None]:
        """Process the action."""
        if context.module_event_data.type == "pull_request":
            await self._delete_closed_pull_request_branch_if_bot_only(context)

        if context.module_config.get("docker", True):
            await self._clean_docker(context)
        for git in context.module_config.get("git", []):
            async with _LOCK:
                await self._clean_git(context, git)

        return module.ProcessOutput()

    @staticmethod
    def _is_bot_login(login: str | None) -> bool:
        """Return True when the login is clearly a bot login."""
        return bool(login and login.endswith("[bot]"))

    @classmethod
    def _looks_like_bot_identity(cls, name: str | None, email: str | None) -> bool:
        """Return True when the name or email looks like a bot identity."""
        if name and "[bot]" in name:
            return True

        if not email:
            return False

        if "[bot]" in email:
            return True

        email_lower = email.lower()
        if email_lower.endswith("@users.noreply.github.com"):
            local_part = email_lower.split("@", 1)[0]
            return local_part.endswith("[bot]")

        return False

    @classmethod
    def _is_bot_commit(cls, commit: Any) -> bool:
        """Return True when a commit appears to be authored/committed by a bot."""
        if cls._is_bot_login(commit.author.login if commit.author else None):
            return True
        if cls._is_bot_login(commit.committer.login if commit.committer else None):
            return True

        author = commit.commit.author if commit.commit else None
        if cls._looks_like_bot_identity(
            author.name if author else None,
            author.email if author else None,
        ):
            return True

        committer = commit.commit.committer if commit.commit else None
        return cls._looks_like_bot_identity(
            committer.name if committer else None,
            committer.email if committer else None,
        )

    async def _delete_closed_pull_request_branch_if_bot_only(
        self,
        context: module.ProcessContext[configuration.CleanConfiguration, _ActionData],
    ) -> None:
        """Delete the source branch when a closed non-merged pull request has bot-only commits."""
        event_data_pull_request = githubkit.webhooks.parse_obj(
            "pull_request",
            context.github_event_data,
        )
        if event_data_pull_request.action != "closed":
            return
        if event_data_pull_request.pull_request.merged:
            return

        head_repo = event_data_pull_request.pull_request.head.repo
        base_repo = event_data_pull_request.pull_request.base.repo
        if not head_repo or not base_repo or head_repo.id != base_repo.id:
            return

        branch_name = event_data_pull_request.pull_request.head.ref
        default_branch = context.github_event_data.get("repository", {}).get("default_branch")
        if branch_name == default_branch:
            return

        has_commits = False
        commit: Any
        async for commit in context.github_project.aio_github.paginate(
            context.github_project.aio_github.rest.pulls.async_list_commits,
            owner=context.github_project.owner,
            repo=context.github_project.repository,
            pull_number=event_data_pull_request.pull_request.number,
        ):
            has_commits = True
            if not self._is_bot_commit(commit):
                return

        if not has_commits:
            return

        try:
            await context.github_project.aio_github.rest.git.async_delete_ref(
                owner=context.github_project.owner,
                repo=context.github_project.repository,
                ref=f"heads/{branch_name}",
            )
        except githubkit.exception.RequestFailed as exception:
            if exception.response.status_code not in (404, 422):
                raise

    async def _clean_docker(
        self,
        context: module.ProcessContext[configuration.CleanConfiguration, _ActionData],
    ) -> None:
        """Clean the Docker images on Docker Hub for the branch we delete."""
        try:
            publish_configuration_content = (
                await context.github_project.aio_github.rest.repos.async_get_content(
                    owner=context.github_project.owner,
                    repo=context.github_project.repository,
                    path=".github/publish.yaml",
                )
            ).parsed_data
            if isinstance(
                publish_configuration_content,
                githubkit_schemas.latest.models.ContentFile,
            ) and isinstance(publish_configuration_content.content, str):
                publish_config = cast(
                    "tag_publish.configuration.Configuration",
                    yaml.load(
                        base64.b64decode(publish_configuration_content.content).decode(
                            "utf-8",
                        ),
                        Loader=yaml.SafeLoader,
                    ),
                )
                message = module_utils.HtmlMessage(utils.format_json(publish_config))  # type: ignore[arg-type]
                message.title = "Used publish configuration"
                _LOGGER.info(message)
            else:
                publish_config = {}
        except githubkit.exception.RequestFailed as exception:
            if exception.response.status_code != 404:
                raise
            return

        for name in context.module_event_data.names:
            if context.module_event_data.type == "pull_request":
                transformers = publish_config.get(
                    "transformers",
                    cast(
                        "tag_publish.configuration.Transformers",
                        tag_publish.configuration.TRANSFORMERS_DEFAULT,
                    ),
                )
                pull_match = tag_publish.match(
                    name,
                    tag_publish.compile_re(
                        transformers.get(
                            "pull_request_to_version",
                            cast("tag_publish.configuration.Transform", [{}]),
                        ),
                    ),
                )
                name = tag_publish.get_value(*pull_match)  # noqa: PLW2901

            for repo in (
                publish_config.get("docker", {})
                .get(
                    "repository",
                    cast(
                        "dict[str, tag_publish.configuration.DockerRepository]",
                        tag_publish.configuration.DOCKER_REPOSITORY_DEFAULT,
                    ),
                )
                .values()
            ):
                repo_versions_types = repo.get(
                    "versions_type",
                    tag_publish.configuration.DOCKER_REPOSITORY_VERSIONS_DEFAULT,
                )
                event_versions_types = _VERSIONS_TYPES_BY_EVENT_TYPE.get(
                    context.module_event_data.type,
                    (context.module_event_data.type,),
                )
                if not any(versions_type in repo_versions_types for versions_type in event_versions_types):
                    continue
                host = repo.get("host", "docker.io")
                if host not in ["docker.io", "ghcr.io"]:
                    _LOGGER.warning("Unsupported host %s", host)
                    continue
                for image in publish_config.get("docker", {}).get("images", []):
                    for tag in image.get("tags", []):
                        tag = tag.format(version=name)  # noqa: PLW2901
                        _LOGGER.info("Cleaning %s/%s:%s", host, image["name"], tag)

                        if host == "docker.io":
                            await self._clean_docker_hub_image(image["name"], tag)
                        else:
                            await self._clean_ghcr_image(
                                image["name"],
                                tag,
                                context.github_project,
                            )

    async def _clean_docker_hub_image(self, image: str, tag: str) -> None:
        async with aiohttp.ClientSession() as session:
            username = os.environ["DOCKERHUB_USERNAME"]
            password = os.environ["DOCKERHUB_PASSWORD"]
            async with (
                asyncio.timeout(settings.c2cciutils.timeout.total_seconds()),
                session.post(
                    "https://hub.docker.com/v2/users/login/",
                    headers={"Content-Type": "application/json"},
                    data=json.dumps(
                        {
                            "username": username,
                            "password": password,
                        },
                    ),
                ) as response,
            ):
                token = (await response.json())["token"]

            async with (
                asyncio.timeout(settings.c2cciutils.timeout.total_seconds()),
                session.head(
                    f"https://hub.docker.com/v2/repositories/{image}/tags/{tag}/",
                    headers={"Authorization": "JWT " + token},
                ) as response,
            ):
                if response.status == 404:
                    return
                if not response.ok:
                    _LOGGER.error("Error checking image: docker.io/%s:%s", image, tag)

            async with (
                asyncio.timeout(settings.c2cciutils.timeout.total_seconds()),
                session.delete(
                    f"https://hub.docker.com/v2/repositories/{image}/tags/{tag}/",
                    headers={"Authorization": "JWT " + token},
                ) as response,
            ):
                if not response.ok:
                    _LOGGER.error(
                        "Error on deleting image: docker.io/%s:%s",
                        image,
                        tag,
                    )

    async def _clean_ghcr_image(
        self,
        image: str,
        tag: str,
        github_project: GithubProject,
    ) -> None:
        image_split = image.split("/", 1)
        async with (
            aiohttp.ClientSession() as session,
            session.delete(
                f"https://api.github.com/orgs/{image_split[0]}/packages/container/{image_split[1]}/versions/{tag}",
                headers={
                    "Authorization": "Bearer " + github_project.token,
                    "Accept": "application/vnd.github.v3+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
            ) as response,
        ):
            if not response.ok:
                _LOGGER.error("Error on deleting image: ghcr.io/%s:%s", image, tag)

    async def _clean_git(
        self,
        context: module.ProcessContext[configuration.CleanConfiguration, _ActionData],
        git: configuration.Git,
    ) -> None:
        """Clean the Git repository for the branch we delete."""
        if git.get("on-type", configuration.ON_TYPE_DEFAULT) not in (
            context.module_event_data.type,
            "all",
        ):
            return

        branch = git.get("branch", configuration.BRANCH_DEFAULT)
        folders = [
            git.get("folder", configuration.FOLDER_DEFAULT).format(name=name)
            for name in context.module_event_data.names
        ]

        if not await module_utils.GIT_WORKTREE_CACHE.any_path_exists(
            context.github_project,
            branch,
            folders,
        ):
            _LOGGER.info(
                "The folders %s do not exist in the branch '%s', nothing to do",
                ", ".join(f"'{folder}'" for folder in folders),
                branch,
            )
            return

        _LOGGER.debug("Create worktree for branch: %s", branch)
        async with module_utils.GIT_WORKTREE_CACHE.working_tree(
            context.github_project,
            branch,
        ) as cwd:
            has_changes = False
            for name, folder in zip(context.module_event_data.names, folders, strict=True):
                try:
                    command = ["tree"]
                    tree_proc = await asyncio.create_subprocess_exec(
                        *command,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                        cwd=cwd,
                    )
                    async with asyncio.timeout(settings.clean.timeouts.tree.total_seconds()):
                        stdout, stderr = await tree_proc.communicate()
                        message = module_utils.AnsiProcessMessage.from_async_artifacts(
                            command,
                            tree_proc,
                            stdout,
                            stderr,
                        )
                        message.title = "Repository tree"
                        _LOGGER.debug(message)
                except Exception:  # pylint: disable=broad-exception-caught
                    _LOGGER.exception("Error while running 'tree' command")

                if not await (cwd / folder).exists():
                    _LOGGER.info(
                        "The folder '%s' does not exist in the branch '%s', nothing to do",
                        folder,
                        branch,
                    )
                    continue

                _LOGGER.info(
                    "Cleaning the folder '%s' in the branch '%s'",
                    folder,
                    branch,
                )

                _, success, _ = await module_utils.run_timeout(
                    ["git", "rm", "-r", folder],
                    None,
                    settings.clean.timeouts.git_rm,
                    f"Remove folder '{folder}'",
                    f"Error removing folder '{folder}'",
                    f"Timeout removing folder '{folder}'",
                    cwd,
                )
                if not success:
                    error_message = f"Failed to remove folder '{folder}' in branch '{branch}'"
                    raise CleanError(error_message)
                commit_args = (
                    ["--amend", "--no-edit"]
                    if git.get("amend", configuration.AMEND_DEFAULT)
                    else ["-m", f"Delete {folder} to clean {context.module_event_data.type} {name}"]
                )
                _, success, _ = await module_utils.run_timeout(
                    ["git", "commit", *commit_args],
                    None,
                    settings.clean.timeouts.git_commit,
                    f"Commit removal of '{folder}'",
                    f"Error committing removal of '{folder}'",
                    f"Timeout committing removal of '{folder}'",
                    cwd,
                )
                if not success:
                    error_message = f"Failed to commit removal of '{folder}' in branch '{branch}'"
                    raise CleanError(error_message)
                has_changes = True
            if not has_changes:
                _LOGGER.info(
                    "No folder removed in the branch '%s', skip the push",
                    branch,
                )
                return
            _, success, _ = await module_utils.run_timeout(
                [
                    "git",
                    "push",
                    *(["--force-with-lease"] if git.get("amend", configuration.AMEND_DEFAULT) else []),
                    "origin",
                    f"HEAD:refs/heads/{branch}",
                ],
                None,
                settings.clean.timeouts.git_push,
                f"Push branch '{branch}'",
                f"Error pushing branch '{branch}'",
                f"Timeout pushing branch '{branch}'",
                cwd,
            )
            if not success:
                error_message = f"Failed to push branch '{branch}'"
                raise CleanError(error_message)
