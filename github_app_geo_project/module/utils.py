# Copyright (c) 2026, Camptocamp SA

"""Module utility functions for the modules."""

import asyncio
import datetime as dt
import enum
import html
import html.parser
import logging
import math
import os
import re
import shlex
import shutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, NamedTuple, cast

import anyio
import githubkit.exception
import githubkit_schemas.latest.models
import html_sanitizer
import markdownify
import security_md
import sqlalchemy.ext.asyncio
from ansi2html import Ansi2HTMLConverter
from ansi2html.style import get_styles
from pydantic import BaseModel

from github_app_geo_project import configuration, models, module, utils
from github_app_geo_project.settings import settings

_LOGGER = logging.getLogger(__name__)
WORKING_DIRECTORY_LOCK = asyncio.Lock()

_ANSI_CONVERTER = Ansi2HTMLConverter(linkify=True)
_ANSI_STYLES = get_styles()

_SANITIZER_SETTINGS: dict[str, Any] = {
    "tags": html_sanitizer.sanitizer.DEFAULT_SETTINGS["tags"] | {"span", "div", "pre", "code"},
    # The `style` attribute is not allowed: the UI Content-Security-Policy only allows
    # nonce based `style-src-elem`, and inline style attributes cannot be nonced
    # (they would require the `'unsafe-inline'` source).
    "attributes": {
        "a": (
            "id",
            "href",
            "name",
            "target",
            "title",
            "rel",
            "class",
            "data-bs-toggle",
            "role",
            "aria-expanded",
            "aria-controls",
        ),
        "span": ("id", "class"),
        "p": ("id", "class"),
        "div": ("id", "class"),
        "em": ("id", "class"),
    },
    "separate": html_sanitizer.sanitizer.DEFAULT_SETTINGS["separate"] | {"pre", "code", "span", "div", "em"},
    "empty": {"hr", "br"},
    "keep_typographic_whitespace": True,
    "element_preprocessors": [],
}
_SANITIZER = html_sanitizer.Sanitizer(_SANITIZER_SETTINGS)


def _serialize_renderer_data(data: Any) -> Any:
    """Recursively convert Pydantic BaseModel instances to dicts for JSON serialization."""
    if isinstance(data, BaseModel):
        return data.model_dump()
    if isinstance(data, dict):
        return {key: _serialize_renderer_data(value) for key, value in data.items()}
    if isinstance(data, list):
        return [_serialize_renderer_data(item) for item in data]
    return data


async def add_output(
    context: module.ProcessContext[Any, Any],
    title: str,
    name: str,
    renderer: str,
    status: models.OutputStatus = models.OutputStatus.SUCCESS,
    access_type: models.AccessType = models.AccessType.PULL,
    renderer_data: dict[str, Any] | BaseModel | None = None,
) -> None:
    """Add or update an output in the database."""
    owner = context.github_project.owner if context.github_project else "camptocamp"
    repository = context.github_project.repository if context.github_project else "test"

    result = await context.session.execute(
        sqlalchemy.select(models.Output).where(
            models.Output.owner == owner,
            models.Output.repository == repository,
            models.Output.name == name,
        ),
    )
    serialize_renderer_data = _serialize_renderer_data(renderer_data)
    existing = result.scalar()
    if existing is not None:
        # Use an explicit UPDATE instead of ORM attribute assignments: when nothing
        # changed the dirty tracking emits no UPDATE at all and the `onupdate` of
        # `updated_at` never fires, leaving the timestamp of the last content change
        # instead of the one of the last successful run.
        await context.session.execute(
            sqlalchemy.update(models.Output)
            .where(models.Output.id == existing.id)
            .values(
                title=title,
                status=status,
                access_type=access_type,
                renderer=renderer,
                renderer_data=serialize_renderer_data,
                job_id=context.job_id,
                updated_at=sqlalchemy.func.now(),
            ),
        )
        await context.session.commit()
        await context.session.refresh(existing)
        return

    output = models.Output(
        title=title,
        status=status,
        owner=owner,
        repository=repository,
        access_type=access_type,
        name=name,
        renderer=renderer,
        renderer_data=serialize_renderer_data,
        job_id=context.job_id,
    )
    context.session.add(output)
    await context.session.commit()


class DashboardIssueItem:
    """The item of the dashboard issue."""

    title: str
    comment: str = ""
    checked: bool | None = None

    def __init__(
        self,
        title: str,
        comment: str = "",
        checked: bool | None = None,
    ) -> None:
        """Initialize the dashboard issue item."""
        self.title = title
        self.comment = comment
        self.checked = checked


DashboardIssueRaw = list[DashboardIssueItem | str]

_CHECK_RE = re.compile(r"- \[([ x])\] (.*)")
_COMMENT_RE = re.compile(r"^(.*)<!--(.*)-->(.*)$")
_PULL_REQUEST_ISSUE_TITLE_PREFIX = "Pull request "
_PULL_REQUEST_REFERENCE_RE = re.compile(r"(?m)^See:\s*#(\d+)\s*$")
_COMMAND_CREDENTIAL_RE = re.compile(r"(https?://[^/@\s:]+:)([^@\s/]+)(@)")
_X_ACCESS_TOKEN_RE = re.compile(r"(x-access-token:)([0-9a-zA-Z_.-]+)")
_GITHUB_TOKEN_RE = re.compile(r"\b(ghs|ghp|github_pat)_[0-9a-zA-Z_]+\b")


def _sanitize_command_argument(argument: str) -> str:
    sanitized = _X_ACCESS_TOKEN_RE.sub(r"\1***", argument)
    sanitized = _COMMAND_CREDENTIAL_RE.sub(r"\1***\3", sanitized)
    return _GITHUB_TOKEN_RE.sub(r"\1_***", sanitized)


def _sanitize_command_arguments(command: list[str]) -> list[str]:
    return [_sanitize_command_argument(str(argument)) for argument in command]


def _sanitize_command_env(env: dict[str, str] | None) -> dict[str, str]:
    if not env:
        return {}
    result = {}
    for name, value in env.items():
        # Skip the variables that are identical to the system ones: they are inherited
        # unchanged and only add noise to the logs, keep just the added/overridden ones.
        if os.environ.get(name) == value:
            continue
        name_split = name.upper().split("_")
        if "TOKEN" in name_split or "KEY" in name_split or "SECRET" in name_split:
            result[name] = "***"
        else:
            result[name] = value
    return result


def _sanitize_command_for_log(command: list[str]) -> str:
    return shlex.join(_sanitize_command_arguments(command))


