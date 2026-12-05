//! Reading extract.py's pickle cache (EXTRACT_VERSION 5) and building one side, as match.Side does.

use crate::pkl::{self, V};
use crate::pyset;
use blake2::digest::{Update, VariableOutput};
use blake2::Blake2bVar;
use rustc_hash::{FxHashMap, FxHashSet};
use std::path::Path;

// ------------------------------------------------------------------ interning (shared by both sides)

#[derive(Default)]
pub struct Interner {
    pub map: FxHashMap<String, u32>,
    pub strs: Vec<String>,
}

impl Interner {
    pub fn id(&mut self, s: String) -> u32 {
        if let Some(&i) = self.map.get(&s) {
            return i;
        }
        let i = self.strs.len() as u32;
        self.strs.push(s.clone());
        self.map.insert(s, i);
        i
    }
}

/// Per-token derived strings, cached by token id: coarse form (match._coarse) and mnemonic (split(" ", 1)[0]).
#[derive(Default)]
pub struct TokCache {
    coarse: FxHashMap<u32, String>,
}

pub type H12 = [u8; 12];

/// match._h: blake2b(digest_size=12) over each item's UTF-8 bytes followed by a NUL.
fn h12<'a, I: IntoIterator<Item = &'a str>>(items: I) -> H12 {
    let mut m = Blake2bVar::new(12).unwrap();
    for s in items {
        m.update(s.as_bytes());
        m.update(&[0u8]);
    }
    let mut out = [0u8; 12];
    m.finalize_variable(&mut out).unwrap();
    out
}

/// match._coarse: every "0x<hex lowercase>" or "-0x<hex lowercase>" run becomes "#".
fn coarse(tok: &str) -> String {
    let c: Vec<char> = tok.chars().collect();
    let mut out = String::with_capacity(tok.len());
    let mut i = 0;
    let starts = |i: usize, p: &str| -> bool {
        let p: Vec<char> = p.chars().collect();
        i + p.len() <= c.len() && c[i..i + p.len()] == p[..]
    };
    while i < c.len() {
        if starts(i, "0x") || starts(i, "-0x") {
            let mut j = i + if c[i] == '-' { 3 } else { 2 };
            while j < c.len() && "0123456789abcdef".contains(c[j]) {
                j += 1;
            }
            out.push('#');
            i = j;
        } else {
            out.push(c[i]);
            i += 1;
        }
    }
    out
}

// ------------------------------------------------------------------ the side

pub struct Ngr {
    /// distinct 3-grams in first-occurrence order (collections.Counter insertion order), with counts
    pub order: Vec<(u32, u32)>,
    /// the same, sorted by gram id (for the weighted Jaccard merge)
    pub sorted: Vec<(u32, u32)>,
}

pub struct Side {
    pub sha: String,
    pub folder: String,
    pub entries: Vec<i64>,
    pub gap: Vec<bool>,
    pub n: Vec<i64>,
    pub size: Vec<i64>,
    pub toks: Vec<Vec<u32>>,
    pub hmask: Vec<H12>,
    pub hcoarse: Vec<H12>,
    pub hmn: Vec<H12>,
    pub strs: Vec<Vec<u32>>,        // frozenset as sorted ids
    pub strs_pyorder: Vec<Vec<u32>>, // frozenset iteration order under PYTHONHASHSEED=0
    pub vts: Vec<Vec<u32>>,
    pub imps: Vec<Vec<u32>>,
    pub callees: Vec<Vec<u32>>,
    pub callers: Vec<Vec<u32>>,
    pub vkey: Vec<Vec<u32>>,
    pub drefs_at: Vec<Vec<(i64, i64)>>,
    pub dusers: FxHashMap<i64, Vec<u32>>,
}

pub struct Shared {
    pub it: Interner,
    pub tc: TokCache,
    pub vt_ids: FxHashMap<(u32, i64), u32>,
    pub grams: FxHashMap<(u32, u32, u32), u32>,
    pub str_hash: FxHashMap<u32, i64>,
}

impl Shared {
    pub fn new() -> Self {
        Shared { it: Interner::default(), tc: TokCache::default(), vt_ids: FxHashMap::default(),
                 grams: FxHashMap::default(), str_hash: FxHashMap::default() }
    }
}

/// One function record of the cache, with every string already interned.
struct FuncIn {
    entry: i64,
    gap: bool,
    size: i64,
    n: i64,
    toks: Vec<u32>,
    calls: Vec<i64>,
    names_imp: Vec<u32>, // icalls + imps names
    strs: Vec<u32>,      // in list order (duplicates kept: the frozenset is built from them)
    vts: Vec<(u32, i64)>,
    drefs: Vec<(i64, i64)>,
}

