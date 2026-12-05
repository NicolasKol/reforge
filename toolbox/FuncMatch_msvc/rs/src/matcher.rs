//! Port of tool_loop-v2 match.py (Matcher): steps V H S T G I C D F O, evidence, pattern, conf rule.
//! Every iteration order that can change which pair is made follows the Python dict / list order it replaces;
//! comments name the Python line where that matters.

use crate::side::{Side, H12};
use rustc_hash::FxHashMap;
use std::hash::Hash;
use std::time::Instant;

pub const NONE: u32 = u32::MAX;

#[derive(Clone)]
pub struct Params {
    pub steps: Vec<char>,
    pub min_n: i64,
    pub compat_ratio: f64,
    pub fuzzy_t: f64,
    pub fuzzy_window: f64,
    pub fuzzy_min_n: i64,
    pub fuzzy_max_df: usize,
    pub fuzzy_topk: usize,
    pub order_max_run: usize,
    pub prop_rounds: usize,
}

impl Default for Params {
    fn default() -> Self {
        // match.DEFAULTS (FROZEN_v2.json match_defaults)
        Params { steps: "VHSTGICDFO".chars().collect(), min_n: 6, compat_ratio: 0.5, fuzzy_t: 0.6, fuzzy_window: 0.3,
                 fuzzy_min_n: 8, fuzzy_max_df: 64, fuzzy_topk: 16, order_max_run: 64, prop_rounds: 20 }
    }
}

pub struct Ev {
    pub v: bool,
    pub code: &'static str,
    pub n: i64,
    pub size_eq: bool,
    pub str_: &'static str,
    pub vt: &'static str,
    pub imp: &'static str,
    pub nbr_agree: i64,
    pub nbr_disagree: i64,
    pub fuzzy: Option<f64>, // None = the int -1 Python writes when no score exists
    pub order: bool,
    pub gap: bool,
}

pub struct PairOut {
    pub a: u32,
    pub b: u32,
    pub step: char,
    pub ev: Ev,
    pub pattern: String,
    pub conf: &'static str,
}

pub struct Matcher<'s> {
    pub a: &'s Side,
    pub b: &'s Side,
    pub p: Params,
    pub ab: Vec<u32>,
    pub ba: Vec<u32>,
    pub step: Vec<char>,
    pub order: Vec<(u32, u32)>, // self.ab insertion order
    pub fuzzy_score: FxHashMap<(u32, u32), f64>,
    pub fuzzy_candidates: Vec<((u32, u32), f64)>, // insertion order
    data_ab: FxHashMap<i64, i64>,
    data_ab_order: Vec<(i64, i64)>,
    data_ba: FxHashMap<i64, i64>,
    pub log: Vec<(char, usize, usize, f64)>, // step, added, total, seconds
}

fn sorted_intersects(x: &[u32], y: &[u32]) -> bool {
    let (mut i, mut j) = (0, 0);
    while i < x.len() && j < y.len() {
        if x[i] == y[j] {
            return true;
        } else if x[i] < y[j] {
            i += 1;
        } else {
            j += 1;
        }
    }
    false
}

/// match.wjaccard over 3-gram multisets given as (gram, count) sorted by gram.
fn wjaccard(x: &[(u32, u32)], y: &[(u32, u32)]) -> f64 {
    let (mut i, mut j) = (0, 0);
    let (mut inter, mut uni) = (0u64, 0u64);
    while i < x.len() && j < y.len() {
        let (gx, cx) = x[i];
        let (gy, cy) = y[j];
        if gx == gy {
            inter += cx.min(cy) as u64;
            uni += cx.max(cy) as u64;
            i += 1;
            j += 1;
        } else if gx < gy {
            uni += cx as u64;
            i += 1;
        } else {
            uni += cy as u64;
            j += 1;
        }
    }
    uni += x[i..].iter().map(|v| v.1 as u64).sum::<u64>();
    uni += y[j..].iter().map(|v| v.1 as u64).sum::<u64>();
    if uni == 0 { 0.0 } else { inter as f64 / uni as f64 }
}

