// t07_vfold: trivially identical virtual methods in many unrelated and related classes.
#include <cstdio>
#include "lab.h"

using namespace lab;

template <class T>
static int poke(T* p, int x) {
    p->tick();
    return p->zero() + (p->yes() ? 1 : 0) + p->ident() + p->twice(x) + p->value();
}

int main(int argc, char** argv) {
    (void)argv;
    long long acc = 0;
#define LAB_POKE(N) acc += poke(get_u##N(), argc);
    LAB_U_LIST(LAB_POKE)
    for (int i = 0; i < component_count(); ++i) {
        Component* c = make_component((i + argc - 1) % component_count());
        c->tick();
        acc += c->kind() * 7 + (c->enabled() ? 3 : 0) + c->id();
        if (auto* w = dynamic_cast<Widget*>(c)) acc += w->width();
        delete c;
    }
    std::printf("acc %lld\n", acc);
    return 0;
}
