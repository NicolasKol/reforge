// t06_fold: functions small or identical enough to be folded or inlined.
#include <cstdio>
#include "lab.h"

using namespace lab;

int main(int argc, char** argv) {
    (void)argv;
    unsigned u = static_cast<unsigned>(argc) * 2654435761u;
    int acc = get_five_a() + get_five_b() + add_a(argc, 3) + add_b(argc, 4);
    acc += static_cast<int>(mix_a(u) ^ mix_b(u + 1) ^ mix_c(u + 2));
    acc += main_helper_result(argc) + impl_helper_result(argc);
    acc += called_once(argc) + called_twice(argc) + called_twice(argc + 1);
    acc += never_inlined(argc) + fib(argc + 10);
    Weighable* things[5];
    for (int i = 0; i < 5; ++i) things[i] = make_thing((i + argc) % 5, 10 + i);
    for (int i = 0; i < 5; ++i) {
        acc += things[i]->weight() + things[i]->price();
        things[i]->on_event();
    }
    Animal* pets[3] = {make_animal(argc % 3), make_animal((argc + 1) % 3), make_animal((argc + 2) % 3)};
    for (Animal* p : pets) acc += p->legs() * 10 + p->sound();
    acc += weigh_unrelated(argc);
    std::printf("acc %d\n", acc);
    for (int i = 0; i < 5; ++i) delete things[i];
    for (Animal* p : pets) delete p;
    return 0;
}
