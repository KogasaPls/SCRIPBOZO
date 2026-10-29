# Keep native trust data current independently of the GPU base image.
FROM ubuntu:26.04 AS native_ca
RUN apt-get update && \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ca-certificates && \
    rm -rf /var/lib/apt/lists/*

FROM ubuntu:questing

# Install Intel XPU drivers
RUN apt-get update && \
  apt-get install -y software-properties-common && \
  add-apt-repository -y ppa:kobuk-team/intel-graphics && \
  apt-get install -y curl ca-certificates ffmpeg libze-intel-gpu1 libze1 intel-metrics-discovery intel-opencl-icd clinfo intel-gsc intel-media-va-driver-non-free libmfx-gen1 libvpl2 libvpl-tools libva-glx2 va-driver-all vainfo libze-dev intel-ocloc && \
  rm -rf /var/lib/apt/lists/*

# Install the complete supported Ubuntu CA data and regenerate native trust.
RUN rm -rf /usr/share/ca-certificates/mozilla
COPY --from=native_ca /usr/share/ca-certificates/ /usr/share/ca-certificates/
COPY --from=native_ca /etc/ca-certificates.conf /etc/ca-certificates.conf
COPY --from=native_ca /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
RUN update-ca-certificates --fresh && \
    ln -sf certs/ca-certificates.crt /etc/ssl/cert.pem

# Download the latest installer
ADD https://astral.sh/uv/install.sh /uv-installer.sh

# Run the installer then remove it
RUN sh /uv-installer.sh && rm /uv-installer.sh

# Ensure the installed binary is on the `PATH`
ENV PATH="/root/.local/bin/:$PATH"
ENV UV_COMPILE_BYTECODE=1
ENV UV_LINK_MODE=copy
ENV UV_CACHE_DIR=/root/.cache/uv
ENV UV_PYTHON_CACHE_DIR=/root/.cache/uv/python
ENV UV_PYTHON_INSTALL_DIR=/root/.local/python

# Install Python via uv
RUN uv python install 3.14

WORKDIR /app

ADD pyproject.toml /app/pyproject.toml
ADD uv.lock /app/uv.lock
ADD README.md /app/README.md

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --extra xpu --no-install-project

ADD ./src /app/src

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --extra xpu

# Keep venv HTTPS clients on the same native trust store after dependency sync.
RUN /app/.venv/bin/python -c "from pathlib import Path; import certifi; p = Path(certifi.__file__).with_name('cacert.pem'); p.unlink(); p.symlink_to('/etc/ssl/certs/ca-certificates.crt')"

CMD ["uv", "run", "python", "-m", "scripbozo"]
