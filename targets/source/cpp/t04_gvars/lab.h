#pragma once
#include <cstdint>

namespace lab {

struct EngineVar {
    uint32_t hash;
    const char* name;   // null when registered by hash only
    int value;
    int def;
    EngineVar* next;
};

constexpr uint32_t gv_hash_ct(const char* s) {
    uint32_t h = 2166136261u;
    while (*s) {
        h ^= static_cast<unsigned char>(*s++);
        h *= 16777619u;
    }
    return h;
}

uint32_t gv_hash(const char* s);
void gv_register(EngineVar* v, const char* name, uint32_t hash, int def);
EngineVar* gv_find(uint32_t hash);
int gv_count(bool named_only);

int fog_factor(int x);
int clamp_draw(int x);
int npc_budget(int x);
int npc_headroom(int x);
int trade_cost(int x);
int fog_and_draw(int x);

}  // namespace lab
