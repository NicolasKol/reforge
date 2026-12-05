# Diff-tool image for the OpenTTD diff-tool evaluation.
#
# Base: the lab's pinned Ghidra 12.0.3 image (reforge-tooleval/ghidra:12.0.3,
# built from adapters/images/ghidra.Dockerfile).
# Adds, every input pinned by SHA-256:
#   - BinExport (Ghidra extension) built from google/binexport commit 289a06b841
#     (main as of 2026-11-27; the last tagged release targets Ghidra 11.0.3 and
#     extensions are version-locked, so it is built against /ghidra here).
#   - BinDiff 8 (official open-source release, bindiff_8_amd64.deb, github.com/google/bindiff).
#   - ghidriff 1.0.0 (PyPI) on pyghidra 3.0.2 (the wheel shipped inside Ghidra 12.0.3).
#
# Build (no context needed):
#   docker build -t reforge-difftools:1 - < difftools.Dockerfile

FROM reforge-tooleval/ghidra:12.0.3 AS build
ADD --checksum=sha256:bd71102213493060956ec229d946beee57158dbd89d0e62b91bca0fa2c5f3531 \
    https://services.gradle.org/distributions/gradle-8.14.3-bin.zip /tmp/gradle.zip
ADD --checksum=sha256:01847f37b7d8c49ad305a557a5705dd18336792f0203239e5aafde8083810a81 \
    https://github.com/google/binexport/archive/289a06b841.tar.gz /tmp/binexport.tar.gz
RUN python3 -m zipfile -e /tmp/gradle.zip /opt && chmod +x /opt/gradle-8.14.3/bin/gradle \
 && mkdir /src && tar xzf /tmp/binexport.tar.gz -C /src --strip-components=1
WORKDIR /src/java
RUN /opt/gradle-8.14.3/bin/gradle --no-daemon -PGHIDRA_INSTALL_DIR=/ghidra buildExtension \
 && ls -la dist

FROM reforge-tooleval/ghidra:12.0.3
COPY --from=build /src/java/dist/ /tmp/binexport_dist/
RUN python3 -m zipfile -e /tmp/binexport_dist/*.zip /ghidra/Ghidra/Extensions/ \
 && ls /ghidra/Ghidra/Extensions/BinExport && rm -rf /tmp/binexport_dist
ADD --checksum=sha256:821990e3974a9df6733794370e485486ac276ba5d777a06b4ebe575f092f4dda \
    https://github.com/google/bindiff/releases/download/v8/bindiff_8_amd64.deb /tmp/bindiff.deb
RUN dpkg-deb -x /tmp/bindiff.deb /opt/bindiff-deb && rm /tmp/bindiff.deb \
 && find /opt/bindiff-deb -maxdepth 4 -type f -name 'bindiff*' -perm -u+x
RUN /opt/venv/bin/pip install --no-cache-dir --disable-pip-version-check \
      --find-links /ghidra/Ghidra/Features/PyGhidra/pypkg/dist \
      pyghidra==3.0.2 ghidriff==1.0.0 \
 && /opt/venv/bin/pip freeze > /opt/difftools-pip-freeze.txt
