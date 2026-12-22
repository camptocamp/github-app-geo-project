A module that does some audit stuff on the project:

- Check and fix the Python, npm and Gradle (Java) dependency vulnerabilities (Trivy)
  - On the stabilization branches and on the default branch
  - Create a pull request for the auto fixable issues
  - Create an issue on error
  - Create an issue if the pull request is open for more than 5 days
- Create a pull request with the updated version in the `ci/dpkg.yaml` files
  - Create an issue if the pull request is open for more than 5 days
- Scan the container images used by the ArgoCD applications (Trivy)
  - Report the list of images of each application and their critical vulnerabilities in the
    dashboard, with one detail page per vulnerable image
- Scan the container images published by the repository (Trivy)
  - Resolve the published tags to their digest and scan each image once, listing the equivalent tags
- Scan the pull request code for secrets and misconfigurations (Trivy)
  - Report the findings as an action required check on the pull request
- Remove the configuration of the audit features that no longer exist (pull request on the
  repositories that still configure them in `.github/ghci.yaml`)

The Python, npm and Gradle dependency CVEs are checked and fixed with Trivy. The container images
used by the ArgoCD applications of the deployment repositories (`argocd-gs-gmf-apps`,
`argocd-gs-ugsp-apps`) are discovered by rendering the Helm charts and scanned with Trivy. The
container images published by a repository are discovered from its `.github/publish.yaml` publishing
configuration, resolved to their manifest digest and scanned with Trivy. The pull requests are
scanned with Trivy, only for the secrets and the configuration files misconfigurations, not for the
dependency vulnerabilities (which are handled by the Trivy dependencies audit on the stabilization
branches and the default branch).

The result will be put in the transversal dashboard.

### Events

This module will be triggered by the `daily` event.

It also reacts to `pull_request` events with action `closed` to close related issues,
and with the actions `opened`, `reopened` and `synchronize` to scan the pull request with Trivy.
When `SECURITY.md` is changed on a `push` to the default branch, it also triggers the same `Renovate` workflow as the `daily` event.

### Job deduplication

To avoid piling up redundant audits, at most one audit job per type and branch can wait in the queue (`new` status) for a given repository: when a new matching job is queued, the previous similar jobs in `new` status are replaced (marked as `skipped`). For example, only one `dpkg (1.21)` job at a time; the jobs to close the related issues and the Trivy pull request scans are deduplicated per pull request.

### Job priorities

The lower the priority number, the sooner the job is processed. The priorities are ordered to run the shortest jobs first, to not block the fast jobs behind the slower audit scans:

| Job                             | Priority                | Value |
| ------------------------------- | ----------------------- | ----- |
| `trivy-pull-request (<number>)` | `PRIORITY_STATUS`       | 10    |
| `close-pull-request-issues`     | `PRIORITY_STANDARD`     | 30    |
| `cleanup`                       | `PRIORITY_STANDARD + 1` | 31    |
| `outdated`                      | `PRIORITY_STANDARD + 2` | 32    |
| `renovate`                      | `PRIORITY_STANDARD + 3` | 33    |
| `config-migration`              | `PRIORITY_STANDARD + 4` | 34    |
| Dpkg/Trivy fan-out              | `PRIORITY_CRON`         | 40    |
| `renovate (<version>)`          | `PRIORITY_CRON + 1`     | 41    |
| `dpkg (<version>)`              | `PRIORITY_CRON + 2`     | 42    |
| `trivy (<branch>)`              | `PRIORITY_CRON + 4`     | 44    |
| `trivy-published (<branch>)`    | `PRIORITY_CRON + 5`     | 45    |
| `trivy-filesystem (<branch>)`   | `PRIORITY_CRON + 6`     | 46    |

