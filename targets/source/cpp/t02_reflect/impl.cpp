#include <cstddef>
#include <cstdio>
#include <cstring>
#include "lab.h"

namespace lab {

static const FieldDesc* g_head = nullptr;
static int g_count = 0;

void TypeRegistry::add(FieldDesc* d) {
    d->next = g_head;
    g_head = d;
    ++g_count;
}

const FieldDesc* TypeRegistry::find(const char* owner, const char* name) {
    for (const FieldDesc* d = g_head; d; d = d->next)
        if (std::strcmp(d->owner, owner) == 0 && std::strcmp(d->name, name) == 0) return d;
    return nullptr;
}

int TypeRegistry::count() { return g_count; }

// One accessor pair per registered field: a distinct function for every (class, member).
template <class C, class F, F C::*M>
int field_get(const void* o) { return static_cast<int>(static_cast<const C*>(o)->*M); }

template <class C, class F, F C::*M>
void field_set(void* o, int v) { static_cast<C*>(o)->*M = static_cast<F>(v); }

struct FieldReg {
    FieldDesc d;
    FieldReg(const char* owner, const char* name, uint32_t offset, uint32_t size,
             int (*get)(const void*), void (*set)(void*, int)) {
        d = FieldDesc{owner, name, offset, size, get, set, nullptr};
        TypeRegistry::add(&d);
    }
};

#define LAB_FIELD(C, F)                                                              \
    static FieldReg reg_##C##F(#C, #F, static_cast<uint32_t>(offsetof(C, F)),         \
                               static_cast<uint32_t>(sizeof(C::F)),                  \
                               &field_get<C, decltype(C::F), &C::F>,                 \
                               &field_set<C, decltype(C::F), &C::F>)

LAB_FIELD(Actor, _hp);
LAB_FIELD(Actor, _mana);
LAB_FIELD(Actor, _speed);
LAB_FIELD(Actor, _team);
LAB_FIELD(Actor, _guid);
LAB_FIELD(Actor, _level);
LAB_FIELD(Wagon, _wheels);
LAB_FIELD(Wagon, _cargo);
LAB_FIELD(Wagon, _owner);
LAB_FIELD(Vec3, _x);
LAB_FIELD(Vec3, _y);
LAB_FIELD(Vec3, _z);
LAB_FIELD(PackedHeader, _kind);
LAB_FIELD(PackedHeader, _length);
LAB_FIELD(PackedHeader, _crc);

void touch_registrations() {}

int dump_fields(char* buf, int n) {
    int used = 0;
    for (const FieldDesc* d = g_head; d && used < n; d = d->next)
        used += std::snprintf(buf + used, n - used, "%s.%s +%u (%u)\n", d->owner, d->name, d->offset, d->size);
    return used;
}

}  // namespace lab
