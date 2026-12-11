# Copyright (c) 2026, Camptocamp SA

"""Application settings loaded from environment variables."""

from __future__ import annotations

import datetime as dt
import enum
import json
import logging
import os
import re
from typing import Annotated, Any, cast

import yaml
from c2casgiutils.config import IntList, StringList  # noqa: TC002, resolved at runtime by pydantic
from pydantic import BaseModel, BeforeValidator, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_LOGGER = logging.getLogger(__name__)

_ISO_DURATION_RE = re.compile(
    r"^P(?:(\d+)Y)?(?:(\d+)M)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?$",
)


def _unit_to_name(unit: str) -> str:
    return {"w": "weeks", "d": "days", "h": "hours", "m": "minutes", "s": "seconds"}[unit]


def _next_unit(unit: str) -> str:
    order = ["w", "d", "h", "m", "s"]
    idx = order.index(unit)
    return _unit_to_name(order[idx + 1]) if idx + 1 < len(order) else "seconds"


def parse_duration(text: str | dt.timedelta) -> dt.timedelta:
    """
    Parse a duration string to a timedelta.

    Supports ISO 8601 duration format (e.g. PT3H, P30D, PT600S) and
    the short format (e.g. 2h30, 2m30, 1d, 1w, 1w2d3h4m5s).
    The supported units are: w (weeks), d (days), h (hours), m (minutes), s (seconds).
    When the last number has no unit, it takes the next logical unit
    (e.g. 2h30 = 2h30m, 2m30 = 2m30s).
    """
    if isinstance(text, dt.timedelta):
        return text
    match = _ISO_DURATION_RE.match(text)
    if match:
        parts = match.groups()
        return dt.timedelta(
            days=int(parts[2] or 0),
            hours=int(parts[3] or 0),
            minutes=int(parts[4] or 0),
            seconds=float(parts[5] or 0),
        )
    segments = re.findall(r"(\d+)([wdhms])?", text)
    if segments:
        kwargs: dict[str, int] = {}
        last_unit = "s"
        for value, unit in segments:
            if unit:
                kwargs.setdefault(_unit_to_name(unit), int(value))
                last_unit = unit
            else:
                kwargs.setdefault(_next_unit(last_unit), int(value))
        return dt.timedelta(**kwargs)
    message = f"Invalid time delta: {text}"
    raise ValueError(message)


Duration = Annotated[dt.timedelta, BeforeValidator(parse_duration)]

_SI_UNIT_RE = re.compile(r"^(\d+(?:\.\d+)?)([kKMGT]?)(i)?([a-zA-Z]?)$")


def parse_si_unit(text: str | float) -> float:
    """
    Parse an SI unit string to bytes.

    Decimal prefixes (`K`/`KB`, `M`/`MB`, `G`/`GB`, `T`/`TB`) use a multiplier of 1000,
    binary prefixes (`Ki`/`KiB`, `Mi`/`MiB`, `Gi`/`GiB`, `Ti`/`TiB`) use a multiplier of 1024.
    The trailing unit letter is ignored (`B`, `o`, ...), fractional values are supported.

    Examples: 1000, 1000M, 1.5G, 2Go, 500MiB, 1T
    """
    if isinstance(text, (int, float)):
        return float(text)
    match = _SI_UNIT_RE.match(text.strip())
    if not match:
        message = f"Invalid SI unit: {text}"
        raise ValueError(message)
    value = float(match.group(1))
    prefix = match.group(2)
    base = 1024 if match.group(3) else 1000
    unit_map: dict[str, int] = {
        "": 1,
        "k": base,
        "K": base,
        "M": base**2,
        "G": base**3,
        "T": base**4,
    }
    return value * unit_map[prefix]


SiUnit = Annotated[float, BeforeValidator(parse_si_unit)]


def _json_loads(value: str | dict[str, Any]) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    return cast("dict[str, Any]", json.loads(value or "{}"))


JsonDict = Annotated[dict[str, Any], BeforeValidator(_json_loads)]


