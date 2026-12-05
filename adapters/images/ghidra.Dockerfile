# Ghidra headless, parameterised by Ghidra release and the JDK it needs.
#
# Build context: the repository root (so the pipeline's own export script and
# analyzer worker are copied in unchanged).
#
# Every input is pinned by the caller (see compose.yaml next to this file):
#   JDK_IMAGE          eclipse-temurin tag *and* digest
#   GHIDRA_VERSION     e.g. 12.2 or 12.0.3
#   GHIDRA_BUILD_DATE  the date part of the release archive name
#   GHIDRA_SHA256      SHA-256 of that archive (checked before unpacking)
#   APT_SNAPSHOT       snapshot.ubuntu.com timestamp for the few apt packages
#
# Layout matches the blacktop/ghidra image the published artifacts were made
# with: Ghidra at /ghidra, the export script at /files/ghidra/scripts.

ARG JDK_IMAGE
FROM ${JDK_IMAGE} AS fetch
ARG GHIDRA_VERSION
ARG GHIDRA_BUILD_DATE
ARG GHIDRA_SHA256
ARG APT_SNAPSHOT
RUN apt-get update --snapshot "${APT_SNAPSHOT}" \
 && apt-get install -y --no-install-recommends --snapshot "${APT_SNAPSHOT}" unzip \
 && rm -rf /var/lib/apt/lists/*
# BuildKit downloads the archive and refuses it unless the SHA-256 matches.
ADD --checksum=sha256:${GHIDRA_SHA256} \
    https://github.com/NationalSecurityAgency/ghidra/releases/download/Ghidra_${GHIDRA_VERSION}_build/ghidra_${GHIDRA_VERSION}_PUBLIC_${GHIDRA_BUILD_DATE}.zip \
    /tmp/ghidra.zip
RUN unzip -q /tmp/ghidra.zip -d /opt \
 && mv "/opt/ghidra_${GHIDRA_VERSION}_PUBLIC" /ghidra

ARG JDK_IMAGE
FROM ${JDK_IMAGE}
ARG GHIDRA_VERSION
ARG APT_SNAPSHOT
RUN apt-get update --snapshot "${APT_SNAPSHOT}" \
 && apt-get install -y --no-install-recommends --snapshot "${APT_SNAPSHOT}" \
      python3 python3-venv procps strace \
 && rm -rf /var/lib/apt/lists/*

COPY --from=fetch /ghidra /ghidra
ENV GHIDRA_INSTALL_DIR=/ghidra \
    GHIDRA_VERSION=${GHIDRA_VERSION} \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1

# Python only post-processes Ghidra's raw export (the pipeline's worker) and
# runs the grader. Versions are the ones the published artifacts used.
COPY adapters/images/tooleval.requirements.txt /opt/tooleval/requirements.txt
RUN python3 -m venv /opt/venv \
 && /opt/venv/bin/pip install --no-cache-dir --disable-pip-version-check \
      -r /opt/tooleval/requirements.txt
ENV PATH=/opt/venv/bin:${PATH}

# The pipeline's own code, unchanged.
COPY adapters/ghidra_decompile/ghidra_scripts/ExportDecompJsonl.java /files/ghidra/scripts/ExportDecompJsonl.java
COPY adapters/ghidra_decompile/analyzer_ghidra_decompile /opt/reforge/adapters/ghidra_decompile/analyzer_ghidra_decompile
# The worker imports its noise lists from targets.binary.elf_x64_gcc.noise_lists.
# Only that module is copied, with empty packages above it.
COPY targets/binary/elf_x64_gcc/noise_lists.py /opt/reforge/targets/binary/elf_x64_gcc/noise_lists.py
RUN touch /opt/reforge/targets/__init__.py /opt/reforge/targets/binary/__init__.py \
          /opt/reforge/targets/binary/elf_x64_gcc/__init__.py
ENV PYTHONPATH=/opt/reforge/adapters/ghidra_decompile:/opt/reforge

RUN mkdir -p /ghidra/projects /work
WORKDIR /work
