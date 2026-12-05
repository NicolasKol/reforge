// pdbdump - raw dump of a PDB through the DIA SDK, one JSON object per line.
//
// Who calls it: oracle_pdb/dump_all.py, once per PDB:  pdbdump <in.pdb> <out.jsonl> <msdia140.dll>
// Reads: the PDB only (never the executable).  Writes: the one output file named on the command line.
//
// It makes no decisions.  Every simple property getter of IDiaSymbol (the list is generated from
// dia2.h by dump_all.py) is called on every symbol, and whatever answers S_OK is written.
// Record kinds ("k"):
//   pdb        the global scope
//   sym        a symbol reached from a compiland, with "depth" and "parent" (walk of all children;
//              local variables and parameters are counted, not written)
//   global     a symbol returned by findChildren on the global scope for one tag
//   udt/udt_child   user-defined types and their direct children
//   contrib, segment, framedata, srcfile, table, stream   the PDB's tables
// "t"/"f" list the boolean properties that answered true/false.  Lines: [rva, length, line, lineEnd, fileId].
#include <windows.h>
#include <dia2.h>
#include <diacreate.h>
#include <cstdio>
#include <set>
#include <string>

template <class T>
struct Ptr {
    T* p = nullptr;
    Ptr() {}
    Ptr(const Ptr&) = delete;
    Ptr& operator=(const Ptr&) = delete;
    ~Ptr() { if (p) p->Release(); }
    T** operator&() { return &p; }
    T* operator->() const { return p; }
    operator T*() const { return p; }
};

static FILE* g_out = nullptr;

static std::string utf8(const wchar_t* w) {
    if (!w) return std::string();
    int n = WideCharToMultiByte(CP_UTF8, 0, w, -1, nullptr, 0, nullptr, nullptr);
    std::string s(n > 0 ? n - 1 : 0, '\0');
    if (n > 1) WideCharToMultiByte(CP_UTF8, 0, w, -1, &s[0], n, nullptr, nullptr);
    return s;
}

static std::string quote(const std::string& v) {
    std::string s = "\"";
    char buf[8];
    for (unsigned char c : v) {
        if (c == '"') s += "\\\"";
        else if (c == '\\') s += "\\\\";
        else if (c < 0x20) { std::snprintf(buf, sizeof buf, "\\u%04x", c); s += buf; }
        else s += static_cast<char>(c);
    }
    return s + "\"";
}

struct Obj {
    std::string s;
    bool first = true;
    void key(const char* k) { s += first ? "{" : ","; first = false; s += '"'; s += k; s += "\":"; }
    void str(const char* k, const std::string& v) { key(k); s += quote(v); }
    void num(const char* k, unsigned long long v) { key(k); s += std::to_string(v); }
    void snum(const char* k, long long v) { key(k); s += std::to_string(v); }
    void raw(const char* k, const std::string& json) { key(k); s += json; }
    std::string close() { return first ? std::string("{}") : s + "}"; }
    void emit() { std::string c = close(); c += '\n'; std::fputs(c.c_str(), g_out); }
};

static std::string guid_str(const GUID& g) {
    char b[64];
    std::snprintf(b, sizeof b, "%08lX-%04X-%04X-%02X%02X-%02X%02X%02X%02X%02X%02X", g.Data1, g.Data2, g.Data3,
                  g.Data4[0], g.Data4[1], g.Data4[2], g.Data4[3], g.Data4[4], g.Data4[5], g.Data4[6], g.Data4[7]);
    return b;
}

