//! CPython emulation needed for seed-0 parity (and nothing else).
//!
//! match.py's T step iterates `frozenset(s for _, s in f["strs"])` of each old-build function. The iteration order of
//! a frozenset of str depends on the str hash, which depends on PYTHONHASHSEED. With PYTHONHASHSEED=0 CPython zeroes
//! the hash secret, so str hash = SipHash-1-3 with keys (0, 0) over the string's PEP 393 buffer (1, 2 or 4 bytes per
//! code point, little endian), -1 mapped to -2, empty string 0 (Python/pyhash.c, Py_HASH_CUTOFF 0, as
//! sys.hash_info reports for the spike venv's Python 3.14.3). The set table follows Objects/setobject.c
//! (set_add_entry, set_table_resize, set_insert_clean: LINEAR_PROBES 9, PERTURB_SHIFT 5, PySet_MINSIZE 8).
//! Checked against the real interpreter by py/check_strorder.py on every cache used.

use siphasher::sip::SipHasher13;
use std::hash::Hasher;

pub fn py_str_hash(s: &str) -> i64 {
    let maxc = s.chars().map(|c| c as u32).max().unwrap_or(0);
    let mut buf: Vec<u8> = Vec::with_capacity(s.len() * 2);
    if maxc < 0x100 {
        for c in s.chars() {
            buf.push(c as u32 as u8);
        }
    } else if maxc < 0x10000 {
        for c in s.chars() {
            buf.extend_from_slice(&(c as u32 as u16).to_le_bytes());
        }
    } else {
        for c in s.chars() {
            buf.extend_from_slice(&(c as u32).to_le_bytes());
        }
    }
    if buf.is_empty() {
        return 0;
    }
    let mut h = SipHasher13::new_with_keys(0, 0);
    h.write(&buf);
    let x = h.finish() as i64;
    if x == -1 { -2 } else { x }
}

const LINEAR_PROBES: usize = 9;
const PERTURB_SHIFT: u32 = 5;

/// Iteration order of a CPython set built by adding `items` (hash, identity) one by one, as frozenset(iterable) does.
/// Identity equality stands in for str equality (items with equal ids are equal strings).
pub fn set_order(items: &[(i64, u32)]) -> Vec<u32> {
    let mut table: Vec<Option<(i64, u32)>> = vec![None; 8];
    let mut mask: usize = 7;
    let mut fill: usize = 0;
    let mut used: usize = 0;
    for &(h, id) in items {
        // set_add_entry (no dummies: nothing is ever deleted)
        let mut i = (h as u64 as usize) & mask;
        let mut perturb = h as u64 as usize;
        let slot;
        'outer: loop {
            let probes = if i + LINEAR_PROBES <= mask { LINEAR_PROBES } else { 0 };
            let mut j = i;
            for _ in 0..=probes {
                match table[j] {
                    None => {
                        slot = Some(j);
                        break 'outer;
                    }
                    Some((eh, eid)) => {
                        if eh == h && eid == id {
                            slot = None;
                            break 'outer;
                        }
                    }
                }
                j += 1;
            }
            perturb >>= PERTURB_SHIFT;
            i = (i.wrapping_mul(5).wrapping_add(1).wrapping_add(perturb)) & mask;
        }
        let Some(j) = slot else { continue };
        table[j] = Some((h, id));
        fill += 1;
        used += 1;
        if fill * 5 < mask * 3 {
            continue;
        }
        // set_table_resize
        let minused = if used > 50000 { used * 2 } else { used * 4 };
        let mut newsize = 8usize;
        while newsize <= minused {
            newsize <<= 1;
        }
        let old = std::mem::replace(&mut table, vec![None; newsize]);
        mask = newsize - 1;
        for e in old.into_iter().flatten() {
            insert_clean(&mut table, mask, e);
        }
        fill = used;
    }
    table.into_iter().flatten().map(|(_, id)| id).collect()
}

fn insert_clean(table: &mut [Option<(i64, u32)>], mask: usize, e: (i64, u32)) {
    let mut perturb = e.0 as u64 as usize;
    let mut i = (e.0 as u64 as usize) & mask;
    loop {
        if table[i].is_none() {
            table[i] = Some(e);
            return;
        }
        if i + LINEAR_PROBES <= mask {
            for j in 1..=LINEAR_PROBES {
                if table[i + j].is_none() {
                    table[i + j] = Some(e);
                    return;
                }
            }
        }
        perturb >>= PERTURB_SHIFT;
        i = (i.wrapping_mul(5).wrapping_add(1).wrapping_add(perturb)) & mask;
    }
}

/// Python's round(x, 3) for a float (correctly rounded, ties to even, on the exact binary value), returned as the
/// nearest double to the decimal result, as float.__round__ does.
pub fn py_round3(x: f64) -> f64 {
    if x == 0.0 || !x.is_finite() {
        return x;
    }
    let neg = x < 0.0;
    let ax = x.abs();
    let bits = ax.to_bits();
    let exp_bits = ((bits >> 52) & 0x7ff) as i32;
    let frac = bits & ((1u64 << 52) - 1);
    let (m, e) = if exp_bits == 0 { (frac, -1074) } else { (frac | (1u64 << 52), exp_bits - 1075) };
    // ax = m * 2^e; want q = round_half_even(ax * 1000)
    let q: u128 = if e >= 0 {
        assert!(e < 60, "py_round3: value too large for this helper");
        (m as u128) * 1000 << e
    } else {
        let sh = (-e) as u32;
        let num = (m as u128) * 1000;
        if sh >= 127 {
            0
        } else {
            let q = num >> sh;
            let r = num - (q << sh);
            let half = 1u128 << (sh - 1);
            if r > half || (r == half && (q & 1) == 1) { q + 1 } else { q }
        }
    };
    let v = (q as f64) / 1000.0;
    if neg { -v } else { v }
}

/// repr() of a Python float in the range the outputs use (|x| in [1e-4, 1e16) or 0): shortest round-trip digits.
pub fn py_float_repr(x: f64) -> String {
    let s = format!("{:?}", x);
    assert!(!s.contains('e'), "py_float_repr: exponent form not covered: {}", s);
    s
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn round3() {
        assert_eq!(py_round3(0.0625), 0.062);
        assert_eq!(py_round3(0.1875), 0.188);
        assert_eq!(py_round3(0.6666666), 0.667);
        assert_eq!(py_round3(1.0), 1.0);
        assert_eq!(py_float_repr(1.0), "1.0");
        assert_eq!(py_float_repr(0.062), "0.062");
    }
}