class _AuditTimeouts(BaseModel):
    subprocess: Annotated[Duration, Field(description="General subprocess timeout")] = dt.timedelta(minutes=1)
    pip_freeze: Annotated[Duration, Field(description="pip freeze timeout")] = dt.timedelta(minutes=1)
    prek: Annotated[Duration, Field(description="prek timeout")] = dt.timedelta(minutes=20)
    git_diff: Annotated[Duration, Field(description="git diff timeout")] = dt.timedelta(minutes=1)
    gradle: Annotated[Duration, Field(description="Gradle timeout")] = dt.timedelta(minutes=1)
    gradle_locks: Annotated[
        Duration, Field(description="Gradle dependency resolution and --write-locks timeout")
    ] = dt.timedelta(minutes=15)
    git_lsfiles: Annotated[Duration, Field(description="git ls-files timeout")] = dt.timedelta(minutes=1)
    python_install: Annotated[Duration, Field(description="Python install timeout")] = dt.timedelta(
        minutes=10
    )
    snyk: Annotated[Duration, Field(description="Snyk timeout")] = dt.timedelta(minutes=5)
    snyk_fix: Annotated[Duration, Field(description="Snyk fix timeout")] = dt.timedelta(minutes=10)
    snyk_code: Annotated[Duration, Field(description="Snyk Code pull request scan timeout")] = dt.timedelta(
        minutes=10
    )
    poetry_version: Annotated[Duration, Field(description="Poetry version timeout")] = dt.timedelta(
        seconds=10
    )
    npm_audit: Annotated[Duration, Field(description="npm audit timeout")] = dt.timedelta(minutes=5)
    node_install: Annotated[Duration, Field(description="fnm Node.js install timeout")] = dt.timedelta(
        minutes=10
    )
    pyenv_local: Annotated[Duration, Field(description="pyenv local timeout")] = dt.timedelta(minutes=5)
    python_version: Annotated[Duration, Field(description="python --version timeout")] = dt.timedelta(
        seconds=5
    )
    poetry_env_remove: Annotated[Duration, Field(description="poetry env remove timeout")] = dt.timedelta(
        minutes=2
    )
    git_reset_hard: Annotated[Duration, Field(description="git reset --hard timeout")] = dt.timedelta(
        minutes=1
    )
    helm_template: Annotated[Duration, Field(description="helm template / dependency update timeout")] = (
        dt.timedelta(minutes=5)
    )
    trivy_image: Annotated[Duration, Field(description="Trivy image scan timeout")] = dt.timedelta(minutes=10)
    trivy_pull_request: Annotated[
        Duration, Field(description="Trivy pull request secrets and misconfigurations scan timeout")
    ] = dt.timedelta(minutes=15)
    snyk_files: Annotated[Duration, Field(description="git ls-files .snyk timeout")] = dt.timedelta(
        seconds=30
    )
    snyk_api: Annotated[Duration, Field(description="Snyk REST API request timeout")] = dt.timedelta(
        minutes=2
    )
    trivy_fs: Annotated[Duration, Field(description="Trivy dependencies scan timeout")] = dt.timedelta(
        minutes=10
    )
    registry: Annotated[
        Duration, Field(description="Container registry API request timeout (published images digest lookup)")
    ] = dt.timedelta(minutes=1)
    cosign_attestation: Annotated[
        Duration, Field(description="Cosign SBOM attestation download and verification timeout")
    ] = dt.timedelta(minutes=2)
    poetry_lock: Annotated[Duration, Field(description="poetry lock timeout")] = dt.timedelta(minutes=15)
    poetry_check_lock: Annotated[Duration, Field(description="poetry check --lock timeout")] = dt.timedelta(
        minutes=2
    )
    pip_dry_run: Annotated[Duration, Field(description="pip install --dry-run timeout")] = dt.timedelta(
        minutes=10
    )