def parse_dashboard_issue(issue_data: str) -> DashboardIssueRaw:
    """Parse the dashboard issue."""
    result: DashboardIssueRaw = []
    lines = issue_data.split("\n")
    last_is_check = False
    for line in lines:
        line = line.strip()  # noqa: PLW2901
        check_match = _CHECK_RE.match(line)
        if check_match is not None:
            checked = check_match.group(1) == "x"
            text = check_match.group(2).strip()
            comment_match = _COMMENT_RE.match(text)
            title = text
            comment = ""
            if comment_match is not None:
                comment = "" if comment_match is None else comment_match.group(2).strip()
                title = f"{comment_match.group(1).strip()} {comment_match.group(3).strip()}".strip()
            result.append(DashboardIssueItem(title, comment, checked))
            last_is_check = True
        else:
            if not last_is_check or line:
                result.append(line)
            last_is_check = False
    return result


def format_dashboard_issue(issue: DashboardIssueRaw) -> str:
    """Format the dashboard issue."""
    result = []
    last_is_check = False
    for item in issue:
        if isinstance(item, DashboardIssueItem):
            checked = "x" if item.checked else " "
            assert "\n" not in item.comment
            comment = f"<!-- {item.comment} --> " if item.comment else ""
            result.append(f"- [{checked}] {comment}{item.title}")
            last_is_check = True
        else:
            if last_is_check:
                result.append("")
                last_is_check = False
            result.append(item)
    return "\n".join(result)


class DashboardIssue:
    """Used to interact with dashboard issue checks."""

    issue: DashboardIssueRaw

    def __init__(self, data: str) -> None:
        """Initialize the dashboard issue."""
        self.issue = parse_dashboard_issue(data)

    def is_checked(self, name: str) -> bool | None:
        """Check if the check is checked."""
        for item in self.issue:
            if isinstance(item, DashboardIssueItem) and item.comment == name:
                return item.checked
        return None

    def get_title(self, name: str) -> str | None:
        """Get the title."""
        for item in self.issue:
            if isinstance(item, DashboardIssueItem) and item.comment == name:
                return item.title
        return None

    def set_check(self, name: str, checked: bool, title: str | None = None) -> bool:
        """Set the check."""
        for item in self.issue:
            if isinstance(item, DashboardIssueItem) and item.comment == name:
                item.checked = checked
                if title is not None:
                    item.title = title
                return True
        return False

    def set_title(self, name: str, title: str) -> bool:
        """Set the title."""
        for item in self.issue:
            if isinstance(item, DashboardIssueItem) and item.comment == name:
                item.title = title
                return True
        return False

    def add_check(self, name: str, title: str, checked: bool) -> None:
        """Add a check."""
        index = len(self.issue) - 1
        for issue in self.issue:
            if isinstance(issue, DashboardIssueItem) and issue.comment == name:
                return

        # Insert the check after the last check
        while index >= 0 and isinstance(self.issue[index], str):
            index -= 1
        if index < 0:
            self.issue.append(DashboardIssueItem(title, name, checked))
        else:
            self.issue.insert(index + 1, DashboardIssueItem(title, name, checked))

    def remove_check(self, name: str) -> None:
        """Remove a check."""
        for index, issue in enumerate(self.issue):
            if isinstance(issue, DashboardIssueItem) and issue.comment == name:
                self.issue.pop(index)
                return

    def to_string(self) -> str:
        """Get the issue data."""
        return format_dashboard_issue(self.issue)

    def __str__(self) -> str:
        """Get the string representation."""
        return self.to_string()


class Message:
    """Represent a message with an optional title."""

    title: str

    def to_html(self, style: str = "h3") -> str:
        """Convert the message to HTML."""
        raise NotImplementedError

    def to_markdown(self, summary: bool = False) -> str:
        """Convert the message to markdown."""
        raise NotImplementedError

    def to_plain_text(self) -> str:
        """Convert the message to plain text."""
        raise NotImplementedError

    @property
    def css_style(self) -> str | None:
        """The CSS style used to render this message."""
        return None


_suffix = 0  # pylint: disable=invalid-name

_BOLD_RE = re.compile(r'<span style="font-weight: bold(;[^"]*)?">([^<]*)</span>')
_ITALIC_RE = re.compile(r'<span style="font-style: italic(;[^"]*)?">([^<]*)</span>')


def html_to_markdown(html: str) -> str:
    """Convert HTML to markdown."""
    html = _BOLD_RE.sub(r"<b>\2</b>", html)
    html = _ITALIC_RE.sub(r"<i>\2</i>", html)
    return markdownify.markdownify(html)


class _PlainTextHTMLParser(html.parser.HTMLParser):
    """HTML parser that extracts the text content, replacing block tags with new lines."""

    def __init__(self) -> None:
        """Initialize the parser."""
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, _attrs: list[tuple[str, str | None]]) -> None:
        """Handle a start tag."""
        if tag in ("script", "style"):
            self._skip_depth += 1
        elif tag in ("br", "p"):
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        """Handle an end tag."""
        if tag in ("script", "style") and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        """Handle text data."""
        if self._skip_depth == 0:
            self.parts.append(data)


def _html_to_text(html_content: str) -> str:
    """Convert HTML to plain text in linear time."""
    parser = _PlainTextHTMLParser()
    parser.feed(html_content)
    parser.close()
    return "".join(parser.parts)


def _truncate_message_content(content: str, max_size: int) -> str:
    """Truncate a message content to a maximum size, adding a marker when truncated."""
    if len(content) <= max_size:
        return content
    return f"{content[:max_size]}\n... truncated (original size: {len(content)} characters)"