impl<'s> Matcher<'s> {
    pub fn new(a: &'s Side, b: &'s Side, p: Params) -> Self {
        let (na, nb) = (a.entries.len(), b.entries.len());
        Matcher { a, b, p, ab: vec![NONE; na], ba: vec![NONE; nb], step: vec!['?'; na], order: Vec::new(),
                  fuzzy_score: FxHashMap::default(), fuzzy_candidates: Vec::new(), data_ab: FxHashMap::default(),
                  data_ab_order: Vec::new(), data_ba: FxHashMap::default(), log: Vec::new() }
    }

    #[inline]
    fn pair(&mut self, a: u32, b: u32, step: char) -> usize {
        if self.ab[a as usize] != NONE || self.ba[b as usize] != NONE {
            return 0;
        }
        self.ab[a as usize] = b;
        self.ba[b as usize] = a;
        self.step[a as usize] = step;
        self.order.push((a, b));
        1
    }

    #[inline]
    fn compatible(&self, a: u32, b: u32) -> bool {
        let (a, b) = (a as usize, b as usize);
        let (sa, sb) = (self.a, self.b);
        let same_mn = sa.hmn[a] == sb.hmn[b];
        if sa.gap[a] != sb.gap[b] && !same_mn {
            return false;
        }
        if same_mn {
            return true;
        }
        let (na, nb) = (sa.n[a], sb.n[b]);
        (na.min(nb) as f64) / (na.max(nb).max(1) as f64) >= self.p.compat_ratio
    }

    /// match.unique_key_step: keys in first-occurrence order over A's entries (dict ia), pair keys unique on both sides.
    fn unique_key_step<K: Hash + Eq + Copy>(&mut self, ka: impl Fn(usize) -> Option<K>, kb: impl Fn(usize) -> Option<K>,
                                            step: char, cond_a: impl Fn(usize) -> bool, cond_b: impl Fn(usize) -> bool) -> usize {
        let mut ia: FxHashMap<K, (u32, u32)> = FxHashMap::default();
        let mut order: Vec<K> = Vec::new();
        for e in 0..self.a.entries.len() {
            if self.ab[e] == NONE && cond_a(e) {
                if let Some(k) = ka(e) {
                    let ent = ia.entry(k).or_insert_with(|| {
                        order.push(k);
                        (0, e as u32)
                    });
                    ent.0 += 1;
                }
            }
        }
        let mut ib: FxHashMap<K, (u32, u32)> = FxHashMap::default();
        for e in 0..self.b.entries.len() {
            if self.ba[e] == NONE && cond_b(e) {
                if let Some(k) = kb(e) {
                    let ent = ib.entry(k).or_insert((0, e as u32));
                    ent.0 += 1;
                }
            }
        }
        let mut n = 0;
        for k in order {
            let (ca, xa) = ia[&k];
            if let Some(&(cb, xb)) = ib.get(&k) {
                if ca == 1 && cb == 1 {
                    n += self.pair(xa, xb, step);
                }
            }
        }
        n
    }

    fn s_v(&mut self) -> usize {
        let (a, b) = (self.a, self.b);
        self.unique_key_step(|e| (!a.vkey[e].is_empty()).then(|| &a.vkey[e][..]),
                             |e| (!b.vkey[e].is_empty()).then(|| &b.vkey[e][..]), 'V', |_| true, |_| true)
    }

    fn s_h(&mut self) -> usize {
        let (a, b, mn) = (self.a, self.b, self.p.min_n);
        self.unique_key_step(|e| Some::<&H12>(&a.hmask[e]), |e| Some::<&H12>(&b.hmask[e]), 'H',
                             |e| a.n[e] >= mn, |e| b.n[e] >= mn)
    }

    fn set_step(&mut self, step: char) -> usize {
        let (a, b) = (self.a, self.b);
        let (va, vb) = match step {
            'S' => (&a.strs, &b.strs),
            'G' => (&a.vts, &b.vts),
            _ => (&a.imps, &b.imps),
        };
        self.unique_key_step(|e| (!va[e].is_empty()).then(|| &va[e][..]),
                             |e| (!vb[e].is_empty()).then(|| &vb[e][..]), step, |_| true, |_| true)
    }