class _UtilsTimeouts(BaseModel):
    find_command: Annotated[Duration, Field(description="find command timeout")] = dt.timedelta(seconds=60)
    git_status: Annotated[Duration, Field(description="git status timeout")] = dt.timedelta(seconds=60)
    git_diff: Annotated[Duration, Field(description="git diff timeout")] = dt.timedelta(seconds=60)
    git_add: Annotated[Duration, Field(description="git add timeout")] = dt.timedelta(seconds=30)
    git_commit: Annotated[Duration, Field(description="git commit timeout")] = dt.timedelta(seconds=600)
    prek_run: Annotated[Duration, Field(description="prek run timeout")] = dt.timedelta(seconds=600)
    git_diff_print: Annotated[Duration, Field(description="git diff print timeout")] = dt.timedelta(
        seconds=30
    )
    git_config: Annotated[Duration, Field(description="git config timeout")] = dt.timedelta(seconds=60)
    git_remote_set_url: Annotated[Duration, Field(description="git remote set-url timeout")] = dt.timedelta(
        seconds=60
    )
    git_fetch: Annotated[Duration, Field(description="git fetch timeout")] = dt.timedelta(seconds=600)
    git_clone: Annotated[Duration, Field(description="git clone timeout")] = dt.timedelta(seconds=1800)
    git_worktree_add: Annotated[Duration, Field(description="git worktree add timeout")] = dt.timedelta(
        seconds=120
    )
    git_worktree_checkout: Annotated[Duration, Field(description="git worktree checkout timeout")] = (
        dt.timedelta(seconds=10)
    )
    git_worktree_remove: Annotated[Duration, Field(description="git worktree remove timeout")] = dt.timedelta(
        seconds=60
    )
    pyenv_install: Annotated[Duration, Field(description="pyenv install timeout")] = dt.timedelta(
        seconds=1800
    )


class _BackportTimeouts(BaseModel):
    git_branch: Annotated[Duration, Field(description="git branch timeout")] = dt.timedelta(seconds=60)
    git_fetch: Annotated[Duration, Field(description="git fetch timeout")] = dt.timedelta(seconds=300)
    git_log: Annotated[Duration, Field(description="git log timeout")] = dt.timedelta(seconds=60)
    git_config: Annotated[Duration, Field(description="git config timeout")] = dt.timedelta(seconds=10)
    git_cherry_pick: Annotated[Duration, Field(description="git cherry-pick timeout")] = dt.timedelta(
        seconds=60
    )
    git_cherry_pick_abort: Annotated[Duration, Field(description="git cherry-pick --abort timeout")] = (
        dt.timedelta(seconds=10)
    )
    git_add: Annotated[Duration, Field(description="git add timeout")] = dt.timedelta(seconds=10)
    git_commit: Annotated[Duration, Field(description="git commit timeout")] = dt.timedelta(seconds=10)


class _CleanTimeouts(BaseModel):
    tree: Annotated[Duration, Field(description="tree command timeout")] = dt.timedelta(seconds=10)
    git_ls_tree: Annotated[Duration, Field(description="git ls-tree timeout")] = dt.timedelta(seconds=60)
    git_rm: Annotated[Duration, Field(description="git rm timeout")] = dt.timedelta(seconds=10)
    git_commit: Annotated[Duration, Field(description="git commit timeout")] = dt.timedelta(seconds=120)
    git_push: Annotated[Duration, Field(description="git push timeout")] = dt.timedelta(seconds=120)


class _CacheCleanTimeouts(BaseModel):
    du_sb: Annotated[Duration, Field(description="du -sb timeout")] = dt.timedelta(seconds=30)
    run_command: Annotated[Duration, Field(description="Generic command timeout")] = dt.timedelta(seconds=120)
    git_worktree_prune: Annotated[Duration, Field(description="git worktree prune timeout")] = dt.timedelta(
        seconds=60
    )
    git_gc: Annotated[Duration, Field(description="git gc timeout")] = dt.timedelta(seconds=600)


