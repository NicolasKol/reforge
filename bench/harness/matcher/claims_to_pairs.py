"""
claims_to_pairs.py - mechanical conversion of a function_pair claims file (run_loop output) to pairs lines
{"a": old address, "b": new address, "step": route} for fieldtest_score.py. Makes no choice; keeps every line.

    python claims_to_pairs.py <claims.jsonl> <pairs_out.jsonl>
"""
import json
import sys


def main(src, dst):
    n = 0
    with open(src, encoding="utf-8") as f, open(dst, "w", encoding="utf-8") as g:
        for line in f:
            if not line.strip():
                continue
            c = json.loads(line)
            g.write(json.dumps({"a": c["attrs"]["counterpart"]["address"], "b": c["address"],
                                "step": c["route"].split(":", 1)[-1]}) + "\n")
            n += 1
    print("converted %d claims" % n)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
