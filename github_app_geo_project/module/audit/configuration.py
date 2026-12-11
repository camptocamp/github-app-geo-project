"""
Automatically generated file from a JSON schema.
"""


from typing import Any, Literal, TypedDict


APPLICATIONS_ROOT_DIRECTORY_DEFAULT = 'apps'
r""" Default value of the field path 'Trivy image configuration apps-root' """



APPLICATION_DIRECTORY_STRUCTURE_DEFAULT = 'auto'
r""" Default value of the field path 'Trivy image configuration app-structure' """



AUTOMATIC_FIX0_DEFAULT = True
r""" Default value of the field path 'Trivy filesystem configuration auto-fix' """



AUTOMATIC_FIX_DEFAULT = False
r""" Default value of the field path 'Snyk configuration auto-fix' """



ApplicationDirectoryStructure = Literal['auto'] | Literal['single'] | Literal['two-level']
r"""
Application directory structure.

`auto` detects the layout, `single` for `<apps-root>/<environment>/<app>/`, `two-level` for `<apps-root>/<environment>/<client>/<app>/`

default: auto
"""
APPLICATIONDIRECTORYSTRUCTURE_AUTO: Literal['auto'] = "auto"
r"""The values for the 'Application directory structure' enum"""
APPLICATIONDIRECTORYSTRUCTURE_SINGLE: Literal['single'] = "single"
r"""The values for the 'Application directory structure' enum"""
APPLICATIONDIRECTORYSTRUCTURE_TWO_LEVEL: Literal['two-level'] = "two-level"
r"""The values for the 'Application directory structure' enum"""



# | Audit configuration.
AuditConfiguration = TypedDict('AuditConfiguration', {
    # | Enable audit.
    # | 
    # | default: True
    'enabled': bool,
    # | Snyk configuration.
    'snyk': "SnykConfiguration",
    # | Snyk Code configuration.
    # | 
    # | Scan the pull request code with Snyk Code (SAST), reported as an action required check
    'snyk-code': "SnykCodeConfiguration",
    # | Dpkg configuration.
    'dpkg': "DpkgConfiguration",
    # | Renovate configuration.
    'renovate': "RenovateConfiguration",
    # | Trivy configuration.
    # | 
    # | Trivy scans: the container images of the ArgoCD applications, the published container images, the Python, npm and Gradle dependencies of the branches, and the pull requests
    'trivy': "TrivyConfiguration",
    # | Version mapping.
    # | 
    # | Mapping of version to the branch name
    # | 
    # | default:
    # |   {}
    'version-mapping': dict[str, str],
    # | Pre-commit configuration.
    'pre-commit': "PreCommitConfiguration",
}, total=False)


class AuditModulesConfiguration(TypedDict, total=False):
    r""" Audit modules configuration. """

    audit: "AuditConfiguration"
    r""" Audit configuration. """



COLLAPSED_IMAGES_DEFAULT: list[Any] = []
r""" Default value of the field path 'Trivy image configuration collapsed-images' """



class CollapsedImage(TypedDict, total=False):
    r""" Collapsed image. """

    application: str
    r"""
    Application.

    Regex pattern matched on the application directory path, matches every application when omitted
    """

    image: str
    r"""
    Image.

    Regex pattern matched on the image reference without its digest, matches every image when omitted
    """



