FROM python:3.11-slim

WORKDIR /code

# Install system dependencies
# - docker-cli: needed by analyzer_ghidra_decompile to exec into the Ghidra container
RUN apt-get update && apt-get install -y \
    docker.io \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY bench/pipeline/requirements.txt /code/requirements.txt
RUN pip install --no-cache-dir -r /code/requirements.txt

# The image keeps the repository's layout for the parts the pipeline uses.
# Build context: the repository root.
COPY targets/__init__.py /code/targets/__init__.py
COPY targets/lab.py /code/targets/lab.py
COPY targets/binary/__init__.py /code/targets/binary/__init__.py
COPY targets/binary/elf_x64_gcc/ /code/targets/binary/elf_x64_gcc/

# Pipeline stages 2a, 2b, 3 and the shared read models
COPY oracles/oracle_dwarf/ /code/oracles/oracle_dwarf/
COPY oracles/oracle_ts/ /code/oracles/oracle_ts/
COPY oracles/join_dwarf_ts/ /code/oracles/join_dwarf_ts/
COPY oracles/oracle_model/ /code/oracles/oracle_model/

# Stage 4 (Ghidra decompile) and the LLM glue
COPY adapters/__init__.py /code/adapters/__init__.py
COPY adapters/ghidra_decompile/ /code/adapters/ghidra_decompile/
COPY adapters/llm/ /code/adapters/llm/

# Stage 5, scoring, loaders, the naming experiment and the stage drivers
COPY bench/__init__.py /code/bench/__init__.py
COPY bench/FuncTier_gcc/ /code/bench/FuncTier_gcc/
COPY bench/NameJudge/ /code/bench/NameJudge/
COPY bench/datasets/ /code/bench/datasets/
COPY bench/results/ /code/bench/results/
COPY bench/naming/ /code/bench/naming/
COPY bench/pipeline/ /code/bench/pipeline/

# The import roots (the same list as in pyproject.toml, for the parts copied above)
ENV PYTHONPATH=/code:/code/oracles:/code/adapters/ghidra_decompile:/code/bench/FuncTier_gcc:/code/bench/NameJudge
ENV REFORGE_ARTIFACTS=/files/artifacts

# One-shot: `docker compose run --rm pipeline <stage> --optimization-level O0`
ENTRYPOINT ["python", "-m", "bench.pipeline"]
