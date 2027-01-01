# Changelog

## 2027-01-01

### Fixed

- The `pull-request-links` job (and any job validating a cached GitHub response) no longer fails with `ValidationError: Invalid JSON: trailing characters` when the response body cached in Redis had duplicated stream chunks: `githubkit` is updated to 0.18.2 with hishel v2, whose storage reads back the chunk count recorded at write time instead of the Redis list length. The custom storage that ignored timeout errors on close is dropped, `githubkit` now keeps the externally managed Redis client unclosed since 0.18.2. The Redis key prefix of the cache moves to `githubkit2-`, as hishel v2 uses another data type for the index keys that hishel 1.4 wrote.

## 2026-12-22

### Changed

- **Audit**: The `fixable: …; all: …` severity counts of the `trivy-images-<branch>` summary and detail pages, and of the `trivy-published-<branch>` pages and version lines, are now colored by severity like on the transversal dashboard (the `all` group dimmed), instead of being displayed as one gray text.

## 2026-12-18

### Added

- **Audit**: The container images reports now show the severity counts split between the vulnerabilities that have a known fix and all of them — `fixable: 11 critical, 73 high, 47 medium, 3 low; all: 11 critical, 76 high, 55 medium, 6 low` — on the `trivy-images-<branch>` summary and detail pages, on the `trivy-published-<branch>` pages and version lines, and on the `Trivy images` / `Trivy published images` lines of the transversal dashboard, replacing the sole count of the vulnerabilities below the display threshold. A scan whose every image failed to scan, to render or to resolve is never displayed as clean, and each published version line of the dashboard carries the error status of its own version.
- **Audit**: The `trivy-images-<branch>` summary now links a detail page for the images whose only vulnerabilities are below the display threshold (badged `[no critical]`), and the detail pages (images and published images) list those vulnerabilities in a collapsed section; they were previously counted but had no details at all.

### Removed

- **Audit**: The `audit.trivy.image.ignore-unfixed` configuration option is removed: the container images reports now show the severity counts split between the fixable ones and all of them, and filtering the unfixed vulnerabilities at the scan would make both groups identical. The vulnerabilities without a fix are now always scanned and reported; repositories that set this key in `.github/ghci.yaml` must remove it, the configuration validation would otherwise reject the unknown key.

### Fixed

- **Patch**: The open `ghci/patch/` pull requests are now matched exactly on the target branch: a branch like `prod-2-10-advance` that only shares a prefix with the target branch `prod-2-10` is no longer reused (and its pull request no longer receives commits based on the wrong branch), and a reusable pull request must also target the branch being patched.
- **Patch**: The artifacts of the previous attempts of a workflow run, still listed by the run artifacts endpoint, are deduplicated by name (the newest one is kept) instead of being applied one after the other and failing with `already exists in index`.

## 2026-12-15

### Fixed

- **Audit**: On the `/dashboard/audit` page filtered to a single repository (`?repository=<owner>/<repo>`), the per-version `Published N images` lines and the `floating tags` line now link the logs of the `trivy-published (<branch>)` scan job, like the aggregate entry; they had no `Logs` link at all.

### Changed

- **Audit**: The published container images lines of the audit dashboard are titled `Published N images` (was `published N images`), and the legacy aggregate line `Published images`.

## 2026-12-14

### Added

- **Audit**: The `trivy-published` scan now stores one detail output page per published version, `trivy-published-<branch>--<version>`, listing the images that version publishes (with their counts and reported vulnerabilities); the `trivy-published-<branch>` page becomes an aggregate listing the versions with their severity breakdown and a link to each version page, and detailing only the images reached through floating tags. The detail pages of versions that are no longer scanned are removed.

### Changed

- **Audit**: On the `/dashboard/audit` page filtered to a single repository (`?repository=<owner>/<repo>`), the published container images are now split per version like on the overview: every version section gets its own `published N images` line linking the version detail page, instead of a single aggregate `Trivy published images <branch>` line, and the floating tags are grouped on a `floating tags` line of the scanned branch.

## 2026-12-13

### Removed

- **Audit**: The Snyk integration is removed from the audit module. The `snyk (<version>)` dependency check/fix jobs, the `audit.snyk` and `audit.snyk-code` configuration, the `Snyk check/fix <version>` dashboard entries and their `/output/<owner>/<repository>/snyk-<version>` pages, the Snyk cloud monitoring and its REST API cleanup, and the `snyk-code-pull-request (<number>)` check are all gone. The dependency vulnerabilities are fully covered by the Trivy dependencies audit (`trivy-filesystem`, already replacing the Snyk auto-fix), the pull request code is still scanned by the Trivy `trivy-pull-request` check (secrets and misconfigurations), and the container images by `trivy` / `trivy-published`. This drops the Snyk coverage of ecosystems that Trivy does not fix without a lock file (a `snyk` binary and the `SNYK_TOKEN` are no longer used by the worker image). The module check title becomes `Audit (dpkg/Renovate/Trivy)` (was `Audit (Snyk/dpkg/Renovate/Trivy)`), required status checks should be updated accordingly.

- **Audit**: A new `config-migration` job (spawned by the `daily` event) opens an auto-merged pull request removing the `audit.snyk` and `audit.snyk-code` keys from the `.github/ghci.yaml` file of the repositories that still configure them; the keys are ignored at runtime since the removal, so no repository breaks in the meantime.

- **Audit**: The transitive dependency floor pins left by the old Snyk audit in the `requirements.txt` and `ci/requirements.txt` files of this repository (with the `not directly required, pinned by Snyk to avoid a vulnerability` comment) are removed.

## 2026-12-11

### Added

- **Audit**: The Trivy dependencies audit (`trivy-filesystem`) now also scans and fixes the default branch when a `SECURITY.md` is present: the default (development) branch is generally not listed in `SECURITY.md`, its dependencies were not audited. The fixes are pushed to the `ghci/audit/trivy-filesystem/<default branch>` branch with auto-merge enabled, and the branch gets its `code` line on the `/dashboard/audit` overview like the stabilization branches.

### Changed

- **Audit**: The Trivy container images scan now verifies the `ghcr.io` pull access before scanning: a private image that cannot be pulled, or an image/tag that does not exist, is reported with a clear, actionable message instead of the misleading Trivy `unable to find the specified image` error, and cosign and Trivy are not run for it. When a scan fails anyway, the reported reason now prefers the remote registry error over the absent local docker/containerd/podman daemon errors.

- **Audit**: New `GHCR_USERNAME`/`GHCR_TOKEN` environment variables (a classic PAT with the `read:packages` scope) used as the `ghcr.io` credentials of the Trivy container images scans: ghcr.io does not accept GitHub App installation tokens to pull private packages (GitHub platform limitation, the `packages: read` permission only covers the REST Packages API), so without this PAT only the public images could be scanned. The denied-access message explains the limitation and this solution.

## 2026-12-10

### Added

- **Audit**: The `trivy-published` scan now stores a per-version summary (distinct image digests, vulnerability counts by severity and scan errors) in its transversal status entry, and the published images report attributes each digest to the versions that publish it through a `{version}` tag pattern instead of attributing the floating tags (`latest`, `main`, …) to every version.

- **Audit**: A check that found no vulnerability is now explicitly summarized as `no vulnerabilities` (displayed in green on the dashboard) instead of an empty summary: this applies to the `Trivy filesystem check/fix <version>` entries and to the `Snyk check/fix <version>` entries (the Snyk scan must also have succeeded, a failed scan is not reported as clean).

### Changed

- **Audit**: The `/dashboard/audit` overview now groups the checks by branch with one line per check instead of a flat list of check entries: under each branch, `code` (the Trivy filesystem audit of the branch), `published N images` (the images published for that version, with their severity breakdown, from the per-version summary of the published images scan), `floating tags` (the images reached only through floating tags) and `ArgoCD images`. A branch with several checks no longer needs to display its full check name; a published entry stored without per-version summary keeps its aggregate line until the next scan.

- **Audit**: On the transversal dashboard (`/dashboard/audit`), the summary of the `Trivy filesystem check/fix <version>` entries now distinguishes the vulnerabilities that have a fix from the ones that don't: it is displayed as `vulnerabilities: fixable: 2 critical, 20 high, 14 medium; all: 5 critical, 24 high, 14 medium`, the `fixable` group counting the vulnerabilities for which Trivy knows a fixed version and the `all` group being dimmed (50% opacity), both still colored per severity; the `fixable` group is omitted when no vulnerability has a fix. The `N vulnerabilities fixed`, `N fixes pinned` and `N package fix(es) skipped` mentions are dropped from the summary: the fix details are in the job logs and the skipped fixes are listed on the output page. A summary stored by an older run is still displayed in the previous format until the next audit run.

- **Audit**: The Trivy container images scans (the ArgoCD applications images and the published images) now request all the severities from Trivy instead of only the ones at or above `trivy.image.severity-threshold` (default `critical`): the vulnerabilities below the threshold are counted and displayed (`1 high, 71 medium, 24 low below the display threshold` on the output pages, `T below the display threshold` in the dashboard summary) but their details are still not stored. An image without any vulnerability at or above the threshold is badged `[no critical]` instead of the misleading `[no vulnerability]` when lower severity findings remain.

- **Audit**: The Snyk summary messages (`N <severity> vulnerabilities`, `N <severity> vulnerabilities can be fixed`) are now sorted by decreasing severity instead of the scan insertion order, consistently with the Trivy filesystem summary.

## 2026-12-09

### Changed

