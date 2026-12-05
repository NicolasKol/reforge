//! Minimal pickle reader for extract.py's cache files (pickle protocol 5 of plain dict / list / tuple / str / int /
//! float / bool / None). Strings are interned while parsing (tokens repeat across functions), containers are shared
//! through Rc so a memo reference costs nothing. Any opcode outside the covered set stops with its byte offset:
//! a cache that uses more of the pickle format fails loudly instead of being read wrongly.

use crate::side::Interner;
use std::cell::RefCell;
use std::io::{BufReader, Read};
use std::path::Path;
use std::rc::Rc;

#[derive(Clone, Debug)]
#[allow(dead_code)] // Float is parsed (meta.seconds) but no matcher input reads it
pub enum V {
    None,
    Bool(bool),
    Int(i64),
    Float(f64),
    Str(u32),
    List(Rc<RefCell<Vec<V>>>),
    Tuple(Rc<Vec<V>>),
    Dict(Rc<RefCell<Vec<(V, V)>>>),
    Mark,
}

impl V {
    pub fn int(&self) -> i64 {
        match self {
            V::Int(i) => *i,
            V::Bool(b) => *b as i64,
            o => panic!("pickle: expected int, got {:?}", o),
        }
    }
    pub fn str_id(&self) -> u32 {
        match self {
            V::Str(s) => *s,
            o => panic!("pickle: expected str, got {:?}", o),
        }
    }
    /// elements of a list or tuple
    pub fn items(&self) -> Vec<V> {
        match self {
            V::List(l) => l.borrow().clone(),
            V::Tuple(t) => (**t).clone(),
            o => panic!("pickle: expected list/tuple, got {:?}", o),
        }
    }
    /// take the elements of a list out (the list is left empty), to free memory while converting
    pub fn take_items(&self) -> Vec<V> {
        match self {
            V::List(l) => std::mem::take(&mut *l.borrow_mut()),
            V::Tuple(t) => (**t).clone(),
            o => panic!("pickle: expected list/tuple, got {:?}", o),
        }
    }
    pub fn take_dict(&self) -> Vec<(V, V)> {
        match self {
            V::Dict(d) => std::mem::take(&mut *d.borrow_mut()),
            o => panic!("pickle: expected dict, got {:?}", o),
        }
    }
    pub fn dict_get(&self, key: u32) -> Option<V> {
        match self {
            V::Dict(d) => d.borrow().iter().find(|(k, _)| matches!(k, V::Str(s) if *s == key)).map(|(_, v)| v.clone()),
            o => panic!("pickle: expected dict, got {:?}", o),
        }
    }
}

struct R<T: Read> {
    r: BufReader<T>,
    pos: u64,
}

impl<T: Read> R<T> {
    fn u8(&mut self) -> u8 {
        let mut b = [0u8; 1];
        self.r.read_exact(&mut b).unwrap_or_else(|e| panic!("pickle: read at {}: {}", self.pos, e));
        self.pos += 1;
        b[0]
    }
    fn bytes(&mut self, n: usize) -> Vec<u8> {
        let mut b = vec![0u8; n];
        self.r.read_exact(&mut b).unwrap_or_else(|e| panic!("pickle: read at {}: {}", self.pos, e));
        self.pos += n as u64;
        b
    }
    fn arr<const N: usize>(&mut self) -> [u8; N] {
        let mut b = [0u8; N];
        self.r.read_exact(&mut b).unwrap_or_else(|e| panic!("pickle: read at {}: {}", self.pos, e));
        self.pos += N as u64;
        b
    }
}

fn long_le(b: &[u8]) -> i64 {
    assert!(b.len() <= 8, "pickle: integer wider than 64 bits");
    if b.is_empty() {
        return 0;
    }
    let mut buf = if b[b.len() - 1] & 0x80 != 0 { [0xffu8; 8] } else { [0u8; 8] };
    buf[..b.len()].copy_from_slice(b);
    i64::from_le_bytes(buf)
}

