# Base of all section, install the apt packages
FROM ubuntu:26.04 AS base-all
LABEL maintainer Camptocamp "info@camptocamp.com"

# Fail on error on pipe, see: https://github.com/hadolint/hadolint/wiki/DL4006.
# Treat unset variables as an error when substituting.
# Print commands and their arguments as they are executed.
SHELL ["/bin/bash", "-o", "pipefail", "-cux"]

RUN --mount=type=cache,target=/var/lib/apt/lists \
    --mount=type=cache,target=/var/cache,sharing=locked \
    apt-get update \
    && apt-get upgrade --assume-yes \
    && apt-get install --assume-yes --no-install-recommends python3-pip python3-venv \
        postgresql-client docker.io procps libmagic1 git curl gnupg zlib1g libpq5 \
    && python3 -m venv /venv

ENV PATH=/venv/bin:$PATH

RUN --mount=type=cache,target=/root/.cache \
    python3 -m pip install --disable-pip-version-check "pip>=26.0" \
    && pip config --global set global.cache-max-size 1000 # [Mo]

# Used to convert the locked packages by poetry to pip requirements format
# We don't directly use `poetry install` because it force to use a virtual environment.
FROM base-all AS poetry

# Fail on error on pipe, see: https://github.com/hadolint/hadolint/wiki/DL4006.
# Treat unset variables as an error when substituting.
# Print commands and their arguments as they are executed.
SHELL ["/bin/bash", "-o", "pipefail", "-cux"]

# Install Poetry
WORKDIR /tmp
COPY requirements.txt ./
RUN --mount=type=cache,target=/root/.cache \
    python3 -m pip install --disable-pip-version-check --requirement=requirements.txt

# Do the conversion
COPY poetry.lock pyproject.toml ./
ENV POETRY_DYNAMIC_VERSIONING_BYPASS=0.0.0
RUN poetry export --output=requirements.txt \
    && poetry export --with=dev --output=requirements-dev.txt

# Base, the biggest thing is to install the Python packages
FROM base-all AS base

# Fail on error on pipe, see: https://github.com/hadolint/hadolint/wiki/DL4006.
# Treat unset variables as an error when substituting.
# Print commands and their arguments as they are executed.
SHELL ["/bin/bash", "-o", "pipefail", "-cux"]

COPY .nvmrc /tmp
RUN --mount=type=cache,target=/var/lib/apt/lists \
    --mount=type=cache,target=/var/cache,sharing=locked \
    NODE_MAJOR="$(cat /tmp/.nvmrc)" \
    && echo "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://deb.nodesource.com/node_${NODE_MAJOR}.x nodistro main" >/etc/apt/sources.list.d/nodesource.list \
    && curl --silent https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key | gpg --dearmor --output=/etc/apt/keyrings/nodesource.gpg \
    && apt-get update \
    && apt-get install --assume-yes --no-install-recommends "nodejs=${NODE_MAJOR}.*"

# Install required packages
RUN --mount=type=cache,target=/var/lib/apt/lists \
    --mount=type=cache,target=/var/cache,sharing=locked \
    apt-get update \
    && apt-get install --assume-yes --no-install-recommends build-essential python3-dev libpq-dev tree

RUN --mount=type=cache,target=/var/cache,sharing=locked \
    --mount=type=cache,target=/root/.cache \
    --mount=type=bind,from=poetry,source=/tmp,target=/poetry \
    python3 -m pip install --disable-pip-version-check --no-deps --requirement=/poetry/requirements.txt \
    && python3 -m compileall /usr/local/lib/python* /usr/lib/python*

# Install packages required by audit
RUN --mount=type=cache,target=/var/lib/apt/lists \
    --mount=type=cache,target=/var/cache,sharing=locked \
    apt-get update \
    && apt-get install --assume-yes --no-install-recommends libproj-dev pkgconf libcairo2-dev libgraphviz-dev unzip \
    default-jdk-headless openjdk-11-jdk-headless openjdk-17-jdk-headless openjdk-21-jdk-headless

COPY scripts/container-entrypoint /usr/local/bin/container-entrypoint
RUN chmod +x /usr/local/bin/container-entrypoint

ENTRYPOINT ["/usr/local/bin/container-entrypoint"]
CMD ["uvicorn", "github_app_geo_project.app:app", "--host=0.0.0.0", "--port=8080"]

ENV PKG_CONFIG_ALLOW_SYSTEM_LIBS=OHYESPLEASE


EXPOSE 8080

WORKDIR /app/

# The final part
FROM base AS runner

# pyenv is installed in `/opt/pyenv` (`PYENV_ROOT`). In production, only the
# `/opt/pyenv/versions` sub folder is mounted as an `emptyDir` volume on the worker
# pods, so the lazily installed Python versions survive the container restarts
# without masking the pyenv sources baked in the image.
ENV PYENV_ROOT=/opt/pyenv \
    PATH=/opt/pyenv/shims:/opt/pyenv/bin:/var/www/.local/bin/:${PATH}

