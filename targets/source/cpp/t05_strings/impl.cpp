#include <cstdio>
#include <cstdlib>
#include "lab.h"

namespace lab {

ParseError::~ParseError() {}
const char* ParseError::what() const { return "parse error: generic"; }

// each of these three owns one string that nothing else references
int log_open(int handle) {
    std::printf("log: opened handle %d\n", handle);
    return handle + 1;
}

int report_missing_asset(int id) {
    std::printf("asset: id %d is missing from the pack\n", id);
    return -id;
}

int parse_header(int kind) {
    if (kind & 1) {
        std::printf("header: odd kind %d rejected\n", kind);
        return 0;
    }
    std::printf("header: kind %d accepted\n", kind);
    return kind / 2;
}

// two functions share one string
int verify_block_a(int n) {
    if (n % 5 == 0) std::printf("verify: checksum mismatch\n");
    return n * 3;
}

int verify_block_b(int n) {
    if (n % 7 == 0) std::printf("verify: checksum mismatch\n");
    return n * 5 + 1;
}

// a string that lives in a catch block: the block is a separate piece of code
static int checked_step(int n) {
    if (n > 30) throw ParseError(n);
    return n * 2;
}

int risky_parse(int n) {
    try {
        return checked_step(n) + checked_step(n / 2);
    } catch (const ParseError& e) {
        std::printf("risky_parse: caught code %d (%s)\n", e.code, e.what());
        return -1;
    }
}

// strings reached through a jump table
const char* opcode_name(int op) {
    switch (op) {
        case 0: return "op:nop";
        case 1: return "op:load";
        case 2: return "op:store";
        case 3: return "op:add";
        case 4: return "op:sub";
        case 5: return "op:jump";
        case 6: return "op:call";
        case 7: return "op:ret";
        default: return "op:unknown";
    }
}

const wchar_t* wide_banner(int n) { return n & 1 ? L"wide: odd banner" : L"wide: even banner"; }

// strings reached through a data table: no instruction references the text itself
static const char* const g_texts[] = {"table: zero", "table: one", "table: two", "table: three"};
const char* table_text(int i) { return g_texts[static_cast<unsigned>(i) % 4]; }

void fatal(const char* why) {
    std::printf("fatal: %s\n", why);
    std::abort();
}

}  // namespace lab