- **Audit**: On the transversal dashboard (`/dashboard/audit`), the summary of the `Trivy filesystem check/fix <version>` entries is colored per severity instead of being entirely red, on the overview page and on the page filtered to a repository (`?repository=<owner>/<repo>`): the `audit-severity-critical`/`audit-severity-high`/`audit-severity-medium`/`audit-severity-low` classes are used, the severity counts are listed in decreasing severity order (previously the alphabetical order put `low` between `high` and `medium`), and the skipped fixes are summarized as `N package fix skipped`/`N package fixes skipped` instead of `N fixes skipped`; mentions without severity (`N vulnerabilities fixed`, `N fixes pinned`) stay in the normal text color. A summary stored by an older run, that has no per-severity breakdown, is still displayed entirely in red until the next audit run.

- **Audit**: The `trivy-images-<branch>` output page of the ArgoCD container images scan is split: it now renders a summary listing, per application, the images with their count of critical vulnerabilities, and every image with a reported vulnerability gets its own detail output page `trivy-images-<branch>--<image slug>` (linked from the summary, listing its full vulnerabilities and the applications that use it), so the no more pages that grow with the product of the applications and their vulnerabilities. The detail pages of the images that have no more vulnerability are removed at the end of each run.

- **Audit**: The vulnerabilities below the display threshold are not stored anywhere anymore: the Trivy container images scans request from Trivy only the severities at or above `trivy.image.severity-threshold` (default `critical`), and the `snyk-<version>`, `trivy-filesystem-<version>`, `trivy-images-<branch>` and `trivy-published-<branch>` output pages drop their collapsed `Vulnerabilities below the display threshold` sections. The severity counts in the pull requests and in the dashboard summaries are unchanged.

- **Audit**: The `/dashboard/audit` overview page now also lists the `Trivy images <branch>` and `Trivy published images <branch>` entries: the ArgoCD deployment repositories, that have no `SECURITY.md` and therefore no Trivy filesystem check, are visible in the dashboard (a branch carrying several Trivy checks is displayed with the full check name).

### Fixed

- **Audit**: The dashboard filtered to a single repository (`/dashboard/audit?repository=<owner>/<repo>`) shows again the full details of every check (the global checks and, per branch, all the check types: Snyk, Dpkg, Trivy images, Trivy published images, Trivy dependencies, Renovate, Cleanup, …) with the `Logs`/`Output`/`Pull request` links. The simplification of the transversal dashboard to the Trivy filesystem summaries now only applies to the unfiltered overview page.

## 2026-12-04

### Added

- **Audit**: New `audit.trivy.image.collapsed-images` option for the Trivy images scan of the ArgoCD applications: a list of `{application, image}` regex pairs (`application` matched on the application directory path, `image` matched on the image reference without its `@sha256:...` digest, an omitted pattern matches everything) whose vulnerabilities are all displayed collapsed on the `trivy-images-<branch>` output page, with a discrete `[N critical – collapsed]` badge instead of the red one, for the images that are not accessible from the outside. The header and transversal dashboard counts are unchanged, and the option can be set per repository in its `.github/ghci.yaml` file.

### Changed

- **Audit**: The Trivy container images scans (ArgoCD applications images and published images) now report every severity: `audit.trivy.image.severity-threshold` (default `critical`) becomes a display threshold, the vulnerabilities at or above it are listed directly on the `trivy-images-<branch>` and `trivy-published-<branch>` output pages and the ones below are listed in a per-image collapsed `Vulnerabilities below the display threshold` section, consistently with the dependencies output pages. An image with only lower severity findings is now badged `[no critical vulnerability]` instead of `[no vulnerability]`.

- **Audit**: The default of `audit.trivy.filesystem.dashboard-severity-threshold` is changed from `high` to `critical`: the `trivy-filesystem-<version>` output pages list only the critical vulnerabilities directly, the high and lower ones moving to the collapsed `Vulnerabilities below the display threshold` section. The fixes are unchanged, they are still applied at or above `fix-severity-threshold` (default `high`).

- **Audit**: Simplify the transversal dashboard (`/dashboard/audit`): for each repository it now lists the branches with only the summary of the `Trivy filesystem check/fix <version>` check (for example `5 critical vulnerabilities, 24 high vulnerabilities, 14 medium vulnerabilities, 1 fixes skipped`), displayed in red. A branch without any finding shows its name only, and a failed scan is flagged with an `[Error]` marker. The other check entries (Snyk, Dpkg, Trivy images, Trivy published images, Renovate, Cleanup, …) are still recorded and reported in the job check runs, but they are no longer displayed on the page, and the `Logs`/`Output`/`Pull request` links are removed; the detailed reports remain accessible from the pull request bodies and from the project page (`Last outputs`).

### Fixed

- **Audit**: The `Failed to scan the image` errors of the Trivy container images reports now include the failure reason extracted from the Trivy output (for example `DENIED: DENIED` for a private image the GitHub application cannot pull, or `timeout` when the scan was killed), instead of a bare message that gave no actionable information.

- When the Redis cache is unavailable (timeout, connection error), getting the GitHub application no more fails: the authentication request is retried with an un-cached client, and the cached token storage degrades to a cache miss. Previously a Redis outage replaced the GitHub application permissions and events check of the home page by a raw `Timeout reading from …` error.

## 2026-12-03

### Changed

- **Audit**: The Trivy pull request scan also supports `.github/trivyignore.yaml`: when `audit.trivy.pull-request.ignore-file` is not configured, it is used as a fallback if `.github/.trivyignore.yaml` does not exist in the pull request.

### Fixed

- **Audit**: The `paths` entries of the Trivy ignore file are now honored by the `trivy config` scan of the pull requests: the scan is run once on the whole tree instead of once per target file, because Trivy reports the base name of the file as the result target when a single file is scanned, and the ignore paths, relative to the repository root, never matched. The findings are still grouped and reported per `config-targets` file in the check summary.

## 2026-12-01

### Changed

- **Audit**: The Snyk and Trivy dependencies pull request bodies are slimmed down: the `Fixes not applied` section and the collapsed raw fix output are no longer embedded in the body (they were duplicated and nested markdown sections), the applied fixes, the skipped fixes with their reason and the raw fix command output are now written to the job logs, still linked from the body. The output pages (`snyk-<version>` and `trivy-filesystem-<version>`) link the job logs of the last run (a new `job_id` column on the `output` table, see the database migration), and the `trivy-filesystem` page annotates the remaining vulnerabilities whose fix was attempted and skipped with the reason (for example a fixed release requiring a newer Python than the branch), with a collapsed `Skipped fixes` section listing all of them.

## 2026-11-30

### Fixed

- **Audit**: The Trivy container images scan of the ArgoCD repositories no more reports a scan error for every private or rate limited image. The `trivy` job was run without registry credentials (unlike `trivy-published`): cosign and Trivy failed with `UNAUTHORIZED: authentication required` on the private `ghcr.io` images, and Docker Hub images were rate limited; a temporary `DOCKER_CONFIG` file is now written with the GitHub App installation token (and the Docker Hub credentials when configured) and passed to both commands. The concurrent `trivy image` subprocesses sharing the BoltDB filesystem scan cache are now serialized by an inner `_TRIVY_IMAGE_LOCK`, they failed with `cache may be in use by another process: timeout` when several scans overlapped (the daily job with the pull request scans). Finally, images of registries GHCI has no credentials for (like `camptocamp.azurecr.io`) are reported as skipped with their reason instead of being counted as scan errors.

- **Clean**: The `on-type` value of the `clean.git` entries that match the deletion of a branch is renamed from `feature_branch` to `branch`: the module does not classify the deleted branches (it emits one uniform action for all of them), and the event type `branch` never matched the documented `feature_branch` value, so an entry restricted to deleted branches was silently never processed. No project configuration uses this key today (the default `all` matches everything).

- **Clean**: The Docker images built from a deleted branch are now cleaned. The `versions_type` of the `tag_publish` configuration (`feature_branch`, `stabilization_branch`) is compared with the branch versions of the deleted branch, while the raw event type `branch` never appeared in that list, so the branch images were always skipped.

## 2026-11-29

### Changed

- **Audit**: The `trivy config` targets of the pull request scan (`audit.trivy.pull-request.config-targets`) are now glob patterns matched recursively from the root of the repository, and the default is `["Dockerfile*", "Containerfile*"]`: every Dockerfile or Containerfile of the pull request is scanned, not only the one at the root.

## 2026-11-27

### Added

- **Audit**: Scan the container images published by a repository with Trivy. A new `trivy-published (<branch>)` job is spawned during the daily fan-out (or when the `trivy-published` dashboard checkbox is checked) for the repositories that have a `.github/publish.yaml` file. The image references of all the supported versions of the `SECURITY.md` file are derived from the publishing configuration, each floating tag is resolved to its manifest digest through the registry v2 API (`ghcr.io` with the GitHub App installation token, Docker Hub with the registry credentials), and every distinct digest is scanned once with `trivy image`: the tags sharing a digest are grouped and reported together with the versions that publish them. The result is published to the transversal dashboard as a `Trivy published images <branch>` entry linking the `/output/<owner>/<repository>/trivy-published-<branch>` page, and the `cleanup` job prunes the output. The scan shares the `audit.trivy.image` configuration with the ArgoCD container images scan; it requires the `packages: read` permission to pull the private images.

