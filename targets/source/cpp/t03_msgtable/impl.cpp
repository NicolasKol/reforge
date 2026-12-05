#include <cstdio>
#include "lab.h"

namespace lab {

// ---- flavour 1 -------------------------------------------------------------
static int on_ping(const Msg& m) { return m.a + 1; }
static int on_pong(const Msg& m) { return m.a - 1; }
static int on_spawn(const Msg& m) {
    int t = 0;
    for (int i = 0; i < m.b + 3; ++i) t += (m.a ^ i) * 3;
    return t;
}
static int on_despawn(const Msg& m) {
    std::printf("despawn %d\n", m.a);
    return -m.a;
}
static int on_tick(const Msg& m) { return m.a * m.b; }
// same body as on_tick: a candidate for identical-code folding inside the table
static int on_tock(const Msg& m) { return m.a * m.b; }

static const HandlerEntry g_handlers[] = {
    {0x100, "ping", &on_ping},
    {0x101, "pong", &on_pong},
    {0x102, "spawn", &on_spawn},
    {0x103, "despawn", &on_despawn},
    {0x104, "tick", &on_tick},
    {0x105, "tock", &on_tock},
};

int handler_count() { return static_cast<int>(sizeof g_handlers / sizeof g_handlers[0]); }

int dispatch(const Msg& m) {
    for (const HandlerEntry& e : g_handlers)
        if (e.id == m.id) return e.fn(m);
    return 0;
}

// ---- flavour 2 -------------------------------------------------------------
Troc::~Troc() {}

#define LAB_TR(Name, Id, Expr)                                    \
    struct Name final : Troc {                                    \
        uint32_t id() const override { return Id; }               \
        int handle(const Msg& m) override { return Expr; }        \
    };                                                            \
    static Name g_##Name;

LAB_TR(TrLogin, 0x200, m.a * 2 + m.b)
LAB_TR(TrLogout, 0x201, m.a + m.b)
LAB_TR(TrMove, 0x202, m.a * m.a - m.b)
LAB_TR(TrAttack, 0x203, (m.a << 3) ^ m.b)
LAB_TR(TrTrade, 0x204, std::printf("trade %d\n", m.a))
// same body as TrLogout::handle
LAB_TR(TrChat, 0x205, m.a + m.b)

static Troc* const g_trocs[] = {&g_TrLogin, &g_TrLogout, &g_TrMove, &g_TrAttack, &g_TrTrade, &g_TrChat};

int troc_count() { return static_cast<int>(sizeof g_trocs / sizeof g_trocs[0]); }

int dispatch_troc(const Msg& m) {
    for (Troc* t : g_trocs)
        if (t->id() == m.id) return t->handle(m);
    return 0;
}

}  // namespace lab