DPKG_SOURCES_DEFAULT = {'ubuntu_22_04': [{'url': 'http://archive.ubuntu.com/ubuntu', 'distribution': 'jammy', 'components': ['main', 'restricted', 'universe', 'multiverse']}, {'url': 'http://security.ubuntu.com/ubuntu', 'distribution': 'jammy-security', 'components': ['main', 'restricted', 'universe', 'multiverse']}, {'url': 'http://security.ubuntu.com/ubuntu', 'distribution': 'jammy-updates', 'components': ['main', 'restricted', 'universe', 'multiverse']}], 'ubuntu_24_04': [{'url': 'http://archive.ubuntu.com/ubuntu', 'distribution': 'noble', 'components': ['main', 'restricted', 'universe', 'multiverse']}, {'url': 'http://security.ubuntu.com/ubuntu', 'distribution': 'noble-security', 'components': ['main', 'restricted', 'universe', 'multiverse']}, {'url': 'http://security.ubuntu.com/ubuntu', 'distribution': 'noble-updates', 'components': ['main', 'restricted', 'universe', 'multiverse']}], 'debian_11': [{'url': 'http://deb.debian.org/debian', 'distribution': 'bullseye', 'components': ['main', 'contrib', 'non-free']}, {'url': 'http://deb.debian.org/debian', 'distribution': 'bullseye-updates', 'components': ['main', 'contrib', 'non-free']}, {'url': 'http://security.debian.org/debian-security', 'distribution': 'bullseye-security', 'components': ['main', 'contrib', 'non-free']}], 'debian_12': [{'url': 'http://deb.debian.org/debian', 'distribution': 'bookworm', 'components': ['main', 'contrib', 'non-free']}, {'url': 'http://deb.debian.org/debian', 'distribution': 'bookworm-updates', 'components': ['main', 'contrib', 'non-free']}, {'url': 'http://security.debian.org/debian-security', 'distribution': 'bookworm-security', 'components': ['main', 'contrib', 'non-free']}]}
r""" Default value of the field path 'Dpkg configuration sources' """



class DpkgConfiguration(TypedDict, total=False):
    r""" Dpkg configuration. """

    enabled: bool
    r"""
    Enable dpkg.

    Enable dpkg audit

    default: True
    """

    sources: dict[str, list["_DpkgSourcesAdditionalpropertiesItem"]]
    r"""
    Dpkg sources.

    default:
      debian_11:
      - components:
        - main
        - contrib
        - non-free
        distribution: bullseye
        url: http://deb.debian.org/debian
      - components:
        - main
        - contrib
        - non-free
        distribution: bullseye-updates
        url: http://deb.debian.org/debian
      - components:
        - main
        - contrib
        - non-free
        distribution: bullseye-security
        url: http://security.debian.org/debian-security
      debian_12:
      - components:
        - main
        - contrib
        - non-free
        distribution: bookworm
        url: http://deb.debian.org/debian
      - components:
        - main
        - contrib
        - non-free
        distribution: bookworm-updates
        url: http://deb.debian.org/debian
      - components:
        - main
        - contrib
        - non-free
        distribution: bookworm-security
        url: http://security.debian.org/debian-security
      ubuntu_22_04:
      - components:
        - main
        - restricted
        - universe
        - multiverse
        distribution: jammy
        url: http://archive.ubuntu.com/ubuntu
      - components:
        - main
        - restricted
        - universe
        - multiverse
        distribution: jammy-security
        url: http://security.ubuntu.com/ubuntu
      - components:
        - main
        - restricted
        - universe
        - multiverse
        distribution: jammy-updates
        url: http://security.ubuntu.com/ubuntu
      ubuntu_24_04:
      - components:
        - main
        - restricted
        - universe
        - multiverse
        distribution: noble
        url: http://archive.ubuntu.com/ubuntu
      - components:
        - main
        - restricted
        - universe
        - multiverse
        distribution: noble-security
        url: http://security.ubuntu.com/ubuntu
      - components:
        - main
        - restricted
        - universe
        - multiverse
        distribution: noble-updates
        url: http://security.ubuntu.com/ubuntu
    """



ENABLE_AUDIT_DEFAULT = True
r""" Default value of the field path 'Audit configuration enabled' """



ENABLE_DPKG_DEFAULT = True
r""" Default value of the field path 'Dpkg configuration enabled' """



ENABLE_PRE_COMMIT_DEFAULT = True
r""" Default value of the field path 'Pre-commit configuration enabled' """



ENABLE_RENOVATE_DEFAULT = True
r""" Default value of the field path 'Renovate configuration enabled' """



ENABLE_SNYK_CODE_PULL_REQUEST_SCAN_DEFAULT = True
r""" Default value of the field path 'Snyk Code configuration enabled' """



ENABLE_SNYK_DEFAULT = True
r""" Default value of the field path 'Snyk configuration enabled' """



ENABLE_TRIVY_DEFAULT = True
r""" Default value of the field path 'Trivy image configuration enabled' """



ENABLE_TRIVY_DEPENDENCIES_DEFAULT = True
r""" Default value of the field path 'Trivy filesystem configuration enabled' """



