#include <cstdio>
#include "lab.h"

namespace lab {

static EngineVar* g_vars = nullptr;

uint32_t gv_hash(const char* s) { return gv_hash_ct(s); }

void gv_register(EngineVar* v, const char* name, uint32_t hash, int def) {
    v->hash = hash;
    v->name = name;
    v->value = def;
    v->def = def;
    v->next = g_vars;
    g_vars = v;
}

EngineVar* gv_find(uint32_t hash) {
    for (EngineVar* v = g_vars; v; v = v->next)
        if (v->hash == hash) return v;
    return nullptr;
}

int gv_count(bool named_only) {
    int n = 0;
    for (EngineVar* v = g_vars; v; v = v->next)
        if (!named_only || v->name) ++n;
    return n;
}

struct GvInit {
    GvInit(EngineVar* v, const char* name, uint32_t hash, int def) { gv_register(v, name, hash, def); }
};

// registered with its text name
#define LAB_GV(ident, text, def)                                                    \
    EngineVar ident;                                                                \
    static GvInit init_##ident(&ident, text, gv_hash_ct(text), def)
// registered by hash only, as most of the field's variables are
#define LAB_GV_HASHED(ident, text, def)                                             \
    EngineVar ident;                                                                \
    static GvInit init_##ident(&ident, nullptr, gv_hash_ct(text), def)

LAB_GV(g_fogDensity, "render.fogDensity", 35);
LAB_GV(g_drawDistance, "render.drawDistance", 1200);
LAB_GV_HASHED(g_maxNpc, "world.maxNpc", 64);
LAB_GV(g_tradeFee, "trade.fee", 5);
LAB_GV_HASHED(g_debugOverlay, "debug.overlay", 0);
LAB_GV_HASHED(g_neverRead, "debug.neverRead", 9);

// one function per variable
int fog_factor(int x) { return x * g_fogDensity.value / 100; }
int clamp_draw(int x) { return x > g_drawDistance.value ? g_drawDistance.value : x; }
int trade_cost(int x) { return x + x * g_tradeFee.value / 100; }
// two functions use the same variable
int npc_budget(int x) { return g_maxNpc.value - x; }
int npc_headroom(int x) { return (g_maxNpc.value - x) * 100 / (g_maxNpc.value + 1); }
// one function uses two variables, and one variable is only read here
int fog_and_draw(int x) {
    if (g_debugOverlay.value) std::printf("overlay on\n");
    return g_fogDensity.value * x + g_drawDistance.value;
}

}  // namespace lab
