# Every base image is pinned by digest. To update, look the new digest of the multi-arch
# index up and change the tag and the digest together.
ARG PYTHON_IMAGE=python:3.13-alpine3.24@sha256:9ef1a599f863231c3d91e941389bfdc4a2d6070557243d54df1a4e57015b960e
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.10@sha256:a3ea1357342c1a4bf9a0c53a3deb1b55379aefa037338d8113d5771efa01774f
# VictoriaLogs (the store) and vmauth (the front), both Apache-2.0, see NOTICE.
ARG VICTORIALOGS_IMAGE=docker.io/victoriametrics/victoria-logs:v1.56.0@sha256:66f069eca6c23ac2480e4344df62e70875834d90659d54897ab8ab46380ab673
ARG VMAUTH_IMAGE=docker.io/victoriametrics/vmauth:v1.159.0@sha256:67f64c6321c1703cb9c0f80e65c5ba337ff620c2b995c9feb3ccf75281ae3666

FROM ${UV_IMAGE} AS uv
FROM ${VICTORIALOGS_IMAGE} AS store
FROM ${VMAUTH_IMAGE} AS front

FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/logs-service
WORKDIR /src
# Dependencies first, exactly as locked; the project itself in a second step.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY README.md LICENSE NOTICE ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

FROM ${PYTHON_IMAGE}
# pip is not needed at run time.
RUN python -m pip uninstall --yes pip \
    && addgroup -g 10001 logs \
    && adduser -D -H -u 10001 -G logs -h /data logs \
    && mkdir /data \
    && chown 10001:10001 /data
COPY --from=store /victoria-logs-prod /usr/local/bin/victoria-logs
COPY --from=front /vmauth-prod /usr/local/bin/vmauth
COPY --from=build /opt/logs-service /opt/logs-service
COPY LICENSE NOTICE /usr/share/licenses/logs/
ENV PATH=/opt/logs-service/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LOGS_DATA_DIR=/data
# The service writes below /data and /tmp only; everything else can be read-only.
USER 10001:10001
VOLUME /data
EXPOSE 8444 5514/tcp 5514/udp
STOPSIGNAL SIGTERM
ENTRYPOINT ["logs-service"]
CMD ["serve"]
