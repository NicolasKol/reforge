#pragma once
#include <cstdint>

namespace lab {

// ---- free functions with identical bodies ---------------------------------
int get_five_a();
int get_five_b();
int add_a(int x, int y);
int add_b(int x, int y);
uint32_t mix_a(uint32_t x);
uint32_t mix_b(uint32_t x);   // same body as mix_a
uint32_t mix_c(uint32_t x);   // same shape, different constant

// ---- same name, different function, one per translation unit ---------------
int main_helper_result(int x);
int impl_helper_result(int x);

// ---- inlining candidates ---------------------------------------------------
int called_once(int x);
int called_twice(int x);
__declspec(noinline) int never_inlined(int x);
int fib(int n);

// ---- identical virtual methods in five unrelated implementations -----------
struct Weighable {
    int w_ = 0;
    virtual ~Weighable();
    virtual int weight() const = 0;
    virtual int price() const = 0;
    virtual void on_event();
};

struct Apple : Weighable { int weight() const override; int price() const override; void on_event() override; };
struct Brick : Weighable { int weight() const override; int price() const override; void on_event() override; };
struct Cloud : Weighable { int weight() const override; int price() const override; };
struct Dune  : Weighable { int weight() const override; int price() const override; };
struct Ember : Weighable { int weight() const override; int price() const override; };

Weighable* make_thing(int which, int w);

// ---- identical overrides inside one hierarchy ------------------------------
struct Animal {
    virtual ~Animal();
    virtual int legs() const;
    virtual int sound() const;
};
struct Dog : Animal { int legs() const override; int sound() const override; };
struct Cat : Animal { int legs() const override; int sound() const override; };

Animal* make_animal(int which);

// ---- classes with no common base whose methods are identical ---------------
struct Crate { int w_ = 3; virtual int weight() const; virtual int stacked() const; };
struct Barrel { int w_ = 4; virtual int weight() const; virtual int rolled() const; };
int weigh_unrelated(int x);

}  // namespace lab