ENABLE_TRIVY_PULL_REQUEST_SCAN_DEFAULT = True
r""" Default value of the field path 'Trivy pull request configuration enabled' """



ENVIRONMENTS_DEFAULT = ['int', 'prod']
r""" Default value of the field path 'Trivy image configuration environments' """



EXCLUDED_APPLICATIONS_DEFAULT: list[Any] = []
r""" Default value of the field path 'Trivy image configuration excluded-apps' """



EXCLUDED_FILES0_DEFAULT: list[Any] = []
r""" Default value of the field path 'Trivy filesystem configuration excluded-files' """



EXCLUDED_FILES_DEFAULT: list[Any] = []
r""" Default value of the field path 'Snyk configuration excluded-files' """



FILES_NOT_TO_FIX_DEFAULT: list[Any] = []
r""" Default value of the field path 'Trivy filesystem configuration files-no-fix' """



FILES_NOT_TO_INSTALL_DEFAULT: list[Any] = []
r""" Default value of the field path 'Snyk configuration files-no-install' """



IGNORE_UNFIXED_DEFAULT = False
r""" Default value of the field path 'Trivy image configuration ignore-unfixed' """



JAVA_PATH_BY_GRADLE_VERSION_DEFAULT: dict[str, Any] = {}
r""" Default value of the field path 'Snyk configuration java-path-for-gradle' """



PIPENV_SYNC_ARGUMENTS_DEFAULT: list[Any] = []
r""" Default value of the field path 'Snyk configuration pipenv-sync-arguments' """



PIP_DRY_RUN_ARGUMENTS_DEFAULT: list[Any] = []
r""" Default value of the field path 'Trivy filesystem configuration pip-install-arguments' """



PIP_INSTALL_ARGUMENTS_DEFAULT: list[Any] = []
r""" Default value of the field path 'Snyk configuration pip-install-arguments' """



POETRY_INSTALL_ARGUMENTS_DEFAULT: list[Any] = []
r""" Default value of the field path 'Snyk configuration poetry-install-arguments' """



# | Pre-commit configuration.
PreCommitConfiguration = TypedDict('PreCommitConfiguration', {
    # | Enable pre-commit.
    # | 
    # | Enable pre-commit audit
    # | 
    # | default: True
    'enabled': bool,
    # | Skip hooks.
    # | 
    # | List of pre-commit hooks to skip
    # | 
    # | default:
    # |   []
    'skip-hooks': list[str],
}, total=False)


class RenovateConfiguration(TypedDict, total=False):
    r""" Renovate configuration. """

    enabled: bool
    r"""
    Enable Renovate.

    Enable Renovate audit

    default: True
    """



SKIP_HOOKS_DEFAULT: list[Any] = []
r""" Default value of the field path 'Pre-commit configuration skip-hooks' """



SNYK_CODE_SEVERITY_THRESHOLD_DEFAULT = 'low'
r""" Default value of the field path 'Snyk Code configuration severity-threshold' """



SNYK_CODE_TEST_ARGUMENTS_DEFAULT: list[Any] = []
r""" Default value of the field path 'Snyk Code configuration test-arguments' """



SNYK_DASHBOARD_SEVERITY_THRESHOLD_DEFAULT = 'medium'
r""" Default value of the field path 'Snyk configuration dashboard-severity-threshold' """



SNYK_FIX_ARGUMENTS_DEFAULT = ['--all-projects']
r""" Default value of the field path 'Snyk configuration fix-arguments' """



SNYK_MONITOR_ARGUMENTS_DEFAULT = ['--all-projects']
r""" Default value of the field path 'Snyk configuration monitor-arguments' """



SNYK_TEST_ARGUMENTS_DEFAULT = ['--all-projects', '--severity-threshold=medium']
r""" Default value of the field path 'Snyk configuration test-arguments' """



# | Snyk Code configuration.
# | 
# | Scan the pull request code with Snyk Code (SAST), reported as an action required check
SnykCodeConfiguration = TypedDict('SnykCodeConfiguration', {
    # | Enable Snyk Code pull request scan.
    # | 
    # | Scan the pull requests with Snyk Code
    # | 
    # | default: True
    'enabled': bool,
    # | Snyk Code severity threshold.
    # | 
    # | Minimum severity level reported by the Snyk Code scan (low, medium, high), Snyk Code does not use the critical severity
    # | 
    # | default: low
    'severity-threshold': "SnykCodeSeverityThreshold",
    # | Snyk Code test arguments.
    # | 
    # | Arguments to pass to `snyk code test`
    # | 
    # | default:
    # |   []
    'test-arguments': list[str],
}, total=False)


