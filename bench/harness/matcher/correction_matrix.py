"""correction_matrix.py - evidence classes x changed pairs, corrected rate (W+NC)/(R+W+NC), from stored grader outputs."""
from bench.harness.matcher import correction as C

PAIRS = [("pair_15.3_P__15.3_noltcg", "P→noltcg"), ("pair_15.3_noltcg__15.3_P", "noltcg→P"),
         ("pair_15.3_P__15.3_Od", "P→Od"), ("pair_15.3_Od__15.3_P", "Od→P"),
         ("pair_15.3_P__15.3_Piltcg-msvc14.51", "P→Piltcg"), ("pair_15.3_Piltcg-msvc14.51__15.3_P", "Piltcg→P"),
         ("pair_15.3_noltcg-msvc14.51__15.3_noltcg-msvc14.44", "14.51→14.44"), ("pair_15.3_noltcg-msvc14.44__15.3_noltcg", "14.44→14.51"),
         ("pair_15.3_P__16.0-RC1_P-msvc14.51", "15.3→16.0 (mix)")]
ROWS = [("matcher", "by_evidence", "step:V"), ("matcher", "by_evidence", "step:H"), ("matcher", "by_evidence", "step:S"),
        ("matcher", "by_evidence", "step:T"), ("matcher", "by_evidence", "step:G"), ("matcher", "by_evidence", "step:C"),
        ("matcher", "by_evidence", "step:D"), ("matcher", "by_evidence", "step:F"), ("matcher", "by_evidence", "step:O"),
        ("matcher", "by_route", "conf:GOLD"), ("matcher", "by_route", "conf:SILVER"), ("matcher", "by_route", "conf:BRONZE"),
        ("keys", "by_route", "key:vslot:d0"), ("keys", "by_route", "key:str:d0"), ("keys", "by_route", "key:vtst:d0"),
        ("keys", "by_route", "key:imp:d0"), ("keys", "by_route", "key:tab:d1"), ("keys", "by_route", "key:only:d1"),
        ("keys", "by_route", "key:callee:d1"), ("keys", "by_route", "key:cref:d1"),
        ("keys", "by_evidence", "GOLD"), ("keys", "by_evidence", "SILVER")]


def main():
    L = C.latest()
    print("| evidence | " + " | ".join(lbl for _, lbl in PAIRS) + " |")
    print("|---|" + "---:|" * len(PAIRS))
    for tool, view, grp in ROWS:
        cells = []
        for folder, _ in PAIRS:
            fname = "claims_pairs_conf.jsonl" if tool == "matcher" else "claims_keys.jsonl"
            r = L.get((folder, fname))
            g = ((r or {}).get("raw", {}).get("kinds", {}).get("function_pair", {}).get(view) or {}).get(grp)
            if not isinstance(g, dict) or "note" in g:
                cells.append("–")
                continue
            R, W, NC, AMB, X = C.counts(g)
            n = R + W + NC
            cells.append("–" if n < 25 else "%s (%d)" % (C.pct(W + NC, n), n))
        print("| %s `%s` | %s |" % (tool, grp, " | ".join(cells)))


if __name__ == "__main__":
    main()