class HtmlMessage(Message):
    """Utility class to convert HTML messages to HTML/markdown."""

    def __init__(self, html: str, title: str = "", css: str | None = None) -> None:
        """Initialize the ANSI message."""
        self.html = html
        self.css = css
        self.title = title
        self._plain_text: str | None = None
        self._html_cache: dict[tuple[str, str], str] = {}

    @staticmethod
    def _collapse_html(content: str, title: str, suffix: int) -> str:
        """Wrap content in a collapse container."""
        return "".join(
            [
                '<div class="collapse-container">',
                '<p class="d-inline-flex gap-1">',
                "<a",
                '  class=""',
                '  data-bs-toggle="collapse"',
                f'  href="#element{suffix}"',
                '  role="button"',
                '  aria-expanded="false"',
                f'  aria-controls="element{suffix}">',
                '<em class="col-up bi bi-chevron-right">&nbsp;</em>',
                '<em class="col-down bi bi-chevron-down">&nbsp;</em>',
                title,
                "</a>",
                "</p>",
                f'<div class="collapse" id="element{suffix}">',
                content,
                "</div>",
                "</div>",
            ],
        )

    def _get_escaped_fallback_html(self, style: str = "h3", collapse_suffix: int | None = None) -> str:
        """Get a safe escaped fallback HTML representation."""
        global _suffix  # noqa: PLW0603

        escaped_html = html.escape(
            _truncate_message_content(
                self.html.replace("{pre}", "").replace("{post}", ""),
                settings.log_message_max_size,
            )
        )
        escaped_title = html.escape(self.title)

        body = f"<pre>{escaped_html}</pre>"
        if style == "collapse" and self.title:
            if collapse_suffix is None:
                _suffix += 1
                collapse_suffix = _suffix
            return self._collapse_html(body, escaped_title, collapse_suffix)

        if self.title and style != "no-title":
            return "\n".join([f"<{style}>{escaped_title}</{style}>", body])

        return body

    def to_html(self, style: str = "h3") -> str:
        """Convert the ANSI message to HTML, the result is cached by style and title."""
        cache_key = (style, self.title)
        if cache_key not in self._html_cache:
            self._html_cache[cache_key] = self._to_html(style)
        return self._html_cache[cache_key]

    def _to_html(self, style: str = "h3") -> str:
        """Convert the ANSI message to HTML."""
        global _suffix  # noqa: PLW0603
        collapse_suffix: int | None = None

        # interpret template parameters
        html = _truncate_message_content(
            self.html.replace(
                "{pre}",
                "<pre>" if style != "collapse" else "",
            ).replace(
                "{post}",
                "</pre>" if style != "collapse" else "",
            ),
            settings.log_message_max_size,
        )
        if self.title and style != "no-title":
            if style == "collapse":
                _suffix += 1
                collapse_suffix = _suffix
                html = self._collapse_html(html, self.title, collapse_suffix)
            else:
                html = "\n".join([f"<{style}>{self.title}</{style}>", html])

        try:
            return cast("str", _SANITIZER.sanitize(html))
        except ValueError as exception:
            _LOGGER.warning(
                "Failed to sanitize HTML message, using escaped fallback: %s",
                exception,
            )
            return self._get_escaped_fallback_html(style, collapse_suffix)

    def to_markdown(self, summary: bool = False) -> str:
        """Convert the ANSI message to markdown."""
        markdown = html_to_markdown(self.html)
        if summary:
            markdown = markdown.split("\n", 1)[0]

        if self.title and not summary:
            markdown = "\n".join(
                [
                    "<details>",
                    f"<summary>{self.title}</summary>",
                    markdown,
                    "</details>",
                ],
            )
        elif self.title:
            markdown = f"#### {self.title}\n{markdown}"
        return markdown

    @property
    def css_style(self) -> str | None:
        """The CSS style used to render this message."""
        return self.css

    def __str__(self) -> str:
        """Get the string representation."""
        return self.to_plain_text()

    def __repr__(self) -> str:
        """Get the string representation."""
        return self.to_plain_text()

    def to_plain_text(self) -> str:
        """Get the plain text message, the result is cached."""
        if self._plain_text is None:
            self._plain_text = self._to_plain_text()
        return self._plain_text

    def _to_plain_text(self) -> str:
        """Get the plain text message."""
        message = _html_to_text(
            _truncate_message_content(self.html, settings.log_message_max_size),
        ).strip()

        if self.title:
            return f"{self.title}\n{message}"
        return message


def _to_html_css(ansi_message_str: str) -> tuple[str, str]:
    html = _ANSI_CONVERTER.convert(ansi_message_str.strip(), full=False)

    attrs = _ANSI_CONVERTER.prepare(ansi_message_str.strip())
    backgrounds = _ANSI_STYLES[:5]
    used_styles = filter(lambda e: e.klass.lstrip(".") in attrs["styles"], _ANSI_STYLES)
    css = "\n".join(list(map(str, backgrounds + list(used_styles))))

    return html, css


class AnsiMessage(HtmlMessage):
    """Convert ANSI messages to HTML/markdown."""

    def __init__(
        self,
        ansi_message_str: str,
        title: str = "",
        _is_html: bool = False,
        css: str | None = None,
    ) -> None:
        """Initialize the ANSI message."""
        html = ansi_message_str
        if not _is_html:
            html, css = _to_html_css(ansi_message_str.strip())
            self.raw_html = html

        super().__init__(html, title, css)

    def to_markdown(self, summary: bool = False) -> str:
        """Convert the ANSI message to markdown."""
        if summary and self.title:
            return f"<details><summary>{self.title}</summary>{html_to_markdown(self.raw_html)}</details>"
        return html_to_markdown(self.raw_html)

    def _to_plain_text(self) -> str:
        """Get the process message."""
        return _truncate_message_content(self.to_markdown(), settings.log_message_max_size)