SnykCodeSeverityThreshold = Literal['low'] | Literal['medium'] | Literal['high']
r"""
Snyk Code severity threshold.

Minimum severity level reported by the Snyk Code scan (low, medium, high), Snyk Code does not use the critical severity

default: low
"""
SNYKCODESEVERITYTHRESHOLD_LOW: Literal['low'] = "low"
r"""The values for the 'Snyk Code severity threshold' enum"""
SNYKCODESEVERITYTHRESHOLD_MEDIUM: Literal['medium'] = "medium"
r"""The values for the 'Snyk Code severity threshold' enum"""
SNYKCODESEVERITYTHRESHOLD_HIGH: Literal['high'] = "high"
r"""The values for the 'Snyk Code severity threshold' enum"""



# | Snyk configuration.
SnykConfiguration = TypedDict('SnykConfiguration', {
    # | Enable Snyk.
    # | 
    # | Enable Snyk audit
    # | 
    # | default: True
    'enabled': bool,
    # | Automatic fix.
    # | 
    # | Apply the fixes and open a pull request with them, when false the vulnerabilities are only reported. Can be set per branch in the .github/ghci.yaml file of the stabilization branch. Disabled by default, the Python and npm dependency fixes are done by the Trivy dependencies audit
    # | 
    # | default: False
    'auto-fix': bool,
    # | Files not to install.
    # | 
    # | Dependency files that will not be installed
    # | 
    # | default:
    # |   []
    'files-no-install': list[str],
    # | Excluded files.
    # | 
    # | List of regex patterns for file names to exclude from the Snyk output page
    # | 
    # | default:
    # |   []
    'excluded-files': list[str],
    # | Snyk dashboard severity threshold.
    # | 
    # | Minimum severity level to display on the Snyk output page, the vulnerabilities below are not displayed (low, medium, high, critical)
    # | 
    # | default: medium
    'dashboard-severity-threshold': "SnykDashboardSeverityThreshold",
    # | Pip install arguments.
    # | 
    # | Arguments to pass to pip install
    # | 
    # | default:
    # |   []
    'pip-install-arguments': list[str],
    # | Pipenv sync arguments.
    # | 
    # | Arguments to pass to pipenv sync
    # | 
    # | default:
    # |   []
    'pipenv-sync-arguments': list[str],
    # | Poetry install arguments.
    # | 
    # | Arguments to pass to pip install
    # | 
    # | default:
    # |   []
    'poetry-install-arguments': list[str],
    # | Java path by Gradle version.
    # | 
    # | Path to the directory that contains Java executable to use for the Gradle minor version
    # | 
    # | default:
    # |   {}
    'java-path-for-gradle': dict[str, str],
    # | Snyk monitor arguments.
    # | 
    # | Arguments to pass to Snyk monitor
    # | 
    # | default:
    # |   - --all-projects
    'monitor-arguments': list[str],
    # | Snyk test arguments.
    # | 
    # | Arguments to pass to Snyk test
    # | 
    # | default:
    # |   - --all-projects
    # |   - --severity-threshold=medium
    'test-arguments': list[str],
    # | Snyk fix arguments.
    # | 
    # | Arguments to pass to Snyk fix
    # | 
    # | default:
    # |   - --all-projects
    'fix-arguments': list[str],
    # | Snyk monitor configuration.
    'monitor': "SnykMonitorConfiguration",
}, total=False)


SnykDashboardSeverityThreshold = Literal['low'] | Literal['medium'] | Literal['high'] | Literal['critical']
r"""
Snyk dashboard severity threshold.

Minimum severity level to display on the Snyk output page, the vulnerabilities below are not displayed (low, medium, high, critical)

default: medium
"""
SNYKDASHBOARDSEVERITYTHRESHOLD_LOW: Literal['low'] = "low"
r"""The values for the 'Snyk dashboard severity threshold' enum"""
SNYKDASHBOARDSEVERITYTHRESHOLD_MEDIUM: Literal['medium'] = "medium"
r"""The values for the 'Snyk dashboard severity threshold' enum"""
SNYKDASHBOARDSEVERITYTHRESHOLD_HIGH: Literal['high'] = "high"
r"""The values for the 'Snyk dashboard severity threshold' enum"""
SNYKDASHBOARDSEVERITYTHRESHOLD_CRITICAL: Literal['critical'] = "critical"
r"""The values for the 'Snyk dashboard severity threshold' enum"""



