# Off-the-shelf arm: Faultless (github.com/squaresLab/faultless, MIT, "proof of concept").
# Build context = the extracted source tarball of commit 059023d874f4103b5e645a9d6d6ddbdb2bbb6da0
# (codeload.github.com/squaresLab/faultless/tar.gz/refs/heads/main, fetched 2026-11-30).
# Separate venv because Faultless pins tree-sitter 0.23.1 while the checker image uses 0.27.
FROM proofcheck/angr:dev
COPY . /opt/faultless-src
RUN python -m venv /opt/faultless && /opt/faultless/bin/pip install --no-cache-dir /opt/faultless-src psutil \
 && /opt/faultless/bin/pip freeze > /opt/faultless/requirements.lock
