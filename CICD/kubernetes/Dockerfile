# Image for one exported MINA Engine Python archive (.pympkg).
#
# Build context (prepared by CICD/kubernetes/deploy-k8s.sh):
#   application.pympkg   the archive from mina_export.py (checksum verified)
#   healthcheck.py       CICD/kubernetes/healthcheck.py
#
#   docker build -f CICD/kubernetes/Dockerfile -t REGISTRY/orders:1.4.0-<sha12> <context>
#
# The archive's own requirements.txt is installed, in the exact versions of its
# constraints.txt, so building the same archive again gives the same packages.
# Nothing from the MINA checkout is copied into the image. Applications that need the Java bridge
# (JMS/EMS, SAP JCo, Java JDBC) should use deploy/Dockerfile.application with
# the MINA runtime image instead (see CICD/docs/KUBERNETES.md).
ARG PYTHON_IMAGE=python:3.11-slim-bookworm

FROM ${PYTHON_IMAGE} AS build
ARG PIP_INDEX_URL
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_INPUT=1
WORKDIR /build
COPY application.pympkg /build/application.pympkg
RUN python -m zipfile -e /build/application.pympkg /opt/mina-app \
    && python -m venv /opt/venv \
    && if [ -f /opt/mina-app/constraints.txt ]; then set -- -c /opt/mina-app/constraints.txt; fi \
    && /opt/venv/bin/python -m pip install --no-cache-dir -r /opt/mina-app/requirements.txt "$@" \
    && /opt/venv/bin/python -m compileall -q /opt/mina-app/application /opt/mina-app/run.py

FROM ${PYTHON_IMAGE}
ARG MINA_APP=mina-app
ARG MINA_VERSION=0.0.0
ARG MINA_ARCHIVE_SHA256=unknown
ARG MINA_SOURCE_COMMIT=unknown
LABEL org.opencontainers.image.title="${MINA_APP}" \
      org.opencontainers.image.version="${MINA_VERSION}" \
      org.opencontainers.image.revision="${MINA_SOURCE_COMMIT}" \
      io.mina.archive.sha256="${MINA_ARCHIVE_SHA256}"
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/tmp \
    MINA_DATA_DIR=/var/lib/mina \
    MINA_LOG_FORMAT=json
RUN groupadd --gid 10001 mina \
    && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /tmp --shell /usr/sbin/nologin mina \
    && mkdir -p /var/lib/mina /run/mina \
    && chown 10001:10001 /var/lib/mina
COPY --from=build /opt/venv /opt/venv
COPY --from=build /opt/mina-app /opt/mina-app
COPY healthcheck.py /opt/mina-health/healthcheck.py
WORKDIR /opt/mina-app
USER 10001:10001
# Fails the build early when a dependency is missing (secrets are checked at runtime).
RUN python -c "import application.main" || (echo 'application.main failed to import' >&2; exit 1)
ENTRYPOINT ["python", "-I", "/opt/mina-app/run.py"]