# | Snyk monitor configuration.
SnykMonitorConfiguration = TypedDict('SnykMonitorConfiguration', {
    # | Snyk monitor environment.
    # | 
    # | Set the project environment project attribute. To clear the project environment set empty array.
    # | For more information see Project attributes https://docs.snyk.io/getting-started/introduction-to-snyk-projects/view-project-information/project-attributes
    'project-environment': list["_SnykMonitorEnvironmentItem"],
    # | Snyk monitor lifecycle.
    # | 
    # | Set the project lifecycle project attribute. To clear the project lifecycle set empty array.
    # | For more information see Project attributes https://docs.snyk.io/snyk-admin/snyk-projects/project-tags
    'project-lifecycle': list["_SnykMonitorLifecycleItem"],
    # | Snyk monitor business criticality.
    # | 
    # | Set the project business criticality project attribute. To clear the project business criticality set empty array.
    # | For more information see Project attributes https://docs.snyk.io/snyk-admin/snyk-projects/project-tags
    'project-business-criticality': list["_SnykMonitorBusinessCriticalityItem"],
    # | Snyk monitor tags.
    # | 
    # | Set the project tags to one or more values.
    # | To clear the project tags set empty dictionary.
    'project-tags': dict[str, str],
}, total=False)


TRIVY_CONFIG_TARGETS_DEFAULT = ['Dockerfile*', 'Containerfile*']
r""" Default value of the field path 'Trivy pull request configuration config-targets' """



TRIVY_FILESYSTEM_DASHBOARD_SEVERITY_THRESHOLD_DEFAULT = 'critical'
r""" Default value of the field path 'Trivy filesystem configuration dashboard-severity-threshold' """



TRIVY_FILESYSTEM_FIX_SEVERITY_THRESHOLD_DEFAULT = 'high'
r""" Default value of the field path 'Trivy filesystem configuration fix-severity-threshold' """



TRIVY_IGNORE_FILE_DEFAULT = '.github/.trivyignore.yaml'
r""" Default value of the field path 'Trivy pull request configuration ignore-file' """



TRIVY_IMAGE_SEVERITY_THRESHOLD_DEFAULT = 'critical'
r""" Default value of the field path 'Trivy image configuration severity-threshold' """



TRIVY_SCANNERS_DEFAULT = ['secret', 'misconfig']
r""" Default value of the field path 'Trivy pull request configuration scanners' """



TRIVY_SEVERITY_DEFAULT = 'HIGH,CRITICAL'
r""" Default value of the field path 'Trivy pull request configuration severity' """



# | Trivy configuration.
# | 
# | Trivy scans: the container images of the ArgoCD applications, the published container images, the Python, npm and Gradle dependencies of the branches, and the pull requests
TrivyConfiguration = TypedDict('TrivyConfiguration', {
    # | Trivy image configuration.
    # | 
    # | Scan the container images used by the ArgoCD applications and the container images published by the repository with Trivy
    'image': "TrivyImageConfiguration",
    # | Trivy pull request configuration.
    # | 
    # | Scan the pull request code with Trivy, reported as an action required check
    'pull-request': "TrivyPullRequestConfiguration",
    # | Trivy filesystem configuration.
    # | 
    # | Scan the Python, npm and Gradle dependencies (poetry.lock, requirements files, package-lock.json and gradle.lockfile) with Trivy and fix the vulnerabilities
    'filesystem': "TrivyFilesystemConfiguration",
}, total=False)


