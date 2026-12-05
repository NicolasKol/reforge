// t05_strings: functions that own a unique string, share one, or reach one through a table.
#include <cstdio>
#include "lab.h"

using namespace lab;

int main(int argc, char** argv) {
    (void)argv;
    int acc = 0;
    acc += log_open(argc);
    acc += report_missing_asset(argc + 2);
    acc += parse_header(argc * 3);
    acc += verify_block_a(argc);
    acc += verify_block_b(argc + 1);
    acc += risky_parse(argc);
    acc += risky_parse(argc + 40);
    for (int op = 0; op < 9; ++op) std::printf("%s ", opcode_name(op + argc - 1));
    std::printf("\n%ls\n", wide_banner(argc));
    std::printf("%s\n", table_text(argc));
    if (acc < -1000000) fatal("unreachable in practice");
    std::printf("acc %d\n", acc);
    return 0;
}