    fn s_t(&mut self) -> usize {
        // dict ua: strings in order of first insertion: A entries order, then each frozenset's iteration order
        let (sa, sb) = (self.a, self.b);
        let mut ua: FxHashMap<u32, (u32, u32)> = FxHashMap::default();
        let mut order: Vec<u32> = Vec::new();
        // check aid only: TOOL_LOOP_RS_T_ORDER=sorted drops the CPython order (shows that parity depends on it)
        let sorted_order = std::env::var("TOOL_LOOP_RS_T_ORDER").map(|v| v == "sorted").unwrap_or(false);
        for e in 0..sa.entries.len() {
            let lst = if sorted_order { &sa.strs[e] } else { &sa.strs_pyorder[e] };
            for &s in lst {
                let ent = ua.entry(s).or_insert_with(|| {
                    order.push(s);
                    (0, e as u32)
                });
                ent.0 += 1;
            }
        }
        let mut ub: FxHashMap<u32, (u32, u32)> = FxHashMap::default();
        for e in 0..sb.entries.len() {
            for &s in &sb.strs[e] {
                let ent = ub.entry(s).or_insert((0, e as u32));
                ent.0 += 1;
            }
        }
        let mut n = 0;
        for s in order {
            let (ca, a) = ua[&s];
            if let Some(&(cb, b)) = ub.get(&s) {
                if ca == 1 && cb == 1 && self.ab[a as usize] == NONE && self.ba[b as usize] == NONE {
                    n += self.pair(a, b, 'T');
                }
            }
        }
        n
    }

    fn s_c(&mut self) -> usize {
        let (sa, sb) = (self.a, self.b);
        let mut total = 0;
        for _ in 0..self.p.prop_rounds {
            let mut n = 0;
            let snapshot = self.order.clone(); // list(self.ab.items())
            for &(a, b) in &snapshot {
                let (a, b) = (a as usize, b as usize);
                for which in 0..2 {
                    let (nba, nbb) = if which == 0 { (&sa.callees[a], &sb.callees[b]) } else { (&sa.callers[a], &sb.callers[b]) };
                    if nba.is_empty() || nbb.is_empty() {
                        continue;
                    }
                    if which == 0 && nba.len() == nbb.len() {
                        for (&x, &y) in nba.iter().zip(nbb.iter()) {
                            if self.ab[x as usize] == NONE && self.ba[y as usize] == NONE && self.compatible(x, y) {
                                n += self.pair(x, y, 'C');
                            }
                        }
                    }
                    let ua: Vec<u32> = nba.iter().copied().filter(|&x| self.ab[x as usize] == NONE).collect();
                    let ub: Vec<u32> = nbb.iter().copied().filter(|&y| self.ba[y as usize] == NONE).collect();
                    if ua.len() == 1 && ub.len() == 1 && self.compatible(ua[0], ub[0]) {
                        n += self.pair(ua[0], ub[0], 'C');
                        continue;
                    }
                    if !ua.is_empty() && !ub.is_empty() {
                        // ga / gb: dicts by masked hash, insertion order of ua
                        let mut ga: FxHashMap<&H12, (u32, u32)> = FxHashMap::default();
                        let mut gorder: Vec<&H12> = Vec::new();
                        for &x in &ua {
                            let h = &sa.hmask[x as usize];
                            let ent = ga.entry(h).or_insert_with(|| {
                                gorder.push(h);
                                (0, x)
                            });
                            ent.0 += 1;
                        }
                        let mut gb: FxHashMap<&H12, (u32, u32)> = FxHashMap::default();
                        for &y in &ub {
                            let ent = gb.entry(&sb.hmask[y as usize]).or_insert((0, y));
                            ent.0 += 1;
                        }
                        for h in gorder {
                            let (ca, x) = ga[h];
                            if let Some(&(cb, y)) = gb.get(h) {
                                if ca == 1 && cb == 1 {
                                    n += self.pair(x, y, 'C');
                                }
                            }
                        }
                    }
                }
            }
            total += n;
            if n == 0 {
                break;
            }
        }
        total
    }

