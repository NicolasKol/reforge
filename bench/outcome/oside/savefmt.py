"""Instrument 2, part 1: read an uncompressed OpenTTD save ("OTTN") by its own structure.

What the file shows (checked on lab saves, see report; layout also described in OpenTTD's
public docs/savegame_format.md):
  header   4-byte tag, uint16 version (big endian), uint16 minor
  chunks   4-byte ASCII tag, 1 type byte, body; a tag of four zero bytes ends the file
  type&15  0 RIFF  (raw blob; 24-bit length + the type byte's upper nibble as bits 24-27)
           1 ARRAY, 2 SPARSE_ARRAY: elements = gamma(len+1) [gamma(index) if sparse] bytes
           3 TABLE, 4 SPARSE_TABLE: gamma(header_len+1) header, then elements as above
  header   list of (field type byte, gamma-length name) ended by 0; then the sub-headers
           of struct fields, depth first, in order
  field    type&15: 1 i8 2 u8 3 i16 4 u16 5 i32 6 u32 7 i64 8 u64 9 stringid 10 string 11 struct;
           type&16: a gamma count precedes the items. Integers are big endian.

Nothing here uses symbols or the program's source; every element is checked to be consumed
exactly, and anything that is not is kept as raw bytes and counted.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

INT_SIZES = {1: 1, 2: 1, 3: 2, 4: 2, 5: 4, 6: 4, 7: 8, 8: 8, 9: 2}
SIGNED = {1, 3, 5, 7}


class Buf:
    def __init__(self, d: bytes, i: int = 0, end: int | None = None):
        self.d, self.i, self.end = d, i, len(d) if end is None else end

    def byte(self):
        if self.i >= self.end:
            raise EOFError
        v = self.d[self.i]; self.i += 1; return v

    def gamma(self):
        b = self.byte()
        if b < 0x80:
            return b
        if b < 0xC0:
            return ((b & 0x3F) << 8) | self.byte()
        if b < 0xE0:
            return ((b & 0x1F) << 16) | (self.byte() << 8) | self.byte()
        if b < 0xF0:
            return ((b & 0x0F) << 24) | (self.byte() << 16) | (self.byte() << 8) | self.byte()
        if b == 0xF0:
            return (self.byte() << 24) | (self.byte() << 16) | (self.byte() << 8) | self.byte()
        raise ValueError(f"bad gamma prefix {b:#x}")

    def take(self, n):
        if self.i + n > self.end:
            raise EOFError
        v = self.d[self.i:self.i + n]; self.i += n; return v

    def int(self, t):
        n = INT_SIZES[t]
        return int.from_bytes(self.take(n), "big", signed=t in SIGNED)


@dataclass
class Field:
    ftype: int
    name: str
    sub: list | None = None      # for structs

    @property
    def base(self):
        return self.ftype & 0x0F

    @property
    def has_len(self):
        return bool(self.ftype & 0x10)


@dataclass
class Chunk:
    tag: str
    ctype: int
    offset: int
    header: list | None = None
    elements: dict = field(default_factory=dict)    # index -> decoded dict, or bytes if raw
    raw_elements: int = 0                            # elements not consumed exactly by the header
    riff: bytes | None = None


def parse_header(b: Buf):
    fields = []
    while True:
        t = b.byte()
        if t == 0:
            break
        n = b.gamma()
        fields.append(Field(t, b.take(n).decode("utf-8", "replace")))
    for f in fields:
        if f.base == 11:
            f.sub = parse_header(b)
    return fields


def decode_value(b: Buf, f: Field):
    def one():
        if f.base in INT_SIZES:
            return b.int(f.base)
        if f.base == 10:
            return b.take(b.gamma()).decode("utf-8", "replace")
        if f.base == 11:
            return [decode_struct(b, f.sub) for _ in range(b.gamma())]
        raise ValueError(f"unknown field type {f.ftype:#x} ({f.name})")
    # a string always carries its own length (header type 0x1a); for other scalars the
    # length flag means a counted list (e.g. 0x12 = list of u8)
    if f.has_len and f.base not in (10, 11):
        return [one() for _ in range(b.gamma())]
    return one()


def decode_struct(b: Buf, fields):
    return {f.name: decode_value(b, f) for f in fields}


def parse(path: Path):
    d = Path(path).read_bytes()
    out = {"tag": d[:4].decode("latin1"), "version": int.from_bytes(d[4:6], "big"),
           "minor": int.from_bytes(d[6:8], "big"), "chunks": {}, "problems": [], "size": len(d)}
    if out["tag"] != "OTTN":
        raise ValueError(f"{path}: not an uncompressed save ({out['tag']!r})")
    i = 8
    while True:
        tag = d[i:i + 4]
        i += 4
        if tag == b"\0\0\0\0":
            break
        m = d[i]; i += 1
        ch = Chunk(tag.decode("latin1"), m & 0x0F, i - 5)
        ct = m & 0x0F
        if ct == 0:
            ln = (d[i] << 16) | (d[i + 1] << 8) | d[i + 2] | ((m >> 4) << 24)
            i += 3
            ch.riff = d[i:i + ln]
            i += ln
        elif ct in (1, 2, 3, 4):
            b = Buf(d, i)
            if ct in (3, 4):
                hl = b.gamma() - 1
                hstart = b.i
                ch.header = parse_header(b)
                if b.i - hstart != hl:
                    out["problems"].append(f"{ch.tag}: header used {b.i - hstart} of {hl} bytes")
                    b.i = hstart + hl
            idx = -1
            while True:
                n = b.gamma()
                if n == 0:
                    break
                ln = n - 1
                if ct in (2, 4):
                    s0 = b.i
                    idx = b.gamma()
                    ln -= b.i - s0
                else:
                    idx += 1
                start = b.i
                body = b.take(ln)
                if ch.header is not None and ln == 0:
                    ch.elements[idx] = {}          # empty element: no fields stored
                elif ch.header is not None:
                    eb = Buf(d, start, start + ln)
                    try:
                        val = decode_struct(eb, ch.header)
                        if eb.i != start + ln:
                            val["__tail__"] = d[eb.i:start + ln]
                            ch.raw_elements += 1
                        ch.elements[idx] = val
                    except (EOFError, ValueError) as e:
                        ch.elements[idx] = body
                        ch.raw_elements += 1
                else:
                    ch.elements[idx] = body
            i = b.i
        else:
            out["problems"].append(f"{ch.tag}: unknown chunk type {m:#x} at {i - 5}; stopped")
            break
        out["chunks"][ch.tag] = ch
    out["trailing_bytes"] = len(d) - i
    return out
