"""The pipeline stages from the command line: files in, files out.

    python -m bench.pipeline oracle-dwarf      --optimization-level O0
    python -m bench.pipeline oracle-ts         --optimization-level O0
    python -m bench.pipeline join-dwarf-ts     --optimization-level O0
    python -m bench.pipeline ghidra-decompile  --optimization-level O0
    python -m bench.pipeline join-ghidra       --optimization-level O0
    python -m bench.pipeline <stage> --help     the stage's options (the fields of its request model)

Each stage walks the artifact tree (REFORGE_ARTIFACTS/synthetic, or --artifacts-root), writes its outputs next to
its inputs and prints its summary as JSON.  A stage's module is only imported when that stage is run.
"""
from __future__ import annotations

import argparse
import importlib
import sys
import types
import typing

STAGES = {   # name -> (module, request model, function)
    "oracle-dwarf": ("bench.pipeline.run_oracle_dwarf", "OracleRunRequest", "run"),
    "oracle-ts": ("bench.pipeline.run_oracle_ts", "OracleTsRunRequest", "run"),
    "join-dwarf-ts": ("bench.pipeline.run_join_dwarf_ts", "JoinRunRequest", "run"),
    "ghidra-decompile": ("bench.pipeline.run_ghidra_decompile", "AnalyzeRunRequest", "run_all"),
    "ghidra-decompile-one": ("bench.pipeline.run_ghidra_decompile", "AnalyzeSingleRequest", "analyze_single"),
    "join-ghidra": ("bench.pipeline.run_join_ghidra", "JoinGhidraRunRequest", "run"),
}


def _plain(annotation):
    """(type, is_list) of a field annotation; Optional[X] counts as X."""
    origin = typing.get_origin(annotation)
    if origin in (typing.Union, types.UnionType):
        inner = [a for a in typing.get_args(annotation) if a is not type(None)]
        return _plain(inner[0]) if len(inner) == 1 else (str, False)
    if origin in (list, typing.List):
        return (typing.get_args(annotation) or (str,))[0], True
    return (annotation if annotation in (str, int, float, bool) else str), False


def parser_for(name, model):
    """One option per field of the stage's request model."""
    ap = argparse.ArgumentParser(prog="python -m bench.pipeline %s" % name, description=(model.__doc__ or "").strip())
    for field, info in model.model_fields.items():
        kind, is_list = _plain(info.annotation)
        opt = "--" + field.replace("_", "-")
        text = info.description or ""
        if kind is bool:
            ap.add_argument(opt, dest=field, action=argparse.BooleanOptionalAction,
                            default=None if info.is_required() else info.default, required=info.is_required(), help=text)
        elif is_list:
            ap.add_argument(opt, dest=field, nargs="*", type=kind, default=argparse.SUPPRESS, help=text)
        else:
            ap.add_argument(opt, dest=field, type=kind, required=info.is_required(), default=argparse.SUPPRESS, help=text)
    return ap


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help") or argv[0] not in STAGES:
        print(__doc__)
        print("stages: " + ", ".join(STAGES))
        return 0 if argv and argv[0] in ("-h", "--help") else 2
    name = argv[0]
    module_name, model_name, func_name = STAGES[name]
    module = importlib.import_module(module_name)
    model = getattr(module, model_name)
    values = {k: v for k, v in vars(parser_for(name, model).parse_args(argv[1:])).items() if v is not None}
    response = getattr(module, func_name)(model(**values))
    print(response.model_dump_json(indent=2) if hasattr(response, "model_dump_json") else response)
    return 0


if __name__ == "__main__":
    sys.exit(main())
