"""
match.py - cross-build function matching from the binaries alone (goal one of the tool loop).

Input:  two feature records from extract.py (old build A, new build B).
Output: a list of pairs (a, b); each pair carries
          step      the matcher step that produced it
          evidence  every check below, computed for the pair after matching (not only the one that produced it)
          pattern   a short string over the evidence, used as the row of the "this evidence is right this often" table
          conf      a class computed by a fixed rule from the evidence (rule in conf_rule, never judged)

Steps (each one only pairs functions that are still unpaired on both sides):
  V   same virtual-slot name key (the baseline route: cd-toolbox name_vslots) unique on both sides
  H   masked code hash unique on both sides (masking in extract.py), function at least min_n instructions
  S   same non-empty set of referenced strings, unique on both sides
  T   a string referenced by exactly one function on each side
  G   same non-empty set of referenced vtables (RTTI class + offset), unique on both sides
  I   same non-empty set of imported functions used, unique on both sides
  C   call-graph propagation from paired functions: callees at the same position of equal-length call
      lists, the only unpaired callee / caller on each side, a masked hash unique among the neighbours
  D   data propagation: data objects referenced at the same instruction of paired functions are paired;
      a function that is the only unpaired user of a paired data object on each side is paired
  F   fuzzy: weighted Jaccard over masked-token 3-grams, mutual best, score >= fuzzy_t
  O   order: between two consecutive pairs that keep address order, equal-sized runs of unpaired functions
      are paired in order (relies on link order being preserved; see the report)
Nothing in here names the target program.
"""
from __future__ import annotations

import collections
import hashlib
import math

DEFAULTS = {
    "steps": ["V", "H", "S", "T", "G", "I", "C", "D", "F", "O"],
    "min_n": 6,              # instructions; below this a masked hash is too common to be a key
    "compat_ratio": 0.5,     # call-graph pairing: size ratio min/max at least this, or same mnemonic hash
    "fuzzy_t": 0.6,          # fuzzy step threshold
    "fuzzy_window": 0.3,     # fuzzy candidates: instruction count within +-30 %
    "fuzzy_min_n": 8,
    "fuzzy_max_df": 64,      # a 3-gram seen in more than this many candidate functions is not used to find candidates
    "fuzzy_topk": 16,
    "order_max_run": 64,     # longest run of unpaired functions the order step pairs
    "prop_rounds": 20,
}


def _h(seq):
    m = hashlib.blake2b(digest_size=12)
    for s in seq:
        m.update(s.encode("utf-8", "surrogatepass"))
        m.update(b"\x00")
    return m.hexdigest()


def _coarse(tok):
    # structure only: every hex number -> #
    out, i = [], 0
    while i < len(tok):
        if tok.startswith("0x", i) or tok.startswith("-0x", i):
            j = i + (3 if tok[i] == "-" else 2)
            while j < len(tok) and tok[j] in "0123456789abcdef":
                j += 1
            out.append("#")
            i = j
        else:
            out.append(tok[i])
            i += 1
    return "".join(out)


class Side:
    def __init__(self, d, tag):
        self.tag = tag
        self.d = d
        self.F = d["funcs"]
        self.entries = sorted(self.F)
        self.index = {e: i for i, e in enumerate(self.entries)}
        F = self.F
        self.hmask = {e: _h(f["toks"]) for e, f in F.items()}
        self.hcoarse = {e: _h(_coarse(t) for t in f["toks"]) for e, f in F.items()}
        self.hmn = {e: _h(t.split(" ", 1)[0] for t in f["toks"]) for e, f in F.items()}
        self.strs = {e: frozenset(s for _, s in f["strs"]) for e, f in F.items()}
        self.vts = {e: frozenset((c, o) for _, c, o in f["vts"]) for e, f in F.items()}
        self.imps = {e: frozenset(n for _, n in f["icalls"] + f["imps"]) for e, f in F.items()}
        self.callees = {}
        callers = collections.defaultdict(list)
        for e, f in F.items():
            seen, lst = set(), []
            for _, t in f["calls"]:
                if t != e and t not in seen:
                    seen.add(t)
                    lst.append(t)
            self.callees[e] = lst
            for t in lst:
                callers[t].append(e)
        self.callers = {e: callers.get(e, []) for e in F}
        vk = collections.defaultdict(list)
        for rva, lst in d["vnames"].items():
            vk[rva] = tuple(sorted(n for n, _ in lst))
        self.vkey = {e: vk.get(e, ()) for e in F}
        # data objects referenced per function, with the instruction index
        self.drefs_at = {}
        users = collections.defaultdict(set)
        for e, f in F.items():
            self.drefs_at[e] = list(f["drefs"])        # (instruction index, data rva)
            for _, r in f["drefs"]:
                users[r].add(e)
        self.dusers = users
        self._ngr = {}

    def ngrams(self, e):
        g = self._ngr.get(e)
        if g is None:
            t = self.F[e]["toks"]
            g = collections.Counter(zip(t, t[1:], t[2:])) if len(t) >= 3 else collections.Counter([tuple(t)])
            self._ngr[e] = g
        return g