class _VersionsTimeouts(BaseModel):
    git_ls_files: Annotated[Duration, Field(description="git ls-files timeout")] = dt.timedelta(seconds=60)
    renovate: Annotated[Duration, Field(description="Renovate graph timeout")] = dt.timedelta(seconds=2700)
    endoflife_date_api: Annotated[Duration, Field(description="endoflife.date API timeout")] = dt.timedelta(
        seconds=120
    )


class _TestsTimeouts(BaseModel):
    echo_command: Annotated[Duration, Field(description="echo command timeout")] = dt.timedelta(seconds=60)


class _PullRequestTimeouts(BaseModel):
    spellcheck_commit: Annotated[Duration, Field(description="Spellcheck per commit timeout")] = dt.timedelta(
        seconds=120
    )
    spellcheck_pull_request: Annotated[Duration, Field(description="Spellcheck pull request timeout")] = (
        dt.timedelta(seconds=60)
    )


class _PatchTimeouts(BaseModel):
    git_apply: Annotated[Duration, Field(description="git apply timeout")] = dt.timedelta(seconds=60)
    git_push: Annotated[Duration, Field(description="git push timeout")] = dt.timedelta(seconds=60)


class _UtilsSettings(BaseModel):
    timeouts: Annotated[_UtilsTimeouts, Field(description="Utils timeouts")] = _UtilsTimeouts()


class _BackportSettings(BaseModel):
    timeouts: Annotated[_BackportTimeouts, Field(description="Backport timeouts")] = _BackportTimeouts()


class _CleanSettings(BaseModel):
    timeouts: Annotated[_CleanTimeouts, Field(description="Clean timeouts")] = _CleanTimeouts()


class _PullRequestSettings(BaseModel):
    timeouts: Annotated[_PullRequestTimeouts, Field(description="Pull request timeouts")] = (
        _PullRequestTimeouts()
    )


class _PatchSettings(BaseModel):
    timeouts: Annotated[_PatchTimeouts, Field(description="Patch timeouts")] = _PatchTimeouts()
    max_consecutive_commits: Annotated[
        int,
        Field(
            description=(
                "Maximum number of consecutive commits created by the patch module on a branch "
                "(or of open `ghci/patch/` pull requests for a protected branch) before refusing "
                "to apply new patches, to avoid infinite loops with unstable CI fixes"
            ),
        ),
    ] = 10
    branch_override_events: Annotated[
        StringList,
        Field(
            description=(
                "Workflow run events allowed to apply a patch on another branch than the run one, "
                "with an artifact named `<message> [<branch>].patch`"
            ),
        ),
    ] = ["schedule", "workflow_dispatch", "repository_dispatch"]


class _ProcessQueueSettings(BaseModel):
    logs_stream_interval: Annotated[Duration, Field(description="Logs stream interval")] = dt.timedelta(
        seconds=2
    )
    job_timeout: Annotated[Duration, Field(description="Job timeout")] = dt.timedelta(minutes=50)
    job_timeout_error: Annotated[Duration, Field(description="Job timeout error threshold")] = dt.timedelta(
        days=1
    )
    create_dashboard_issue: Annotated[bool, Field(description="Create dashboard issue flag")] = True
    empty_thread_sleep: Annotated[Duration, Field(description="Sleep when no jobs")] = dt.timedelta(
        seconds=10
    )
    debug: Annotated[bool, Field(description="Debug mode")] = False
    max_workers: Annotated[int, Field(description="Max thread pool workers")] = 2
    slow_callback_duration: Annotated[Duration, Field(description="Slow callback duration")] = dt.timedelta(
        minutes=1
    )
    priority_groups: Annotated[IntList, Field(description="Maximum priority value per queue worker")] = [
        2147483647
    ]
    socket_timeout: Annotated[Duration, Field(description="Socket timeout")] = dt.timedelta(minutes=2)
    suppressed_logger_names: Annotated[
        StringList, Field(description="Logger names to suppress from DB logs")
    ] = ["asyncio", "hishel", "httpcore"]
    suppressed_logger_level: Annotated[
        str,
        Field(
            description="Log level name to suppress and below (DEBUG, INFO, WARNING, ERROR, CRITICAL)",
        ),
    ] = "DEBUG"