class AnsiProcessMessage(AnsiMessage):
    """Represent a message from a subprocess."""

    def __init__(
        self,
        args: list[str],
        returncode: int | None,
        stdout: str | bytes,
        stderr: str | bytes,
        error: str | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        """Initialize the process message."""
        self.args = _sanitize_command_arguments(args)
        self.env = _sanitize_command_env(env)

        self.returncode = returncode
        if isinstance(stdout, bytes):
            try:
                stdout = stdout.decode()
            except UnicodeDecodeError:
                stdout = "- binary data -"
        self.stdout, stdout_css = _to_html_css(stdout or "")

        if isinstance(stderr, bytes):
            try:
                stderr = stderr.decode()
            except UnicodeDecodeError:
                stderr = "- binary data -"
        # The raw stderr text, before the ANSI to HTML conversion.
        self.plain_stderr = stderr
        self.stderr, stderr_css = _to_html_css(stderr or "")

        message = [f"Command: {shlex.join(self.args)}"]
        if self.env:
            message.append("Environment variable:")
            for name, value in self.env.items():
                message.append(f"  {name}: {value}")
        if error:
            message.append(f"Error: {error}")
        if returncode is not None:
            message.append(f"Return code: {returncode}")
        if self.stdout.strip():
            message.append("Output:")
            message.append(f"{{pre}}{self.stdout}{{post}}")
        if self.stderr.strip():
            message.append("Error:")
            message.append(f"{{pre}}{self.stderr}{{post}}")

        super().__init__(
            "".join([f"<p>{line}</p>" for line in message]),
            _is_html=True,
            css=utils.merge_css_blocks((stdout_css, stderr_css)),
        )

    def to_markdown(self, summary: bool = False) -> str:
        """Convert the process message to markdown."""
        return "\n".join(
            (
                [
                    "<details>",
                    f"<summary>{self.title}</summary>",
                    f"Command: {shlex.join(self.args)}",
                    *(
                        ["Environment variables:", *[f"{name}: {value}" for name, value in self.env.items()]]
                        if self.env
                        else []
                    ),
                    f"Return code: {self.returncode}",
                    *(
                        [
                            "",
                            "Output:",
                            "```",
                            html_to_markdown(self.stdout.strip()),
                            "```",
                        ]
                        if self.stdout.strip()
                        else []
                    ),
                    *(
                        [
                            "",
                            "Error:",
                            "```",
                            html_to_markdown(self.stderr.strip()),
                            "```",
                        ]
                        if self.stderr.strip()
                        else []
                    ),
                    "</details>",
                ]
                if summary and self.title
                else [
                    *([f"#### {self.title}"] if self.title else []),
                    f"Command: {shlex.join(self.args)}",
                    *(
                        ["Environment variables:", *[f"{name}: {value}" for name, value in self.env.items()]]
                        if self.env
                        else []
                    ),
                    f"Return code: {self.returncode}",
                    *(
                        [
                            "",
                            "Output:",
                            "```",
                            html_to_markdown(self.stdout.strip()),
                            "```",
                        ]
                        if self.stdout.strip()
                        else []
                    ),
                    *(
                        [
                            "",
                            "Error:",
                            "```",
                            html_to_markdown(self.stderr.strip()),
                            "```",
                        ]
                        if self.stderr.strip()
                        else []
                    ),
                ]
            ),
        )

    @staticmethod
    def from_async_artifacts(
        command: list[str],
        proc: asyncio.subprocess.Process,  # pylint: disable=no-member
        stdout: bytes | None,
        stderr: bytes | None,
        env: dict[str, str] | None = None,
    ) -> "AnsiProcessMessage":
        """Create an AnsiProcessMessage from async artifacts."""
        return AnsiProcessMessage(
            command,
            -999 if proc.returncode is None else proc.returncode,
            "" if stdout is None else stdout.decode(),
            "" if stderr is None else stderr.decode(),
            env=env,
        )


async def get_cwd() -> anyio.Path | None:
    """
    Get the current working directory.

    Did not raise an exception if it does not exist, return None instead.
    """
    try:
        return await anyio.Path.cwd()
    except FileNotFoundError:
        return None


async def run_timeout(
    command: list[str],
    env: dict[str, str] | None,
    timeout: dt.timedelta | int,  # noqa: ASYNC109
    success_message: str,
    error_message: str,
    timeout_message: str,
    cwd: anyio.Path,
    error: bool = True,
) -> tuple[str | None, bool, Message | None]:
    """
    Run a command with a timeout.

    Arguments:
    ---------
    command: The command to run
    env: The environment variables
    timeout: The timeout
    success_message: The message on success
    error_message: The message on error
    timeout_message: The message on timeout
    cwd: The working directory
    error: Set to false to don't get error log (silent mode)

    Return:
    ------
    The standard output, the success, the logged message
    """
    timeout_seconds = timeout.total_seconds() if isinstance(timeout, dt.timedelta) else timeout
    sanitized_command = _sanitize_command_for_log(command)
    log_message = "Run command: %s"
    args: list[Any] = [sanitized_command]
    if cwd:
        log_message += ", in %s"
        args.append(cwd)
    if timeout:
        log_message += ", timeout %ds"
        args.append(int(timeout_seconds))
    _LOGGER.info(log_message, *args)
    async_proc = None
    start = dt.datetime.now(dt.UTC)
    try:
        async with asyncio.timeout(timeout_seconds):
            try:
                async_proc = await asyncio.create_subprocess_exec(
                    *command,
                    cwd=cwd,
                    env=env,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, stderr = await async_proc.communicate()
            finally:
                _LOGGER.debug("Command %s finished", sanitized_command)
            assert async_proc.returncode is not None
            message: Message = AnsiProcessMessage.from_async_artifacts(
                command,
                async_proc,
                stdout,
                stderr,
                env=env,
            )
            success = async_proc.returncode == 0
            if success:
                message.title = f"{success_message}, in {dt.datetime.now(dt.UTC) - start}s."
                _LOGGER.info(message)
            else:
                message.title = f"{error_message}, in {dt.datetime.now(dt.UTC) - start}s."
                _LOGGER.warning(message)
            return stdout.decode(), success, message
    except FileNotFoundError as exception:
        if error:
            _LOGGER.exception("%s not found: %s", command[0], exception)  # noqa: TRY401
        else:
            _LOGGER.warning("%s not found", command[0])
        cmd = ["find", "/", "-name", command[0]]
        proc = await asyncio.create_subprocess_exec(  # pylint: disable=subprocess-run-check
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
        )
        async with asyncio.timeout(settings.utils.timeouts.find_command.total_seconds()):
            stdout, stderr = await proc.communicate()
        message = AnsiProcessMessage.from_async_artifacts(cmd, proc, stdout, stderr, env=env)
        message.title = f"Find {command[0]}"
        _LOGGER.debug(message)
        return None, False, message
    except TimeoutError as exception:
        if async_proc:
            try:
                async_proc.kill()
            except ProcessLookupError:
                pass
            message = AnsiProcessMessage(
                command,
                None,
                ("" if async_proc.stdout is None else (await async_proc.stdout.read()).decode()),
                ("" if async_proc.stderr is None else (await async_proc.stderr.read()).decode()),
                error=str(exception),
                env=env,
            )
            message.title = timeout_message
            _LOGGER.warning(message)
            return None, False, message
        if error:
            _LOGGER.exception(
                "TimeoutError for %s: %s",
                command[0],
                exception,  # noqa: TRY401
            )
        else:
            _LOGGER.warning("TimeoutError for %s", command[0])
        return None, False, AnsiProcessMessage(command, None, "", "", str(exception), env=env)


async def has_changes(cwd: anyio.Path, include_un_followed: bool = False) -> bool:
    """Check if there are changes."""
    if include_un_followed:
        stdout, _, _ = await run_timeout(
            ["git", "status", "--porcelain"],
            None,
            settings.utils.timeouts.git_status,
            "Git status",
            "Error getting git status",
            "Timeout getting git status",
            cwd,
        )
        return bool(stdout)
    _, success, _ = await run_timeout(
        ["git", "diff", "--exit-code"],
        None,
        settings.utils.timeouts.git_diff,
        "Git diff",
        "Error running git diff",
        "Timeout running git diff",
        cwd,
    )
    return not success


async def create_commit(message: str, cwd: anyio.Path) -> bool:
    """Do a commit."""
    _, success, _ = await run_timeout(
        ["git", "add", "--all"],
        None,
        settings.utils.timeouts.git_add,
        "Add files to commit",
        "Error adding files to commit",
        "Timeout adding files to commit",
        cwd,
    )
    if not success:
        return False
    _, success, _ = await run_timeout(
        [
            "git",
            "commit",
            f"--message={message}",
        ],
        None,
        settings.utils.timeouts.git_commit,
        "Commit",
        "Error committing files",
        "Timeout committing files",
        cwd,
    )
    return success


class PullRequestStatus(enum.Enum):
    """The status of a pull request creation or update."""

    CREATED = "created"
    """A new pull request has been created."""
    UPDATED = "updated"
    """An existing, not stale, pull request has been found and updated."""
    STALE = "stale"
    """The pull request is open for too long, this is a voluntary failure to raise attention."""
    NO_CHANGES = "no-changes"
    """All the changes have been reverted by the pre-commit hooks, there is nothing to commit."""
    ERROR = "error"
    """An error occurred, like a push failure."""


class PullRequestResult(NamedTuple):
    """The result of `create_pull_request`."""

    status: PullRequestStatus
    pull_request: githubkit_schemas.latest.models.PullRequest | None = None
    message: str | None = None
    """The reason of a `STALE` status, as markdown with a link to the pull request."""

    @property
    def success(self) -> bool:
        """Tell if the pull request creation or update should be considered successful."""
        return self.status in (
            PullRequestStatus.CREATED,
            PullRequestStatus.UPDATED,
            PullRequestStatus.NO_CHANGES,
        )


async def create_pull_request(
    branch: str,
    new_branch: str,
    message: str,
    body: str,
    github_project: configuration.GithubProject,
    cwd: anyio.Path,
    auto_merge: bool = True,
) -> PullRequestResult:
    """Create a pull request."""
    _, success, _ = await run_timeout(
        ["git", "push", "--force-with-lease", "origin", f"HEAD:refs/heads/{new_branch}"],
        None,
        60,
        "Push branch",
        "Error pushing branch",
        "Timeout pushing branch",
        cwd,
    )
    if not success:
        return PullRequestResult(PullRequestStatus.ERROR)
    pull_requests = (
        await github_project.aio_github.rest.pulls.async_list(
            owner=github_project.owner,
            repo=github_project.repository,
            state="open",
            head=f"{github_project.owner}:{new_branch}",
        )
    ).parsed_data
    if pull_requests:
        assert pull_requests is not None
        pull_request = pull_requests[0]
        _LOGGER.debug(
            "Found pull request #%s (%s - %s)",
            pull_request.number,
            pull_request.created_at,
            pull_request.head.ref,
        )
        # Update the title and the body if needed
        if pull_request.title != message or pull_request.body != body:
            await github_project.aio_github.rest.pulls.async_update(
                owner=github_project.owner,
                repo=github_project.repository,
                pull_number=pull_request.number,
                title=message,
                body=body,
            )
        # Create an issue if the pull request is open for 5 days
        if pull_request.created_at < dt.datetime.now(
            tz=dt.UTC,
        ) - dt.timedelta(days=5):
            nb_days = (dt.datetime.now(tz=dt.UTC) - pull_request.created_at).days
            _LOGGER.warning("Pull request #%s is open for %d days", pull_request.number, nb_days)
            stale_message = (
                f"Pull request [#{pull_request.number}]({pull_request.html_url}) is open for {nb_days} days"
            )
            title_start = f"Pull request {message} is open for "
            title = f"{title_start}{nb_days} days"
            issue_body = f"See: #{pull_request.number}"
            found = False
            issues = (
                await github_project.aio_github.rest.issues.async_list_for_repo(
                    owner=github_project.owner,
                    repo=github_project.repository,
                    creator=f"{github_project.application.slug}[bot]",
                    state="open",
                )
            ).parsed_data
            if issues:
                assert issues is not None
                for issue in issues:
                    if issue.title.startswith(title_start):
                        found = True
                        if issue_body != issue.body:
                            await github_project.aio_github.rest.issues.async_update(
                                owner=github_project.owner,
                                repo=github_project.repository,
                                issue_number=issue.number,
                                body=issue_body,
                                title=title,
                            )
                        elif issue.title != title:
                            await github_project.aio_github.rest.issues.async_update(
                                owner=github_project.owner,
                                repo=github_project.repository,
                                issue_number=issue.number,
                                title=title,
                            )
            if not found:
                await github_project.aio_github.rest.issues.async_create(
                    owner=github_project.owner,
                    repo=github_project.repository,
                    title=title,
                    body=issue_body,
                )
            return PullRequestResult(PullRequestStatus.STALE, pull_request, stale_message)
    else:
        created_pull_request = await github_project.aio_github.rest.pulls.async_create(
            owner=github_project.owner,
            repo=github_project.repository,
            data={
                "title": message,
                "body": body,
                "head": new_branch,
                "base": branch,
            },
        )
        if auto_merge:
            await auto_merge_pull_request(github_project, created_pull_request.parsed_data)
        return PullRequestResult(PullRequestStatus.CREATED, created_pull_request.parsed_data)
    return PullRequestResult(PullRequestStatus.UPDATED, pull_request)


async def auto_merge_pull_request(
    github_project: configuration.GithubProject,
    pull_request: githubkit_schemas.latest.models.PullRequest,
) -> None:
    """Enable the automerge of a pull request."""
    exception: Exception | None = None
    for n in range(10):
        try:
            if n != 0:
                await asyncio.sleep(math.pow(n, 2))
            await github_project.aio_github.graphql.arequest(
                """
                mutation EnableAutoMerge($pullRequestId: ID!) {
                    enablePullRequestAutoMerge(input: {pullRequestId: $pullRequestId, mergeMethod: MERGE}) {
                        clientMutationId
                    }
                }
                """,
                variables={"pullRequestId": pull_request.node_id},
            )
        except githubkit.exception.RequestFailed as request_exception:
            if request_exception.response.status_code == 400:
                continue
            raise
        else:
            return
    if exception is not None:
        raise exception


_PYENV_INSTALL_LOCKS: dict[str, asyncio.Lock] = {}


def get_pyenv_root() -> Path:
    """Get the pyenv root directory, same resolution as pyenv itself."""
    return Path(os.environ.get("PYENV_ROOT") or Path.home() / ".pyenv")


async def pyenv_python_installed(python_version: str) -> bool:
    """Check if a Python version is installed with pyenv."""
    versions_path = anyio.Path(get_pyenv_root() / "versions")
    return bool([path async for path in versions_path.glob(f"{python_version}*")])


async def ensure_pyenv_python(python_version: str) -> None:
    """Install a Python version with pyenv if not already installed."""
    if await pyenv_python_installed(python_version):
        return
    # The lock creation is safe: asyncio is single-threaded and setdefault doesn't await.
    lock = _PYENV_INSTALL_LOCKS.setdefault(python_version, asyncio.Lock())
    async with lock:
        # Double check, another task may have installed the version while waiting for the lock.
        if await pyenv_python_installed(python_version):
            return
        await run_timeout(
            ["pyenv", "install", python_version],
            None,
            settings.utils.timeouts.pyenv_install,
            f"Install the Python version {python_version} with pyenv",
            f"Error while installing the Python version {python_version} with pyenv",
            f"Timeout while installing the Python version {python_version} with pyenv",
            anyio.Path(get_pyenv_root()),
        )


async def create_commit_pull_request(
    branch: str,
    new_branch: str,
    message: str,
    body: str,
    project: configuration.GithubProject,
    cwd: anyio.Path,
    enable_prek: bool = True,
    skip_prek_hooks: list[str] | None = None,
    auto_merge: bool = True,
) -> PullRequestResult:
    """Do a commit, then create a pull request."""
    skip_prek_hooks = skip_prek_hooks or []
    if enable_prek and await (cwd / ".pre-commit-config.yaml").exists():
        # If the .python-version file exists, we activate pyenv in the subprocess
        env = dict(os.environ)
        python_version_file = cwd / ".python-version"
        if await python_version_file.exists():
            async with await python_version_file.open("r", encoding="utf-8") as file:
                python_version = (await file.readline()).strip()
            # Only a plain version like `3.13` or `3.13.1` can be installed on demand,
            # a pyenv virtualenv name requires its base version to be created first.
            if re.match(r"^\d+\.\d+(\.\d+)?$", python_version):
                await ensure_pyenv_python(python_version)
            pyenv_root = get_pyenv_root()
            env["PATH"] = f"{Path(pyenv_root) / 'shims'!s}:{Path(pyenv_root) / 'bin'!s}:{env['PATH']}"
        env["SKIP"] = ",".join(skip_prek_hooks)
        await run_timeout(
            ["prek", "run", "--all-files", "--show-diff-on-failure", "--config=.pre-commit-config.yaml"],
            env,
            settings.utils.timeouts.prek_run,
            "Run prek",
            "Error running prek",
            "Timeout running prek",
            cwd,
        )
    # The hooks can revert all the changes to the committed state, for example when the
    # modification was only a formatting difference normalized back by prettier, in that
    # case there is nothing to commit and this is not an error.
    stdout, status_success, _ = await run_timeout(
        ["git", "status", "--porcelain"],
        None,
        settings.utils.timeouts.git_status,
        "Get the status after the hooks",
        "Error getting the status after the hooks",
        "Timeout getting the status after the hooks",
        cwd,
    )
    if status_success and not (stdout or "").strip():
        _LOGGER.info("No changes left after the pre-commit hooks, nothing to commit")
        return PullRequestResult(PullRequestStatus.NO_CHANGES)
    # Print the changes to be committed
    await run_timeout(
        ["git", "diff"],
        None,
        settings.utils.timeouts.git_diff_print,
        "Changes to be committed",
        "Error printing changes to be committed",
        "Timeout printing changes to be committed",
        cwd,
    )

    if not await create_commit(message, cwd):
        _LOGGER.debug("No changes to commit")
        return PullRequestResult(PullRequestStatus.ERROR)
    return await create_pull_request(branch, new_branch, message, body, project, cwd, auto_merge=auto_merge)


async def close_pull_request_issues(
    new_branch: str,
    message: str,
    github_project: configuration.GithubProject,
) -> None:
    """
    Close the pull request, issue and delete the branch.

    The 'Pull request is open for 5 days' issue.
    """
    pull_requests = (
        await github_project.aio_github.rest.pulls.async_list(
            owner=github_project.owner,
            repo=github_project.repository,
            state="open",
            head=f"{github_project.owner}:{new_branch}",
        )
    ).parsed_data
    for pull_request in pull_requests:  # type: ignore[attr-defined]
        await github_project.aio_github.rest.pulls.async_update(
            owner=github_project.owner,
            repo=github_project.repository,
            pull_number=pull_request.number,
            state="closed",
        )

    try:
        await github_project.aio_github.rest.git.async_delete_ref(
            owner=github_project.owner,
            repo=github_project.repository,
            ref=new_branch,
        )
    except githubkit.exception.RequestFailed as exception:
        # The branch can already be deleted, e.g. by GitHub after the pull request merge,
        # or when the pull request was manually closed and the branch removed.
        if exception.response.status_code not in (404, 422):
            raise

    title_start = f"Pull request {message} is open for "
    issue: githubkit_schemas.latest.models.Issue
    async for issue in github_project.aio_github.paginate(
        github_project.aio_github.rest.issues.async_list_for_repo,
        owner=github_project.owner,
        repo=github_project.repository,
        state="open",
        creator=f"{github_project.application.slug}[bot]",
    ):
        if issue.title.startswith(title_start):
            await github_project.aio_github.rest.issues.async_update(
                owner=github_project.owner,
                repo=github_project.repository,
                issue_number=issue.number,
                state="closed",
            )


async def close_pull_request_related_issues(
    github_project: configuration.GithubProject,
    pull_request_number: int,
    pull_request_title: str | None = None,
) -> None:
    """Close all warning issues related to a pull request."""
    title_start = (
        f"{_PULL_REQUEST_ISSUE_TITLE_PREFIX}{pull_request_title} is open for "
        if pull_request_title is not None
        else None
    )
    issue: githubkit_schemas.latest.models.Issue
    async for issue in github_project.aio_github.paginate(
        github_project.aio_github.rest.issues.async_list_for_repo,
        owner=github_project.owner,
        repo=github_project.repository,
        state="open",
        creator=f"{github_project.application.slug}[bot]",
    ):
        if not issue.title.startswith(_PULL_REQUEST_ISSUE_TITLE_PREFIX):
            continue

        body: str = issue.body or ""
        references = {int(match.group(1)) for match in _PULL_REQUEST_REFERENCE_RE.finditer(body)}
        if pull_request_number in references or (
            title_start is not None and issue.title.startswith(title_start)
        ):
            await github_project.aio_github.rest.issues.async_update(
                owner=github_project.owner,
                repo=github_project.repository,
                issue_number=issue.number,
                state="closed",
            )


_SSH_LOCK = asyncio.Lock()


class GitWorktreeCache:
    """Cache for Git repositories using worktrees.

    Maintains a cache of Git repositories with worktrees, allowing efficient
    access to different branches without cloning the full repository each time.
    """

    def __init__(self, cache_dir: anyio.Path | None = None) -> None:
        """Initialize the GitWorktreeCache.

        Arguments:
        ---------
        cache_dir: The directory where the cache will be stored.
            Defaults to ~/.cache/ghci/git/
        """
        self._cache_dir: anyio.Path | None = cache_dir
        self._locks: dict[str, asyncio.Lock] = {}
        self._locks_lock = asyncio.Lock()
        self._branch_locks: dict[str, asyncio.Lock] = {}
        self._branch_locks_lock = asyncio.Lock()

    async def _get_cache_dir(self) -> anyio.Path:
        """Get the cache directory, initializing it lazily if needed."""
        if self._cache_dir is None:
            self._cache_dir = await anyio.Path.home() / ".cache" / "ghci" / "git"
        return self._cache_dir

    async def _get_lock(self, key: str) -> asyncio.Lock:
        """Get the lock for a repository."""
        async with self._locks_lock:
            if key not in self._locks:
                self._locks[key] = asyncio.Lock()
            return self._locks[key]

    async def _get_branch_lock(self, key: str) -> asyncio.Lock:
        """Get the lock for a repository branch."""
        async with self._branch_locks_lock:
            if key not in self._branch_locks:
                self._branch_locks[key] = asyncio.Lock()
            return self._branch_locks[key]

    async def _set_user_config(
        self, repo_path: anyio.Path, github_project: configuration.GithubProject
    ) -> None:
        """Set the git user configuration for the bot in the repository."""
        user = (
            await github_project.aio_github.rest.users.async_get_by_username(
                github_project.application.slug + "[bot]",
            )
        ).parsed_data
        for config in [
            ["user.email", f"{user.id}+{user.login}@users.noreply.github.com"],
            ["user.name", user.login],
            ["gpg.format", "ssh"],
        ]:
            await run_timeout(
                ["git", "config", *config],
                None,
                settings.utils.timeouts.git_config,
                f"Set {config[0]}",
                f"Error setting {config[0]}",
                f"Timeout setting {config[0]}",
                repo_path,
            )

    async def _ensure_cache(self, github_project: configuration.GithubProject) -> anyio.Path:
        """Ensure the cache repository exists and is up to date.

        Returns the path to the cache repository.
        """
        cache_path = (await self._get_cache_dir()) / github_project.owner / github_project.repository

        # Ensure SSH key is available
        ssh_key_path = await anyio.Path("~/.ssh/id_rsa").expanduser()
        if not await ssh_key_path.exists():
            async with _SSH_LOCK:
                directory = await anyio.Path("~/.ssh").expanduser()
                await directory.mkdir(parents=True, exist_ok=True)
                async with await (directory / "id_rsa").open("w", encoding="utf-8") as file:
                    await file.write(github_project.application.private_key)

        if await (cache_path / ".git").exists():
            # Update the remote URL with the current token in case it has expired
            await run_timeout(
                [
                    "git",
                    "remote",
                    "set-url",
                    "origin",
                    f"https://x-access-token:{github_project.token}@github.com/{github_project.owner}/{github_project.repository}.git",
                ],
                None,
                settings.utils.timeouts.git_remote_set_url,
                "Update remote URL",
                "Error updating remote URL",
                "Timeout updating remote URL",
                cache_path,
            )
            # Fetch latest updates
            _, success, _ = await run_timeout(
                ["git", "fetch", "--prune", "origin"],
                None,
                settings.utils.timeouts.git_fetch,
                "Fetch latest changes",
                "Error fetching latest changes",
                "Timeout fetching latest changes",
                cache_path,
            )
            if not success:
                _LOGGER.warning(
                    "Failed to fetch latest changes for %s/%s",
                    github_project.owner,
                    github_project.repository,
                )
        else:
            # Initial clone
            await anyio.Path(cache_path).parent.mkdir(parents=True, exist_ok=True)
            _, success, _ = await run_timeout(
                [
                    "git",
                    "clone",
                    "--no-checkout",
                    f"https://x-access-token:{github_project.token}@github.com/{github_project.owner}/{github_project.repository}.git",
                    str(cache_path),
                ],
                None,
                settings.utils.timeouts.git_clone,
                "Clone repository",
                "Error cloning the repository",
                "Timeout cloning the repository",
                cache_path.parent,
            )
            if not success:
                error_message = "Failed to clone the repository"
                raise ValueError(error_message)

        # Detach HEAD so the default branch is not locked in the cache repo,
        # allowing linked worktrees to check out any branch including the default one
        await run_timeout(
            ["git", "checkout", "--detach"],
            None,
            settings.utils.timeouts.git_worktree_checkout,
            "Detach HEAD in cache repo",
            "Error detaching HEAD in cache repo",
            "Timeout detaching HEAD in cache repo",
            cache_path,
        )

        # Set git user config in the cache repo
        await self._set_user_config(cache_path, github_project)

        return cache_path

    async def any_path_exists(
        self,
        github_project: configuration.GithubProject,
        branch: str,
        paths: list[str],
    ) -> bool:
        """Check if any of the given paths exist on the origin branch.

        Arguments:
        ---------
        github_project: The GitHub project information
        branch: The branch to check the paths on
        paths: The paths to check the existence of

        Returns
        -------
        True if at least one of the paths exists, also returns True when the
        check fails to let the caller use the working tree that will raise
        the error.
        """
        cache_key = f"{github_project.owner}/{github_project.repository}"
        branch_key = f"{cache_key}/{branch}"
        branch_lock = await self._get_branch_lock(branch_key)
        lock = await self._get_lock(cache_key)

        async with branch_lock, lock:
            cache_path = await self._ensure_cache(github_project)

            output, success, _ = await run_timeout(
                ["git", "ls-tree", "--name-only", f"origin/{branch}", "--", *paths],
                None,
                settings.clean.timeouts.git_ls_tree,
                f"Check paths existence on {branch}",
                f"Error checking paths existence on {branch}",
                f"Timeout checking paths existence on {branch}",
                cache_path,
                error=False,
            )
            if not success:
                return True
            return bool(output and output.strip())

    async def _get_worktree_path(
        self,
        github_project: configuration.GithubProject,
        branch: str,
    ) -> anyio.Path:
        """
        Get the deterministic worktree path of a repository branch.

        The last element is the repository name because some tools derive the project
        name from the folder name (e.g. Gradle, used by the Snyk monitor, names the
        root project after the folder when `settings.gradle` has no `rootProject.name`),
        a stable name avoids creating a new Snyk project on every run.
        """
        safe_branch = re.sub(r"[^A-Za-z0-9._-]", "-", branch)
        return (
            await self._get_cache_dir()
            / "worktrees"
            / github_project.owner
            / github_project.repository
            / safe_branch
            / github_project.repository
        )

    @asynccontextmanager
    async def working_tree(
        self,
        github_project: configuration.GithubProject,
        branch: str,
    ) -> AsyncIterator[anyio.Path]:
        """Context manager that provides a working tree for the given branch.

        The working tree is created from the cache at a deterministic path and cleaned up on exit.

        Arguments:
        ---------
        github_project: The GitHub project information
        branch: The branch to check out

        Yields
        ------
        The path to the working tree
        """
        async with self._checkout_working_tree(github_project, branch, f"origin/{branch}") as path:
            yield path

    @asynccontextmanager
    async def pull_request_working_tree(
        self,
        github_project: configuration.GithubProject,
        pull_request_number: int,
    ) -> AsyncIterator[anyio.Path]:
        """Context manager that provides a working tree for the head of the given pull request.

        The head is fetched into the ``refs/pull/<number>/head`` ref of the cache repository,
        this ref exists on the base repository also for the pull requests opened from a fork.

        Arguments:
        ---------
        github_project: The GitHub project information
        pull_request_number: The number of the pull request to check out

        Yields
        ------
        The path to the working tree
        """
        ref = f"refs/pull/{pull_request_number}/head"
        async with self._checkout_working_tree(
            github_project,
            ref,
            ref,
            fetch_refspec=f"+{ref}:{ref}",
        ) as path:
            yield path

    @asynccontextmanager
    async def _checkout_working_tree(
        self,
        github_project: configuration.GithubProject,
        name: str,
        checkout_ref: str,
        fetch_refspec: str | None = None,
    ) -> AsyncIterator[anyio.Path]:
        """Create a detached working tree for the ref, and clean it up on exit."""
        cache_key = f"{github_project.owner}/{github_project.repository}"
        branch_key = f"{cache_key}/{name}"
        branch_lock = await self._get_branch_lock(branch_key)
        lock = await self._get_lock(cache_key)

        async with branch_lock:
            async with lock:
                cache_path = await self._ensure_cache(github_project)

                if fetch_refspec is not None:
                    _, success, _ = await run_timeout(
                        ["git", "fetch", "--force", "origin", fetch_refspec],
                        None,
                        settings.utils.timeouts.git_fetch,
                        f"Fetch {name}",
                        f"Error fetching {name}",
                        f"Timeout fetching {name}",
                        cache_path,
                        error=False,
                    )
                    if not success:
                        message = f"Failed to fetch {name}"
                        raise module.GHCIError(message)

                worktree_path = await self._get_worktree_path(github_project, name)
                # Remove the leftovers of a previously interrupted run
                if await worktree_path.exists():
                    await run_timeout(
                        ["git", "worktree", "remove", "--force", str(worktree_path)],
                        None,
                        settings.utils.timeouts.git_worktree_remove,
                        f"Remove leftover worktree for {name}",
                        "Error removing the leftover worktree",
                        "Timeout removing the leftover worktree",
                        cache_path,
                        error=False,
                    )
                    await anyio.to_thread.run_sync(
                        lambda: shutil.rmtree(worktree_path, ignore_errors=True),
                    )
                # Remove the worktree registrations of directories that do not exist anymore
                await run_timeout(
                    ["git", "worktree", "prune"],
                    None,
                    settings.utils.timeouts.git_worktree_remove,
                    "Prune the worktrees",
                    "Error pruning the worktrees",
                    "Timeout pruning the worktrees",
                    cache_path,
                    error=False,
                )
                await worktree_path.parent.mkdir(parents=True, exist_ok=True)
                # Create worktree in detached HEAD to avoid conflicts with other worktrees
                _, success, _ = await run_timeout(
                    ["git", "worktree", "add", "--detach", str(worktree_path), checkout_ref],
                    None,
                    settings.utils.timeouts.git_worktree_add,
                    f"Add worktree for {name}",
                    f"Error adding worktree for {name}",
                    f"Timeout adding worktree for {name}",
                    cache_path,
                )
                if not success:
                    await anyio.to_thread.run_sync(
                        lambda: shutil.rmtree(worktree_path, ignore_errors=True),
                    )
                    message = f"Failed to add worktree for branch {name}"
                    raise module.GHCIError(message)

            try:
                yield worktree_path
            finally:
                async with lock:
                    # Remove worktree
                    await run_timeout(
                        ["git", "worktree", "remove", "--force", str(worktree_path)],
                        None,
                        settings.utils.timeouts.git_worktree_remove,
                        f"Remove worktree for {name}",
                        f"Error removing worktree for {name}",
                        f"Timeout removing worktree for {name}",
                        cache_path,
                        error=False,
                    )
                    # Ensure cleanup of any leftover files
                    await anyio.to_thread.run_sync(lambda: shutil.rmtree(worktree_path, ignore_errors=True))


GIT_WORKTREE_CACHE = GitWorktreeCache()


def get_alternate_versions(security: security_md.Security, branch: str) -> list[str]:
    """Get the stabilization versions."""
    alternate_index = security.alternate_tag_index
    version_index = security.version_index

    if version_index < 0:
        _LOGGER.warning("No Version column in the SECURITY.md")
        return []

    last = False
    result = []
    for row in security.data:
        if row[version_index] == branch:
            if alternate_index >= 0:
                result = [v.strip() for v in row[alternate_index].split(",") if v.strip()]
            last = True
        elif last:
            last = False
            break

    if last:
        result.append("latest")

    if not result:
        _LOGGER.warning("Branch %s not found in the SECURITY.md", branch)

    return result


def manage_updated(status: dict[str, Any], key: str, days_old: int = 2) -> None:
    """
    Manage the updated status.

    Add an updated field to the status and remove the old status.
    """
    status.setdefault(key, {})["updated"] = dt.datetime.now(
        dt.UTC,
    ).isoformat()
    for other_key, other_object in list(status.items()):
        if (
            not isinstance(other_object, dict)
            or "updated" not in other_object
            or utils.datetime_with_timezone(
                dt.datetime.fromisoformat(other_object["updated"]),
            )
            < dt.datetime.now(dt.UTC) - dt.timedelta(days=days_old)
        ):
            _LOGGER.debug(
                "Remove old status %s (%s < %s)",
                other_key,
                other_object.get("updated", "-"),
                dt.datetime.now(dt.UTC) - dt.timedelta(days=days_old),
            )
            del status[other_key]


def manage_updated_separated(
    updated: dict[str, dt.datetime],
    data: dict[str, Any],
    key: str,
    days_old: int = 2,
) -> None:
    """
    Manage the updated status.

    Add an updated field to the status and remove the old status.
    """
    updated[key] = dt.datetime.now(dt.UTC)
    _LOGGER.debug("Set updated %s to %s", key, updated[key])
    min_date = dt.datetime.now(dt.UTC) - dt.timedelta(days=days_old)
    for other_key, date in list(updated.items()):
        date = utils.datetime_with_timezone(date)  # noqa: PLW2901
        if date < min_date:
            _LOGGER.debug(
                "Remove old date %s (%s < %s)",
                other_key,
                date,
                min_date,
            )
            del updated[other_key]

    for other_key in list(data.keys()):
        if other_key not in updated:
            _LOGGER.debug("Remove old status %s", other_key)
            del data[other_key]
