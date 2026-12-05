// t04_gvars: a registry of named variables looked up by a hash of the name.
#include <cstdio>
#include "lab.h"

using namespace lab;

int main(int argc, char** argv) {
    (void)argv;
    std::printf("fog %d draw %d npc %d trade %d both %d\n",
                fog_factor(argc * 10), clamp_draw(argc * 900), npc_budget(argc),
                trade_cost(100 * argc), fog_and_draw(argc));
    std::printf("npc again %d\n", npc_headroom(argc));
    if (EngineVar* v = gv_find(gv_hash("trade.fee"))) {
        v->value = 7 + argc;
        std::printf("trade.fee -> %d, cost now %d\n", v->value, trade_cost(100));
    }
    std::printf("%d variables registered, %d with a text name\n", gv_count(false), gv_count(true));
    return 0;
}