class _C2cciutilsSettings(BaseModel):
    timeout: Annotated[dt.timedelta, Field(description="c2cciutils timeout")] = dt.timedelta(seconds=30)


class _SqlAlchemySettings(BaseModel):
    url: Annotated[str, Field(description="SQLAlchemy database URL")] = (
        f"postgresql+asyncpg://{os.environ.get('PGUSER', 'postgresql')}:{os.environ.get('PGPASSWORD', 'postgresql')}"
        f"@{os.environ.get('PGHOST', 'db')}:{os.environ.get('PGPORT', '5432')}"
        f"/{os.environ.get('PGDATABASE', 'tests')}"
    )
    pool_recycle: Annotated[int | None, Field(description="DB pool recycle seconds")] = None
    pool_size: Annotated[int | None, Field(description="DB pool size")] = None
    max_overflow: Annotated[int | None, Field(description="DB max overflow")] = None
    pool_pre_ping: Annotated[
        bool,
        Field(description="Test the DB connections before using them, to not use dead connections"),
    ] = True
    db_schema: Annotated[str, Field(description="DB schema name")] = "ghci"


class _GitHubApp(BaseModel):
    id: Annotated[int, Field(description="GitHub app ID")]
    private_key: Annotated[str, Field(description="GitHub app private key")]
    url: Annotated[str | None, Field(description="GitHub app URL")] = None
    admin_url: Annotated[str | None, Field(description="GitHub app admin URL")] = None
    webhook_secret: Annotated[str | None, Field(description="GitHub app webhook secret")] = None

    @field_validator("private_key", mode="before")
    @classmethod
    def _normalize_private_key(cls, value: str) -> str:
        return "\n".join([e.strip() for e in value.strip().split("\n")])


class _AppConfig(BaseModel):
    github_app: Annotated[_GitHubApp, Field(description="GitHub app configuration")]
    title: Annotated[str | None, Field(description="Application title")] = None
    description: Annotated[str | None, Field(description="Application description")] = None
    modules: Annotated[StringList, Field(description="Space-separated module names")] = []


class _RedisSettings(BaseModel):
    host: Annotated[str | None, Field(description="Redis host")] = None
    port: Annotated[int, Field(description="Redis port")] = 6379
    db: Annotated[int, Field(description="Redis DB number")] = 0
    username: Annotated[str | None, Field(description="Redis username")] = None
    password: Annotated[str | None, Field(description="Redis password")] = None
    options: Annotated[
        dict[str, object] | None,
        Field(description="Redis connection options, e.g. 'ssl_cert_reqs=None,socket_timeout=5'."),
    ] = None

    @field_validator("options", mode="before")
    @classmethod
    def parse_options(cls, value: str | dict[str, object] | None) -> dict[str, object] | None:
        if value is None or isinstance(value, dict):
            return value
        parts = [e.strip() for e in value.split(",") if e.strip()]
        if not parts:
            return None
        return {e[: e.index("=")]: yaml.safe_load(e[e.index("=") + 1 :]) for e in parts}


class _WebhookSettings(BaseModel):
    secret_dry_run: Annotated[bool, Field(description="Webhook dry run")] = False
    github_secret: Annotated[str | None, Field(description="GitHub webhook HMAC secret")] = None


class _DispatchPublishingSettings(BaseModel):
    config: Annotated[JsonDict, Field(description="Dispatch publish config")] = {}


class RenovateLogLevel(enum.StrEnum):
    """Log level for the renovate-graph subprocess."""

    TRACE = "trace"
    DEBUG = "debug"
    INFO = "info"
    WARN = "warn"
    ERROR = "error"
    FATAL = "fatal"


