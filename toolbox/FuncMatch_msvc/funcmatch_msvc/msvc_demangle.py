"""msvc_demangle.py - demangle MSVC RTTI type-descriptor names ('.?AV...@@') to C++ class names.

Covers the type-name grammar RTTI names use: nested names, templates (?$), name back-references,
class/struct/union/enum arguments, primitive types, pointers/references with cv, integer constants
($0), empty packs ($$V), rvalue references ($$Q). Anything else raises Unsupported, so a caller
can count and inspect what is not covered instead of guessing.
"""
from __future__ import annotations

PRIM = {"C": "signed char", "D": "char", "E": "unsigned char", "F": "short", "G": "unsigned short", "H": "int",
        "I": "unsigned int", "J": "long", "K": "unsigned long", "M": "float", "N": "double", "O": "long double",
        "X": "void", "Z": "..."}
PRIM2 = {"_J": "__int64", "_K": "unsigned __int64", "_N": "bool", "_W": "wchar_t", "_S": "char16_t", "_U": "char32_t",
         "_Q": "char8_t", "_D": "__int8", "_E": "unsigned __int8", "_F": "__int16", "_G": "unsigned __int16",
         "_H": "__int32", "_I": "unsigned __int32", "_L": "__int128", "_M": "unsigned __int128"}


class Unsupported(Exception):
    pass


class _P:
    def __init__(self, s):
        self.s = s
        self.names = []

    def ident(self, i):
        j = self.s.index("@", i)
        return self.s[i:j], j + 1

    def qualname(self, i):
        frags = []
        while True:
            if i >= len(self.s):
                raise Unsupported("end inside name")
            c = self.s[i]
            if c == "@":
                return frags, i + 1
            if self.s.startswith("?$", i):
                saved = self.names
                self.names = []
                base, i = self.ident(i + 2)
                args = []
                while self.s[i] != "@":
                    a, i = self.type_(i)
                    if a is not None:
                        args.append(a)
                i += 1
                self.names = saved
                frags.append((base + "<" + ",".join(args) + ">", base))
                self.names.append(base + "<" + ",".join(args) + ">")
            elif c.isdigit():
                k = int(c)
                if k >= len(self.names):
                    raise Unsupported("name backref")
                frags.append((self.names[k], self.names[k].split("<")[0]))
                i += 1
            elif c == "?":
                raise Unsupported("special name")
            else:
                nm, i = self.ident(i)
                self.names.append(nm)
                frags.append((nm, nm))

    def name_str(self, i):
        frags, i = self.qualname(i)
        return "::".join(f[0] for f in reversed(frags)), i

    def number(self, i):
        neg = self.s[i] == "?"
        if neg:
            i += 1
        c = self.s[i]
        if c.isdigit():
            v, i = int(c) + 1, i + 1
        else:
            v = 0
            while self.s[i] != "@":
                ch = self.s[i]
                if not "A" <= ch <= "P":
                    raise Unsupported("number")
                v = v * 16 + ord(ch) - 65
                i += 1
            i += 1
        return (-v if neg else v), i

    def type_(self, i):
        s = self.s
        c = s[i]
        if c in "UVT":
            n, i = self.name_str(i + 1)
            return n, i
        if c == "W":
            n, i = self.name_str(i + 2)
            return n, i
        if c in PRIM:
            return PRIM[c], i + 1
        if c == "_" and s[i:i + 2] in PRIM2:
            return PRIM2[s[i:i + 2]], i + 2
        if c in "PQRSA":
            j = i + 1
            if s[j] == "E":
                j += 1
            if s[j] not in "ABCD":
                raise Unsupported("pointer form")
            t, j = self.type_(j + 1)
            return t + ("&" if c == "A" else " *"), j
        if s.startswith("$0", i):
            v, j = self.number(i + 2)
            return str(v), j
        if s.startswith("$$V", i):
            return None, i + 3
        if s.startswith("$$Q", i):
            j = i + 3
            if s[j] == "E":
                j += 1
            t, j = self.type_(j + 1)
            return t + "&&", j
        if c.isdigit():
            return "?", i + 1
        raise Unsupported("type code %r" % s[i:i + 3])


def demangle_class(m):
    """-> (full, loose) or raises Unsupported. loose drops every template argument list."""
    if not (m.startswith(".?AV") or m.startswith(".?AU") or m.startswith(".?AT")):
        raise Unsupported("not a class type descriptor")
    p = _P(m)
    frags, i = p.qualname(4)
    if m[i:] not in ("@", ""):
        raise Unsupported("trailing %r" % m[i:])
    full = "::".join(f[0] for f in reversed(frags))
    loose = "::".join(f[1] for f in reversed(frags))
    return full, loose