def wjaccard(a, b):
    inter = sum((a & b).values())
    union = sum((a | b).values())
    return inter / union if union else 0.0


class Matcher:
    def __init__(self, A, B, params=None):
        self.A, self.B = A, B
        self.p = dict(DEFAULTS, **(params or {}))
        self.ab, self.ba, self.step = {}, {}, {}
        self.fuzzy_score = {}
        self.data_ab, self.data_ba = {}, {}
        self.log = []

    # ---------------------------------------------------------------- helpers
    def pair(self, a, b, step):
        if a in self.ab or b in self.ba:
            return False
        self.ab[a], self.ba[b], self.step[a] = b, a, step
        return True

    def compatible(self, a, b):
        A, B = self.A, self.B
        if A.F[a]["kind"].startswith("gap:") != B.F[b]["kind"].startswith("gap:") and A.hmn[a] != B.hmn[b]:
            return False
        if A.hmn[a] == B.hmn[b]:
            return True
        na, nb = A.F[a]["n"], B.F[b]["n"]
        return min(na, nb) / max(na, nb, 1) >= self.p["compat_ratio"]

    def unique_key_step(self, keyA, keyB, step, cond=lambda e, side: True):
        ia, ib = collections.defaultdict(list), collections.defaultdict(list)
        for e in self.A.entries:
            if e not in self.ab and cond(e, self.A):
                k = keyA(e)
                if k:
                    ia[k].append(e)
        for e in self.B.entries:
            if e not in self.ba and cond(e, self.B):
                k = keyB(e)
                if k:
                    ib[k].append(e)
        n = 0
        for k, la in ia.items():
            lb = ib.get(k)
            if lb and len(la) == 1 and len(lb) == 1:
                n += self.pair(la[0], lb[0], step)
        return n

    # ---------------------------------------------------------------- steps
    def s_V(self):
        return self.unique_key_step(lambda e: self.A.vkey[e], lambda e: self.B.vkey[e], "V")

    def s_H(self):
        mn = self.p["min_n"]
        return self.unique_key_step(lambda e: self.A.hmask[e], lambda e: self.B.hmask[e], "H",
                                    lambda e, s: s.F[e]["n"] >= mn)

    def s_S(self):
        return self.unique_key_step(lambda e: self.A.strs[e], lambda e: self.B.strs[e], "S")

    def s_G(self):
        return self.unique_key_step(lambda e: self.A.vts[e], lambda e: self.B.vts[e], "G")

    def s_I(self):
        return self.unique_key_step(lambda e: self.A.imps[e], lambda e: self.B.imps[e], "I")

    def s_T(self):
        ua, ub = collections.defaultdict(set), collections.defaultdict(set)
        for e in self.A.entries:
            for s in self.A.strs[e]:
                ua[s].add(e)
        for e in self.B.entries:
            for s in self.B.strs[e]:
                ub[s].add(e)
        n = 0
        for s, la in ua.items():
            lb = ub.get(s)
            if lb and len(la) == 1 and len(lb) == 1:
                a, b = next(iter(la)), next(iter(lb))
                if a not in self.ab and b not in self.ba:
                    n += self.pair(a, b, "T")
        return n

    def s_C(self):
        A, B = self.A, self.B
        total = 0
        for _ in range(self.p["prop_rounds"]):
            n = 0
            for a, b in list(self.ab.items()):
                for nbA, nbB, tag in ((A.callees[a], B.callees[b], "C"), (A.callers[a], B.callers[b], "C")):
                    if not nbA or not nbB:
                        continue
                    # positional, equal-length call lists (callees only)
                    if tag == "C" and nbA is A.callees[a] and len(nbA) == len(nbB):
                        for x, y in zip(nbA, nbB):
                            if x not in self.ab and y not in self.ba and self.compatible(x, y):
                                n += self.pair(x, y, "C")
                    ua = [x for x in nbA if x not in self.ab]
                    ub = [y for y in nbB if y not in self.ba]
                    if len(ua) == 1 and len(ub) == 1 and self.compatible(ua[0], ub[0]):
                        n += self.pair(ua[0], ub[0], "C")
                        continue
                    if ua and ub:
                        ga, gb = collections.defaultdict(list), collections.defaultdict(list)
                        for x in ua:
                            ga[A.hmask[x]].append(x)
                        for y in ub:
                            gb[B.hmask[y]].append(y)
                        for h, la in ga.items():
                            lb = gb.get(h)
                            if lb and len(la) == 1 and len(lb) == 1:
                                n += self.pair(la[0], lb[0], "C")
            total += n
            if not n:
                break
        return total

    def s_D(self):
        A, B = self.A, self.B
        total = 0
        for _ in range(self.p["prop_rounds"]):
            # pair data objects through paired functions with equal masked code (same instruction index)
            for a, b in self.ab.items():
                if A.hmask[a] != B.hmask[b]:
                    continue
                ra, rb = A.drefs_at[a], B.drefs_at[b]
                if len(ra) != len(rb):
                    continue
                for (ia, da), (ib, db) in zip(ra, rb):
                    if ia == ib and da not in self.data_ab and db not in self.data_ba:
                        self.data_ab[da], self.data_ba[db] = db, da
            n = 0
            for da, db in self.data_ab.items():
                ua = [x for x in A.dusers.get(da, ()) if x not in self.ab]
                ub = [y for y in B.dusers.get(db, ()) if y not in self.ba]
                if len(ua) == 1 and len(ub) == 1 and self.compatible(ua[0], ub[0]):
                    n += self.pair(ua[0], ub[0], "D")
            n += self.s_C()
            total += n
            if not n:
                break
        return total

    def s_F(self):
        """Fuzzy step. Candidates come from an inverted index of masked-token 3-grams that are rare on the
        other side (document frequency <= fuzzy_max_df), limited to fuzzy_topk candidates by shared rare
        grams and to the size window; the score is the weighted Jaccard of the 3-gram multisets."""
        A, B = self.A, self.B
        t, w, mn = self.p["fuzzy_t"], self.p["fuzzy_window"], self.p["fuzzy_min_n"]
        maxdf, topk = self.p.get("fuzzy_max_df", 64), self.p.get("fuzzy_topk", 16)
        ua = [e for e in A.entries if e not in self.ab and A.F[e]["n"] >= mn]
        ub = [e for e in B.entries if e not in self.ba and B.F[e]["n"] >= mn]
        inv = collections.defaultdict(list)
        for e in ub:
            for g in B.ngrams(e):
                inv[g].append(e)
        scores = {}
        for a in ua:
            na = A.F[a]["n"]
            hits = collections.Counter()
            for g in A.ngrams(a):
                lst = inv.get(g)
                if lst and len(lst) <= maxdf:
                    hits.update(lst)
            cands = [b for b, _ in hits.most_common(4 * topk)
                     if abs(B.F[b]["n"] - na) <= w * max(na, B.F[b]["n"])][:topk]
            ga = A.ngrams(a)
            for b in cands:
                scores[(a, b)] = wjaccard(ga, B.ngrams(b))
        best_a, best_b = {}, {}
        for (a, b), sc in scores.items():
            if sc > best_a.get(a, (None, -1))[1]:
                best_a[a] = (b, sc)
            if sc > best_b.get(b, (None, -1))[1]:
                best_b[b] = (a, sc)
        self.fuzzy_candidates = {}
        n = 0
        for a, (b, sc) in sorted(best_a.items(), key=lambda kv: -kv[1][1]):
            if best_b.get(b, (None,))[0] == a:
                self.fuzzy_candidates[(a, b)] = sc
                self.fuzzy_score[(a, b)] = sc
                if sc >= t:
                    n += self.pair(a, b, "F")
        return n

    def s_O(self):
        A, B = self.A, self.B
        anchors = sorted((A.index[a], B.index[b]) for a, b in self.ab.items())
        n = 0
        for (ia1, ib1), (ia2, ib2) in zip(anchors, anchors[1:]):
            if ib2 <= ib1:
                continue
            ga = [A.entries[i] for i in range(ia1 + 1, ia2) if A.entries[i] not in self.ab]
            gb = [B.entries[i] for i in range(ib1 + 1, ib2) if B.entries[i] not in self.ba]
            if ga and len(ga) == len(gb) and len(ga) <= self.p["order_max_run"] and (ia2 - ia1) == (ib2 - ib1):
                if all(self.compatible(x, y) for x, y in zip(ga, gb)):
                    for x, y in zip(ga, gb):
                        n += self.pair(x, y, "O")
        return n

    def run(self):
        for s in self.p["steps"]:
            n = getattr(self, "s_" + s)()
            self.log.append((s, n, len(self.ab)))
        return self

    # ---------------------------------------------------------------- evidence
    def evidence(self, a, b):
        A, B = self.A, self.B
        fa, fb = A.F[a], B.F[b]
        ev = {}
        ev["V"] = bool(A.vkey[a]) and A.vkey[a] == B.vkey[b]
        if A.hmask[a] == B.hmask[b]:
            ev["code"] = "exact"
        elif A.hcoarse[a] == B.hcoarse[b]:
            ev["code"] = "struct"
        elif A.hmn[a] == B.hmn[b]:
            ev["code"] = "mnem"
        else:
            ev["code"] = "diff"
        ev["n"] = fa["n"]
        ev["size_eq"] = fa["size"] == fb["size"]
        ev["str"] = ("eq" if A.strs[a] == B.strs[b] else ("some" if A.strs[a] & B.strs[b] else "diff")) if (A.strs[a] or B.strs[b]) else "none"
        ev["vt"] = ("eq" if A.vts[a] == B.vts[b] else "diff") if (A.vts[a] or B.vts[b]) else "none"
        ev["imp"] = ("eq" if A.imps[a] == B.imps[b] else "diff") if (A.imps[a] or B.imps[b]) else "none"
        agree = sum(1 for x in A.callees[a] if self.ab.get(x) in set(B.callees[b])) + \
            sum(1 for x in A.callers[a] if self.ab.get(x) in set(B.callers[b]))
        disagree = sum(1 for x in A.callees[a] if x in self.ab and self.ab[x] not in set(B.callees[b])) + \
            sum(1 for x in A.callers[a] if x in self.ab and self.ab[x] not in set(B.callers[b]))
        ev["nbr_agree"] = agree
        ev["nbr_disagree"] = disagree
        ev["fuzzy"] = round(self.fuzzy_score.get((a, b), -1), 3)
        ia, ib = A.index[a], B.index[b]
        pa = A.entries[ia - 1] if ia else None
        na = A.entries[ia + 1] if ia + 1 < len(A.entries) else None
        ev["order"] = (pa is not None and self.ab.get(pa) == (B.entries[ib - 1] if ib else None)) or \
                      (na is not None and self.ab.get(na) == (B.entries[ib + 1] if ib + 1 < len(B.entries) else None))
        ev["gap"] = fa["kind"].startswith("gap:")
        return ev

    @staticmethod
    def pattern(ev):
        nb = ev["nbr_agree"]
        ctx = "".join(k for k, v in (("s", ev["str"] == "eq"), ("v", ev["vt"] == "eq"), ("i", ev["imp"] == "eq")) if v) or "-"
        return "code=%s|ctx=%s|nbr=%s%s|ord=%d|small=%d" % (
            ev["code"], ctx, "2+" if nb >= 2 else nb, "x" if ev["nbr_disagree"] else "", int(ev["order"]), int(ev["n"] < 6))

    @staticmethod
    def conf_rule(ev):
        """Fixed rule over recorded evidence. GOLD: two independent lines of evidence agree and none
        contradicts; SILVER: one strong line; BRONZE: the rest."""
        strong_code = ev["code"] == "exact" and ev["n"] >= 6
        ctx = ev["str"] == "eq" or ev["vt"] == "eq" or ev["V"]
        nbr = ev["nbr_agree"] >= 1 and ev["nbr_disagree"] == 0
        lines = sum([strong_code, bool(ctx), nbr])
        if lines >= 2 and not ev["nbr_disagree"]:
            return "GOLD"
        if lines >= 1:
            return "SILVER"
        return "BRONZE"

    def pairs(self):
        out = []
        for a, b in sorted(self.ab.items()):
            ev = self.evidence(a, b)
            out.append({"a": a, "b": b, "step": self.step[a], "evidence": ev, "pattern": self.pattern(ev),
                        "conf": self.conf_rule(ev)})
        return out