fn key(sh: &mut Shared, s: &str) -> u32 {
    sh.it.id(s.to_string())
}

fn pair_ii(v: &V) -> (i64, i64) {
    let t = v.items();
    assert_eq!(t.len(), 2, "expected a 2-tuple");
    (t[0].int(), t[1].int())
}

impl Side {
    /// Read one cache file and build the side.
    pub fn load(p: &Path, sh: &mut Shared) -> Side {
        let root = pkl::load(p, &mut sh.it);
        let (k_meta, k_funcs, k_vnames) = (key(sh, "meta"), key(sh, "funcs"), key(sh, "vnames"));
        let meta = root.dict_get(k_meta).expect("meta");
        let kv = |sh: &mut Shared, d: &V, k: &str| -> V { let id = key(sh, k); d.dict_get(id).unwrap_or_else(|| panic!("key {}", k)) };
        let ev = kv(sh, &meta, "extract_version").int();
        assert_eq!(ev, 5, "extract_version");
        let sha_id = kv(sh, &meta, "sha256").str_id();
        let folder_id = kv(sh, &meta, "folder").str_id();
        let sha = sh.it.strs[sha_id as usize].clone();
        let folder = sh.it.strs[folder_id as usize].clone();
        let ks: Vec<u32> = ["entry", "kind", "size", "n", "toks", "calls", "icalls", "strs", "vts", "imps", "drefs"]
            .iter().map(|k| key(sh, k)).collect();
        let funcs_v = root.dict_get(k_funcs).expect("funcs");
        let vn_v = root.dict_get(k_vnames).expect("vnames");
        drop(root);
        let mut funcs: Vec<FuncIn> = Vec::new();
        for (k, f) in funcs_v.take_dict() {
            let k = k.int();
            let mut fields: Vec<Option<V>> = vec![None; ks.len()];
            for (fk, fv) in f.take_dict() {
                let id = fk.str_id();
                if let Some(i) = ks.iter().position(|&x| x == id) {
                    fields[i] = Some(fv);
                }
            }
            let g = |i: usize| -> &V { fields[i].as_ref().unwrap_or_else(|| panic!("function field {} missing", i)) };
            let kind = &sh.it.strs[g(1).str_id() as usize];
            let fi = FuncIn {
                entry: g(0).int(),
                gap: kind.starts_with("gap:"),
                size: g(2).int(),
                n: g(3).int(),
                toks: g(4).take_items().iter().map(|t| t.str_id()).collect(),
                calls: g(5).take_items().iter().map(|t| pair_ii(t).1).collect(),
                names_imp: g(6).take_items().iter().chain(g(9).take_items().iter())
                    .map(|t| t.items()[1].str_id()).collect(),
                strs: g(7).take_items().iter().map(|t| t.items()[1].str_id()).collect(),
                vts: g(8).take_items().iter().map(|t| { let x = t.items(); (x[1].str_id(), x[2].int()) }).collect(),
                drefs: g(10).take_items().iter().map(pair_ii).collect(),
            };
            assert_eq!(fi.entry, k);
            funcs.push(fi);
        }
        let mut vnames: Vec<(i64, Vec<u32>)> = Vec::new();
        for (k, l) in vn_v.take_dict() {
            vnames.push((k.int(), l.take_items().iter().map(|t| t.items()[0].str_id()).collect()));
        }
        Side::build(sha, folder, funcs, vnames, sh)
    }