The `trivy (<branch>)`, `trivy-published (<branch>)` and `trivy-filesystem (<branch>)`
jobs are the slowest and are serialized (`_TRIVY_LOCK`, shared by the three Trivy jobs),
that is why they have the highest priority numbers. The `trivy-pull-request (<number>)` jobs are
serialized by their own lock too (`_TRIVY_PULL_REQUEST_LOCK`), but they keep the fast
`PRIORITY_STATUS` value because they are pull request checks: they can safely overlap with the daily
scans as `trivy fs` and `trivy config` use the memory scan cache, the shared vulnerability database is
opened read-only, and the concurrent `trivy image` subprocesses of the daily scans are themselves
serialized by `_TRIVY_IMAGE_LOCK`.

### Other files used by the module

- [`SECURITY.md`](https://github.com/camptocamp/c2cciutils/wiki/SECURITY.md) from the default branch to get the stabilization branches.
- `.tools-version` on the stabilization branch to get the used minor Python version. The matching `pyenv` Python version is lazily installed at runtime if missing.
- `.nvmrc`, `.node-version` or `.tool-versions` (`nodejs` entry, in this order of precedence) on the stabilization branch to get the pinned Node.js version. The matching Node.js version is lazily installed at runtime with `fnm` if missing, and used for `npm audit fix`. Without any version file, or if the installation fails, the Node.js version of the Docker image is used.
- `gradlew` on the stabilization branch to get the Gradle version. The Java version used to run Gradle is the newest installed OpenJDK compatible with that Gradle version (Gradle 8.x → Java 21, 7.x → Java 17, 6.x → Java 11, looked up in `/usr/lib/jvm`), otherwise the system default Java.
- `.trivyignore` and `.trivyignore.yaml` on the stabilization branch, the ignore policies read natively by the Trivy dependencies scan; the `reason` and `expire` fields of the YAML entries are displayed on the output page.
- `.github/ghci.yaml` on the stabilization branch to get some branch-specific configuration.

### Functionality Details

#### Python, npm and Gradle Dependencies Scan and Fix (Trivy filesystem)

The `trivy-filesystem (<branch>)` job scans the Python, npm and Gradle dependencies of each stabilization
branch and of the default branch with `trivy fs --scanners vuln --format json` and fixes them.
The default (development) branch is generally not listed in `SECURITY.md`, it is
audited as soon as a `SECURITY.md` is present. The scan reads the dependency files (`poetry.lock`, `requirements*.txt`,
`package-lock.json`, `gradle.lockfile`) directly: the dependencies are not installed in the audit
environment, and the rescan done after the fixes is a real confirmation of what was fixed. Every
vulnerability from the LOW severity is reported; only those at or above
`trivy.filesystem.fix-severity-threshold` (default `high`) are fixed, to limit the churn of the transitive
fixes, and only those at or above `trivy.filesystem.dashboard-severity-threshold` (default `critical`)
are listed on the output page, the ones below the threshold being not displayed.

The project type is auto-detected per directory:

- **With Poetry** (a `poetry.lock` file is committed next to its `pyproject.toml`): the lock is
  bumped to the smallest version fixing all the selected vulnerabilities of the package, direct or
  transitive, without touching the `pyproject.toml`. For each package a temporary `==<fixed>`
  constraint is written in the `pyproject.toml`, `poetry lock` (conservative in Poetry 2.x,
  `--no-update` on 1.x) moves only that entry, the original `pyproject.toml` is restored and
  `poetry lock` is run again, validated with `poetry check --lock`. A fixed version forbidden by the
  original constraint of a direct dependency, or that does not resolve with the other constraints,
  is not pinned: it is reported as a skipped fix (the direct dependency updates are the job of
  Renovate).
- **Without Poetry** (requirements files): an existing `==`/`>=` pin is bumped to the fixed version,
  a vulnerable package that is not listed gets a `<package>>=<fixed>` floor appended, then the edited
  file is validated with `pip install --dry-run --ignore-installed` (extra arguments from
  `trivy.filesystem.pip-install-arguments`); a file that does not resolve anymore is fully reverted and
  reported as a skipped fix.
- **npm** (a `package-lock.json` file): a single `npm audit fix --package-lock-only --ignore-scripts`
  run per lock file fixes all the selected packages of the project, with the Node.js version pinned by
  the repository (`.nvmrc`, `.node-version`, `.tool-versions`) installed on demand with
  [fnm](https://github.com/Schniz/fnm). No `node_modules` is installed and no lifecycle script is
  run, the rescan confirms what was really fixed in the lock file. Range prefixes added by npm to
  exact `package.json` pins are stripped back; packages with no fix inside the current ranges are not
  forced: they are reported as a skipped fix (the direct dependency updates are the job of Renovate).
- **Gradle** (`gradle.lockfile` files, Trivy result type `gradle`): the vulnerable Maven coordinate
  (`group:artifact`) is bumped in the source of truth — first the version catalog
  (`gradle/libs.versions.toml`, a `version.ref` key or a literal `version`), then an inline
  `group:artifact:version` coordinate in the `build.gradle` / `build.gradle.kts` scripts — and the
  lock files are regenerated with `./gradlew --write-locks dependencies` (the JDK compatible with the
  project Gradle version is selected automatically). The applied fixes are confirmed by the rescan. A
  coordinate that cannot be located in the catalog or the build files, or a regeneration that fails, is
  reverted and reported as a skipped fix. The fixed releases are ordered with a Maven-aware comparison;
  the versions it cannot model safely (ranges, unusual qualifiers) are skipped.

The Python modes check the fixed releases against the branch Python version (`.tool-versions`):
a version whose PyPI `Requires-Python` is newer than the branch interpreter is never pinned, the
vulnerability stays handled by the ignore policies. Pipenv (`Pipfile.lock`), Yarn and pnpm, and the
other ecosystems are reported, not fixed.

Gradle projects are auditable only when their `gradle.lockfile` files are committed (Gradle dependency
locking). When a Gradle project (a `gradlew` wrapper) has no committed lock file, a separate bootstrap
pull request is opened on the `ghci/audit/trivy-gradle-lock/<version>` branch: it adds a
`dependencyLocking` activation for the resolvable runtime and compile configurations to the root build
script and runs `./gradlew --write-locks` to generate the lock files. **This pull request is intentionally
never auto-merged** (it changes the build behavior and must be reviewed). The dependency fixes then follow
on a later audit run once it is merged. The bootstrap is idempotent: it is skipped as soon as a lock file
is committed, and reverted when the generation produces none. When a repository enables Gradle dependency
locking, the dependency update tooling (Renovate) must regenerate the lock files after bumping a version,
otherwise the locked build fails on the resolution drift.

The fixes are pushed to the `ghci/audit/trivy-filesystem/<version>` branch with auto-merge enabled, and
the pull request body contains the `Fixed vulnerabilities` section (confirmed by the rescan), the
`Fixes applied (pins added to requirements files)` section and the `Logs`/`Output` links. The applied
fixes, the skipped fixes with their reason and the raw fix command output are **not** embedded in the
body: they are written to the job logs, linked from the body. The ignored vulnerabilities are
displayed with the reason read from the `.trivyignore.yaml` files (entries with `id`, `reason` and
optionally `expire`).

Every `trivy-filesystem (<version>)` job creates or updates the
`/output/<owner>/<repository>/trivy-filesystem-<version>` page, listing the remaining and the ignored
vulnerabilities with their CVE links, and records a `Trivy filesystem check/fix <version>` entry in
the transversal status: it is the only entry type displayed on the transversal dashboard page, with its
summary split between the fixable vulnerabilities (those for which Trivy knows a fixed version) and all
the reported ones — for example `vulnerabilities: fixable: 2 critical, 20 high; all: 5 critical, 24 high,
14 medium` —, the counts colored per severity (the critical ones in red, the high ones in orange), the
severities in decreasing order, the `all` group dimmed (50% opacity), the `fixable` group omitted when no
vulnerability has a fix, and `no vulnerabilities` in green when the scan is clean. The fixed,
pinned and skipped counts are not summarized anymore, they are in the job logs and on the output page.
A remaining vulnerability whose automatic fix was
attempted but skipped is annotated on the page with the reason (for example a fixed release requiring
a newer Python than the branch), and a collapsed `Skipped fixes` section lists all the skipped fixes of
the run. The output page header links the job logs of the last run. When `trivy.filesystem.auto-fix` is
set to `false`, the vulnerabilities are only reported, no pull request (fix or locking bootstrap) is
created.

#### Container Images Scan (Trivy)

The ArgoCD deployment repositories (`argocd-gs-gmf-apps`, `argocd-gs-ugsp-apps`) reference a large
number of container images that are not visible from a plain dependency scan. The `audit` module
discovers and scans them with [Trivy](https://trivy.dev). The whole feature runs **inside the GHCI
worker pods**:

- The default branch of the repository is cloned into the git worktree cache, no ArgoCD server
  or Kubernetes cluster access is needed.
- The applications are discovered from the `apps/<environment>/[<client>/]<app>/Chart.yaml` tree,
  limited to the configured `environments` (default `["int", "prod"]`, which excludes the
  `apps/example/` test applications). The directory layout (`single` for
  `apps/<env>/<app>/`, `two-level` for `apps/<env>/<client>/<app>/`) is **detected automatically**
  with `app-structure: auto` (the default), so no per-repository configuration is required;
  `excluded-apps` adds optional regex exclusions.
- Each application directory is rendered with `helm dependency update` and `helm template`; the
  container image references are extracted from the generated manifests
  (both `image: <name>:<tag>` strings and `image: {repository, tag|digest}` objects). The
  `helm dependency update` is run without `--skip-refresh` because the subchart repositories are
  not registered with `helm repo add` and, with that flag, Helm fails to resolve them (it looks
  for an index cache of the ad hoc `helm-manager-<hash>` repository that is never written), see
  [helm/helm#11001](https://github.com/helm/helm/issues/11001) and
  [helm/helm#12921](https://github.com/helm/helm/issues/12921).
- Every distinct image reference is scanned exactly once with
  `trivy image --format=json --severity=LOW,MEDIUM,HIGH,CRITICAL,UNKNOWN <image>` (every severity is
  scanned so that the vulnerabilities below the display threshold are counted, not silently dropped),
  with a semaphore
  of 4 concurrent scans, a module-wide `_TRIVY_LOCK` so that two reports never overlap, and an inner
  `_TRIVY_IMAGE_LOCK` around the `trivy image` subprocesses: the BoltDB filesystem scan cache
  supports a single writer, and concurrent processes would fail with
  `cache may be in use by another process: timeout` (see the
  [Trivy troubleshooting](https://trivy.dev/docs/v0.76/guide/references/troubleshooting#cache-lock-errors)).
  An image shared by several applications is therefore **not scanned twice**.
- A temporary `DOCKER_CONFIG` file is written with the registry credentials so that cosign and
  Trivy can pull the images without being rate limited; images of the other registries (like
  `camptocamp.azurecr.io`) are **skipped** with a message, as GHCI has no credentials for them:
  they are not counted as scan errors. For `ghcr.io`, **ghcr.io does not accept GitHub App
  installation tokens to pull private packages** (GitHub platform limitation, the `packages: read`
  permission only covers the REST Packages API): set the `GHCR_USERNAME` and `GHCR_TOKEN`
  environment variables to a **classic PAT with the `read:packages` scope** to scan the private
  images; without them the installation token is used and only the public images can be pulled.
  The Docker Hub credentials are configured with `DOCKERHUB_USERNAME` and `DOCKERHUB_PASSWORD`.
- Before scanning a `ghcr.io` image, the **pull access is verified** by resolving its manifest
  with the same credentials Trivy uses. A private package that cannot be pulled (`DENIED`) or an
  image/tag that does not exist is reported as a scan error with a clear, actionable message
  (the platform limitation and the `GHCR_USERNAME`/`GHCR_TOKEN` solution for a denied pull), and
  cosign and Trivy are not run for it. Without this check Trivy reports a generic
  `unable to find the specified image` error listing the absent local docker, containerd and
  podman daemons first, hiding the real remote cause. A transient registry error does not block
  the scan; when Trivy fails anyway, the reported reason prefers the `remote error` line of its
  output over the local daemon errors.
- The scan errors of the report count the images that failed to scan, the applications whose Helm
  chart failed to render and, for the published images, the tags whose digest could not be
  resolved (tags that are simply not published yet are skipped, not counted). A tag that cannot be
  resolved is displayed with its error badge on the pages of the versions that publish it, and
  counted in their per-version summaries. The job is in error when nothing was scanned
  successfully, and a report with scan errors is never displayed as `no vulnerabilities`. On the
  dashboard, each per-version line carries the status of its own version (nothing scanned
  successfully for it means `[Error]`), stored entries from before this status inherit the one of
  the aggregate entry.
- The image scans prefer the **SBOM attestation** over pulling the image (see
  [SBOM attestation scans](#sbom-attestation-scans)).
- The Trivy database cache is written to `/var/www/.cache/trivy` (the same writable directory
  pattern as `/opt/fnm/node-versions`), the container entrypoint does not need any extra
  `emptyDir` mount.

Every `trivy (<branch>)` job creates or updates the
`/output/<owner>/<repository>/trivy-images-<branch>` **summary** page, listing per application the
container images it uses with, for each image, its count of vulnerabilities at or above
`trivy.image.severity-threshold` (default `critical`) and the `fixable: …; all: …` breakdown of its
vulnerabilities by severity, counting all the scanned severities: the vulnerabilities for which
Trivy knows a fixed version, then all of them — for example `fixable: 1 critical, 73 high; all: 26
critical, 499 high, 1094 medium, 861 low` —, the `fixable` group omitted when no vulnerability has
a fix, colored per severity like on the transversal dashboard (the `all` group dimmed). Each image
with at least one vulnerability, at or below the threshold, gets a link to a **detail**
page `/output/<owner>/<repository>/trivy-images-<branch>--<image slug>` — the image reference
lower-cased, non-alphanumeric characters replaced by `-`, suffixed with a short hash of the reference
for uniqueness — listing its full vulnerabilities (CVE, package, installed version, fixed version,
title) and the applications that use it; the below-threshold ones are listed in a collapsed section
of the page, without their references (never displayed) to keep the page bounded. There is one detail page per distinct image, whatever the
number of applications referencing it, so the page size no longer grows with the product of the
applications and their vulnerabilities. The detail pages of the images that have no more
vulnerability are removed at the end of each run. The page headers list the same `fixable/all`
breakdown across the distinct scanned images. The stored outputs are re-rendered with the current
template, so outputs saved before the breakdown are displayed with the previous `below the display
threshold` texts until the next scan regenerates them. The transversal status gets a
`Trivy images <branch>` entry summarizing the scan (`N applications, M images, fixable: …; all: …`)
with its fixable/total severity counts, displayed on the transversal dashboard overview.

The images that are not accessible from the outside can be visually de-emphasized with
`trivy.image.collapsed-images`, a list of `{application, image}` regex pairs: `application` is
matched on the application directory path, `image` on the image reference **without its digest**
(`@sha256:...`), and an omitted pattern matches everything. A matching image gets a discrete
`[collapsed]` marker next to its badge on the summary page; its vulnerabilities still count in the
page header and in the transversal summary, and are listed on its detail page. Like the other
image scan options, it can be set per repository in the `.github/ghci.yaml` file of the scanned
repository.

The image scan is enabled by default (`audit.trivy.image.enabled`) with `app-structure: auto`, so an
ArgoCD deployment repository needs **no configuration**: the fan-out spawns a `trivy` job as soon
as the default branch has an `apps` directory and a scanned `environment`. Repositories without
ArgoCD applications are therefore unaffected.

The fan-out also handles the case of a repository **without `SECURITY.md`** (both argocd
repositories): instead of pruning all transversal entries, it keeps the `Trivy images <branch>`
entries in `known_types` and continues the daily cleanup, so that a scan result is not erased
every day.

#### Published Images Scan (Trivy)

Repositories that **publish** container images (with
[tag-publish](https://github.com/camptocamp/tag-publish) via a `.github/publish.yaml` file) have
their own images scanned, independently of the ArgoCD applications scan. A single
`trivy-published (<branch>)` job is spawned during the fan-out (daily cron or dashboard checkbox)
on the default branch, when `audit.trivy.image.enabled` is set (default) and a
`.github/publish.yaml` file exists:

- The image references are derived from the publish configuration for **all the supported versions**
  of the `SECURITY.md` file (`<host>/<name>:<tag>`), exactly as the `versions` module builds them.
- Every tag is resolved to its manifest digest through the registry v2 API (`HEAD` on
  `/v2/<name>/manifests/<tag>`, `Docker-Content-Digest`), with a short-lived pull token exchanged
  from the GitHub App installation token for `ghcr.io`. Because the published tags are floating
  (`latest`, `main`, `test`, `<version>`, ...), several tags can point to the **same digest**: they
  are grouped, and each distinct digest is scanned **once**. A tag that is not published (404) is
  skipped, it is not an error. Each digest is attributed to the versions that publish it through a
  `{version}` tag pattern; a digest reached only through floating tags is attributed to **no
  version**.
- Each distinct digest is scanned with `trivy image --format=json <host>/<name>@<digest>`, sharing
  the `_TRIVY_LOCK` and the Trivy database cache with the other Trivy jobs. A temporary
  `DOCKER_CONFIG` file is written with the registry credentials described above: pulling the
  private `ghcr.io` images requires the `GHCR_USERNAME`/`GHCR_TOKEN` classic PAT, the GitHub App
  installation token only gives access to the public images.

Every `trivy-published (<branch>)` job creates or updates one page per published version,
`/output/<owner>/<repository>/trivy-published-<branch>--<version>`, listing per scanned image its
repository, digest, the equivalent tags and the supported versions that publish it, the reported
vulnerabilities at or above `trivy.image.severity-threshold` and the same `fixable: …; all: …`
breakdown of its severities as on the ArgoCD images pages (the ones below the threshold are counted
and displayed, and listed in a collapsed section of the image block); an image published by several
versions is displayed on each of their
pages. The `/output/<owner>/<repository>/trivy-published-<branch>` aggregate page lists the versions
with their counts and a link to each version page, and details the images reached only through
floating tags. The transversal status gets a `Trivy published images <branch>` entry
summarizing the scan (`N images (M tags), fixable: …; all: …`) with its fixable/total severity
counts, with an additional **per-version summary**: the number of distinct image digests, the
vulnerability counts by severity, the counts of the vulnerabilities with a known fix, the scan
errors and the URL of the version page, for every version publishing
images through a `{version}` tag pattern, and the same (without URL) for the images reached only
through floating tags. The dashboard renders this per-version data as one `Published N images` line
per version. The scan shares the
`trivy.image` configuration (and its `severity-threshold` option) with the ArgoCD
container images scan; there is no separate configuration block.

#### SBOM attestation scans

Before pulling an image, both container image scans (`trivy` and `trivy-published`) try to scan
the **SBOM attestation** instead, which avoids downloading the image layers:

- On `ghcr.io` images only (the registry we can map back to a GitHub organization), cosign is
  run: `cosign verify-attestation <image> --type=cyclonedx`, with the certificate OIDC issuer
  restricted to `https://token.actions.githubusercontent.com` and the certificate identity to
  `^https://github.com/<organization>/`, the organization owning the image namespace. An
  attestation published from another account is therefore never trusted.
- When the verification succeeds, the CycloneDX document (a few megabytes, against hundreds for
  the full image) is extracted from the attestation payload and scanned with
  `trivy sbom --format=json --severity=<severities> <file>`, the same severity list as the image
  scans; the pages mark those results with `[via SBOM]`.
- When there is no attestation, when the signature does not verify, or when cosign fails, the
  scan silently falls back to `trivy image`, which is the only possibility for most third-party
  images.

The SBOM attestations of our images are published automatically by
[tag-publish](https://github.com/camptocamp/tag-publish) since version 1.4.0 (the `sbom` property
of the Docker images, enabled by default); the images published before that version have none
until they are published again.

#### Pull Request Scan (Trivy)

Every `opened`, `reopened` or `synchronize` pull request event spawns a
`trivy-pull-request (<number>)` job that scans the head of the pull request in the worker:

- The head is fetched with the `refs/pull/<number>/head` ref of the repository cache, which
  also covers the pull requests opened from a fork.
- `trivy fs --scanners=<scanners> --severity=<severity> --format=json .` scans the whole tree
  for the configured scanners (`secret` and `misconfig` by default).
- `trivy config --severity=<severity> --format=json .` runs once on the whole tree, so the
  findings carry the repository-relative path of their file and the `paths` entries of the
  ignore file match (Trivy reports only the base name when a single file is scanned). The
  findings are then reported per file, for the files matching one of the `config-targets` glob
  patterns, matched recursively from the root of the repository (`Dockerfile*` and
  `Containerfile*` by default).
- The `--ignorefile` argument is added with the configured `ignore-file` path
  (`.github/.trivyignore.yaml` by default, in `audit.trivy.pull-request`) only if the file
  exists in the pull request. When `ignore-file` is not configured, `.github/trivyignore.yaml`
  is used as a fallback if `.github/.trivyignore.yaml` does not exist.
- The scan is serialized by `_TRIVY_PULL_REQUEST_LOCK` and uses the same Trivy database cache
  as the container images scans (`/var/www/.cache/trivy`); this is safe because `trivy fs` and
  `trivy config` use the memory scan cache and the vulnerability database is opened read-only.

The findings do not fail the pull request: the check run is completed with the
`action_required` conclusion (orange warning) and lists up to 50 findings per command
(severity, rule, file, line, title) in its summary. The check run is red only when Trivy
itself failed to run (tool error or timeout), and green when there is no finding. The scan is
enabled by default; set `audit.trivy.pull-request.enabled` to `false` in `.github/ghci.yaml`
to disable it (the check run then succeeds with a `disabled` message).

Add a `.github/.trivyignore.yaml` (or `.github/trivyignore.yaml`) file in the repository to
ignore known false positives, for example:

```yaml
ignores:
  - ids:
      - generic-api-key
    paths:
      - tests/**
```

The check is advisory: required status checks should not be configured on it, it is meant to
attract attention on new secrets or Dockerfile misconfigurations.

#### Configuration Migration

The Snyk audits have been removed from GHCI, but a repository may still configure them in its
`.github/ghci.yaml` file. The `daily` event also spawns a `config-migration` job that removes the
`audit.snyk` and `audit.snyk-code` keys from the `.github/ghci.yaml` file of the default branch and
opens an auto-merged pull request (branch `ghci/audit/config-migration`) when they are present. The
removed keys are ignored at runtime since the removal (module configurations are `TypedDict`s read
with `dict.get`), so an unmigrated repository keeps working; the pull request only keeps the
configuration clean. The keys to remove are listed in `_REMOVED_CONFIG_KEYS` for future feature
removals.

#### Version Update Pull Requests

For projects using the `ci/dpkg.yaml` file format, the module checks for outdated dependencies and creates pull requests with updated versions. This keeps dependencies up-to-date and reduces technical debt.

#### Issue Management

If errors occur during the scanning or PR creation process, or if pull requests remain open for too long (> 5 days), the module creates issues to alert the project maintainers.

#### Cleanup and Clean Situation Report

The daily `cleanup` job (also triggered when `SECURITY.md` is removed from the default branch) removes the leftovers of versions that are no more supported:

- Close the `ghci/audit/{dpkg,renovate,trivy-filesystem}/<version>` branches and their pull requests, including the branches left behind by merged or manually closed pull requests.
- Close the related bot issues (`Pull request Audit ... is open for N days`), including the `Cleanup Renovate configuration` ones.
- Delete the Trivy images outputs (`/output/<owner>/<repository>/trivy-images-<branch>`, its per-image detail pages `trivy-images-<branch>--<image slug>` included) and the Trivy dependencies outputs (`/output/<owner>/<repository>/trivy-filesystem-<version>`) of the removed versions.
- Clear the dashboard checks when `SECURITY.md` is removed.

The cleanup job additionally removes every leftover of the **removed Snyk audit**, whatever the version: the `ghci/audit/snyk/<version>` branches and their pull requests, the `Pull request Audit Snyk check/fix <version>` issues and the `snyk-<version>` outputs. These temporary cleanups are tracked for removal in `camptocamp/github-app-geo-project#1613`.

The Dpkg/Trivy fan-out job additionally prunes the transversal dashboard entries (`Dpkg <version>`, `Trivy filesystem check/fix <version>`, `Trivy images <branch>`) and the legacy vulnerability sections (`=== <version>` in the dashboard issue, also the removed Snyk audit leftovers) of the versions removed from `SECURITY.md`.

The `cleanup` job reports the resulting situation in the output of its check run (`Cleanup: Everything is clean`, or `Cleanup: N leftover(s) removed` with the details of what was removed) and as a `Cleanup` entry in the transversal dashboard.

### Configuration Options

You can configure the audit module behavior through the `.github/ghci.yaml` file.

[Configuration reference](https://github.com/camptocamp/github-app-geo-project/blob/master/AUDIT-CONFIG.md).

#### Transversal Dashboard

The vulnerability dashboard is displayed on the web UI at `/dashboard/audit` (the transversal dashboard).

The overview page is simplified: for each repository it lists the branches, with one line per Trivy
check under every branch, all colored per severity:

- `code`: the summary of the `Trivy filesystem check/fix <branch>` entry — for example
  `vulnerabilities: fixable: 2 critical, 20 high, 14 medium; all: 5 critical, 24 high, 14 medium` —
  listing the vulnerabilities that have a known fix, then all the reported ones in a dimmed (50%
  opacity) group, in decreasing severity order; the `fixable` group is omitted when no vulnerability
  has a fix. The default branch gets its `code` line too when a `SECURITY.md` is present;
- `Published N images`: the published container images of that version, built from the per-version
  summary of the `Trivy published images <branch>` entry: the image count and, when any, the
  `vulnerabilities: fixable: …; all: …` counts by severity (the `all` group dimmed) and the scan
  errors; the images reached only through floating tags are grouped on a `floating tags` line of the
  scanned branch;
- `ArgoCD images`: the `Trivy images <branch>` entry, displayed with the fixable/all vulnerability
  counts like the `code` line, followed by the neutral application and image counts, so that the
  ArgoCD deployment repositories that have no `SECURITY.md` (and therefore no Trivy filesystem
  check) appear in the dashboard.

A branch without any finding shows its name only, a failed scan is flagged with an `[Error]` marker
on its line, and a published entry stored before the per-version summaries existed keeps a single
`Published images` line with its aggregate summary until the next scan. The other check entries
(Dpkg, Renovate, Cleanup, …) are still recorded in the transversal status and reported in the
job check runs, but they are not displayed on the overview; a repository without any Trivy entry
does not appear.

The repository links navigate to the dashboard filtered to a single repository with
`?repository=<owner>/<repo>`. This filtered page shows the full details: every check entry of the
repository (the global checks and, per branch, all the check types) with its summary — the Trivy
filesystem ones colored per severity —, its `[Error]` marker and the `Logs`/`Output`/`Pull request`
links. The published container images are also split per version like on the overview: every version
section gets its `Published N images` line linking the scan job logs and the
`trivy-published-<branch>--<version>` detail page, and the scanned branch keeps the aggregate
`Trivy published images <branch>` entry (with the logs and the aggregate output) and its
`floating tags` line (with the logs and the aggregate output too). The detailed reports are also accessible
from the `Output` page linked in the pull request bodies and from the project page
(`/project/<owner>/<repository>`, `Last outputs`).

You can control which vulnerabilities appear on the output pages; the dashboard summary counts every reported severity:

- `trivy.filesystem.dashboard-severity-threshold` — same, for the Trivy dependencies output page (default: `critical`)
- `trivy.image.severity-threshold` — minimum severity level displayed with full details on the Trivy
  container images and published images output pages (default: `critical`); all the severities are scanned,
  the vulnerabilities below the threshold are counted and displayed, and their details are listed in a
  collapsed section of the image detail pages
- `trivy.filesystem.excluded-files` — same, for the Trivy dependencies output page