    fn s_d(&mut self) -> usize {
        let (sa, sb) = (self.a, self.b);
        let mut total = 0;
        for _ in 0..self.p.prop_rounds {
            for i in 0..self.order.len() {
                let (a, b) = self.order[i];
                let (a, b) = (a as usize, b as usize);
                if sa.hmask[a] != sb.hmask[b] {
                    continue;
                }
                let (ra, rb) = (&sa.drefs_at[a], &sb.drefs_at[b]);
                if ra.len() != rb.len() {
                    continue;
                }
                for (&(ia, da), &(ib, db)) in ra.iter().zip(rb.iter()) {
                    if ia == ib && !self.data_ab.contains_key(&da) && !self.data_ba.contains_key(&db) {
                        self.data_ab.insert(da, db);
                        self.data_ab_order.push((da, db));
                        self.data_ba.insert(db, da);
                    }
                }
            }
            let mut n = 0;
            for i in 0..self.data_ab_order.len() {
                let (da, db) = self.data_ab_order[i];
                let mut ua = sa.dusers.get(&da).map(|v| v.as_slice()).unwrap_or(&[]).iter().copied()
                    .filter(|&x| self.ab[x as usize] == NONE);
                let mut ub = sb.dusers.get(&db).map(|v| v.as_slice()).unwrap_or(&[]).iter().copied()
                    .filter(|&y| self.ba[y as usize] == NONE);
                let (x0, x1) = (ua.next(), ua.next());
                let (y0, y1) = (ub.next(), ub.next());
                if let (Some(x), None, Some(y), None) = (x0, x1, y0, y1) {
                    if self.compatible(x, y) {
                        n += self.pair(x, y, 'D');
                    }
                }
            }
            n += self.s_c();
            total += n;
            if n == 0 {
                break;
            }
        }
        total
    }

    fn s_f(&mut self, grams: &mut FxHashMap<(u32, u32, u32), u32>, ngr_a: &mut NgrCache, ngr_b: &mut NgrCache) -> usize {
        let (sa, sb) = (self.a, self.b);
        let (t, w, mn) = (self.p.fuzzy_t, self.p.fuzzy_window, self.p.fuzzy_min_n);
        let (maxdf, topk) = (self.p.fuzzy_max_df, self.p.fuzzy_topk);
        let ua: Vec<u32> = (0..sa.entries.len()).filter(|&e| self.ab[e] == NONE && sa.n[e] >= mn).map(|e| e as u32).collect();
        let ub: Vec<u32> = (0..sb.entries.len()).filter(|&e| self.ba[e] == NONE && sb.n[e] >= mn).map(|e| e as u32).collect();
        for &e in &ua {
            ngr_a.ensure(sa, e as usize, grams);
        }
        for &e in &ub {
            ngr_b.ensure(sb, e as usize, grams);
        }
        // inverted index: gram -> b list in ub order
        let mut inv: FxHashMap<u32, Vec<u32>> = FxHashMap::default();
        for &b in &ub {
            for &(g, _) in &ngr_b.get(b as usize).order {
                inv.entry(g).or_default().push(b);
            }
        }
        let mut cnt: Vec<u32> = vec![0; sb.entries.len()];
        let mut touched: Vec<u32> = Vec::new();
        let mut scores: Vec<(u32, u32, f64)> = Vec::new();
        for &a in &ua {
            let na = sa.n[a as usize];
            let ga = ngr_a.get(a as usize);
            touched.clear();
            for &(g, _) in &ga.order {
                if let Some(lst) = inv.get(&g) {
                    if lst.len() <= maxdf {
                        for &b in lst {
                            if cnt[b as usize] == 0 {
                                touched.push(b);
                            }
                            cnt[b as usize] += 1;
                        }
                    }
                }
            }
            // Counter.most_common(4 * topk): count descending, ties in insertion order (heapq.nlargest is stable)
            let mut ranked: Vec<u32> = touched.clone();
            ranked.sort_by(|x, y| cnt[*y as usize].cmp(&cnt[*x as usize]));
            ranked.truncate(4 * topk);
            let cands: Vec<u32> = ranked.into_iter().filter(|&b| {
                let nb = sb.n[b as usize];
                ((nb - na).abs() as f64) <= w * (na.max(nb) as f64)
            }).take(topk).collect();
            for &b in &touched {
                cnt[b as usize] = 0;
            }
            for b in cands {
                let sc = wjaccard(&ga.sorted, &ngr_b.get(b as usize).sorted);
                scores.push((a, b, sc));
            }
        }
        // best_a (insertion-ordered by a), best_b
        let mut best_a: Vec<(u32, u32, f64)> = Vec::new();
        let mut best_a_pos: FxHashMap<u32, usize> = FxHashMap::default();
        let mut best_b: FxHashMap<u32, (u32, f64)> = FxHashMap::default();
        for &(a, b, sc) in &scores {
            match best_a_pos.get(&a) {
                Some(&p) => {
                    if sc > best_a[p].2 {
                        best_a[p] = (a, b, sc);
                    }
                }
                None => {
                    if sc > -1.0 {
                        best_a_pos.insert(a, best_a.len());
                        best_a.push((a, b, sc));
                    }
                }
            }
            let cur = best_b.get(&b).map(|v| v.1).unwrap_or(-1.0);
            if sc > cur {
                best_b.insert(b, (a, sc));
            }
        }
        // sorted(best_a.items(), key=lambda kv: -kv[1][1]) is stable
        best_a.sort_by(|x, y| y.2.partial_cmp(&x.2).unwrap());
        self.fuzzy_candidates.clear();
        let mut n = 0;
        for (a, b, sc) in best_a {
            if best_b.get(&b).map(|v| v.0) == Some(a) {
                self.fuzzy_candidates.push(((a, b), sc));
                self.fuzzy_score.insert((a, b), sc);
                if sc >= t {
                    n += self.pair(a, b, 'F');
                }
            }
        }
        n
    }

