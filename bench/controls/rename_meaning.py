"""
rename_meaning.py - part B: the meaning-preserving naming scheme.

Who calls it: a person, in two steps.
    .venv\\Scripts\\python.exe rename_meaning.py words      # writes the vocabulary to be reworded
    (model-written synonym tables are put in <controls>/renamed/15.3/synonyms/*.json)
    .venv\\Scripts\\python.exe rename_meaning.py compose    # checks the tables, writes mapping_meaning.json

How the names are made: every identifier in the rename set is split into words at underscores, digits and
camel-case boundaries (`GetTileOwner` -> Get|Tile|Owner, `_settings_game` -> _|settings|_|game).  Each
distinct word (case-folded) gets one replacement word, written by a model that sees only word lists (not
the code, not the identifiers).  The replacement must differ from the word, must not itself be a word of
OpenTTD's vocabulary (so `Rail` cannot become `Track`, which OpenTTD also uses), and must be letters only.
The new identifier keeps the old one's shape: separators, digits, word count, and each word's casing style
(lower, Capitalised, UPPER).  Collisions with any existing identifier or another new name get a numeric
suffix.

What can leak through this scheme, by construction: the shape (word count, casing, underscores, digits,
member-prefix conventions such as `_` for globals), the semantics of every word (that is the point), and
any knowledge the model that wrote the synonyms has of OpenTTD's vocabulary (it saw the word list, which is
OpenTTD's vocabulary).  A model under test could invert common synonyms (Fetch -> Get).
"""
from __future__ import annotations

import collections
import json
import os
import re
import sys
from pathlib import Path
from targets.lab import lab

CONTROLS = lab("controls", env="REFORGE_CONTROLS")
R = CONTROLS / "renamed" / "15.3"
SEG = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z][a-z]+|[A-Z]+|[a-z]+|\d+|_+")


def split(name):
    parts = SEG.findall(name)
    assert "".join(parts) == name, (name, parts)
    return parts


def style(w):
    if w.isupper() and len(w) > 1:
        return "U"
    if w[0].isupper():
        return "C"
    return "L"


def apply_style(w, s):
    return w.upper() if s == "U" else (w[:1].upper() + w[1:].lower() if s == "C" else w.lower())


def words_step():
    rs = json.loads((R / "rename_set.json").read_text(encoding="utf-8"))
    rs = {k: v for k, v in rs.items() if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", k)}
    vocab_all = collections.Counter()
    for sp in rs:
        for p in split(sp):
            if p[0].isalpha():
                vocab_all[p.lower()] += 1
    renamed = [s for s, d in rs.items() if d["rename"]]
    vocab = collections.Counter()
    for sp in renamed:
        for p in split(sp):
            if p[0].isalpha():
                vocab[p.lower()] += 1
    out = R / "synonyms"
    out.mkdir(parents=True, exist_ok=True)
    words = sorted(vocab)
    (out / "vocabulary_all.txt").write_text("\n".join(sorted(vocab_all)) + "\n", encoding="utf-8")
    n = 4
    chunk = (len(words) + n - 1) // n
    for i in range(n):
        (out / ("words_%d.txt" % (i + 1))).write_text("\n".join(words[i * chunk:(i + 1) * chunk]) + "\n", encoding="utf-8")
    print("%d identifiers to rename, %d distinct words (%d in the whole project vocabulary), %d chunks" % (len(renamed), len(words), len(vocab_all), n))


def compose_step():
    rs = json.loads((R / "rename_set.json").read_text(encoding="utf-8"))
    out = R / "synonyms"
    vocab_all = set((out / "vocabulary_all.txt").read_text(encoding="utf-8").split())
    syn = {}
    for f in sorted(out.glob("synonyms_*.json")):
        syn.update({k.lower(): v for k, v in json.loads(f.read_text(encoding="utf-8")).items()})
    problems = collections.defaultdict(list)
    renamed = sorted(s for s, d in rs.items() if d["rename"])
    needed = {p.lower() for s in renamed for p in split(s) if p[0].isalpha()}
    for w in sorted(needed):
        v = syn.get(w)
        if v is None:
            problems["missing"].append(w)
        elif not v.isalpha():
            problems["not_letters"].append([w, v])
        elif v.lower() == w:
            problems["unchanged"].append(w)
        elif v.lower() in vocab_all:
            problems["in_openttd_vocabulary"].append([w, v])
    taken = set(rs) | set(json.loads((R / "decls.json").read_text(encoding="utf-8"))["project"])
    mapping, collisions = {}, 0
    for sp in renamed:
        parts = split(sp)
        new = "".join(apply_style(syn.get(p.lower(), p), style(p)) if p[0].isalpha() else p for p in parts)
        base, k = new, 2
        while new in taken or new == sp:
            new = "%s%d" % (base, k)
            k += 1
            collisions += 1
        taken.add(new)
        mapping[sp] = new
    (R / "mapping_meaning.json").write_text(json.dumps(mapping, indent=0, sort_keys=True), encoding="utf-8")
    rep = {"identifiers": len(mapping), "distinct_words": len(needed), "synonym_entries": len(syn),
           "problems": {k: v[:200] for k, v in problems.items()}, "problem_counts": {k: len(v) for k, v in problems.items()},
           "collisions_suffixed": collisions}
    (R / "mapping_meaning_report.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
    print(json.dumps({k: rep[k] for k in ("identifiers", "distinct_words", "synonym_entries", "problem_counts", "collisions_suffixed")}))


if __name__ == "__main__":
    {"words": words_step, "compose": compose_step}[sys.argv[1]]()