- **Audit**: Scan the head of every pull request with Trivy, as a new `trivy-pull-request (<number>)` job: `trivy fs` with the `secret` and `misconfig` scanners and `trivy config` on the `Dockerfile`, restricted to the `HIGH` and `CRITICAL` severities. The scan runs in the GHCI worker pods on the `refs/pull/<number>/head` ref (pull requests opened from a fork included). The findings do not fail the pull request: the check run is completed with the `action_required` conclusion (orange warning) with the list of the findings in its summary, and is red only when Trivy itself failed. The `--ignorefile=.github/.trivyignore.yaml` argument is added only when the file exists in the pull request, and the scan is enabled by default (disable it with `audit.trivy.pull-request.enabled: false` in `.github/ghci.yaml`). The check runs are now completed with a `success`, `failure` or `action_required` conclusion, according to the new `action_required` field of the module result.

- **Audit**: Scan and fix the Python dependencies of the stabilization branches with Trivy, replacing the Snyk auto-fix for this ecosystem. The new daily `trivy-filesystem (<version>)` job runs `trivy fs --scanners vuln` on the branch (the dependencies are not installed anymore in the audit environment, so the rescan honestly confirms the fixes) and creates a pull request on `ghci/audit/trivy-filesystem/<version>` with the fixes of the packages having a vulnerability at or above `trivy.filesystem.fix-severity-threshold` (default `high`, the transitive churn is kept low): for Poetry projects the `poetry.lock` entries are bumped minimally to the fixed version, direct or transitive, through a temporary constraint and two conservative `poetry lock` runs, the `pyproject.toml` is left untouched and the result is validated with `poetry check --lock`; for requirements files the pins are bumped, vulnerable packages that are not listed get a `>=` floor, and each edited file is validated with `pip install --dry-run` and reverted if it does not resolve anymore. Fixed releases requiring a newer Python than the branch one (PyPI `Requires-Python` versus `.tool-versions`) are never pinned. The result is published to the transversal dashboard as a `Trivy filesystem check/fix <version>` entry linking an `/output/<owner>/<repository>/trivy-filesystem-<version>` page listing the remaining and the ignored vulnerabilities (reasons read from the `.trivyignore.yaml` files), the skipped fixes are listed in the pull request with their reasons, and the `cleanup` job handles the new branches and outputs. Pipenv and the other ecosystems are reported, not fixed.

- **Audit**: Fix the npm dependencies in the Trivy dependencies audit. The `package-lock.json` results of the `trivy fs --scanners vuln` scan are now parsed and, for the packages at or above `trivy.filesystem.fix-severity-threshold`, `npm audit fix --package-lock-only --ignore-scripts` is run once per project directory (no `node_modules` installed, no lifecycle script executed, with the Node.js version pinned by the repository installed on demand with fnm), the fixes confirmed by the rescan go to the `ghci/audit/trivy-filesystem/<version>` pull request, and the exact `package.json` pins that npm widened with a range are restored. Packages with no fix inside the current ranges are left to Renovate and reported as skipped fixes.

- **Audit**: Fix the Java dependencies of the Gradle projects, on the same `trivy-filesystem (<version>)` job. Trivy reports the vulnerable Maven coordinates (`group:artifact`) of the committed `gradle.lockfile` files (result type `gradle`); the coordinate is bumped in the source of truth — first the version catalog `gradle/libs.versions.toml` (`version.ref` key or literal `version`), then an inline `group:artifact:version` in the `build.gradle` / `build.gradle.kts` scripts — and the lock files are regenerated with `./gradlew --write-locks dependencies`, the JDK compatible with the project Gradle version being selected automatically. The applied fixes are confirmed by the rescan; a coordinate that cannot be located, or a regeneration that fails, is reverted and reported as skipped. The fixed releases are ordered with a Maven-aware comparison and the versions it cannot model safely are skipped. When a Gradle project has no committed lock file, a separate bootstrap pull request is opened on `ghci/audit/trivy-gradle-lock/<version>` that enables dependency locking on the resolvable runtime and compile configurations and generates the lock files; this pull request is **never auto-merged** and the fixes follow once it is merged.

### Changed

- **Audit**: The default of `snyk.auto-fix` is now `false`: Snyk keeps scanning and reporting the vulnerabilities but does not change the files, does not create fix pull requests and does not enable auto-merge on them anymore, the Python dependency fixes are done by the Trivy dependencies audit. The previous behavior can be restored per repository or per branch with `audit.snyk.auto-fix: true` in `.github/ghci.yaml`.

### Changed

- **Audit**: The Trivy configuration is reorganized per scan mode: the container images scan keys (`enabled`, `apps-root`, `environments`, `app-structure`, `severity-threshold`, `ignore-unfixed`, `excluded-apps`) move from `audit.trivy.*` to `audit.trivy.image.*`, the new Python dependencies audit keys live in `audit.trivy.filesystem.*`, next to the existing `audit.trivy.pull-request.*`. No repository configures these keys today (all the features are designed to work without configuration), so nothing breaks in practice.

### Removed

- **Audit**: The GitHub Security Advisory creation, never functional (the feature was permanently disabled and the `repository_security_advisories` permission never requested by the deployed applications). The `audit.snyk.advisory-severity-threshold` configuration key disappears.

### Fixed