pub fn load(p: &Path, it: &mut Interner) -> V {
    let f = std::fs::File::open(p).unwrap_or_else(|e| panic!("open {}: {}", p.display(), e));
    let mut r = R { r: BufReader::with_capacity(1 << 22, f), pos: 0 };
    let mut stack: Vec<V> = Vec::new();
    let mut memo: Vec<V> = Vec::new();
    let pop_mark = |stack: &mut Vec<V>| -> Vec<V> {
        let k = stack.iter().rposition(|v| matches!(v, V::Mark)).expect("pickle: no MARK");
        let items = stack.split_off(k + 1);
        stack.pop();
        items
    };
    let put = |memo: &mut Vec<V>, idx: usize, v: V| {
        if idx >= memo.len() {
            memo.resize(idx + 1, V::None);
        }
        memo[idx] = v;
    };
    let s_str = |r: &mut R<std::fs::File>, n: usize, it: &mut Interner| -> V {
        let b = r.bytes(n);
        let s = String::from_utf8(b).unwrap_or_else(|_| panic!("pickle: string at {} is not plain UTF-8 (surrogates?)", r.pos));
        V::Str(it.id(s))
    };
    loop {
        let at = r.pos;
        let op = r.u8();
        match op {
            0x80 => { r.u8(); }                                  // PROTO
            0x95 => { r.arr::<8>(); }                            // FRAME
            b'.' => break,                                       // STOP
            b'(' => stack.push(V::Mark),                         // MARK
            b'0' => { stack.pop(); }                             // POP
            b'1' => { pop_mark(&mut stack); }                    // POP_MARK
            b'2' => { let t = stack.last().unwrap().clone(); stack.push(t); } // DUP
            b'N' => stack.push(V::None),
            0x88 => stack.push(V::Bool(true)),
            0x89 => stack.push(V::Bool(false)),
            b'J' => { let b = r.arr::<4>(); stack.push(V::Int(i32::from_le_bytes(b) as i64)); }
            b'K' => { let b = r.u8(); stack.push(V::Int(b as i64)); }
            b'M' => { let b = r.arr::<2>(); stack.push(V::Int(u16::from_le_bytes(b) as i64)); }
            0x8a => { let n = r.u8() as usize; let b = r.bytes(n); stack.push(V::Int(long_le(&b))); }        // LONG1
            0x8b => { let n = u32::from_le_bytes(r.arr::<4>()) as usize; let b = r.bytes(n); stack.push(V::Int(long_le(&b))); } // LONG4
            b'G' => { let b = r.arr::<8>(); stack.push(V::Float(f64::from_be_bytes(b))); }                   // BINFLOAT
            0x8c => { let n = r.u8() as usize; let v = s_str(&mut r, n, it); stack.push(v); }                 // SHORT_BINUNICODE
            b'X' => { let n = u32::from_le_bytes(r.arr::<4>()) as usize; let v = s_str(&mut r, n, it); stack.push(v); } // BINUNICODE
            0x8d => { let n = u64::from_le_bytes(r.arr::<8>()) as usize; let v = s_str(&mut r, n, it); stack.push(v); } // BINUNICODE8
            b']' => stack.push(V::List(Rc::new(RefCell::new(Vec::new())))),
            b'}' => stack.push(V::Dict(Rc::new(RefCell::new(Vec::new())))),
            b')' => stack.push(V::Tuple(Rc::new(Vec::new()))),
            0x8f => stack.push(V::List(Rc::new(RefCell::new(Vec::new())))),   // EMPTY_SET (kept as a list)
            b't' => { let items = pop_mark(&mut stack); stack.push(V::Tuple(Rc::new(items))); }
            0x91 => { let items = pop_mark(&mut stack); stack.push(V::List(Rc::new(RefCell::new(items)))); } // FROZENSET
            0x85 => { let a = stack.pop().unwrap(); stack.push(V::Tuple(Rc::new(vec![a]))); }
            0x86 => { let b = stack.pop().unwrap(); let a = stack.pop().unwrap(); stack.push(V::Tuple(Rc::new(vec![a, b]))); }
            0x87 => { let c = stack.pop().unwrap(); let b = stack.pop().unwrap(); let a = stack.pop().unwrap();
                      stack.push(V::Tuple(Rc::new(vec![a, b, c]))); }
            b'a' => { let v = stack.pop().unwrap();
                      match stack.last().unwrap() { V::List(l) => l.borrow_mut().push(v), o => panic!("APPEND to {:?} at {}", o, at) } }
            b'e' | 0x90 => { let items = pop_mark(&mut stack);           // APPENDS, ADDITEMS
                      match stack.last().unwrap() { V::List(l) => l.borrow_mut().extend(items), o => panic!("APPENDS to {:?} at {}", o, at) } }
            b's' => { let v = stack.pop().unwrap(); let k = stack.pop().unwrap();
                      match stack.last().unwrap() { V::Dict(d) => d.borrow_mut().push((k, v)), o => panic!("SETITEM to {:?} at {}", o, at) } }
            b'u' => { let items = pop_mark(&mut stack);
                      assert!(items.len() % 2 == 0, "SETITEMS odd at {}", at);
                      match stack.last().unwrap() {
                          V::Dict(d) => { let mut d = d.borrow_mut(); let mut it2 = items.into_iter();
                                          while let (Some(k), Some(v)) = (it2.next(), it2.next()) { d.push((k, v)); } }
                          o => panic!("SETITEMS to {:?} at {}", o, at) } }
            0x94 => { let v = stack.last().unwrap().clone(); let i = memo.len(); put(&mut memo, i, v); } // MEMOIZE
            b'q' => { let i = r.u8() as usize; let v = stack.last().unwrap().clone(); put(&mut memo, i, v); }
            b'r' => { let i = u32::from_le_bytes(r.arr::<4>()) as usize; let v = stack.last().unwrap().clone(); put(&mut memo, i, v); }
            b'h' => { let i = r.u8() as usize; stack.push(memo[i].clone()); }
            b'j' => { let i = u32::from_le_bytes(r.arr::<4>()) as usize; stack.push(memo[i].clone()); }
            o => panic!("pickle: opcode {:#04x} at byte {} is not covered by this reader", o, at),
        }
    }
    // a dict built by SETITEMS keeps a key seen twice twice; Python keeps the last value at the first position.
    // extract.py writes no such dict (every dict is built from a Python dict), so a duplicate is an error later.
    drop(memo);
    assert_eq!(stack.len(), 1, "pickle: stack not single at STOP");
    stack.pop().unwrap()
}