ENV PATH=${PATH}:/app/node_modules/.bin

COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.cache \
    npm install --engine-strict=true \
    && ln -s node_modules/@jamietanna/renovate-graph/patches/ . \
    && node_modules/.bin/patch-package

# Smoke tests reproducing the `renovate-graph` startup import chain, so a runtime incompatibility
# between the installed Node.js and the `renovate` distribution (like `RegExp.escape` missing on
# Node.js older than 24), or a broken `patch-package` patch, fails the image build instead of
# failing the production jobs.
RUN node -e "require('renovate/dist/workers/global/initialize'); require('renovate/dist/workers/global/index')" \
    && node -e "require('@jamietanna/renovate-graph/dist/check-if-patched').ensureRenovateDependencyIsPatched(false)"

COPY . /app/
ARG VERSION=dev
RUN --mount=type=cache,target=/root/.cache \
    POETRY_DYNAMIC_VERSIONING_BYPASS=${VERSION} python3 -m pip install --disable-pip-version-check --no-deps --editable=. \
    && python3 -m compileall

# Create the home of www-data
RUN mkdir /var/www \
    && chmod a+rwx /var/www \
    && chown -R 33:33 /var/www

# Install pyenv, the Python versions are lazily installed at runtime on first use
# into `PYENV_ROOT/versions` (`/opt/pyenv/versions`, the `emptyDir` volume in
# production). The build dependencies are kept in the image so pyenv can compile
# from source when no prebuilt binary is available.
# The bootstrap `python` shim makes `<pyenv root>/shims/python` (used by the audit
# tools running on the branch Python) always resolvable, even on a fresh volume before any lazy
# `pyenv install`; it delegates to `pyenv exec` and is replaced by the real shims
# on the first `pyenv install` (rehash).
RUN --mount=type=cache,target=/var/lib/apt/lists \
    --mount=type=cache,target=/var/cache,sharing=locked \
    apt-get update \
    && apt-get install --assume-yes --no-install-recommends \
        zlib1g-dev libreadline-dev libssl-dev libffi-dev libsqlite3-dev libbz2-dev liblzma-dev libncurses-dev \
    && git clone --depth=1 https://github.com/pyenv/pyenv.git /opt/pyenv \
    && pyenv global system \
    && mkdir --parents /opt/pyenv/versions /opt/pyenv/shims \
    && printf '#!/bin/sh\nexec pyenv exec "$(basename "$0")" "$@"\n' > /opt/pyenv/shims/python \
    && chown --recursive 33:33 /opt/pyenv \
    && chmod --recursive a+rwX /opt/pyenv

# fnm (Fast Node Manager) is used by the `audit` module to lazily install at
# runtime the Node.js version pinned by the audited repositories (`.nvmrc`,
# `.node-version`, `.tool-versions`). The versions are installed into
# `FNM_DIR/node-versions` (`/opt/fnm/node-versions`), which should be mounted
# as an `emptyDir` volume on the worker pods in production, like
# `/opt/pyenv/versions`, so the lazily installed versions survive the
# container restarts.
ARG FNM_VERSION=1.39.0
ENV FNM_DIR=/opt/fnm
RUN case "$(uname -m)" in \
        x86_64) FNM_ASSET=fnm-linux.zip ;; \
        aarch64) FNM_ASSET=fnm-arm64.zip ;; \
        armv7l) FNM_ASSET=fnm-arm32.zip ;; \
        *) echo "Unsupported architecture: $(uname -m)" >&2 && exit 1 ;; \
    esac \
    && curl --location --fail --silent --show-error \
        --output=/tmp/fnm.zip \
        "https://github.com/Schniz/fnm/releases/download/v${FNM_VERSION}/${FNM_ASSET}" \
    && unzip /tmp/fnm.zip -d /usr/local/bin \
    && chmod +x /usr/local/bin/fnm \
    && rm /tmp/fnm.zip \
    && fnm --version \
    && mkdir --parents /opt/fnm/node-versions \
    && chown --recursive 33:33 /opt/fnm \
    && chmod --recursive a+rwX /opt/fnm