- **Audit**: The Trivy images scan no more fails to render the Helm charts of the applications that have remote subchart dependencies. The `helm dependency update` was run with `--skip-refresh`, and for the repositories that are not added with `helm repo add` (the usual case in the ArgoCD application repositories, where the dependencies are referenced by URL), Helm then looks for the index cache of the ad hoc `helm-manager-<hash>` repository that is never written and fails with `no cached repository for helm-manager-<hash> found` (see [helm/helm#11001](https://github.com/helm/helm/issues/11001) and [helm/helm#12921](https://github.com/helm/helm/issues/12921)), reported as `chart rendering failed` on the output page (127 of the 148 applications of `argocd-gs-gmf-apps`). The flag is dropped so that Helm downloads the missing repository indexes into its cached Helm home.

## 2026-11-25

### Added

- **Audit**: Scan the container images used by the ArgoCD applications with Trivy, replacing the legacy `snyk-images` GitHub Actions workflow that no longer works (its Snyk token was fetched from the abandoned gopass store). The scan runs entirely in the GHCI worker pods: the applications are discovered by rendering their Helm charts, each distinct image reference is scanned once (an image shared by several applications is not scanned twice), and the result is published to the transversal dashboard as a `Trivy images <branch>` entry linking an `/output/<owner>/<repository>/trivy-images-<branch>` page that lists, for every application, the images it uses with their critical vulnerabilities. Enabled by default (`audit.trivy.enabled`), with automatic detection of the application layout
  (`app-structure: auto`) and a default environment list (`int`, `prod`), so an ArgoCD deployment
  repository needs no configuration: the fan-out only spawns a `trivy` job when the repository has
  an `apps` directory and a scanned environment, leaving every other repository unaffected. The
  fan-out no more prunes these entries when the repository has no `SECURITY.md`. The audit
  dashboard now accepts a `?repository=<owner>/<repo>` filter and the repository titles link to it.
  The `helm` and `trivy` binaries are added to the worker image with a pinned sha256 kept up to
  date by Renovate (`github-release-attachments`).

## 2026-11-23

### Fixed

- **Audit**: The daily `Update Renovate configuration` audit job no more fails with `Error while create commit or pull request` when the `baseBranchPatterns` of the `.github/renovate.json5` file are already up to date. The list was unconditionally reassigned, which rewrote the file with the serialization style of the editor instead of the prettier one: `git diff` saw a formatting-only change, the pre-commit hooks reverted it, and the commit then failed with `nothing to commit, working tree clean`, reported as an error. The value is now only written when it actually differs, and when the hooks revert all the changes the result is the new `NO_CHANGES` status: a success with no commit, that closes the pull requests and issues of the previous runs.

## 2026-11-13

### Changed

- **Patch**: A `.patch` artifact targeting another branch than the run one with a `[<branch>]` suffix is applied through a pull request, it is the designed behavior: the destination branch is never committed directly, the commit lands on a `ghci/patch/<branch>-<run-id>` branch (reused from the previous run when the pull request is still open) and the pull request, with auto-merge enabled, is validated by the CI of the destination branch. This is how maintenance workflows like `Update ngeo <version>` update their stabilization branch, instead of failing with `Failed to push the changes` when the destination branch refuses any direct commit.
- **Patch**: The pull request opened when a direct push is declined now also detects the repository rules rejection (`GH013`, `push declined due to repository rule violations`), in addition to the classic branch protection (`GH006`, `protected branch hook declined`).

## 2026-11-12

### Fixed

- **Queue**: A finished job is no more reported with a check run that stays `in progress` forever. The `404 Not Found` answered by GitHub because of the API eventual consistency (see the 2026-11-11 entry) also reached the `PATCH` that sets the check run to `completed` when the module terminated quickly, in less than a second for the dispatcher. As that update was awaited at the end of the job processing, the exception failed the job after it was already marked as done; the check run stayed `in progress` and the job was never relaunched. The completed updates are now retried on `404` with a backoff, and a check run that cannot be updated only logs an error instead of failing the already terminated job.

## 2026-11-11

### Fixed

- **Queue**: A job is no more failed when GitHub transiently answers `404 Not Found` on the check run that it just created. When a job starts without an existing check run, the application created it with `POST /repos/{owner}/{repo}/check-runs` and immediately updated it to `in_progress` with a `PATCH`; because of the GitHub API eventual consistency the freshly created check run can not be visible yet and the update returned a 404 (`githubkit.exception.RequestFailed`) that failed the whole job, while relaunching it worked because the check run existed in the meantime. The check run of a starting job is now created directly with the `in_progress` status (and its `started_at` date), no update immediately follows the creation anymore; only the relaunched jobs, whose check run already exists, still update it to `in_progress`.

## 2026-11-10

### Fixed

- **Audit**: A Snyk requirement pin whose fixed release needs a newer Python than the branch is no more added to the requirements files. Snyk appends a minimum-version lower bound for every reported vulnerability without checking the branch interpreter, so on a stabilization branch pinned to an older Python (e.g. `2.8` on Python 3.10) the injected `filelock>=4.2.1` or `pillow>=13.0.0` made the Docker image `pip install` fail with `No matching distribution found`, and the audit pull request could never build. The `Requires-Python` of the pinned version is now read from PyPI and, when it is incompatible with the Python version taken from `.tool-versions`, the pin is dropped: it is neither committed nor reported as a fix, and is logged with a `Python-incompatible pins skipped` message.

## 2026-11-09

### Fixed

- **Changelog**: The pull requests that are not merged are no more added to a release, and no more assigned its milestone. The pull requests of a release are looked up with `GET /repos/{owner}/{repo}/commits/{sha}/pulls`, which, as documented by GitHub, returns the merged pull requests **and the open ones** when the commit is not present in the default branch. That is the case of every commit of a stabilization branch, so all the open pull requests of the branch were listed for each of its commits, even the ones that don't contain them at all: a release of the `2.8` branch was filled with every open pull request targeting `2.8`, like the `ghci/audit/dpkg/2.8` ones, and each of them got the milestone of the release, which kept it in the changelog of every later regeneration. Only the merged pull requests are used now, a pull request closed without being merged is not part of a release either, and a commit whose only associated pull requests are unmerged is listed by itself as it was already the case for a commit without any pull request.
- **Changelog**: A release is no more computed from an homonym tag. The tag names were parsed with a prefix regular expression on their three first segments and compared on `(major, minor, patch)` only, so `2.4.0`, `2.4.0rc1`, `2.4.0.dev18` and `2.4.0-dev.13` were all the same tag, and the tags mapping kept only the last one returned by `GET /repos/{owner}/{repo}/tags`, whose order is the Git one and not the version one. Generating the changelog of `2.4.0` on `camptocamp/c2cgeoportal` silently used `2.4.0-dev.13`: the comparison was `2.3.0.dev3...2.4.0-dev.13` (2126 commits dated from 2019) in place of `2.3.4...2.4.0` (1960 commits), while the release stayed named `2.4.0` and its heading stayed `# 2.4.0`, which made the mistake invisible. The whole tag name is now parsed with `packaging.version`, so the pre-releases and the tags with more than three segments (`1.4.5.1`) are all distinct tags, correctly ordered. The tags that are not versions are still skipped with a warning.
- **Changelog**: The pre-releases are never used as the base of a release comparison. The lookup of the previous tag scans every tag of the repository on a major change, and, now that `2.9.0rc1` is a distinct tag that sorts before `2.9.0`, it would have been chosen in place of `2.9.0` as the base of `3.0.0`. The `rc` and `dev` tags are filtered out of that lookup. A repository that has only pre-release tags gets an empty changelog, in place of using a pre-release as a base.
- **Changelog**: The heading of a release body and the title of its job are the tag name, and not its three first segments. The release of the pre-release tag `2.4.0rc1` was titled `# 2.4.0` and the release of the hotfix tag `1.4.5.1` was titled `# 1.4.5`, so two releases could share a heading and a pre-release was indistinguishable from its release. The legacy `release<major>` tags are titled by their name too, `# release1` in place of `# 1.0.0`.

### Changed

- **Changelog**: The commit of a tag is only fetched for the tag of the release being generated, in place of every tag of the repository. The commit date of the other tags was never read: only their name is used, to find the base of the comparison. On `camptocamp/c2cgeoportal` this is 1 `GET /repos/{owner}/{repo}/commits/{sha}` call per job in place of 263, and the invalid tags no more cost an API call before being skipped.
- **Changelog**: The rule that picks the base of a release comparison is documented in the module `README.md` and in the `_previous_tag` docstring. The base of `2.9.0` is `2.8.0` and not `2.8.1`, and the base of `3.0.0` is `2.9.0` and not `2.9.7`: the `.0` of a version line is the tag created with the stabilization branch, while the versions with a non-zero patch are backports committed on that branch only, and are therefore not part of the history of the next version line. This behavior is unchanged, it was only commented as `# Return the first one`.

## 2026-11-08

### Added

- **Backport**: When the `BACKPORT_TODO` conflicts are resolved and the file is removed from the branch, the body of the backport pull request is reset to the clean `Backport of #<number> to <branch>` message followed by a `Conflicts resolved manually` note, instead of keeping the now obsolete conflict resolution instructions. Only a body generated by the application is rewritten, a customized body is left untouched.

### Fixed

- **Changelog**: With `create-release: false`, the module never creates a release anymore. Previously, only the tag creation event was guarded by the option, but the changelog generation flow (triggered by the `release`, `pull_request`, `milestone` and `discussion` events) still created a release for a tag that had none, for example when editing a milestoned pull request. The changelog of an already existing release is still updated.
- **Dashboard**: The dashboard issues are titled with the GitHub application name again (e.g. `Geo GHCI int Dashboard`) instead of the configuration key of the application (e.g. `main Dashboard`). Since the FastAPI migration, the title was built from the internal configuration key (`GHCI__APPLICATION__<KEY>__*`), which is not meaningful for the users. The expected title is now also set on every dashboard issue update, so the existing open issues created with a wrong title are renamed automatically by the application.

## 2026-11-07

### Changed

- **Pull request checks**: The merge commits are now allowed in a pull request whose head branch is the default branch or one of the stabilization branches listed in the `SECURITY.md` file of the same repository (e.g. a `2.9` branch merged forward into `master`). The head branch must belong to the repository itself, a fork branch named like a stabilization branch does not bypass the `check-no-merge-commits` check. The other commit message checks (fixup, squash, first capital, minimum head length, own revert) still apply.

### Fixed

- **Outputs**: The `Last outputs` timestamps of the project pages are refreshed on every successful run again. When a module rewrote an output with strictly identical content (e.g. a daily Snyk report without new or fixed vulnerabilities), the ORM dirty tracking emitted no SQL `UPDATE` at all, so the column-level `onupdate` of `updated_at` never fired and the output looked weeks old even though the audit ran successfully every day. `add_output` now performs an explicit `UPDATE` that always sets `updated_at` to the current database time.

## 2026-11-06

### Added

- **Audit**: The Snyk pull request body has a new `Fixes applied (pins added to requirements files)` section, listing the vulnerabilities addressed by the version pins that `snyk fix` added to the `requirements.txt` files, with the same line format as the `Fixed vulnerabilities` section plus the pinned version. The rescan cannot confirm these fixes: Snyk builds the pip dependency tree from the packages installed in the audit environment, which is not reinstalled after the fix, so until now the pins applied to the requirements files were never reported in the pull request body. The list is derived from the `git diff` taken after `snyk fix`/`npm audit fix` and matched with the scan done before the fix by target file, package name (normalized as defined by PEP 503) and pinned version; the vulnerabilities already confirmed fixed by the rescan are excluded to not report them twice.
- **Backport**: The labels of the source pull request are copied to the backport pull request, so the changelog of the target branch classifies it like the original one (`enhancement`, `bug`, `dependencies`, ...). The `backport <branch>` labels are excluded, to not request a backport of the backport pull request, and the copy is done on every run so a backport pull request also gets the labels added to the source pull request in the meantime. A failing label copy is only logged: the backport pull request is already created and must not be reported as a failure.

### Changed

- **Utils**: `create_pull_request` and `create_commit_pull_request` now return a typed `PullRequestResult` (a `PullRequestStatus` — `CREATED`, `UPDATED`, `STALE` or `ERROR` —, the pull request and a markdown reason message) instead of a `(bool, pull request)` tuple. The voluntary failure used to raise attention on a pull request open for more than 5 days (`STALE`) is now distinguishable from a real error like a push failure (`ERROR`), and the existing not stale pull request is now returned with the `UPDATED` status.
- **Utils**: `create_pull_request` now also updates the title of an existing pull request when it differs, and no more only its body.
- **Audit**: When the audit pull request is open for more than 5 days, the job no more logs the misleading `Error while create commit or pull request` error: the reason (`Pull request #<number> is open for <days> days`, with a link to the pull request) is reported in the check run summary in place of the generic `Module failed`, the dashboard issue title is updated with it, and the transversal status keeps the pull request link. The Renovate jobs now also report their pull request messages in the check run summary instead of the generic `Module failed`.
- **Audit**: The check run name now includes the job action, e.g. `Audit (Snyk/dpkg/Renovate) - repo_event - dpkg (4.0)` in place of `Audit (Snyk/dpkg/Renovate): repo_event`, to distinguish the checks of the parallel jobs (one per type and version) attached to the same commit; the default check output title includes it too. The modules opt in with the new `check_name_per_action` method of the `Module` base class, the other modules keep their historical check name.
- **Backport**: A rerun of a failed backport job is no more blocked by the already existing `ghci/backport/<number>-to-<branch>` branch: the cherry-picks are redone from the target branch, the branch is force pushed and the already opened pull request is reused and updated. The branch is only overwritten when its head commit was committed by the application itself, a branch whose `BACKPORT_TODO` conflicts were resolved and pushed by a human contributor is never clobbered; in that case the job fails with the reason in the check run summary. The declared permissions of the module are also completed with `issues: write` and `pull_requests: write`, which the module already needed to create the labels and the pull requests.

### Fixed

- **Backport**: A failed backport pull request creation is no more reported as a success: the result of `create_pull_request` was ignored, so a push failure (`ERROR`) still ended the job with the `Backport pull request created` summary. The reason of the failure (`Error while creating the backport pull request` for a push error, the stale pull request message otherwise) is now reported in the check run summary, which fails.

## 2026-11-05

### Changed

- **Patch**: An expired artifact, flagged as expired in the run or whose download answers `410 Gone`, is no more silently skipped: the reason is reported in the check output summary, the check run gets a `failure` conclusion and the job ends in `report error` instead of `done`. The other artifacts of the run are still applied, and any other download error still raises and fails the job. An artifact with an empty patch is still ignored without error, because an empty patch means that the workflow produced no change to apply.

### Fixed

- **Docker**: The container entrypoint no more exports `UV_CONFIG_FILE` (a global `uv.toml` with `exclude-newer = "7 days"`, added with the container dependency cooldown). The variable was inherited by every `uv` invocation made while processing the audited repositories (the Snyk resolution of the uv projects by `snyk test --all-projects`, the `uv-lock` `prek` hook of the repositories, Renovate), and `UV_CONFIG_FILE` takes precedence over the project configuration: it overrode the `exclude-newer` setting of the repositories' own `[tool.uv]` and rewrote their `uv.lock` header (`exclude-newer-span = "P2D"` became `"P7D"`). The audit module committed that change and opened a pull request, then the repository CI (which doesn't have the variable) regenerated `P2D` in an `Apply pre-commit fix` commit, leaving an empty pull request (e.g. https://github.com/camptocamp/docker-mapserver/pull/1986) or a pull request polluted with unrelated `uv.lock` churn (e.g. https://github.com/camptocamp/c2cgeoportal/pull/13604), recreated on every audit cycle. The application itself never installs packages with `uv` at runtime (its own installs use `pip`, whose cooldown is kept through `PIP_CONFIG_FILE`), so the uv cooldown is simply removed. With a clean environment the audited `uv.lock` files stay consistent, the next audit runs produce no diff and the existing empty pull requests are closed automatically.
- **Audit**: The transversal dashboard (`/dashboard/audit`) displays the pull request created by an audit job as a clickable `Pull request` link instead of the raw markdown text `[Pull request](<url>)`. The markdown link was built for the check run summary and the issue dashboard, but it was reused as-is in the transversal status `summary`, which the HTML dashboard template renders escaped. The pull request URL is now stored in a dedicated `pull_request_url` field of the transversal status and rendered by the dashboard template next to the `Logs` and `Output` links; the transversal `summary` stays plain text. The entries generated before this fix keep their raw markdown summary until they are regenerated by a next audit run.

## 2026-10-26

### Fixed

- **Versions**: The `pyproject.toml` and `setup.py` files under the `.github` folder are no more collected as published packages. `git ls-files "*/pyproject.toml"` matches at any depth because the Git wildmatch `*` crosses the `/`, so the uv project that installs the publishing tool, `.github/publish/pyproject.toml` added by the separate publishing job pattern, was reported as a PyPI package named after its `[project].name`, and the transversal dashboard listed a package that is published nowhere.

## 2026-10-07

### Added

- **Patch**: A `.patch` artifact can now target another branch than the branch of the workflow run, with the name `<message> [<branch>].patch`: the artifacts of a run are grouped per target branch, and each group gets its own worktree, its own push and its own pull request. This lets a scheduled workflow that runs on the default branch produce changes for the stabilization branches, like the `.po` files refreshed from the running instances, without giving the workflow a personal access token to push a branch and to open the pull request. The override is only honoured for the workflow run events listed in the new `patch.branch_override_events` setting (`GHCI__PATCH__BRANCH_OVERRIDE_EVENTS`, default `schedule`, `workflow_dispatch` and `repository_dispatch`); on any other event, typically a pull request, the artifact is skipped and the reason is reported in the check output summary.
- **Patch**: When the direct push is rejected because the target branch is protected, an open `ghci/patch/<branch>-*` pull request whose head commit was created by the patch module is now reused: the new commit is force pushed on its head branch instead of opening a new pull request. A scheduled workflow that runs daily no more piles up one pull request per run while the previous one is still open, and a pull request whose head commit was pushed by somebody else is never reused. The lookup of the open pull requests also stops on the last partial page instead of asking for one more.

## 2026-10-05

### Fixed

- **Audit**: Fix the Snyk REST API cleanup always failing with HTTP `400` (`SNYK-OPENAPI-0001`, "Parameter 'cli_monitored_before' must be url encoded"): the `cli_monitored_before` query parameter was sent with the `+00:00` ISO offset, the datetimes are now formatted with the URL-safe `Z` UTC suffix (`%Y-%m-%dT%H:%M:%SZ`). Both the post-monitor stale projects pruning and the age-based cleanup of the `cleanup` job were impacted and never deleted anything.
- **Audit**: The Snyk REST API cleanup errors are no more silent: the API failures raise an internal error caught at the cleanup functions boundary, the `cleanup` job reports `Snyk API error(s)` in its check run summary and clean situation report, and its `Cleanup` transversal dashboard entry switches to the `error` status (previously a failing cleanup still reported `Everything is clean`). The post-monitor pruning also adds a `Snyk projects cleanup failed` message to the job output. Failed project deletions are counted and reported as errors too.
- **Docker**: The image installs JDKs instead of JREs (`default-jdk-headless`, `openjdk-{11,17,21}-jdk-headless`): the Gradle builds of the audited repositories use Java toolchains requiring a compiler, and the JRE-only installations made the Gradle dependency analysis fail with `Toolchain installation '/usr/lib/jvm/java-21-openjdk-amd64' does not provide the required capabilities: [JAVA_COMPILER]` (e.g. `mapfish-print`, task `:docs:compileJava`), so `snyk monitor`/`snyk test` failed every day on the Gradle repositories.

## 2026-10-02

### Fixed

- **Changelog**: Deleting a tag no longer recreates it with a new release. The `delete` webhook on a tag was dispatched with the same event data as the `create` webhook (`{"type": "tag"}`), and the release creation of that event data calls `POST /releases` which also creates the missing Git tag on the default branch: a tag removed by mistake (or on purpose) was immediately resurrected with an empty release, the recreated tag fired a new `create` webhook and the new release a `release: created` webhook, which queued more jobs and piled up releases named after the tag. The tag deletion is now a distinct `tag-delete` event data that never creates anything and deletes the releases still pointing to the deleted tag (`404` tolerated, GitHub generally removes the release with the tag).
- **Changelog**: A release is never created for a tag that doesn't exist on the repository anymore. The tag is checked with `git.get_ref` before the creation, so a job queued from a `create` webhook and processed after the tag deletion doesn't resurrect the tag on the default branch anymore.
- **Changelog**: The concurrent release creations don't fail the job anymore. When GitHub answers `422 already_exists` on the `tag_name` because another job created the release in the mean time, the existing release is fetched and updated in place of raising, and the `tag_name` is no longer sent in the release updates (it never changes and is what triggers the `422`).

### Changed

- **Changelog**: The module event data is now a typed Pydantic model (`type`, `version`) in place of an untyped `dict`, the serialized JSON payloads are unchanged and the jobs already in the queue are still loaded.

## 2026-10-01

### Added

- **Audit**: When the Gradle version of the audited repository has no `java-path-for-gradle` mapping, `_select_java_version` now falls back to the newest installed OpenJDK able to run that Gradle version (Gradle 8.x → Java 21, 7.x → Java 17, 6.x → Java 11, looked up in `/usr/lib/jvm`) instead of using the system default Java. This fixes the `snyk monitor`/`snyk test` Gradle failures `Unsupported class file major version 69` caused by the Java 25 now installed in the Docker image, which Gradle ≤ 8 cannot run. Recent Gradle versions (9+) keep using the system default Java, and the explicit `java-path-for-gradle` mapping takes precedence.
- **Audit**: The daily `cleanup` job also deletes, through the Snyk REST API, the `cli` origin projects of the repository that were not re-monitored since too long (new `audit.snyk_api_stale_age` setting, `GHCI__AUDIT__SNYK_API_STALE_AGE`, default 7 days). Unlike the post-monitor pruning, this does not depend on the monitor run result: it removes the leftovers of runs that uploaded projects with unstable names (e.g. Gradle projects named after the random worktree folder) and the projects of references whose monitor fails for a long time. The removed projects are added to the clean situation report.
- **Audit**: When no Snyk organization is configured (`audit.snyk_org` / `SNYK_ORG`), the single organization accessible with the API token is now used automatically; with several accessible organizations a warning is logged and the Snyk REST API cleanup is skipped.
- **Audit**: The Snyk pull request body now lists the CVE fixed by the run in a `Fixed vulnerabilities` section: severity, package name and version, target file, links to the CVE (`nvd.nist.gov`) and to the Snyk vulnerability page, and the version the vulnerability is fixed in. The list is the difference between the `snyk test --json` scan done before `snyk fix`/`npm audit fix` and the one done after them, so it also reports the vulnerabilities fixed by `npm audit fix`. The raw output of the fix commands is moved into a collapsed `<details>` section so the fixed CVE stay readable.

### Changed

- **Utils**: The `GitWorktreeCache` working trees are now created at a deterministic path (`<cache dir>/worktrees/<owner>/<repository>/<sanitized branch>/<repository>`) instead of a random `mkdtemp` folder, and the leftovers of an interrupted run are removed (`git worktree remove --force` + `git worktree prune`) before creating the worktree. The last path element is the repository name, so the tools that derive the project name from the folder name are stable across runs: Gradle repositories without `rootProject.name` in their `settings.gradle` (e.g. `mapfish-print`) were uploading a new randomly named Snyk project (`tmpXXXXXXXX`) on every successful `snyk monitor` run, duplicating the projects daily.
- **Audit**: The Snyk REST API cleanup skip reasons (no token, no organization, no target found) and its removals are now logged at the `INFO` level instead of `DEBUG`, so they are visible in the job logs.

### Fixed

- **Audit**: The Snyk pull request body links the generated/updated output again (`[Logs](...) | [Output](...)`), the `[Output]` link was dropped when the markdown links were removed from the dashboard summary. The `snyk-<version>` output is now created or updated by every `snyk (<version>)` job, even when every vulnerability was fixed or when only vulnerabilities below the dashboard threshold remain, so the link is always present and the URL is stable. Its page displays `No vulnerability found.` when there is nothing to report.
- **Queue**: Jobs whose referenced check run does not exist anymore on GitHub (for example when the branch was deleted after the pull request was closed) are no longer marked as `fail` with an unhandled `404` when they are (re)processed: like the GitHub App not installed on the repository, the job is now marked as `skipped` with a warning log.
- **Dispatcher**: The `workflow_job` webhook events delivered by GitHub with `action: completed` but a stale snapshot of the job (`conclusion` and `completed_at` null, `status` not `completed`) are now normalized before parsing: the `action` is rewritten from the actual job status (`queued`/`waiting`, `in_progress` otherwise), so the payload validates against the matching `githubkit-schemas` webhook model instead of raising a Pydantic `ValidationError` that made the dispatch job fail on every (re)run.

## 2026-09-29

### Added

- **Patch**: Loop protection to avoid an infinite chain of commits when the CI fix is unstable (for example a non-deterministic `pre-commit`). The module refuses to apply a new patch when the last `patch.max_consecutive_commits` commits (default: `10`) of the branch were all created by the patch module (identified by the commit message trailer `From the artifact of the previous workflow run`), or, for a protected branch, when there are already that many open `ghci/patch/<branch>-*` pull requests created by the patch module. The module then fails with an explanatory summary and does not touch the branch; the counter is reset as soon as an other commit is pushed on the branch (or the pending pull requests are closed or merged).
- **Settings**: New `patch.max_consecutive_commits` setting (`GHCI__PATCH__MAX_CONSECUTIVE_COMMITS`, default `10`).

## 2026-09-28

### Changed

- **Audit**: `npm audit fix` and `snyk fix` now use the Node.js version pinned by the audited repository, from its `.nvmrc`, `.node-version` or `.tool-versions` (`nodejs` entry) file at the repository root, in this order of precedence. The version is lazily installed at runtime with `fnm` (`fnm install`, which is a no-op when the version is already installed) and its installation directory is prepended to the `PATH` of the Snyk flow. When no version file is present, or when the installation or the resolution fails, a warning is logged and the Node.js version of the Docker image is used, like before. Previously `npm audit fix` always ran with the image Node.js (and its `npm` major), which could rewrite the `package-lock.json` `lockfileVersion` or fail on the `engines` constraints of the audited project.

### Fixed

- **Audit**: Fix the leftovers that stay behind the daily Snyk/dpkg monitoring. The `ghci/audit/*` branches of merged or manually closed pull requests are now deleted (`close_pull_request_issues` deletes the branch even when no open pull request is found, and tolerates an already deleted reference). The transversal dashboard entries (`Snyk check/fix <version>`, `Dpkg <version>`) and the legacy vulnerability sections (`=== <version>` in the dashboard issue) of versions removed from `SECURITY.md` are now really pruned: the pruning loop iterated on an empty intermediate status and was a no-op since the transversal status update was changed to merge the entries instead of replacing them; the pruning is now done in `update_transversal_status` from the `known_types` computed by the fan-out job (using the mapped version names). The `snyk-<version>` outputs of removed versions are deleted from the database by the `cleanup` job, and the `cleanup` job now closes the `Pull request Audit Cleanup Renovate configuration for version <version> is open for N days` issues that never matched the previously used title.

### Added

- **Audit**: Cleanup of the Snyk cloud projects through the Snyk REST API (Target → Reference → Project structure). After each successful `snyk monitor`, the projects of the branch reference that were not refreshed by the run (dependency files that are not scanned anymore) are deleted, so a reference contains exactly the current dependency files without recreating the projects every day. The daily `cleanup` job deletes all the projects whose `target_reference` is a version removed from `SECURITY.md` (all the references of the repository when `SECURITY.md` is removed); a reference without any project disappears from the Snyk UI. Only the `cli` origin projects are deleted, the cleanup is best-effort (API errors never fail the audit job), and the removed references are added to the `cleanup` job clean situation report.
- **Settings**: New `audit.snyk_token` (`GHCI__AUDIT__SNYK_TOKEN`, defaults to the `SNYK_TOKEN` environment variable used by the Snyk CLI), `audit.snyk_org` (`GHCI__AUDIT__SNYK_ORG`, defaults to the `SNYK_ORG` environment variable, UUID or slug resolved through the API), `audit.snyk_api_url` (`GHCI__AUDIT__SNYK_API_URL`, default `https://api.snyk.io`) and `audit.snyk_api_cleanup` (`GHCI__AUDIT__SNYK_API_CLEANUP`, default `True`) kill switch settings, plus the `audit.timeouts.snyk_api` timeout (`GHCI__AUDIT__TIMEOUTS__SNYK_API`, default 2 minutes). Without a token or organization configured, the REST API cleanup is skipped.
- **Audit**: The daily `cleanup` job reports the clean situation: its check run output displays `Cleanup: Everything is clean` or `Cleanup: N leftover(s) removed` with the details of the removed branches, pull requests, issues and outputs, and a `Cleanup` entry with the same summary is added to the audit transversal dashboard (displayed as a global type, like `Outdated version`).
- **Docker**: The image installs `fnm` (Fast Node Manager, pinned with the `FNM_VERSION` build argument, updated by `Renovate` from the GitHub releases with a regex manager) in `/usr/local/bin`, with `FNM_DIR=/opt/fnm`. Like `/opt/pyenv/versions`, the `/opt/fnm/node-versions` sub folder should be mounted as an `emptyDir` volume on the worker pods in production, so the lazily installed Node.js versions survive the container restarts. The Node.js installed from the project `.nvmrc` (used by `renovate-graph`) is unchanged.
- **Settings**: New `audit.timeouts.node_install` timeout (`GHCI__AUDIT__TIMEOUTS__NODE_INSTALL`, default 10 minutes) for the lazy `fnm install` calls.

## 2026-09-10

### Changed

- **Settings**: `parse_data_size` is renamed to `parse_si_unit` and returns a `float` instead of an `int`. It accepts fractional values (`1.5G`), any trailing unit letter (ignored: `Mo`, `Go`, `MiB`, `Tb`, ...), and uses a multiplier of `1000` when the `i` is absent (SI prefixes: `K`/`KB`, `M`/`MB`, `G`/`GB`, `T`/`TB`) or `1024` when it is present (binary prefixes: `Ki`/`KiB`, `Mi`/`MiB`, `Gi`/`GiB`, `Ti`/`TiB`). The `DataSize` type is renamed to `SiUnit`, and the settings using it (`renovate_graph_max_old_space_size`, the `cache_clean` `*_max_size` and `log_max`) are now floats, which changes their default effective values (for example `3G`: `3221225472` → `3000000000` bytes, `1000M`: `1048576000` → `1000000000` bytes).

## 2026-09-09

### Added

- **Settings**: New `renovate_graph_max_old_space_size` setting (`GHCI__VERSIONS__RENOVATE_GRAPH_MAX_OLD_SPACE_SIZE`, default `3G`): the Node.js V8 heap limit (`--max-old-space-size`) used when running `renovate-graph`. It is passed via `NODE_OPTIONS` so the subprocess is not limited by Node.js's default heap size, which is derived from the host available memory (not the container limit) and can be lower than what big repositories need.

### Fixed

- **Versions**: Fix `renovate-graph` crashing with `FATAL ERROR: Ineffective mark-compacts near heap limit Allocation failed - JavaScript heap out of memory` (return code `-6`, a V8 heap abort, not a Kubernetes/container OOM kill) on large repositories. The subprocess is now run with `NODE_OPTIONS=--max-old-space-size=<MB>` derived from the `renovate_graph_max_old_space_size` setting.
- **Versions**: The `renovate-graph` executions are now serialized by an in-process lock: each instance can use up to `renovate_graph_max_old_space_size` (default `3G`) of Node.js heap, so two concurrent runs could exhaust the container memory. A `versions` job that needs `renovate-graph` while another one is running now waits for it to finish (a debug message is logged while waiting).

### Changed

- **Utils**: The subprocess log messages (`AnsiProcessMessage`) no more list the environment variables that are identical to the system ones. Since callers usually build the subprocess environment from a copy of `os.environ` plus a few overrides, only the added or overridden variables are now shown in the `Environment variable` section (the `TOKEN`/`KEY`/`SECRET` masking is preserved), which removes a lot of noise from the job logs.

### Fixed

- **UI**: The inline `<style>` element of the `versions` module repository dashboard (`/dashboard/versions?repository=<owner>/<repository>`) had no `nonce`, its rules (for example `.dep-unsupported`) were then blocked by the `style-src-elem` Content-Security-Policy directive. The dashboard view now transmits `request.state.nonce` to the module renderers: `render_template` has a new `nonce` parameter because the `Jinja2Templates` context processors are not applied to the `jinja2.Environment` it builds. This also fixes the `audit` module dashboard styles, which were rendered with an empty `nonce` and then blocked too.
- **UI**: The inline `style` attributes are no more emitted: the `limit` input of the `jobs` page filter form uses a rule of the `head_styles` block, and the HTML sanitizer no more allows the `style` attribute on the `a`, `span`, `p`, `div` and `em` elements. The inline style attributes cannot be nonced, they were already blocked by the Content-Security-Policy and allowing them would require an `'unsafe-inline'` source.

## 2026-09-08

### Fixed

- **Docker**: Fix `pyenv` not found at runtime (`FileNotFoundError: 'pyenv'` in the `audit` module): the production worker pods mount an `emptyDir` volume on `/var/www/.pyenv`, masking the `pyenv` sources cloned at that path in the image. `pyenv` is now installed in `/opt/pyenv` (`PYENV_ROOT`), and only the `/opt/pyenv/versions` sub folder should be mounted as a volume in production, so the lazily installed Python versions still survive the container restarts without masking the `pyenv` sources. The image also bakes a bootstrap `python` shim (replaced by the real shims on the first `pyenv install`), so the Snyk `--command=<pyenv root>/shims/python` arguments always resolve.
- **Cache clean**: The `pyenv` cache is cleaned at `<pyenv root>/cache` (based on `PYENV_ROOT`, `/opt/pyenv/cache` with the Docker image) instead of `~/.pyenv/cache`.
- **Queue**: Fix the event loop blocked for minutes by huge `HtmlMessage` log entries (for example the `versions` module dumping the full pygments-highlighted transversal status JSON). `HtmlMessage.to_plain_text` used a throwaway `html_sanitizer.Sanitizer` whose final `lxml` cleaner pass called `drop_tag()` on every element, which is quadratic for highlighted contents with thousands of sibling `<span>`, and every message was fully sanitized twice (console handler + job logs handler). The job timeout could not fire while the loop was blocked and the watchdog reported `event loop is blocked`. The plain text extraction is now linear, based on `html.parser` from the standard library, and the `to_html` / `to_plain_text` conversion results are cached per message instance.

### Added

- **Settings**: New `log_message_max_size` setting (`GHCI__LOG_MESSAGE_MAX_SIZE`, default `10000` characters): the HTML message contents are truncated, with a `... truncated (original size: N characters)` marker, in the log conversion paths (`to_html`, `to_plain_text` and the escaped fallback).

## 2026-09-07

### Changed

- **Docker**: The Python versions are no more compiled with `pyenv` during the image build. `pyenv` is cloned in `/var/www/.pyenv` (the default root, `$HOME/.pyenv`) and the versions are lazily installed on first use (by the `audit` module before `pyenv local`, and before running `prek` when the target repository has a `.python-version` file). The `PYENV_ROOT` environment variable is no more set in the image, `pyenv global` is set to `system`, and the CPython build dependencies (`zlib1g-dev`, `libreadline-dev`, `libssl-dev`, `libffi-dev`, `libsqlite3-dev`, `libbz2-dev`, `liblzma-dev`, `libncurses-dev`) stay installed for source builds.
- **Utils**: New `get_pyenv_root`, `pyenv_python_installed` and `ensure_pyenv_python` helpers. `create_commit_pull_request` installs a plain Python version (`X.Y` or `X.Y.Z`) from the repository `.python-version` before running `prek` (a pyenv virtualenv name is left untouched), and resolves the `pyenv` root without a `pyenv root` subprocess call.

### Added

- **Settings**: The `utils.timeouts.pyenv_install` timeout (`GHCI__UTILS__TIMEOUTS__PYENV_INSTALL`, default 30 minutes) for the lazy `pyenv install` calls.

### Fixed

- **Docker**: The image now installs Node.js 24 (instead of 22), as required by `renovate` 44 / `@jamietanna/renovate-graph` 0.40 (`engines.node: ^24.11.0`). On Node.js 22, the `versions` module failed at runtime with `TypeError: RegExp.escape is not a function`. The Docker build now runs `npm install` with `--engine-strict=true` and a smoke test importing the `renovate` module chain, so similar incompatibilities fail the image build instead of production jobs.

## 2026-09-02

### Changed

- **Clean**: The `clean` module now checks the folders existence on the target branch (with `git ls-tree`) before creating the worktree, and skips the worktree creation and the final `git push` when there is nothing to clean. Previously, a full worktree was created and a no-op push was done even when none of the folders to clean existed.

## 2026-08-31

### Changed

- **Audit**: Audit jobs of the same type on the same repository and branch are now deduplicated in the queue: when a new matching job is queued, the previous similar jobs in `new` status are replaced (marked as `skipped`), and their GitHub check runs are closed as `skipped`. For example, there can be at most one `snyk (1.21)` job in `new` status at a time for a repository.
- **Audit**: The `close-pull-request-issues` job names now include the pull request number, to avoid deduplicating jobs concerning different pull requests.
- **Audit**: The sub-job priorities are reordered to run the shortest jobs first: `cleanup` to `PRIORITY_STANDARD + 1` (31), `outdated` to `PRIORITY_STANDARD + 2` (32), `renovate` to `PRIORITY_STANDARD + 3` (33), the Snyk/dpkg fan-out to `PRIORITY_CRON` (40), `renovate (<version>)` to `PRIORITY_CRON + 1` (41), `dpkg (<version>)` to `PRIORITY_CRON + 2` (42) and `snyk (<version>)` to `PRIORITY_CRON + 3` (43, the slowest). The Snyk/dpkg fan-out priority is lowered from `PRIORITY_CRON + 10` to `PRIORITY_CRON`.
- **Queue**: The `jobs_unique_on` deduplication mechanism is now also applied to the jobs created from module actions and from dashboard issue edits, previously only the jobs created by the dispatcher were deduplicated.

## 2026-08-28

### Changed

- **Audit**: The `pre-commit` subprocess call in the audit module is replaced by `prek`. The audit timeout setting is renamed from `precommit` to `prek` (`GHCI__AUDIT__TIMEOUTS__PREK`).
- **Utils**: `create_commit_pull_request` parameters are renamed from `enable_pre_commit` / `skip_pre_commit_hooks` to `enable_prek` / `skip_prek_hooks`. The redundant `pre-commit` subprocess call is removed; only `prek` is now executed.
- **CI**: GitHub Actions workflow now uses `prek run` instead of `pre-commit run`, with cache keys and artifact names updated accordingly.

### Removed

- **Dependencies**: `pre-commit` is no longer a dependency. `prek` (already present) is the sole Git hook manager.
- **Settings**: The `_UtilsTimeouts.precommit_run` field is removed (redundant with `prek_run`).
- **Settings**: The `_CacheCleanSettings.pre_commit_max_size` field is removed (redundant with `prek_max_size`). The `~/.cache/pre-commit` cache entry is removed from the `cache-clean` module.

## 2026-08-27

### Added

- **Patch**: When the direct push to a protected branch (e.g. `main`) is rejected, the `patch` module now automatically creates a new branch (`ghci/patch/<branch>-<run-id>`) and opens a pull request with auto-merge enabled, instead of failing silently.

### Fixed

- **Queue**: Fix `MissingGreenlet` error on `SIGINT`/`SIGTERM` caused by `HandleSigint` replacing the correct `handle_signal` handler and attempting synchronous database operations in the async event loop. The existing `_requeue_cancelled_job` + `finally` cleanup in `_process_one_job` now handles job re-queueing on shutdown.
- **Queue**: Wrap `session.commit()` in the `_process_one_job` `finally` block with `asyncio.shield()` to protect the commit from being cancelled by a second signal during shutdown.

### Changed

- **Settings**: The `sqlalchemy.url` setting now uses `postgresql+asyncpg://` directly. The `sync_url` and `async_url` computed properties are removed. Update `GHCI__SQLALCHEMY__URL` environment variable to include the `+asyncpg` driver prefix.

### Removed

- **Dependencies**: `psycopg2` is no longer a dependency (the synchronous PostgreSQL driver was only used by the removed `HandleSigint` signal handler).

## 2026-08-26

### Fixed

- **Patch**: The `patch` module no longer crashes on `workflow_job` webhooks whose job steps carry a `pending` status (e.g. `completed.workflow_job.steps[i].status`). Such payloads previously raised a Pydantic `ValidationError` because `githubkit-schemas` only accepts `queued`, `in_progress` or `completed`. Invalid step statuses are now rewritten to `queued` before parsing.

## 2026-08-25

### Added

- **Queue**: On shutdown (`SIGTERM` or `SIGINT`), the interrupted jobs are now logged (visible in the job logs) and put back to `new`, to be reprocessed on the next start, instead of being definitively marked as `fail`.
- **Queue**: Log a message when the process starts and when a shutdown signal is received, to easily find the restarts in the container logs.
- **Health check**: `ghci-health-check` now prints explicit messages when the process-queue event loop seems blocked (warning from half of the timeout, error when marking the container as unhealthy).
- **Health check**: `ghci-health-check` now uses `py-spy` to dump real-time stack traces of the `process-queue` process when the event loop appears blocked, showing exactly where each thread is stuck.

### Changed

- **Queue**: `SIGTERM` and `SIGINT` now use the same graceful shutdown path: the tasks are cancelled and waited (the jobs cleanup, logs flush and commit are done), instead of abruptly stopping the event loop.
- **Health check**: `ghci-health-check` uses `py-spy dump` instead of `cat /var/ghci/job_info` for diagnostic output, providing real-time OS-level thread stack traces even when the event loop is completely frozen.

### Removed

- **Queue**: The synchronous `SIGINT` handler is replaced by the unified graceful shutdown path (it also did a blocking database call in the event loop).
- **Queue**: The `/var/ghci/job_info` file is no longer written by `_PrometheusWatch`. The health check now relies on `py-spy` for real-time stack traces, making the periodically-updated job info file obsolete.

## 2026-08-24

### Added

- **Versions**: The `renovate-graph` subprocess log level is now configurable via `GHCI__VERSIONS__RENOVATE_GRAPH_LOG_LEVEL` (default: `info`). Set to `debug` to get Renovate debug logs.

## 2026-08-22

### Added

- **Settings**: All hardcoded timeouts across modules are now configurable through Pydantic settings, organized per module (`settings.<module>.timeouts.<operation>`). Affected modules: `utils`, `audit`, `versions`, `clean`, `backport`, `cache_clean`, `tests`, `pull_request`, `patch`.

### Changed

- **Breaking**: `settings.audit_timeouts` moved to `settings.audit.timeouts`. Environment variables change from `GHCI__AUDIT_TIMEOUTS__*` to `GHCI__AUDIT__TIMEOUTS__*`.

## 2026-08-17

### Added

- **Queue**: Added step logs in the job preamble (`Get GitHub application`, `Get GitHub project`, `Get GitHub rate limit`, `Get dashboard issue`, `Get project configuration`, check run creation/update), to identify where a job hangs when it never reaches the module processing.

### Fixed

- **Versions module**: The subprocesses (`git ls-files`, `renovate-graph`) are now killed when their timeout expires, instead of being left running.
- **Queue**: The job selection now only locks the picked row (`LIMIT 1` added to the `FOR UPDATE SKIP LOCKED` query), instead of locking all the jobs of the current priority level for the whole selection transaction, which could make the other workers see no available job.
- **Database**: The SQLAlchemy connection pools now test the connections before using them (`pool_pre_ping` enabled by default, can be disabled with `GHCI__SQLALCHEMY__POOL_PRE_PING=false`), to not hang on dead connections (for example after a database restart).

## 2026-08-11

### Fixed

- **Modules & Queue**: Replaced blocking synchronous file I/O calls (`pathlib.Path.exists()`, `pathlib.Path.mkdir()`, `open()`, `shutil.rmtree()`, `tempfile.mkdtemp()`, `os.chdir()`, `c2cciutils.get_config()`) with async equivalents (`anyio.Path`, `anyio.to_thread.run_sync`) across all modules. This prevents the event loop from being blocked, allowing the `asyncio.timeout()` (50 min) to properly fire and cancel stuck jobs instead of leaving them in `PENDING` status permanently.
- **Queue**: Added explicit task cleanup after `asyncio.timeout()` fires to ensure the inner processing task is cancelled and its resources are released.

## 2026-08-10

### Changed

- **Patch module**: When `git push` fails, the module now returns `ProcessOutput(success=False)` instead of raising `PatchError`. This marks the job as `REPORT_ERROR` (yellow warning) instead of `FAIL` (red danger), distinguishing a push failure from a system error.

## 2026-07-20

### Added

- **Audit module**: Added configurable `dashboard-severity-threshold` (default: `medium`) and `advisory-severity-threshold` (default: `high`) to `snyk` configuration.
- **Audit module**: Added `excluded-files` configuration option to exclude specific files (regex patterns) from the dashboard and advisory creation.
- **Audit module**: Vulnerabilities in the issue dashboard are now grouped by file with `==== <file_name>` headers under `=== <version>` section titles.
- **Audit module**: The module now automatically creates GitHub Security Advisories for vulnerabilities meeting the `advisory-severity-threshold` (requires `security_advisories: write` permission).
- **Audit module**: Added `_VulnerabilityData` structured data class and `SEVERITY_ORDER` ordering, `ECOSYSTEM_MAP` for Snyk-to-GitHub ecosystem mapping.

## 2026-07-15

### Added

- **Admin access**: GitHub OAuth users can now be granted admin status based on their repository permissions. Configured via `C2C__AUTH__GITHUB__REPOSITORY` and `C2C__AUTH__GITHUB__ACCESS_TYPE` (default: `pull`). Set `C2C__AUTH__GITHUB__ACCESS_TYPE=admin` to require admin permissions on the repository.

## 2026-07-08

### Changed

- **Framework migration**: replaced Pyramid WSGI + `c2cwsgiutils` with FastAPI ASGI + `c2casgiutils`.
- **Web server**: replaced `waitress` + `gunicorn` with `uvicorn`.
- **Templates**: converted all Mako templates to Jinja2.
- **Configuration**: environment variables are now centralized via `pydantic-settings` with the `GHCI__` prefix.
  - All application-specific settings are grouped under `GHCI__APPLICATION__<name>__<property>` (e.g. `GHCI__APPLICATION__TEST__GITHUB_APP_ID`).
  - Old flat env vars (`LOG_LEVEL`, `SQL_LOG_LEVEL`, `SERVICE_URL`, `VISIBLE_ENTRY_POINT`, `TEST_APPLICATION`, `TEST_USER`, `GHCI_APPLICATIONS`, `GHCI_TEST_*`) are removed or replaced.
  - The `C2C_AUTH_GITHUB_*` vars have been updated to `C2C__AUTH__GITHUB__*` format.
  - `C2C_PROMETHEUS_PORT` → `C2C__PROMETHEUS__PORT`.
  - `SQLALCHEMY_URL` → `GHCI__SQLALCHEMY__URL` (now uses `postgresql+asyncpg://`).
  - Duration fields now accept ISO 8601 format (`PT3H`, `P30D`, `PT600S`) and combined short formats (`2h30`, `2m30`, `1w2d`).
  - Redis settings are now under `settings.redis.*`.
  - Webhook settings are under `settings.webhook.*`.
  - Module-specific settings are grouped: `settings.audit.*`, `settings.versions.*`, `settings.dispatch_publishing.*`, `settings.process_queue.*`.
  - `settings.application_settings` property removed; use `settings.application_configs` directly.
- **Dependencies**: `itsdangerous` added as explicit dependency (required by `SessionMiddleware`).
- **Security**:
  - Authentication types are now an `AuthType` enum.
  - `X-Hub-Signature-256` validation is now handled exclusively in `security.py`.
  - CSP headers are enforced via `ArmorHeaderMiddleware`; inline scripts and styles use `CSP_NONCE`.
  - All inline styles moved to CSS classes.
  - ANSI log messages now use CSS classes instead of inline styles.
  - Repository-level permission checks (`has_repo_access`) restored for `logs_view`, `output_view`, and `project_view`.
- **Database**: `JobLogEntry` gained a `css_style` column to store ANSI CSS styles alongside log entries.
- **Logging**: root logger level is temporarily set to `DEBUG` during job processing so that INFO/DEBUG messages are captured in the job log.
- **Duration parsing**: consolidated in `settings.py`; supports ISO 8601 and combined short formats (e.g. `2h30`, `2m30`).
- `_AppConfig` model now properly passes `title`, `description`, `github_app.url`, `github_app.admin_url`, `github_app.webhook_secret` from environment variables.
- The `color` field in `_DependencyBase` and `_Dependencies` models was renamed to `css_class` and now holds CSS class names instead of CSS variable names.

### Added

- **Health checks**: SQLAlchemy and Redis health checks registered via `c2casgiutils.health_checks`.
- **Prometheus**: metrics instrumentation via `prometheus_fastapi_instrumentator.Instrumentator` and Prometheus HTTP server.
- **Sentry**: error tracking initialized if DSN is configured.
- **Logging**: `_LOGGER` module-level logger convention documented in `AGENTS.md`.
- Debug log of all settings at application startup (`LOG_LEVEL=DEBUG`).
- Tests for `merge_css_blocks` and `_to_html_css` functions.

### Removed

- `c2cwsgiutils` dependency completely replaced by `c2casgiutils`.
- `production.ini` and `gunicorn.conf.py` configuration files.
- `requirements.txt` restored (was deleted during migration).
- `app.state.settings` and `app.state.db_url` — use `settings` directly.
- `attrdict` dependency removed.
- `pkg_resources` replaced with `importlib.metadata.entry_points`.

### Fixed

- Jinja2 operator precedence: parenthesize `(a - b) | filter` to avoid `a - (b | filter)`.
- Template filter registration: `markdown`, `sanitizer`, `pprint_date`, `pprint_short_date`, `pprint_full_date`, `pprint_duration` are now registered as Jinja2 filters (not just globals).
- `pprint_date` and `markdown` now return `Markup` objects to avoid double-escaping.
- `markdown` filter handles `None` input.
- Dark mode `data-bs-theme` attribute now works thanks to CSP nonce support.
- `test_pprint_duration` uses `timedelta` objects instead of string literals.
- Acceptance test reference images updated to match Jinja2 rendering.

### Migration notes

- **Database**: After deploying this version, run the following SQL to add the `css_style` column to `job_log`:
  ```sql
  ALTER TABLE job_log ADD COLUMN css_style TEXT;
  ```
- **Environment variables**: See the updated `README.md` for the new environment variable format.