    fn build(sha: String, folder: String, funcs: Vec<FuncIn>, vnames: Vec<(i64, Vec<u32>)>, sh: &mut Shared) -> Side {
        // match.Side: entries = sorted(F); F iteration order = dict order (callers lists follow it)
        let mut entries: Vec<i64> = funcs.iter().map(|f| f.entry).collect();
        entries.sort();
        let idx_of: FxHashMap<i64, u32> = entries.iter().enumerate().map(|(i, &e)| (e, i as u32)).collect();
        assert_eq!(idx_of.len(), entries.len(), "duplicate function entry");
        let nf = entries.len();
        let mut s = Side {
            sha, folder, entries, gap: vec![false; nf], n: vec![0; nf], size: vec![0; nf],
            toks: vec![Vec::new(); nf], hmask: vec![[0; 12]; nf], hcoarse: vec![[0; 12]; nf], hmn: vec![[0; 12]; nf],
            strs: vec![Vec::new(); nf], strs_pyorder: vec![Vec::new(); nf], vts: vec![Vec::new(); nf],
            imps: vec![Vec::new(); nf], callees: vec![Vec::new(); nf], callers: vec![Vec::new(); nf],
            vkey: vec![Vec::new(); nf], drefs_at: vec![Vec::new(); nf], dusers: FxHashMap::default(),
        };
        let mut dict_order: Vec<u32> = Vec::with_capacity(nf);
        for f in funcs {
            let k = f.entry;
            let e = idx_of[&k] as usize;
            dict_order.push(e as u32);
            s.gap[e] = f.gap;
            s.n[e] = f.n;
            s.size[e] = f.size;
            // hashes over the token strings
            {
                let strs = &sh.it.strs;
                s.hmask[e] = h12(f.toks.iter().map(|&i| strs[i as usize].as_str()));
                s.hmn[e] = h12(f.toks.iter().map(|&i| strs[i as usize].split(' ').next().unwrap()));
            }
            for &i in &f.toks {
                if !sh.tc.coarse.contains_key(&i) {
                    let c = coarse(&sh.it.strs[i as usize]);
                    sh.tc.coarse.insert(i, c);
                }
            }
            s.hcoarse[e] = h12(f.toks.iter().map(|i| sh.tc.coarse[i].as_str()));
            s.toks[e] = f.toks;
            // strings: frozenset, plus the CPython iteration order
            let mut items: Vec<(i64, u32)> = Vec::with_capacity(f.strs.len());
            for id in f.strs {
                let h = *sh.str_hash.entry(id).or_insert_with(|| pyset::py_str_hash(&sh.it.strs[id as usize]));
                items.push((h, id));
            }
            s.strs_pyorder[e] = pyset::set_order(&items);
            let mut ss: Vec<u32> = s.strs_pyorder[e].clone();
            ss.sort();
            s.strs[e] = ss;
            // vtables: frozenset((cls, off))
            let mut vv: Vec<u32> = f.vts.into_iter().map(|(cid, o)| {
                let nid = sh.vt_ids.len() as u32;
                *sh.vt_ids.entry((cid, o)).or_insert(nid)
            }).collect();
            vv.sort();
            vv.dedup();
            s.vts[e] = vv;
            // imports: frozenset(names of icalls + imps)
            let mut iv = f.names_imp;
            iv.sort();
            iv.dedup();
            s.imps[e] = iv;
            // callees: distinct, first-occurrence order, no self edge
            let mut seen = FxHashSet::default();
            let mut lst = Vec::new();
            for t in f.calls {
                if t != k && seen.insert(t) {
                    lst.push(*idx_of.get(&t).unwrap_or_else(|| panic!("call target {:#x} not a function", t)));
                }
            }
            s.callees[e] = lst;
            s.drefs_at[e] = f.drefs;
        }
        // callers / dusers in F (dict) order, as Python builds them
        for &e in &dict_order {
            let e = e as usize;
            for i in 0..s.callees[e].len() {
                let t = s.callees[e][i] as usize;
                s.callers[t].push(e as u32);
            }
            for &(_, r) in &s.drefs_at[e] {
                let u = s.dusers.entry(r).or_default();
                if u.last() != Some(&(e as u32)) {
                    u.push(e as u32); // set semantics: only e is adding now, so a repeat is the last entry
                }
            }
        }
        // vslot name key: tuple(sorted(names)) for every vnames rva that is a function
        for (rva, names) in vnames {
            if let Some(&e) = idx_of.get(&rva) {
                let mut nm = names;
                nm.sort_by(|a, b| sh.it.strs[*a as usize].cmp(&sh.it.strs[*b as usize])); // code point order
                s.vkey[e as usize] = nm;
            }
        }
        s
    }
}

/// match.Side.ngrams (n >= 3 only: the fuzzy step's fuzzy_min_n keeps shorter functions out)
pub fn make_ngr(t: &[u32], grams: &mut FxHashMap<(u32, u32, u32), u32>) -> Ngr {
    assert!(t.len() >= 3, "ngrams on a function shorter than 3 tokens is not ported");
    let mut pos: FxHashMap<u32, usize> = FxHashMap::default();
    let mut order: Vec<(u32, u32)> = Vec::new();
    for w in t.windows(3) {
        let ng = grams.len() as u32;
        let g = *grams.entry((w[0], w[1], w[2])).or_insert(ng);
        match pos.get(&g) {
            Some(&p) => order[p].1 += 1,
            None => {
                pos.insert(g, order.len());
                order.push((g, 1));
            }
        }
    }
    let mut sorted = order.clone();
    sorted.sort_unstable();
    Ngr { order, sorted }
}