# | Trivy filesystem configuration.
# | 
# | Scan the Python, npm and Gradle dependencies (poetry.lock, requirements files, package-lock.json and gradle.lockfile) with Trivy and fix the vulnerabilities
TrivyFilesystemConfiguration = TypedDict('TrivyFilesystemConfiguration', {
    # | Enable Trivy dependencies.
    # | 
    # | Enable the Trivy dependencies audit, only applied to branches that have a `poetry.lock`, a requirements file, a `package-lock.json` or a Gradle project
    # | 
    # | default: True
    'enabled': bool,
    # | Automatic fix.
    # | 
    # | Apply the fixes and open a pull request with them, when false the vulnerabilities are only reported. Can be set per branch in the .github/ghci.yaml file of the stabilization branch
    # | 
    # | default: True
    'auto-fix': bool,
    # | Trivy filesystem fix severity threshold.
    # | 
    # | Minimum severity level of the vulnerabilities to fix: vulnerabilities below this threshold are reported and ignored, not pinned, to limit the churn of transitive fixes (low, medium, high, critical)
    # | 
    # | default: high
    'fix-severity-threshold': "TrivyFilesystemFixSeverityThreshold",
    # | Trivy filesystem dashboard severity threshold.
    # | 
    # | Minimum severity level to display on the output page, the vulnerabilities below are not displayed (low, medium, high, critical)
    # | 
    # | default: critical
    'dashboard-severity-threshold': "TrivyFilesystemDashboardSeverityThreshold",
    # | Excluded files.
    # | 
    # | List of regex patterns for file names to exclude from the Trivy dependencies output page
    # | 
    # | default:
    # |   []
    'excluded-files': list[str],
    # | Files not to fix.
    # | 
    # | Dependency files in which the fixes are not applied and not validated, the vulnerabilities they report are only reported
    # | 
    # | default:
    # |   []
    'files-no-fix': list[str],
    # | Pip dry run arguments.
    # | 
    # | Arguments to pass to `pip install --dry-run` when validating the fixed requirements files
    # | 
    # | default:
    # |   []
    'pip-install-arguments': list[str],
}, total=False)


TrivyFilesystemDashboardSeverityThreshold = Literal['low'] | Literal['medium'] | Literal['high'] | Literal['critical']
r"""
Trivy filesystem dashboard severity threshold.

Minimum severity level to display on the output page, the vulnerabilities below are not displayed (low, medium, high, critical)

default: critical
"""
TRIVYFILESYSTEMDASHBOARDSEVERITYTHRESHOLD_LOW: Literal['low'] = "low"
r"""The values for the 'Trivy filesystem dashboard severity threshold' enum"""
TRIVYFILESYSTEMDASHBOARDSEVERITYTHRESHOLD_MEDIUM: Literal['medium'] = "medium"
r"""The values for the 'Trivy filesystem dashboard severity threshold' enum"""
TRIVYFILESYSTEMDASHBOARDSEVERITYTHRESHOLD_HIGH: Literal['high'] = "high"
r"""The values for the 'Trivy filesystem dashboard severity threshold' enum"""
TRIVYFILESYSTEMDASHBOARDSEVERITYTHRESHOLD_CRITICAL: Literal['critical'] = "critical"
r"""The values for the 'Trivy filesystem dashboard severity threshold' enum"""



TrivyFilesystemFixSeverityThreshold = Literal['low'] | Literal['medium'] | Literal['high'] | Literal['critical']
r"""
Trivy filesystem fix severity threshold.

Minimum severity level of the vulnerabilities to fix: vulnerabilities below this threshold are reported and ignored, not pinned, to limit the churn of transitive fixes (low, medium, high, critical)

default: high
"""
TRIVYFILESYSTEMFIXSEVERITYTHRESHOLD_LOW: Literal['low'] = "low"
r"""The values for the 'Trivy filesystem fix severity threshold' enum"""
TRIVYFILESYSTEMFIXSEVERITYTHRESHOLD_MEDIUM: Literal['medium'] = "medium"
r"""The values for the 'Trivy filesystem fix severity threshold' enum"""
TRIVYFILESYSTEMFIXSEVERITYTHRESHOLD_HIGH: Literal['high'] = "high"
r"""The values for the 'Trivy filesystem fix severity threshold' enum"""
TRIVYFILESYSTEMFIXSEVERITYTHRESHOLD_CRITICAL: Literal['critical'] = "critical"
r"""The values for the 'Trivy filesystem fix severity threshold' enum"""