// ---- generic property dump: one macro per getter type, the lists come from dia2.h ----------------
#define P_BOOL(n) { BOOL v = 0; if (s->get_##n(&v) == S_OK) { std::string& l = v ? t : f; if (!l.empty()) l += ','; l += "\"" #n "\""; } }
#define P_DWORD(n) { DWORD v = 0; if (s->get_##n(&v) == S_OK) o.num(#n, v); }
#define P_ULL(n) { ULONGLONG v = 0; if (s->get_##n(&v) == S_OK) o.num(#n, v); }
#define P_LONG(n) { LONG v = 0; if (s->get_##n(&v) == S_OK) o.snum(#n, v); }
#define P_LL(n) { LONGLONG v = 0; if (s->get_##n(&v) == S_OK) o.snum(#n, v); }
#define P_BSTR(n) { BSTR v = nullptr; if (s->get_##n(&v) == S_OK && v) { o.str(#n, utf8(v)); SysFreeString(v); } }
#define P_GUID(n) { GUID v; if (s->get_##n(&v) == S_OK) o.str(#n, guid_str(v)); }
#define P_VARIANT(n) { VARIANT v; VariantInit(&v); if (s->get_##n(&v) == S_OK) { \
    if (v.vt == VT_BSTR) o.str(#n, utf8(v.bstrVal)); \
    else if (v.vt == VT_I1 || v.vt == VT_I2 || v.vt == VT_I4 || v.vt == VT_INT || v.vt == VT_BOOL) { VARIANT w; VariantInit(&w); if (VariantChangeType(&w, &v, 0, VT_I4) == S_OK) o.snum(#n, w.lVal); } \
    else if (v.vt == VT_UI1 || v.vt == VT_UI2 || v.vt == VT_UI4 || v.vt == VT_UINT) { VARIANT w; VariantInit(&w); if (VariantChangeType(&w, &v, 0, VT_UI4) == S_OK) o.num(#n, w.ulVal); } \
    else if (v.vt == VT_I8) o.snum(#n, v.llVal); \
    else if (v.vt == VT_UI8) o.num(#n, v.ullVal); \
    else if (v.vt != VT_EMPTY) o.num(#n "_vt", v.vt); \
    VariantClear(&v); } }
#define P_SYM(n) { IDiaSymbol* r = nullptr; if (s->get_##n(&r) == S_OK && r) { DWORD id = 0; if (r->get_symIndexId(&id) == S_OK) o.num(#n "_id", id); r->Release(); } }

static void sym_props(IDiaSymbol* s, Obj& o) {
    std::string t, f;
#include "dia_symbol_props.inc"
    o.raw("t", "[" + t + "]");
    o.raw("f", "[" + f + "]");
}

static void contrib_props(IDiaSectionContrib* s, Obj& o) {
    std::string t, f;
#include "dia_contrib_props.inc"
    o.raw("t", "[" + t + "]");
    o.raw("f", "[" + f + "]");
}

static void segment_props(IDiaSegment* s, Obj& o) {
    std::string t, f;
#include "dia_segment_props.inc"
    o.raw("t", "[" + t + "]");
    o.raw("f", "[" + f + "]");
}

static void framedata_props(IDiaFrameData* s, Obj& o) {
    std::string t, f;
#include "dia_framedata_props.inc"
    o.raw("t", "[" + t + "]");
    o.raw("f", "[" + f + "]");
}

static std::string hex(const BYTE* p, DWORD n) {
    static const char* d = "0123456789abcdef";
    std::string s;
    s.reserve(n * 2);
    for (DWORD i = 0; i < n; ++i) { s += d[p[i] >> 4]; s += d[p[i] & 15]; }
    return s;
}

// The file ids that line records carry are not the ids of the SourceFiles table, so every file a
// line record names is written once, as a "linefile" record, the first time it is seen.
static std::set<DWORD> g_line_files;

static void note_line_file(IDiaLineNumber* ln, DWORD id) {
    if (!g_line_files.insert(id).second) return;
    Obj o;
    o.str("k", "linefile");
    o.num("id", id);
    Ptr<IDiaSourceFile> sf;
    if (ln->get_sourceFile(&sf) == S_OK && sf) {
        BSTR fn = nullptr;
        DWORD uid = 0, ct = 0, cb = 0;
        BYTE sum[64];
        if (sf->get_uniqueId(&uid) == S_OK) o.num("uniqueId", uid);
        if (sf->get_fileName(&fn) == S_OK && fn) { o.str("fileName", utf8(fn)); SysFreeString(fn); }
        if (sf->get_checksumType(&ct) == S_OK) o.num("checksumType", ct);
        if (sf->get_checksum(sizeof sum, &cb, sum) == S_OK) o.str("checksum", hex(sum, cb));
    }
    o.emit();
}

static std::string lines_json(IDiaEnumLineNumbers* e) {
    std::string out = "[";
    IDiaLineNumber* ln = nullptr;
    ULONG got = 0;
    bool first = true;
    while (e->Next(1, &ln, &got) == S_OK && got == 1) {
        DWORD rva = 0, len = 0, line = 0, lineEnd = 0, file = 0;
        ln->get_relativeVirtualAddress(&rva);
        ln->get_length(&len);
        ln->get_lineNumber(&line);
        ln->get_lineNumberEnd(&lineEnd);
        ln->get_sourceFileId(&file);
        note_line_file(ln, file);
        char b[96];
        std::snprintf(b, sizeof b, "%s[%lu,%lu,%lu,%lu,%lu]", first ? "" : ",", rva, len, line, lineEnd, file);
        out += b;
        first = false;
        ln->Release();
    }
    return out + "]";
}

static std::string type_str(IDiaSymbol* t, int depth = 0);

static std::string type_of(IDiaSymbol* s) {
    Ptr<IDiaSymbol> t;
    if (s->get_type(&t) != S_OK || !t) return std::string();
    return type_str(t);
}

// A rough, readable spelling of a type symbol.  For reports only; nothing is decided on it.
static std::string type_str(IDiaSymbol* t, int depth) {
    if (depth > 6) return "...";
    DWORD tag = 0;
    t->get_symTag(&tag);
    BSTR name = nullptr;
    std::string nm;
    if (t->get_name(&name) == S_OK && name) { nm = utf8(name); SysFreeString(name); }
    ULONGLONG len = 0;
    t->get_length(&len);
    switch (tag) {
        case SymTagBaseType: {
            DWORD bt = 0;
            t->get_baseType(&bt);
            return "base" + std::to_string(bt) + ":" + std::to_string(len);
        }
        case SymTagPointerType: {
            Ptr<IDiaSymbol> inner;
            BOOL ref = 0;
            t->get_reference(&ref);
            if (t->get_type(&inner) == S_OK && inner) return type_str(inner, depth + 1) + (ref ? "&" : "*");
            return "?*";
        }
        case SymTagArrayType: {
            Ptr<IDiaSymbol> inner;
            DWORD count = 0;
            t->get_count(&count);
            if (t->get_type(&inner) == S_OK && inner) return type_str(inner, depth + 1) + "[" + std::to_string(count) + "]";
            return "?[]";
        }
        case SymTagFunctionType: return "fn";
        case SymTagUDT: case SymTagEnum: case SymTagTypedef: return nm;
        case SymTagVTableShape: {
            DWORD count = 0;
            t->get_count(&count);
            return "vtshape:" + std::to_string(count);
        }
        default: return "tag" + std::to_string(tag);
    }
}

static unsigned long long g_locals_skipped = 0;

static void walk(IDiaSession* session, IDiaSymbol* s, DWORD parent, int depth) {
    DWORD tag = 0, id = 0;
    s->get_symTag(&tag);
    s->get_symIndexId(&id);
    if (tag == SymTagData) {
        DWORD loc = 0;
        s->get_locationType(&loc);
        if (loc != LocIsStatic && loc != LocIsTLS && loc != LocIsConstant) { ++g_locals_skipped; return; }
    }
    Obj o;
    o.str("k", "sym");
    o.num("depth", depth);
    o.num("parent", parent);
    sym_props(s, o);
    if (tag == SymTagFunction) {
        DWORD rva = 0;
        ULONGLONG len = 0;
        if (s->get_relativeVirtualAddress(&rva) == S_OK && s->get_length(&len) == S_OK && len) {
            Ptr<IDiaEnumLineNumbers> e;
            if (session->findLinesByRVA(rva, static_cast<DWORD>(len), &e) == S_OK && e) o.raw("lines", lines_json(e));
        }
        Ptr<IDiaSymbol> ft;
        if (s->get_type(&ft) == S_OK && ft) {
            Obj to;
            sym_props(ft, to);
            o.raw("type", to.close());
        }
    } else if (tag == SymTagInlineSite) {
        Ptr<IDiaEnumLineNumbers> e;
        if (s->findInlineeLines(&e) == S_OK && e) o.raw("lines", lines_json(e));
    } else if (tag == SymTagData) {
        o.str("type_str", type_of(s));
    }
    o.emit();
    Ptr<IDiaEnumSymbols> kids;
    if (s->findChildren(SymTagNull, nullptr, nsNone, &kids) != S_OK || !kids) return;
    IDiaSymbol* c = nullptr;
    ULONG got = 0;
    while (kids->Next(1, &c, &got) == S_OK && got == 1) {
        walk(session, c, id, depth + 1);
        c->Release();
    }
}

static void dump_global_tag(IDiaSymbol* global, enum SymTagEnum tag) {
    Ptr<IDiaEnumSymbols> e;
    if (global->findChildren(tag, nullptr, nsNone, &e) != S_OK || !e) return;
    IDiaSymbol* s = nullptr;
    ULONG got = 0;
    while (e->Next(1, &s, &got) == S_OK && got == 1) {
        bool skip = false;
        if (tag == SymTagData) {
            DWORD loc = 0;
            s->get_locationType(&loc);
            skip = loc != LocIsStatic && loc != LocIsTLS;
        }
        if (!skip) {
            Obj o;
            o.str("k", "global");
            sym_props(s, o);
            if (tag == SymTagData) o.str("type_str", type_of(s));
            o.emit();
        }
        s->Release();
    }
}

static void dump_udts(IDiaSymbol* global) {
    Ptr<IDiaEnumSymbols> e;
    if (global->findChildren(SymTagUDT, nullptr, nsNone, &e) != S_OK || !e) return;
    IDiaSymbol* u = nullptr;
    ULONG got = 0;
    while (e->Next(1, &u, &got) == S_OK && got == 1) {
        DWORD uid = 0;
        u->get_symIndexId(&uid);
        Obj o;
        o.str("k", "udt");
        sym_props(u, o);
        Ptr<IDiaLineNumber> ln;
        if (u->getSrcLineOnTypeDefn(&ln) == S_OK && ln) {
            DWORD line = 0;
            ln->get_lineNumber(&line);
            o.num("defn_line", line);
            Ptr<IDiaSourceFile> sf;
            BSTR fn = nullptr;
            if (ln->get_sourceFile(&sf) == S_OK && sf && sf->get_fileName(&fn) == S_OK && fn) {
                o.str("defn_file", utf8(fn));
                SysFreeString(fn);
            }
        }
        o.emit();
        Ptr<IDiaEnumSymbols> kids;
        if (u->findChildren(SymTagNull, nullptr, nsNone, &kids) == S_OK && kids) {
            IDiaSymbol* c = nullptr;
            ULONG g2 = 0;
            while (kids->Next(1, &c, &g2) == S_OK && g2 == 1) {
                DWORD tag = 0;
                c->get_symTag(&tag);
                if (tag == SymTagData || tag == SymTagBaseClass || tag == SymTagFunction || tag == SymTagVTable) {
                    Obj co;
                    co.str("k", "udt_child");
                    co.num("udt", uid);
                    sym_props(c, co);
                    co.str("type_str", type_of(c));
                    co.emit();
                }
                c->Release();
            }
        }
        u->Release();
    }
}

static void dump_tables(IDiaSession* session) {
    Ptr<IDiaEnumTables> tables;
    if (session->getEnumTables(&tables) == S_OK && tables) {
        IDiaTable* t = nullptr;
        ULONG got = 0;
        while (tables->Next(1, &t, &got) == S_OK && got == 1) {
            BSTR name = nullptr;
            LONG count = 0;
            t->get_name(&name);
            t->get_Count(&count);
            Obj o;
            o.str("k", "table");
            o.str("name", utf8(name));
            o.snum("count", count);
            o.emit();
            if (name) SysFreeString(name);
            Ptr<IDiaEnumSectionContribs> contribs;
            Ptr<IDiaEnumSegments> segments;
            Ptr<IDiaEnumFrameData> frames;
            Ptr<IDiaEnumSourceFiles> files;
            if (t->QueryInterface(__uuidof(IDiaEnumSectionContribs), reinterpret_cast<void**>(&contribs)) == S_OK && contribs) {
                IDiaSectionContrib* c = nullptr;
                while (contribs->Next(1, &c, &got) == S_OK && got == 1) {
                    Obj co;
                    co.str("k", "contrib");
                    contrib_props(c, co);
                    Ptr<IDiaSymbol> comp;
                    BSTR cn = nullptr;
                    if (c->get_compiland(&comp) == S_OK && comp && comp->get_name(&cn) == S_OK && cn) {
                        co.str("compiland", utf8(cn));
                        SysFreeString(cn);
                    }
                    co.emit();
                    c->Release();
                }
            } else if (t->QueryInterface(__uuidof(IDiaEnumSegments), reinterpret_cast<void**>(&segments)) == S_OK && segments) {
                IDiaSegment* c = nullptr;
                while (segments->Next(1, &c, &got) == S_OK && got == 1) {
                    Obj co;
                    co.str("k", "segment");
                    segment_props(c, co);
                    co.emit();
                    c->Release();
                }
            } else if (t->QueryInterface(__uuidof(IDiaEnumFrameData), reinterpret_cast<void**>(&frames)) == S_OK && frames) {
                IDiaFrameData* c = nullptr;
                while (frames->Next(1, &c, &got) == S_OK && got == 1) {
                    Obj co;
                    co.str("k", "framedata");
                    framedata_props(c, co);
                    co.emit();
                    c->Release();
                }
            } else if (t->QueryInterface(__uuidof(IDiaEnumSourceFiles), reinterpret_cast<void**>(&files)) == S_OK && files) {
                IDiaSourceFile* c = nullptr;
                while (files->Next(1, &c, &got) == S_OK && got == 1) {
                    Obj co;
                    co.str("k", "srcfile");
                    DWORD id = 0, ct = 0, cb = 0;
                    BSTR fn = nullptr;
                    BYTE sum[64];
                    c->get_uniqueId(&id);
                    co.num("id", id);
                    if (c->get_fileName(&fn) == S_OK && fn) { co.str("fileName", utf8(fn)); SysFreeString(fn); }
                    if (c->get_checksumType(&ct) == S_OK) co.num("checksumType", ct);
                    if (c->get_checksum(sizeof sum, &cb, sum) == S_OK) co.str("checksum", hex(sum, cb));
                    co.emit();
                    c->Release();
                }
            }
            t->Release();
        }
    }
    Ptr<IDiaEnumDebugStreams> streams;
    if (session->getEnumDebugStreams(&streams) == S_OK && streams) {
        IDiaEnumDebugStreamData* st = nullptr;
        ULONG got = 0;
        while (streams->Next(1, &st, &got) == S_OK && got == 1) {
            BSTR name = nullptr;
            LONG count = 0;
            st->get_name(&name);
            st->get_Count(&count);
            Obj o;
            o.str("k", "stream");
            o.str("name", utf8(name));
            o.snum("count", count);
            // items are small fixed-size records; keep them raw so nothing is interpreted here
            std::string items = "[";
            unsigned long long total = 0;
            for (LONG i = 0; i < count && total < (1u << 20); ++i) {
                BYTE buf[4096];
                DWORD cb = 0;
                ULONG fetched = 0;
                if (st->Next(1, sizeof buf, &cb, buf, &fetched) != S_OK || fetched != 1) break;
                items += (i ? ",\"" : "\"") + hex(buf, cb) + "\"";
                total += cb;
            }
            o.raw("items_hex", items + "]");
            o.emit();
            if (name) SysFreeString(name);
            st->Release();
        }
    }
}

int wmain(int argc, wchar_t** argv) {
    if (argc != 4) {
        std::fprintf(stderr, "usage: pdbdump <in.pdb> <out.jsonl> <msdia140.dll>\n");
        return 2;
    }
    if (FAILED(CoInitialize(nullptr))) return 3;
    Ptr<IDiaDataSource> source;
    HRESULT hr = NoRegCoCreate(argv[3], __uuidof(DiaSource), __uuidof(IDiaDataSource), reinterpret_cast<void**>(&source));
    if (FAILED(hr)) { std::fprintf(stderr, "cannot create DiaSource from the given dll: 0x%08lx\n", hr); return 3; }
    hr = source->loadDataFromPdb(argv[1]);
    if (FAILED(hr)) { std::fprintf(stderr, "loadDataFromPdb failed: 0x%08lx\n", hr); return 4; }
    Ptr<IDiaSession> session;
    if (FAILED(source->openSession(&session))) return 4;
    Ptr<IDiaSymbol> global;
    if (FAILED(session->get_globalScope(&global))) return 4;
    if (_wfopen_s(&g_out, argv[2], L"wb") != 0 || !g_out) { std::fprintf(stderr, "cannot open output\n"); return 5; }
    {
        Obj o;
        o.str("k", "pdb");
        sym_props(global, o);
        o.emit();
    }
    // 1. everything reachable from the compilands
    {
        Ptr<IDiaEnumSymbols> comps;
        if (global->findChildren(SymTagCompiland, nullptr, nsNone, &comps) == S_OK && comps) {
            IDiaSymbol* c = nullptr;
            ULONG got = 0;
            while (comps->Next(1, &c, &got) == S_OK && got == 1) {
                walk(session, c, 0, 0);
                c->Release();
            }
        }
    }
    // 2. what the global scope returns per tag
    dump_global_tag(global, SymTagFunction);
    dump_global_tag(global, SymTagPublicSymbol);
    dump_global_tag(global, SymTagThunk);
    dump_global_tag(global, SymTagData);
    dump_global_tag(global, SymTagExport);
    // 3. types
    dump_udts(global);
    // 4. tables and debug streams
    dump_tables(session);
    {
        Obj o;
        o.str("k", "end");
        o.num("locals_and_parameters_not_written", g_locals_skipped);
        o.emit();
    }
    std::fclose(g_out);
    return 0;
}