    fn s_o(&mut self) -> usize {
        let mut anchors: Vec<(u32, u32)> = self.order.clone(); // (A.index[a], B.index[b]); indices are the ids
        anchors.sort();
        let mut n = 0;
        for w in anchors.windows(2) {
            let ((ia1, ib1), (ia2, ib2)) = (w[0], w[1]);
            if ib2 <= ib1 {
                continue;
            }
            let ga: Vec<u32> = (ia1 + 1..ia2).filter(|&i| self.ab[i as usize] == NONE).collect();
            let gb: Vec<u32> = (ib1 + 1..ib2).filter(|&i| self.ba[i as usize] == NONE).collect();
            if !ga.is_empty() && ga.len() == gb.len() && ga.len() <= self.p.order_max_run && (ia2 - ia1) == (ib2 - ib1) {
                if ga.iter().zip(gb.iter()).all(|(&x, &y)| self.compatible(x, y)) {
                    for (&x, &y) in ga.iter().zip(gb.iter()) {
                        n += self.pair(x, y, 'O');
                    }
                }
            }
        }
        n
    }

    pub fn run(&mut self, grams: &mut FxHashMap<(u32, u32, u32), u32>, ngr_a: &mut NgrCache, ngr_b: &mut NgrCache) {
        let steps = self.p.steps.clone();
        for s in steps {
            let t0 = Instant::now();
            let n = match s {
                'V' => self.s_v(),
                'H' => self.s_h(),
                'S' => self.set_step('S'),
                'T' => self.s_t(),
                'G' => self.set_step('G'),
                'I' => self.set_step('I'),
                'C' => self.s_c(),
                'D' => self.s_d(),
                'F' => self.s_f(grams, ngr_a, ngr_b),
                'O' => self.s_o(),
                _ => panic!("unknown step {}", s),
            };
            self.log.push((s, n, self.order.len(), t0.elapsed().as_secs_f64()));
        }
    }