# helm and trivy are used by the `audit` module to template the ArgoCD applications
# (to discover the container images they reference) and to scan those images for
# vulnerabilities; cosign is used to download and verify the SBOM attestations of the
# published images. They are downloaded from their GitHub releases, with the checksum
# verified against the pinned digest; Renovate keeps both the version and the digest
# up to date through the `github-release-attachments` datasource (see the
# `customManagers` in `.github/renovate.json5`).
# The image is built for `linux/amd64` (the worker pods architecture); the amd64
# checksum is the only one pinned.
SHELL ["/bin/bash", "-o", "pipefail", "-cux"]
ARG HELM_VERSION=v4.3.2
# renovate: datasource=github-release-attachments depName=helm/helm packageName=helm/helm
ARG HELM_SHA256=d1c0278d46beab79582d7e50f5b3dc206944ba8e577cde618513fd07daa53983
RUN curl --location --fail --silent --show-error \
        --output=/tmp/helm.tar.gz \
        "https://get.helm.sh/helm-${HELM_VERSION}-linux-amd64.tar.gz" \
    && printf '%s  %s\n' "${HELM_SHA256}" "/tmp/helm.tar.gz" | sha256sum --check \
    && tar --extract --gzip --file=/tmp/helm.tar.gz --directory=/tmp \
    && mv /tmp/linux-amd64/helm /usr/local/bin/helm \
    && chmod +x /usr/local/bin/helm \
    && rm --recursive --force /tmp/helm.tar.gz /tmp/linux-amd64 \
    && helm version --short

ARG TRIVY_VERSION=v0.76.2
# renovate: datasource=github-release-attachments depName=aquasecurity/trivy packageName=aquasecurity/trivy
ARG TRIVY_SHA256=bc0fc726e017b8927a62b2d3531d7a84ee01769daf5c99ed866dced54089fdbf
RUN curl --location --fail --silent --show-error \
        --output=/tmp/trivy.tar.gz \
        "https://github.com/aquasecurity/trivy/releases/download/${TRIVY_VERSION}/trivy_${TRIVY_VERSION#v}_Linux-64bit.tar.gz" \
    && printf '%s  %s\n' "${TRIVY_SHA256}" "/tmp/trivy.tar.gz" | sha256sum --check \
    && tar --extract --gzip --file=/tmp/trivy.tar.gz --directory=/tmp trivy \
    && mv /tmp/trivy /usr/local/bin/trivy \
    && chmod +x /usr/local/bin/trivy \
    && rm --recursive --force /tmp/trivy.tar.gz \
    && trivy --version \
    && mkdir --parents /var/www/.cache/trivy \
    && chown --recursive 33:33 /var/www/.cache

ARG COSIGN_VERSION=v3.1.5
# renovate: datasource=github-release-attachments depName=sigstore/cosign packageName=sigstore/cosign
ARG COSIGN_SHA256=912502def4baf810eaf36b210a4f51e1da214f9f6d664e2a9a2154cfc67ee0d6
RUN curl --location --fail --silent --show-error \
        --output=/tmp/cosign \
        "https://github.com/sigstore/cosign/releases/download/${COSIGN_VERSION}/cosign-linux-amd64" \
    && printf '%s  %s\n' "${COSIGN_SHA256}" "/tmp/cosign" | sha256sum --check \
    && mv /tmp/cosign /usr/local/bin/cosign \
    && chmod +x /usr/local/bin/cosign \
    && cosign version

RUN mkdir -p /prometheus-metrics \
    && chmod a+rwx /prometheus-metrics

ENV C2C__TOOLS__LOGGING__APPLICATION_MODULE=github_app_geo_project

# Run as the www-data user instead of root (Trivy DS-0002). The writable locations
# used at runtime (`/var/www` home, `/opt/pyenv`, `/opt/fnm`, `/prometheus-metrics`)
# are already owned by 33:33 or world-writable.
USER www-data

# Do the lint, used by the tests
FROM base AS tests

# Fail on error on pipe, see: https://github.com/hadolint/hadolint/wiki/DL4006.
# Treat unset variables as an error when substituting.
# Print commands and their arguments as they are executed.
SHELL ["/bin/bash", "-o", "pipefail", "-cux"]

RUN --mount=type=cache,target=/var/lib/apt/lists \
    --mount=type=cache,target=/var/cache,sharing=locked \
    apt-get install --assume-yes --no-install-recommends \
    libglib2.0-0 libnss3 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 libxkbcommon0 libxcomposite1 \
    libxdamage1 libxfixes3 libxrandr2 libgbm1 libpango-1.0-0 libcairo2 libasound2t64

RUN --mount=type=cache,target=/root/.cache \
    --mount=type=bind,from=poetry,source=/tmp,target=/poetry \
    python3 -m pip install --disable-pip-version-check --no-deps --requirement=/poetry/requirements-dev.txt

# hadolint ignore=DL3003
COPY . ./
RUN --mount=type=cache,target=/root/.cache \
    POETRY_DYNAMIC_VERSIONING_BYPASS=0.0.0 python3 -m pip install --disable-pip-version-check --no-deps --editable=. \
    && python3 -m pip freeze >/requirements.txt

COPY scripts/* /usr/bin/

RUN mkdir -p /var/ghci \
    && chmod a+rwx /var/ghci

# Set runner as final
FROM runner