# | Trivy image configuration.
# | 
# | Scan the container images used by the ArgoCD applications and the container images published by the repository with Trivy
TrivyImageConfiguration = TypedDict('TrivyImageConfiguration', {
    # | Enable Trivy.
    # | 
    # | Enable the container images audit: the ArgoCD applications images for the repositories that have an `apps/` directory, and the published images for the repositories that have a `.github/publish.yaml` file
    # | 
    # | default: True
    'enabled': bool,
    # | Applications root directory.
    # | 
    # | The directory that contains the ArgoCD applications, `<apps-root>/<environment>/[<client>/]<app>/Chart.yaml`
    # | 
    # | default: apps
    'apps-root': str,
    # | Environments.
    # | 
    # | The environment sub-directories of `apps-root` that are scanned, matching the directories deployed by ArgoCD
    # | 
    # | default:
    # |   - int
    # |   - prod
    'environments': list[str],
    # | Application directory structure.
    # | 
    # | `auto` detects the layout, `single` for `<apps-root>/<environment>/<app>/`, `two-level` for `<apps-root>/<environment>/<client>/<app>/`
    # | 
    # | default: auto
    'app-structure': "ApplicationDirectoryStructure",
    # | Trivy image severity threshold.
    # | 
    # | Minimum severity level to list on the container images output pages, the vulnerabilities below are counted and displayed but not stored (low, medium, high, critical)
    # | 
    # | default: critical
    'severity-threshold': "TrivyImageSeverityThreshold",
    # | Ignore unfixed.
    # | 
    # | Do not report the vulnerabilities that have no fix yet
    # | 
    # | default: False
    'ignore-unfixed': bool,
    # | Excluded applications.
    # | 
    # | List of regex patterns for application directory paths to exclude from the images scan
    # | 
    # | default:
    # |   []
    'excluded-apps': list[str],
    # | Collapsed images.
    # | 
    # | List of application/image pattern pairs marked collapsed with a discrete badge on the images summary output page, for the images that are not accessible from the outside; their vulnerabilities are still counted and listed on their detail page. `application` is a regex matched on the application directory path, `image` is a regex matched on the image reference without its digest (`@sha256:...`); an omitted pattern matches everything
    # | 
    # | default:
    # |   []
    'collapsed-images': list["CollapsedImage"],
}, total=False)


TrivyImageSeverityThreshold = Literal['low'] | Literal['medium'] | Literal['high'] | Literal['critical']
r"""
Trivy image severity threshold.

Minimum severity level to list on the container images output pages, the vulnerabilities below are counted and displayed but not stored (low, medium, high, critical)

default: critical
"""
TRIVYIMAGESEVERITYTHRESHOLD_LOW: Literal['low'] = "low"
r"""The values for the 'Trivy image severity threshold' enum"""
TRIVYIMAGESEVERITYTHRESHOLD_MEDIUM: Literal['medium'] = "medium"
r"""The values for the 'Trivy image severity threshold' enum"""
TRIVYIMAGESEVERITYTHRESHOLD_HIGH: Literal['high'] = "high"
r"""The values for the 'Trivy image severity threshold' enum"""
TRIVYIMAGESEVERITYTHRESHOLD_CRITICAL: Literal['critical'] = "critical"
r"""The values for the 'Trivy image severity threshold' enum"""



# | Trivy pull request configuration.
# | 
# | Scan the pull request code with Trivy, reported as an action required check
TrivyPullRequestConfiguration = TypedDict('TrivyPullRequestConfiguration', {
    # | Enable Trivy pull request scan.
    # | 
    # | Scan the pull requests with Trivy
    # | 
    # | default: True
    'enabled': bool,
    # | Trivy scanners.
    # | 
    # | The Trivy scanners run on the pull request with the `trivy fs` command
    # | 
    # | default:
    # |   - secret
    # |   - misconfig
    'scanners': list[str],
    # | Trivy severity.
    # | 
    # | The minimum severities reported by the Trivy scans, as a comma separated list
    # | 
    # | default: HIGH,CRITICAL
    'severity': str,
    # | Trivy ignore file.
    # | 
    # | The path of the Trivy ignore file in the repository, the `--ignorefile` argument is added only if the file exists. When not set, `.github/trivyignore.yaml` is used as a fallback if `.github/.trivyignore.yaml` does not exist
    # | 
    # | default: .github/.trivyignore.yaml
    'ignore-file': str,
    # | Trivy config targets.
    # | 
    # | The glob patterns of the files reported from the whole tree `trivy config` scan, matched recursively from the root of the repository
    # | 
    # | default:
    # |   - Dockerfile*
    # |   - Containerfile*
    'config-targets': list[str],
}, total=False)


