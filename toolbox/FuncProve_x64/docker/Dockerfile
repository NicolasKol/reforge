# Proof-check pilot image: the benchmark's compiler (Debian trixie GCC 14.2.0-19,
# binutils 2.44 -- same versions as the REFORGE build receipts) plus angr/claripy/Z3
# for symbolic equivalence checking and tree-sitter for source mutation.
FROM debian:trixie@sha256:3cda3ca472ce45507a5109c6a3907093e24d9ae67d55954c9a07a45665dafba2

RUN apt-get update && apt-get install -y --no-install-recommends \
        gcc-14=14.2.0-19 gcc=4:14.2.0-1 binutils=2.44-3 libc6-dev make \
        python3 python3-venv python3-dev ca-certificates file \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /opt/req.txt
RUN python3 -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r /opt/req.txt

ENV PATH=/opt/venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /work
