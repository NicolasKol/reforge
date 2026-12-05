//! tool_loop_rs - Rust pilot of the tool_loop-v2 cross-build matcher (match.py). Not a frozen tool; the Python
//! matcher stays the reference. Reads extract.py's pickle caches and writes the six matcher outputs of
//! run_loop.run_pair byte for byte as Python writes them on Windows (json.dumps, CRLF):
//!   pairs.jsonl, claims_pairs_step.jsonl, claims_pairs_conf.jsonl, claims_fuzzy_curve.jsonl   (all steps)
//!   claims_pairs_noO_step.jsonl                                                             (no order step)
//!   claims_fuzzy_alone.jsonl                                                                (V then F, t = 0)
//! plus profile_rs.json (phase and step seconds). Keys, constructor names and run.json are not produced.
//!
//!   tool_loop_rs <old.pkl> <new.pkl> <out dir> [--variants full,noO,fuzzy_alone]
//!   tool_loop_rs --strorder <x.pkl> <out.txt>     (check aid: per function, the T-step string order as hashes)

mod matcher;
mod pkl;
mod pyset;
mod side;

use matcher::{Matcher, NgrCache, Params, PairOut};
use side::{Shared, Side};
use std::fmt::Write as _;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::time::Instant;

const NL: &str = "\r\n"; // Python text-mode write on Windows

fn ev_json(o: &PairOut) -> String {
    let e = &o.ev;
    let fz = match e.fuzzy {
        Some(x) => pyset::py_float_repr(pyset::py_round3(x)),
        None => "-1".to_string(),
    };
    format!("{{\"V\": {}, \"code\": \"{}\", \"n\": {}, \"size_eq\": {}, \"str\": \"{}\", \"vt\": \"{}\", \"imp\": \"{}\", \
\"nbr_agree\": {}, \"nbr_disagree\": {}, \"fuzzy\": {}, \"order\": {}, \"gap\": {}}}",
            e.v, e.code, e.n, e.size_eq, e.str_, e.vt, e.imp, e.nbr_agree, e.nbr_disagree, fz, e.order, e.gap)
}

fn claim(sha_new: &str, b: i64, sha_old: &str, a: i64, route: &str, attrs: &str) -> String {
    // run_loop.pair_claim; attrs is the inner text of the attrs dict before "counterpart"
    format!("{{\"binary_sha256\": \"{}\", \"kind\": \"function_pair\", \"address\": {}, \"value\": null, \"route\": \"{}\", \
\"attrs\": {{{}, \"counterpart\": {{\"binary_sha256\": \"{}\", \"address\": {}}}}}}}",
            sha_new, b, route, attrs, sha_old, a)
}

fn write_lines(p: &Path, lines: &[String]) {
    let f = std::fs::File::create(p).unwrap_or_else(|e| panic!("create {}: {}", p.display(), e));
    let mut w = std::io::BufWriter::with_capacity(1 << 20, f);
    for l in lines {
        w.write_all(l.as_bytes()).unwrap();
        w.write_all(NL.as_bytes()).unwrap();
    }
    w.flush().unwrap();
}

struct Prof {
    t0: Instant,
    phases: Vec<(String, f64)>,
    steps: Vec<String>,
}

impl Prof {
    fn ph(&mut self, name: &str, t: Instant) {
        self.phases.push((name.to_string(), t.elapsed().as_secs_f64()));
    }
}

fn curve_rows(m: &Matcher, sha_new: &str, sha_old: &str) -> Vec<String> {
    let (sa, sb) = (m.a, m.b);
    m.fuzzy_candidates.iter().map(|&((a, b), sc)| {
        let bin = ((sc * 10.0) as i64).min(9);
        let paired = if m.ab[a as usize] == b { "paired" } else { "not-paired" };
        claim(sha_new, sb.entries[b as usize], sha_old, sa.entries[a as usize], &format!("fuzzybin:0.{}", bin),
              &format!("\"score\": {}, \"evidence\": \"{}\"", pyset::py_float_repr(pyset::py_round3(sc)), paired))
    }).collect()
}