    // ---------------------------------------------------------------- evidence
    pub fn evidence(&self, a: u32, b: u32) -> Ev {
        let (sa, sb) = (self.a, self.b);
        let (a, b) = (a as usize, b as usize);
        let v = !sa.vkey[a].is_empty() && sa.vkey[a] == sb.vkey[b];
        let code = if sa.hmask[a] == sb.hmask[b] {
            "exact"
        } else if sa.hcoarse[a] == sb.hcoarse[b] {
            "struct"
        } else if sa.hmn[a] == sb.hmn[b] {
            "mnem"
        } else {
            "diff"
        };
        let (xa, xb) = (&sa.strs[a], &sb.strs[b]);
        let str_ = if !xa.is_empty() || !xb.is_empty() {
            if xa == xb { "eq" } else if sorted_intersects(xa, xb) { "some" } else { "diff" }
        } else {
            "none"
        };
        let vt = if !sa.vts[a].is_empty() || !sb.vts[b].is_empty() { if sa.vts[a] == sb.vts[b] { "eq" } else { "diff" } } else { "none" };
        let imp = if !sa.imps[a].is_empty() || !sb.imps[b].is_empty() { if sa.imps[a] == sb.imps[b] { "eq" } else { "diff" } } else { "none" };
        let mut agree = 0i64;
        let mut disagree = 0i64;
        for (la, lb) in [(&sa.callees[a], &sb.callees[b]), (&sa.callers[a], &sb.callers[b])] {
            let mut setb: Vec<u32> = lb.clone();
            setb.sort_unstable();
            for &x in la.iter() {
                let y = self.ab[x as usize];
                if y != NONE {
                    if setb.binary_search(&y).is_ok() {
                        agree += 1;
                    } else {
                        disagree += 1;
                    }
                }
            }
        }
        let fuzzy = self.fuzzy_score.get(&(a as u32, b as u32)).copied();
        // ev["order"]: Python compares ab.get(prev) with B's prev (None when absent), so None == None counts
        let (na_, nb_) = (sa.entries.len(), sb.entries.len());
        let get = |x: usize| -> Option<u32> { let y = self.ab[x]; if y == NONE { None } else { Some(y) } };
        let prev_b = if b > 0 { Some((b - 1) as u32) } else { None };
        let next_b = if b + 1 < nb_ { Some((b + 1) as u32) } else { None };
        let o1 = a > 0 && get(a - 1) == prev_b;
        let o2 = a + 1 < na_ && get(a + 1) == next_b;
        Ev { v, code, n: sa.n[a], size_eq: sa.size[a] == sb.size[b], str_, vt, imp, nbr_agree: agree,
             nbr_disagree: disagree, fuzzy, order: o1 || o2, gap: sa.gap[a] }
    }

    pub fn pattern(ev: &Ev) -> String {
        let mut ctx = String::new();
        if ev.str_ == "eq" { ctx.push('s'); }
        if ev.vt == "eq" { ctx.push('v'); }
        if ev.imp == "eq" { ctx.push('i'); }
        if ctx.is_empty() { ctx.push('-'); }
        let nb = if ev.nbr_agree >= 2 { "2+".to_string() } else { ev.nbr_agree.to_string() };
        format!("code={}|ctx={}|nbr={}{}|ord={}|small={}", ev.code, ctx, nb, if ev.nbr_disagree != 0 { "x" } else { "" },
                ev.order as i32, (ev.n < 6) as i32)
    }

    pub fn conf_rule(ev: &Ev) -> &'static str {
        let strong_code = ev.code == "exact" && ev.n >= 6;
        let ctx = ev.str_ == "eq" || ev.vt == "eq" || ev.v;
        let nbr = ev.nbr_agree >= 1 && ev.nbr_disagree == 0;
        let lines = strong_code as i32 + ctx as i32 + nbr as i32;
        if lines >= 2 && ev.nbr_disagree == 0 {
            "GOLD"
        } else if lines >= 1 {
            "SILVER"
        } else {
            "BRONZE"
        }
    }

    pub fn pairs(&self) -> Vec<PairOut> {
        let mut out = Vec::with_capacity(self.order.len());
        for a in 0..self.ab.len() {
            let b = self.ab[a];
            if b == NONE {
                continue;
            }
            let ev = self.evidence(a as u32, b);
            let pattern = Self::pattern(&ev);
            let conf = Self::conf_rule(&ev);
            out.push(PairOut { a: a as u32, b, step: self.step[a], ev, pattern, conf });
        }
        out
    }
}

/// Side.ngrams cache, kept across matcher runs on the same sides (as Side._ngr is).
pub struct NgrCache(pub Vec<Option<crate::side::Ngr>>);

impl NgrCache {
    pub fn new(n: usize) -> Self {
        NgrCache((0..n).map(|_| None).collect())
    }
    fn ensure(&mut self, s: &Side, e: usize, grams: &mut FxHashMap<(u32, u32, u32), u32>) {
        if self.0[e].is_none() {
            self.0[e] = Some(crate::side::make_ngr(&s.toks[e], grams));
        }
    }
    fn get(&self, e: usize) -> &crate::side::Ngr {
        self.0[e].as_ref().unwrap()
    }
}
