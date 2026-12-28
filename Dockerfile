FROM ubuntu:26.04

# Install Intel XPU drivers and the system trust store.
RUN apt-get update && \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        ca-certificates software-properties-common && \
    add-apt-repository -y ppa:kobuk-team/intel-graphics && \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        ffmpeg libze-intel-gpu1 libze1 intel-metrics-discovery intel-opencl-icd \
        clinfo intel-gsc intel-media-va-driver-non-free libmfx-gen1 libvpl2 \
        libvpl-tools libva-glx2 va-driver-all vainfo libze-dev intel-ocloc && \
    rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
ENV SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt \
    UV_TLS_CA_STORE=system \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON=3.14 \
    UV_MANAGED_PYTHON=1

RUN uv python install 3.14

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --extra xpu --no-install-project

COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --extra xpu

CMD ["/app/.venv/bin/python", "-m", "scripbozo"]
