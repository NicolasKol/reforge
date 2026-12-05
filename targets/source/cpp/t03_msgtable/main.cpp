// t03_msgtable: message handlers, as a table of free functions and as handler classes.
#include <cstdio>
#include "lab.h"

using namespace lab;

int main(int argc, char** argv) {
    (void)argv;
    int total = 0;
    for (uint32_t id = 0x100; id < 0x100 + 8; ++id) {
        Msg m{id, argc, static_cast<int>(id & 7)};
        total += dispatch(m);
    }
    for (uint32_t id = 0x200; id < 0x200 + 8; ++id) {
        Msg m{id, argc + 1, static_cast<int>(id & 3)};
        total += dispatch_troc(m);
    }
    std::printf("total %d over %d table handlers and %d handler classes\n", total, handler_count(), troc_count());
    return 0;
}
