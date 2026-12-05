#include <cstdio>
#include "lab.h"

namespace lab {

int get_five_a() { return 5; }
int get_five_b() { return 5; }
int add_a(int x, int y) { return x + y; }
int add_b(int x, int y) { return x + y; }

uint32_t mix_a(uint32_t x) {
    for (int i = 0; i < 4; ++i) {
        x ^= x >> 13;
        x *= 0x5bd1e995u;
        x ^= x << 7;
    }
    return x;
}

uint32_t mix_b(uint32_t x) {
    for (int i = 0; i < 4; ++i) {
        x ^= x >> 13;
        x *= 0x5bd1e995u;
        x ^= x << 7;
    }
    return x;
}

uint32_t mix_c(uint32_t x) {
    for (int i = 0; i < 4; ++i) {
        x ^= x >> 13;
        x *= 0x1b873593u;
        x ^= x << 7;
    }
    return x;
}

// a second function called `helper` lives in helper2.cpp
static int helper(int x) { return x * 31 + 7; }
int impl_helper_result(int x) { return helper(x) + helper(x + 1); }

static int once_body(int x) { return (x * x) ^ 0x55; }
int called_once(int x) { return once_body(x) + 1; }
int called_twice(int x) { return x * 3 - 1; }
int never_inlined(int x) { return x * 7 + 2; }
int fib(int n) { return n < 2 ? n : fib(n - 1) + fib(n - 2); }

Weighable::~Weighable() {}
void Weighable::on_event() {}

int Apple::weight() const { return w_; }
int Brick::weight() const { return w_; }
int Cloud::weight() const { return w_; }
int Dune::weight() const { return w_; }
int Ember::weight() const { return w_; }

int Apple::price() const { return w_ * 2; }
int Brick::price() const { return w_ * 2; }       // same body as Apple::price
int Cloud::price() const { return w_ * 3 + 1; }
int Dune::price() const { return 11; }
int Ember::price() const { return 11; }           // same body as Dune::price

void Apple::on_event() {}                          // empty, like the base's
void Brick::on_event() { std::printf("brick event\n"); }

Weighable* make_thing(int which, int w) {
    Weighable* t;
    switch (which) {
        case 0: t = new Apple; break;
        case 1: t = new Brick; break;
        case 2: t = new Cloud; break;
        case 3: t = new Dune; break;
        default: t = new Ember; break;
    }
    t->w_ = w;
    return t;
}

Animal::~Animal() {}
int Animal::legs() const { return 0; }
int Animal::sound() const { return 0; }
int Dog::legs() const { return 4; }
int Cat::legs() const { return 4; }               // same body as Dog::legs
int Dog::sound() const { return 1; }
int Cat::sound() const { return 2; }

Animal* make_animal(int which) {
    switch (which) {
        case 0: return new Dog;
        case 1: return new Cat;
        default: return new Animal;
    }
}

int Crate::weight() const { return w_; }
int Crate::stacked() const { return w_ * 4; }
int Barrel::weight() const { return w_; }          // same body as Crate::weight, no common base
int Barrel::rolled() const { return w_ * 9; }

int weigh_unrelated(int x) {
    Crate* c = new Crate;
    Barrel* b = new Barrel;
    int r = (x & 1 ? c->weight() : b->weight()) + c->stacked() + b->rolled();
    delete c;
    delete b;
    return r;
}

}  // namespace lab