fn run_variant<'s>(name: &str, sa: &'s Side, sb: &'s Side, p: Params, sh: &mut Shared, na: &mut NgrCache,
                   nb: &mut NgrCache, prof: &mut Prof) -> (Matcher<'s>, Vec<PairOut>) {
    let t = Instant::now();
    let mut m = Matcher::new(sa, sb, p);
    m.run(&mut sh.grams, na, nb);
    let te = Instant::now();
    let pairs = m.pairs();
    let ev_s = te.elapsed().as_secs_f64();
    for &(s, n, tot, sec) in &m.log {
        prof.steps.push(format!("{{\"variant\": \"{}\", \"step\": \"{}\", \"s\": {:.4}, \"added\": {}, \"total\": {}}}", name, s, sec, n, tot));
    }
    prof.steps.push(format!("{{\"variant\": \"{}\", \"step\": \"evidence\", \"s\": {:.4}, \"added\": {}, \"total\": {}}}", name, ev_s, pairs.len(), m.order.len()));
    prof.ph(&format!("matcher_{}", name), t);
    (m, pairs)
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() >= 4 && args[1] == "--strorder" {
        let mut sh = Shared::new();
        let s = Side::load(Path::new(&args[2]), &mut sh);
        let mut out = String::new();
        for e in 0..s.entries.len() {
            if s.strs_pyorder[e].len() < 2 {
                continue;
            }
            let _ = write!(out, "{}", s.entries[e]);
            for &id in &s.strs_pyorder[e] {
                let _ = write!(out, " {}", sh.str_hash[&id]);
            }
            out.push('\n');
        }
        std::fs::write(&args[3], out).unwrap();
        return;
    }
    if args.len() < 4 {
        eprintln!("usage: tool_loop_rs <old.pkl> <new.pkl> <out dir> [--variants full,noO,fuzzy_alone]");
        std::process::exit(2);
    }
    let (pa, pb, out) = (PathBuf::from(&args[1]), PathBuf::from(&args[2]), PathBuf::from(&args[3]));
    let mut variants = vec!["full".to_string(), "noO".to_string(), "fuzzy_alone".to_string()];
    let mut i = 4;
    while i < args.len() {
        if args[i] == "--variants" && i + 1 < args.len() {
            variants = args[i + 1].split(',').map(|s| s.to_string()).collect();
            i += 2;
        } else {
            panic!("unknown argument {}", args[i]);
        }
    }
    std::fs::create_dir_all(&out).unwrap();
    let mut prof = Prof { t0: Instant::now(), phases: Vec::new(), steps: Vec::new() };
    let mut sh = Shared::new();

    // reading the pickle and building the side are one pass here (strings are interned while parsing)
    let t = Instant::now();
    let sa = Side::load(&pa, &mut sh);
    prof.ph("load_side_old", t);
    let t = Instant::now();
    let sb = Side::load(&pb, &mut sh);
    prof.ph("load_side_new", t);
    let (sha_old, sha_new) = (sa.sha.clone(), sb.sha.clone());
    let mut na = NgrCache::new(sa.entries.len());
    let mut nb = NgrCache::new(sb.entries.len());

    if variants.iter().any(|v| v == "full") {
        let (m, pairs) = run_variant("full", &sa, &sb, Params::default(), &mut sh, &mut na, &mut nb, &mut prof);
        let t = Instant::now();
        let mut lp = Vec::with_capacity(pairs.len());
        let mut ls = Vec::with_capacity(pairs.len());
        let mut lc = Vec::with_capacity(pairs.len());
        for o in &pairs {
            let (a, b) = (sa.entries[o.a as usize], sb.entries[o.b as usize]);
            lp.push(format!("{{\"a\": {}, \"b\": {}, \"step\": \"{}\", \"evidence\": {}, \"pattern\": \"{}\", \"conf\": \"{}\"}}",
                            a, b, o.step, ev_json(o), o.pattern, o.conf));
            ls.push(claim(&sha_new, b, &sha_old, a, &format!("step:{}", o.step),
                          &format!("\"evidence\": \"{}\", \"conf\": \"{}\"", o.pattern, o.conf)));
            lc.push(claim(&sha_new, b, &sha_old, a, &format!("conf:{}", o.conf), &format!("\"evidence\": \"step:{}\"", o.step)));
        }
        write_lines(&out.join("pairs.jsonl"), &lp);
        write_lines(&out.join("claims_pairs_step.jsonl"), &ls);
        write_lines(&out.join("claims_pairs_conf.jsonl"), &lc);
        write_lines(&out.join("claims_fuzzy_curve.jsonl"), &curve_rows(&m, &sha_new, &sha_old));
        prof.ph("write_full", t);
    }
    if variants.iter().any(|v| v == "noO") {
        let p = Params { steps: "VHSTGICDF".chars().collect(), ..Params::default() };
        let (_m, pairs) = run_variant("noO", &sa, &sb, p, &mut sh, &mut na, &mut nb, &mut prof);
        let t = Instant::now();
        let ls: Vec<String> = pairs.iter().map(|o| {
            let (a, b) = (sa.entries[o.a as usize], sb.entries[o.b as usize]);
            claim(&sha_new, b, &sha_old, a, &format!("step:{}", o.step), &format!("\"evidence\": \"{}\", \"conf\": \"{}\"", o.pattern, o.conf))
        }).collect();
        write_lines(&out.join("claims_pairs_noO_step.jsonl"), &ls);
        prof.ph("write_noO", t);
    }
    if variants.iter().any(|v| v == "fuzzy_alone") {
        let p = Params { steps: vec!['V', 'F'], fuzzy_t: 0.0, ..Params::default() };
        let (m, _pairs) = run_variant("fuzzy_alone", &sa, &sb, p, &mut sh, &mut na, &mut nb, &mut prof);
        let t = Instant::now();
        write_lines(&out.join("claims_fuzzy_alone.jsonl"), &curve_rows(&m, &sha_new, &sha_old));
        prof.ph("write_fuzzy_alone", t);
    }
    let total = prof.t0.elapsed().as_secs_f64();
    let phases: Vec<String> = prof.phases.iter().map(|(n, s)| format!("[\"{}\", {:.3}]", n, s)).collect();
    let rec = format!("{{\n \"old\": \"{}\", \"new\": \"{}\", \"sha_old\": \"{}\", \"sha_new\": \"{}\",\n \"functions_old\": {}, \"functions_new\": {},\n \"tool\": \"tool_loop_rs {}\",\n \"phases_s\": [{}],\n \"total_s\": {:.3},\n \"steps\": [\n  {}\n ]\n}}\n",
                      sa.folder, sb.folder, sha_old, sha_new, sa.entries.len(), sb.entries.len(), env!("CARGO_PKG_VERSION"),
                      phases.join(", "), total, prof.steps.join(",\n  "));
    std::fs::write(out.join("profile_rs.json"), rec).unwrap();
    println!("{{\"phases_s\": [{}], \"total_s\": {:.3}}}", phases.join(", "), total);
}