class _VersionsSettings(BaseModel):
    renovate_graph_retry_number: Annotated[int, Field(description="Renovate retry number")] = 10
    renovate_graph_retry_delay: Annotated[Duration, Field(description="Renovate retry delay")] = dt.timedelta(
        minutes=10
    )
    renovate_graph_log_level: Annotated[RenovateLogLevel, Field(description="Renovate graph log level")] = (
        RenovateLogLevel.INFO
    )
    renovate_graph_max_old_space_size: Annotated[
        SiUnit,
        Field(description="Renovate graph Node.js max old space size (--max-old-space-size)"),
    ] = parse_si_unit("3G")
    external_packages_update_period: Annotated[Duration, Field(description="Update period")] = dt.timedelta(
        days=30
    )
    timeouts: Annotated[_VersionsTimeouts, Field(description="Versions timeouts")] = _VersionsTimeouts()


class _CacheCleanSettings(BaseModel):
    """Cache clean thresholds."""

    pip_max_size: Annotated[SiUnit, Field(description="Max size for pip cache")] = parse_si_unit("1000M")
    poetry_artifacts_max_size: Annotated[SiUnit, Field(description="Max size for poetry artifacts")] = (
        parse_si_unit("500M")
    )
    poetry_virtualenvs_max_size: Annotated[SiUnit, Field(description="Max size for poetry virtualenvs")] = (
        parse_si_unit("500M")
    )
    pyenv_max_size: Annotated[SiUnit, Field(description="Max size for pyenv cache")] = parse_si_unit("200M")
    prek_max_size: Annotated[SiUnit, Field(description="Max size for prek cache")] = parse_si_unit("200M")
    npm_max_size: Annotated[SiUnit, Field(description="Max size for npm cache")] = parse_si_unit("500M")
    log_max: Annotated[SiUnit, Field(description="Max size of log file")] = parse_si_unit("10M")
    log_backup_count: Annotated[int, Field(description="Number of backup log files")] = 5
    timeouts: Annotated[_CacheCleanTimeouts, Field(description="Cache clean timeouts")] = (
        _CacheCleanTimeouts()
    )


class _AuditSettings(BaseModel):
    dpkg_cache_duration: Annotated[Duration, Field(description="DPKG cache duration")] = dt.timedelta(hours=3)
    snyk_token: Annotated[
        str | None,
        Field(
            description="Snyk REST API token, defaults to the SNYK_TOKEN environment variable used by the CLI"
        ),
    ] = os.environ.get("SNYK_TOKEN")
    snyk_org: Annotated[
        str | None,
        Field(
            description=(
                "Snyk organization UUID or slug used by the REST API cleanup, "
                "defaults to the SNYK_ORG environment variable used by the CLI"
            )
        ),
    ] = os.environ.get("SNYK_ORG")
    snyk_api_url: Annotated[str, Field(description="Snyk API base URL")] = "https://api.snyk.io"
    snyk_api_cleanup: Annotated[
        bool,
        Field(
            description="Clean the stale Snyk projects and the references of unsupported versions through the REST API"
        ),
    ] = True
    snyk_api_stale_age: Annotated[
        Duration,
        Field(
            description=(
                "Age after which a Snyk project that was not re-monitored is considered stale "
                "and deleted by the cleanup job"
            )
        ),
    ] = dt.timedelta(days=7)
    timeouts: Annotated[_AuditTimeouts, Field(description="Audit timeouts")] = _AuditTimeouts()


class _TestSettings(BaseModel):
    """Test settings."""

    app_name: Annotated[str | None, Field(description="Test application name")] = None
    github_app_id: Annotated[str | None, Field(description="Test GitHub app ID")] = None
    github_app_private_key: Annotated[str | None, Field(description="Test GitHub app private key")] = None
    timeouts: Annotated[_TestsTimeouts, Field(description="Tests timeouts")] = _TestsTimeouts()


