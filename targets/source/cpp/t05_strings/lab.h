#pragma once
#include <cstdint>

namespace lab {

struct ParseError {
    int code;
    explicit ParseError(int c) : code(c) {}
    virtual ~ParseError();
    virtual const char* what() const;
};

int log_open(int handle);
int report_missing_asset(int id);
int parse_header(int kind);
int verify_block_a(int n);
int verify_block_b(int n);
int risky_parse(int n);
const char* opcode_name(int op);
const wchar_t* wide_banner(int n);
const char* table_text(int i);
[[noreturn]] void fatal(const char* why);

}  // namespace lab