VERSION_MAPPING_DEFAULT: dict[str, Any] = {}
r""" Default value of the field path 'Audit configuration version-mapping' """



class _DpkgSourcesAdditionalpropertiesItem(TypedDict, total=False):
    url: str
    r"""
    URL.

    URL of the source
    """

    distribution: str
    r"""
    Distribution.

    Distribution of the source
    """

    components: list[str]
    r"""
    Components.

    Components of the source
    """



_SnykMonitorBusinessCriticalityItem = Literal['critical'] | Literal['high'] | Literal['medium'] | Literal['low']
_SNYKMONITORBUSINESSCRITICALITYITEM_CRITICAL: Literal['critical'] = "critical"
r"""The values for the '_SnykMonitorBusinessCriticalityItem' enum"""
_SNYKMONITORBUSINESSCRITICALITYITEM_HIGH: Literal['high'] = "high"
r"""The values for the '_SnykMonitorBusinessCriticalityItem' enum"""
_SNYKMONITORBUSINESSCRITICALITYITEM_MEDIUM: Literal['medium'] = "medium"
r"""The values for the '_SnykMonitorBusinessCriticalityItem' enum"""
_SNYKMONITORBUSINESSCRITICALITYITEM_LOW: Literal['low'] = "low"
r"""The values for the '_SnykMonitorBusinessCriticalityItem' enum"""



_SnykMonitorEnvironmentItem = Literal['frontend'] | Literal['backend'] | Literal['internal'] | Literal['external'] | Literal['mobile'] | Literal['saas'] | Literal['onprem'] | Literal['hosted'] | Literal['distributed']
_SNYKMONITORENVIRONMENTITEM_FRONTEND: Literal['frontend'] = "frontend"
r"""The values for the '_SnykMonitorEnvironmentItem' enum"""
_SNYKMONITORENVIRONMENTITEM_BACKEND: Literal['backend'] = "backend"
r"""The values for the '_SnykMonitorEnvironmentItem' enum"""
_SNYKMONITORENVIRONMENTITEM_INTERNAL: Literal['internal'] = "internal"
r"""The values for the '_SnykMonitorEnvironmentItem' enum"""
_SNYKMONITORENVIRONMENTITEM_EXTERNAL: Literal['external'] = "external"
r"""The values for the '_SnykMonitorEnvironmentItem' enum"""
_SNYKMONITORENVIRONMENTITEM_MOBILE: Literal['mobile'] = "mobile"
r"""The values for the '_SnykMonitorEnvironmentItem' enum"""
_SNYKMONITORENVIRONMENTITEM_SAAS: Literal['saas'] = "saas"
r"""The values for the '_SnykMonitorEnvironmentItem' enum"""
_SNYKMONITORENVIRONMENTITEM_ONPREM: Literal['onprem'] = "onprem"
r"""The values for the '_SnykMonitorEnvironmentItem' enum"""
_SNYKMONITORENVIRONMENTITEM_HOSTED: Literal['hosted'] = "hosted"
r"""The values for the '_SnykMonitorEnvironmentItem' enum"""
_SNYKMONITORENVIRONMENTITEM_DISTRIBUTED: Literal['distributed'] = "distributed"
r"""The values for the '_SnykMonitorEnvironmentItem' enum"""



_SnykMonitorLifecycleItem = Literal['production'] | Literal['development'] | Literal['sandbox']
_SNYKMONITORLIFECYCLEITEM_PRODUCTION: Literal['production'] = "production"
r"""The values for the '_SnykMonitorLifecycleItem' enum"""
_SNYKMONITORLIFECYCLEITEM_DEVELOPMENT: Literal['development'] = "development"
r"""The values for the '_SnykMonitorLifecycleItem' enum"""
_SNYKMONITORLIFECYCLEITEM_SANDBOX: Literal['sandbox'] = "sandbox"
r"""The values for the '_SnykMonitorLifecycleItem' enum"""

