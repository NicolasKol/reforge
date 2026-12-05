#pragma once
#include <cstdint>

// t07_vfold: many classes whose virtual methods are trivially identical (empty bodies, constant
// returns, defaulted destructors), the pattern the field profile reports for the game: a handful
// of functions serving a very large number of vtable slots of unrelated classes.

namespace lab {

#define LAB_U_LIST(X) \
    X(0) X(1) X(2) X(3) X(4) X(5) X(6) X(7) X(8) X(9) X(10) X(11) \
    X(12) X(13) X(14) X(15) X(16) X(17) X(18) X(19) X(20) X(21) X(22) X(23)

// ---- 24 unrelated classes: no common base ---------------------------------
#define LAB_U(N)                                                  \
    struct U##N {                                                 \
        int v_ = N;                                               \
        virtual ~U##N() = default;                                \
        virtual void tick() {}                                    \
        virtual int zero() const { return 0; }                    \
        virtual bool yes() const { return true; }                 \
        virtual int ident() const { return 1000 + N; }            \
        virtual int twice(int x) const { return x * 2; }          \
        virtual int value() const { return v_; }                  \
    };                                                            \
    U##N* get_u##N();
LAB_U_LIST(LAB_U)

// ---- one hierarchy: 16 classes directly under Component --------------------
struct Component {
    int n_ = 0;
    virtual ~Component() = default;
    virtual void tick() {}
    virtual int kind() const { return 0; }
    virtual bool enabled() const { return true; }
    virtual int id() const = 0;
};

#define LAB_C_LIST(X) X(0) X(1) X(2) X(3) X(4) X(5) X(6) X(7) X(8) X(9) X(10) X(11) X(12) X(13) X(14) X(15)
#define LAB_C(N)                                                  \
    struct C##N : Component {                                     \
        void tick() override {}                                   \
        int kind() const override { return 0; }                   \
        bool enabled() const override { return (N & 1) != 0; }    \
        int id() const override { return 100 + N; }               \
    };
LAB_C_LIST(LAB_C)

// ---- a second level: 8 classes under Widget, which is under Component ------
struct Widget : Component {
    int kind() const override { return 1; }
    int id() const override { return 200; }
    virtual int width() const { return 10; }
};

#define LAB_W_LIST(X) X(0) X(1) X(2) X(3) X(4) X(5) X(6) X(7)
#define LAB_W(N)                                                  \
    struct W##N : Widget {                                        \
        int width() const override { return 10; }                 \
        int id() const override { return 300 + N; }               \
    };
LAB_W_LIST(LAB_W)

Component* make_component(int which);
int component_count();

}  // namespace lab