class LogLevel(enum.StrEnum):
    """Log level for the application."""

    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class ApplicationSettings(BaseSettings):
    """Application settings."""

    model_config = SettingsConfigDict(
        env_prefix="GHCI__",
        env_nested_delimiter="__",
    )

    template_dir: Annotated[str, Field(description="Templates directory path")] = (
        "/app/github_app_geo_project/templates"
    )
    service_url: Annotated[str, Field(description="Base URL")] = "http://localhost:8080/"
    log_level: Annotated[LogLevel, Field(description="Log level for the application's own loggers")] = (
        LogLevel.INFO
    )
    log_level_other: Annotated[LogLevel, Field(description="Log level for other (library) loggers")] = (
        LogLevel.WARNING
    )
    log_message_max_size: Annotated[
        int,
        Field(
            description=(
                "Maximum size in characters of an HTML message content used in logs, "
                "longer messages are truncated"
            )
        ),
    ] = 10_000
    session_secret: Annotated[str, Field(description="Session secret")] = "change-me"  # noqa: S105
    configuration: Annotated[str | None, Field(description="Config YAML path")] = None
    sqlalchemy: Annotated[_SqlAlchemySettings, Field(description="Database settings")] = _SqlAlchemySettings()
    test: Annotated[_TestSettings, Field(description="Test settings")] = _TestSettings()
    application_configs: Annotated[dict[str, _AppConfig], Field(description="Application configs")] = {}
    redis: Annotated[_RedisSettings, Field(description="Redis settings")] = _RedisSettings()
    webhook: Annotated[_WebhookSettings, Field(description="Webhook settings")] = _WebhookSettings()
    dispatch_publishing: Annotated[
        _DispatchPublishingSettings, Field(description="Dispatch publishing settings")
    ] = _DispatchPublishingSettings()
    versions: Annotated[_VersionsSettings, Field(description="Versions settings")] = _VersionsSettings()
    audit: Annotated[_AuditSettings, Field(description="Audit settings")] = _AuditSettings()
    cache_clean: Annotated[_CacheCleanSettings, Field(description="Cache clean settings")] = (
        _CacheCleanSettings()
    )
    utils: Annotated[_UtilsSettings, Field(description="Utils settings")] = _UtilsSettings()
    backport: Annotated[_BackportSettings, Field(description="Backport settings")] = _BackportSettings()
    clean: Annotated[_CleanSettings, Field(description="Clean settings")] = _CleanSettings()
    pull_request: Annotated[_PullRequestSettings, Field(description="Pull request settings")] = (
        _PullRequestSettings()
    )
    patch: Annotated[_PatchSettings, Field(description="Patch settings")] = _PatchSettings()
    process_queue: Annotated[_ProcessQueueSettings, Field(description="Process queue")] = (
        _ProcessQueueSettings()
    )
    c2cciutils: Annotated[_C2cciutilsSettings, Field(description="c2cciutils")] = _C2cciutilsSettings()

    @model_validator(mode="before")
    @classmethod
    def _parse_application_configs(cls, data: dict[str, Any]) -> dict[str, Any]:
        app_configs: dict[str, dict[str, Any]] = {}
        for key, value in os.environ.items():
            if key.startswith("GHCI__APPLICATION__") and key != "GHCI__APPLICATION__":
                suffix = key[len("GHCI__APPLICATION__") :]
                if "__" not in suffix:
                    continue
                app_name, prop_name = suffix.split("__", 1)
                prop_name = prop_name.lower()
                app_configs.setdefault(app_name.lower(), {})[prop_name] = value
        parsed: dict[str, _AppConfig] = {}
        for app_name, props in app_configs.items():
            try:
                parsed[app_name] = _AppConfig(
                    github_app=_GitHubApp(
                        id=int(props.get("github_app_id") or 0),
                        private_key=props.get("github_app_private_key", ""),
                        url=props.get("github_app_url"),
                        admin_url=props.get("github_app_admin_url"),
                        webhook_secret=props.get("github_app_webhook_secret"),
                    ),
                    title=props.get("title"),
                    description=props.get("description"),
                    modules=props["modules"].split()
                    if isinstance(props.get("modules"), str)
                    else props.get("modules", []),
                )
            except Exception:
                _LOGGER.exception("Failed to parse application config for %s", app_name)
        data["application_configs"] = parsed
        return data


settings = ApplicationSettings()
