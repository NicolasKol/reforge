"""BinDiff only: a third claims file per pair with route = BinDiff's own confidence bin (0.1 wide) and
evidence = similarity bin, so one consultation shows whether BinDiff's confidence value means anything.

    python conf_claims.py <pair> <bindiff tool dir>   -> claims_confidence.jsonl
"""
import json
import sys

from bench.harness.difftools.run import OUT


def main():
    pid, tool = sys.argv[1:3]
    d = OUT / "pairs" / pid / tool
    with open(d / "claims_confidence.jsonl", "w", newline="\n") as f:
        for line in (d / "claims_breakdown.jsonl").read_text().splitlines():
            c = json.loads(line)
            c["route"] = c["route"].split(":", 1)[0] + ":" + c["attrs"]["conf_bin"]
            f.write(json.dumps(c) + "\n")


if __name__ == "__main__":
    main()
